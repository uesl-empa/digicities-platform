# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The user's path, end to end, in one process.

What is real: the FastAPI app and every router, the workspace registry and
storage, provisioning, the graph client, the onboarding agent's own
``AgentSession`` (from the agent repository), convert and submit.

What is a stand-in: the triplestore (``FakeTriplestore``, real HTTP over an
rdflib dataset), the model service (``StubService``), and the language model
(``ScriptedModel``: replies a test queues; any call a test did not queue fails
the test, so a run is the same every time and needs no key).

The agent repository is found through ``AGENT_DIR``, else ``MODULES_DIR``, else
next to this repository. Without it these tests skip; ``REQUIRE_AGENT=1`` (CI)
turns the skip into a failure.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

from e2e_support import WS_ID, FakeTriplestore, StubService

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO = REPO_ROOT / "demo_workspaces" / "energy-simulation"


def _agent_dir() -> Path | None:
    candidates = [os.getenv("AGENT_DIR"), os.getenv("MODULES_DIR"),
                  REPO_ROOT.parent / "digicities-onboarding-agent",
                  REPO_ROOT.parent.parent / "digicities-onboarding-agent"]
    for c in candidates:
        if c and (Path(c) / "onboarding_agent" / "headless.py").is_file():
            return Path(c)
    return None


class ScriptedModel:
    """Stands in for every chat model the agent builds. ``queue(reply)`` adds the
    next reply; a call with nothing queued fails the test and says what was asked."""

    def __init__(self):
        self.replies: list = []
        self.calls: list = []

    def queue(self, *replies) -> None:
        self.replies.extend(replies)

    def _next(self, prompt, schema=None):
        self.calls.append(prompt)
        if not self.replies:
            raise AssertionError(
                "the agent called the language model, and the test queued no reply. "
                f"It asked: {str(prompt)[:400]}")
        reply = self.replies.pop(0)
        if schema is not None:
            return schema(**reply) if isinstance(reply, dict) and isinstance(schema, type) else reply
        from langchain_core.messages import AIMessage
        return reply if isinstance(reply, AIMessage) else AIMessage(content=str(reply))



# The model the running test scripts. Clients look it up when they are CALLED:
# the agent builds some clients once, when a module is first imported, and those
# must answer from the current test's script, not from the one that was current
# at import.
_CURRENT: list[ScriptedModel] = []


class _Client:
    """What the agent's model factory returns while these tests run."""

    def __init__(self, schema=None):
        self._schema = schema

    def _answer(self, prompt):
        if not _CURRENT:
            raise AssertionError("the agent called the language model outside an end-to-end test")
        return _CURRENT[-1]._next(prompt, self._schema)

    def invoke(self, prompt, *a, **k):
        return self._answer(prompt)

    def stream(self, prompt, *a, **k):
        yield self._answer(prompt)

    def with_structured_output(self, schema=None, **k):
        return _Client(schema)

    def with_retry(self, **k):
        return self

    def bind_tools(self, *a, **k):
        return self

    def with_config(self, *a, **k):
        return self


def _script_every_model(monkeypatch, model: ScriptedModel) -> None:
    """Replace the agent's model factory, in ``_llm`` and in every agent module
    that already holds its own reference to it. No call can reach a provider."""
    import onboarding_agent._llm  # noqa: F401  (loads the factory)

    def make_llm(*a, **k):
        return _Client()

    for name, module in list(sys.modules.items()):
        if name.split(".")[0] == "onboarding_agent" and hasattr(module, "make_llm"):
            monkeypatch.setattr(module, "make_llm", make_llm)
    _CURRENT.append(model)


def _reset_caches() -> None:
    """Everything that remembers a URL, a folder or the workspace list."""
    from apps.api import deps, registry_cache
    from backend.triplestore import factory

    factory.get_backend.cache_clear()
    deps._client_for.cache_clear()
    with registry_cache._lock:
        registry_cache._by_id, registry_cache._contexts = {}, []
        registry_cache._summaries, registry_cache._loaded = {}, False
        registry_cache._deleted.clear()
    agent_graph = sys.modules.get("onboarding_agent.core.graph")
    if agent_graph is not None:
        agent_graph._client.cache_clear()


def _install(layout: str, tmp_path, monkeypatch, triplestore, service, model,
             empty: bool = False) -> Path:
    """The whole stack pointed at the stand-ins, with a registered copy of the
    demo workspace (or, with ``empty``, no workspace yet: the test creates one).
    ``layout`` is where the workspace's files live:

    ``in_usecases``   under ``USECASES_DIR/<id>``, found by discovery;
    ``elsewhere``     in another folder, named by the workspace registry file
                      (as the bundled demo and any registered local workspace are).
    """
    pytest.importorskip("fastapi")
    agent = _agent_dir()
    if agent is None:
        if os.getenv("REQUIRE_AGENT") == "1":
            pytest.fail("REQUIRE_AGENT=1 but the onboarding agent repository was not found")
        pytest.skip("the onboarding agent repository is not available (set AGENT_DIR)")

    usecases = tmp_path / "usecases"
    usecases.mkdir()
    registry_file = tmp_path / "workspaces.yaml"
    if layout == "in_usecases":
        root = usecases / WS_ID
        registry_file.write_text("workspaces: []\n", encoding="utf-8")
    else:
        root = tmp_path / "registered" / WS_ID
        registry_file.write_text(
            "workspaces:\n"
            f"  - id: {WS_ID}\n    name: End to end\n    backend: local\n"
            f"    path: '{root.as_posix()}'\n", encoding="utf-8")
    if not empty:
        shutil.copytree(DEMO, root, ignore=shutil.ignore_patterns("results", "exports", "temp"))

    for name, value in {
        "USECASES_DIR": str(usecases),
        "DIGICITIES_WORKSPACES_FILE": str(registry_file),
        "STORAGE_BACKEND": "local",
        "TRIPLESTORE_BACKEND": "fuseki",
        "FUSEKI_URL": triplestore.url,
        "GRAPHDB_URL": triplestore.url,
        "DEMO_ENERGY_SIMULATOR_URL": service.url + "/api/energy_simulation",
        "MODULES_DIR": str(agent),
    }.items():
        monkeypatch.setenv(name, value)
    # Some modules load the developer's own `.env` when they are imported (login
    # on, a database, NextCloud credentials). None of that may reach this stack.
    for name in ("FUSEKI_ADMIN_USER", "FUSEKI_ADMIN_PASSWORD", "GRAPHDB_REPO",
                 "DATABASE_URL", "REQUIRE_LOGIN", "ADMIN_EMAIL", "ADMIN_PASSWORD",
                 "ALLOW_REGISTRATION", "API_AUTH_ENABLED", "NEXTCLOUD_BASE_URL",
                 "NEXTCLOUD_BASIC_USERNAME", "NEXTCLOUD_BASIC_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    import backend.db.session as db_session
    db_session._engine.cache_clear()
    db_session._sessionmaker.cache_clear()
    # The agent refuses to start a mapping without a key. These reach no provider:
    # every model the agent builds is the scripted one.
    for name in ("ANTHROPIC_API_KEY", "MISTRAL_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "scripted-model-no-network")
    monkeypatch.syspath_prepend(str(agent))

    import onboarding_agent  # noqa: F401  (so its modules are there to be scripted)
    import onboarding_agent.core.agent_llm  # noqa: F401
    _script_every_model(monkeypatch, model)
    import onboarding_agent.core.graph as agent_graph
    monkeypatch.setattr(agent_graph, "_GRAPHDB_BASE", triplestore.url)

    _reset_caches()
    return root


class Stack:
    """One running stack: the workspace folder, the stand-ins and an HTTP client."""

    def __init__(self, layout, root, client, triplestore, service, model):
        self.layout, self.root, self.client = layout, root, client
        self.triplestore, self.service, self.model = triplestore, service, model


# The second layout fails today: the API routers read `USECASES_DIR/<id>` while
# the registry, the storage and provisioning read the workspace's own folder
# (`apps/api/deps.ws_root` ignores `ctx.storage`). Nearly every test fails in
# it; the few that touch only one side pass, so the mark is not strict. Remove
# the mark when the routers go through the storage: every test must then pass
# in both layouts.
LAYOUTS = [
    "in_usecases",
    pytest.param("elsewhere", marks=pytest.mark.xfail(
        strict=False, reason="API routers read USECASES_DIR/<id>, not the workspace's storage")),
]


def _run_stack(layout: str, tmp_path, empty: bool):
    triplestore, service, model = FakeTriplestore(), StubService(), ScriptedModel()
    monkeypatch = pytest.MonkeyPatch()
    try:
        root = _install(layout, tmp_path, monkeypatch, triplestore, service, model, empty)
        from fastapi.testclient import TestClient

        from apps.api.main import app
        with TestClient(app) as client:
            if empty:       # created the way the website does it; that loads its graph
                r = client.post("/api/workspaces",
                                json={"name": "End to end", "workspace_id": WS_ID})
            else:
                r = client.post(f"/api/workspaces/{WS_ID}/provision")
            assert r.status_code == 200, r.text
            yield Stack(layout, root, client, triplestore, service, model)
    finally:
        if model in _CURRENT:
            _CURRENT.remove(model)
        monkeypatch.undo()
        _reset_caches()
        triplestore.close()
        service.close()


@pytest.fixture(scope="module", params=LAYOUTS)
def stack(request, tmp_path_factory):
    """The stack with the demo workspace, once per test module and per layout
    (loading the graph takes seconds, so tests of a module share it). A test
    that uses it runs for both layouts: the user's path must not depend on
    where the files are."""
    yield from _run_stack(request.param, tmp_path_factory.mktemp(request.param), False)


@pytest.fixture(scope="module")
def fresh(tmp_path_factory):
    """The stack with a workspace just created through the API, nothing in it."""
    yield from _run_stack("in_usecases", tmp_path_factory.mktemp("fresh"), True)


@pytest.fixture()
def client(stack):
    stack.service.received.clear()
    stack.model.replies.clear()
    return stack.client
