# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Clearing a workspace leaves it as a new one is: its id and card, nothing else.

The clear used to empty only the canonical content folders, so a cleared
workspace kept the agent's chats, its copy of an uploaded folder, its series
files (`resources/`) and anything outside the layout, and a remote-backed
workspace kept every file in the server's working copy, which the agent reads
and a later push would publish again. Now every file but the card goes, in the
store and the working copy; the layout is put back. The API route has the id
typed back and closes the workspace's open agent chats. Clearing and deleting
are for the owner, an editor or an admin, never for someone who only sees it.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import fsspec
import pytest

from backend.workspace import deletion, mirror
from backend.workspace.storage import CANONICAL_SUBDIRS, WorkspaceStorage

CARD = '{"name": "Kiln study"}'


def _fill(root: Path) -> None:
    for rel, text in {
        "workspace_meta/metadata.json": CARD,
        "workspace_meta/onboarding_chats/chat-1.json": "{}",
        "workspace_meta/onboarding_source/data/kilns.csv": "id\nk1\n",
        "workspace_meta/service_identity.json": "{}",
        "ingestion/output/ws1.ttl": "replica",
        "resources/heat.csv": "t,v\n",
        "queries/mine.rq": "SELECT * {}",
        "05/workspace_meta/stray.json": "{}",
    }.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _files(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


@pytest.fixture()
def graphs(monkeypatch):
    calls = []
    monkeypatch.setattr(deletion, "clear_all_graphs", lambda repo: calls.append(repo) or True)
    monkeypatch.setattr(deletion, "ensure_workspace_repo", lambda ctx: True)
    return calls


def test_a_cleared_workspace_keeps_only_its_card(tmp_path, graphs):
    root = tmp_path / "ws1"
    _fill(root)
    ctx = SimpleNamespace(id="ws1", graphdb_repository="ws1",
                          storage=WorkspaceStorage.local(str(root)))
    out = deletion.clear_workspace(ctx)
    assert _files(root) == ["workspace_meta/metadata.json"]
    assert (root / "workspace_meta" / "metadata.json").read_text(encoding="utf-8") == CARD
    assert all((root / d).is_dir() for d in CANONICAL_SUBDIRS)
    assert out == {"files_deleted": 7, "graphs_cleared": True, "core_reloaded": True,
                   "failed": []}
    assert graphs == ["ws1"]


def test_a_remote_workspace_is_cleared_in_its_working_copy_too(tmp_path, monkeypatch, graphs):
    remote, local = tmp_path / "remote" / "ws1", tmp_path / "usecases" / "ws1"
    monkeypatch.setenv("USECASES_DIR", str(tmp_path / "usecases"))
    mirror._last_pull.clear()
    _fill(remote)
    ctx = SimpleNamespace(id="ws1", graphdb_repository="ws1", storage=WorkspaceStorage(
        fsspec.filesystem("file"), str(remote).replace("\\", "/"), "webdav"))
    mirror.pull(ctx, force=True)                       # the server's working copy
    (local / ".agent-keys.json").write_text("{}", encoding="utf-8")
    assert "resources/heat.csv" in _files(local)

    deletion.clear_workspace(ctx)
    assert _files(remote) == ["workspace_meta/metadata.json"]
    assert _files(local) == [".agent-keys.json", ".mirror-manifest.json",
                             "workspace_meta/metadata.json"]
    assert mirror.push(ctx)["pushed"] == []            # nothing old goes back up


def test_a_bundled_demo_is_refused(tmp_path, graphs):
    ctx = SimpleNamespace(id=deletion.BUNDLED_DEMO_IDS[0], graphdb_repository="x",
                          storage=WorkspaceStorage.local(str(tmp_path)))
    with pytest.raises(deletion.WorkspaceProtected):
        deletion.clear_workspace(ctx)


# ── the API route ──────────────────────────────────────────────────────────────
fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import backend.workspace as bw  # noqa: E402
from apps.api import agent as api_agent  # noqa: E402
from apps.api.auth_local import current_user_optional  # noqa: E402
from apps.api.deps import get_ctx  # noqa: E402
from apps.api.main import app  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    app.dependency_overrides[get_ctx] = lambda: SimpleNamespace(id="ws1", graphdb_repository="ws1")
    cleared = []
    monkeypatch.setattr(bw, "clear_workspace", lambda ctx: cleared.append(ctx.id) or {
        "files_deleted": 3, "graphs_cleared": True, "core_reloaded": True, "failed": []})
    yield TestClient(app), cleared
    app.dependency_overrides.clear()


def test_the_route_wants_the_id_typed_back(client):
    c, cleared = client
    r = c.post("/api/workspaces/ws1/clear", json={"confirm": "ws2"})
    assert r.status_code == 400 and cleared == []


def test_the_route_clears_and_closes_the_workspaces_chats(client, monkeypatch):
    c, cleared = client
    closed = []
    monkeypatch.setattr(api_agent, "_SESSIONS", type(api_agent._SESSIONS)({
        "a": SimpleNamespace(ws_id="ws1", close=lambda: closed.append("a")),
        "b": SimpleNamespace(ws_id="other", close=lambda: closed.append("b"))}))
    r = c.post("/api/workspaces/ws1/clear", json={"confirm": "ws1"})
    assert r.status_code == 200 and cleared == ["ws1"]
    assert r.json()["chats_closed"] == 1 and list(api_agent._SESSIONS) == ["b"]
    assert closed == ["a"]                  # the closed session released what it held


@pytest.mark.parametrize("call", ["clear", "delete"])
def test_a_user_who_only_sees_a_workspace_can_neither_clear_nor_delete_it(client, monkeypatch, call):
    """Shared with them to look at, not to empty or remove: owner, editor or admin only."""
    c, cleared = client
    deleted = []
    monkeypatch.setattr(bw, "delete_workspace", lambda ws, **k: deleted.append(ws) or {
        "files_removed": True, "dataset_dropped": True, "registry_entry_removed": False})
    from backend.db import workspaces_repo
    monkeypatch.setattr(workspaces_repo, "can_edit", lambda ws, uid: uid == "owner")
    app.dependency_overrides[current_user_optional] = lambda: {"id": "viewer", "is_admin": False}
    r = (c.post("/api/workspaces/ws1/clear", json={"confirm": "ws1"}) if call == "clear"
         else c.delete("/api/workspaces/ws1"))
    assert r.status_code == 403 and cleared == [] and deleted == []

    app.dependency_overrides[current_user_optional] = lambda: {"id": "owner", "is_admin": False}
    r = (c.post("/api/workspaces/ws1/clear", json={"confirm": "ws1"}) if call == "clear"
         else c.delete("/api/workspaces/ws1"))
    assert r.status_code == 200 and (cleared if call == "clear" else deleted) == ["ws1"]
