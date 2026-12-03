# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Shared test harness.

Single sys.path bootstrap for the whole suite: the repo root (for
``backend.*`` and ``apps.*``). Individual test files must not touch sys.path.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest  # noqa: E402
from rdflib.plugins import sparql as _rdflib_sparql  # noqa: E402

# An in-memory rdflib Dataset, like a triplestore, must treat a named graph it
# does not hold as empty. By default rdflib DOWNLOADS any FROM graph it lacks
# (e.g. an inferred companion a fixture didn't build), which a store never does.
_rdflib_sparql.SPARQL_LOAD_GRAPHS = False


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture()
def api_app():
    """The FastAPI app; skips when the apps/api extra isn't installed.

    Yields the app and clears any dependency_overrides a test installed,
    so ctx overrides can't leak between tests.
    """
    pytest.importorskip("fastapi")
    from apps.api.main import app

    yield app
    app.dependency_overrides.clear()


@pytest.fixture()
def api_client(api_app):
    from fastapi.testclient import TestClient

    with TestClient(api_app) as client:
        yield client


import pytest


@pytest.fixture(autouse=True)
def _isolate_db(monkeypatch):
    """Isolate the metadata DB per test: default to NO database (so the API behaves as the
    filesystem-registry app unless a test opts in), and clear the lru_cached engine so a
    per-test DATABASE_URL (e.g. a temp SQLite) can't leak into later tests. Tests that want a
    DB set DATABASE_URL themselves (this runs first; their setenv wins)."""
    for _e in ("DATABASE_URL", "REQUIRE_LOGIN", "ADMIN_EMAIL", "ADMIN_PASSWORD",
               "ALLOW_REGISTRATION"):
        monkeypatch.delenv(_e, raising=False)   # default: no DB, auth off, no seed

    def _clear():
        try:
            import backend.db.session as S
            S._engine.cache_clear()
            S._sessionmaker.cache_clear()
        except Exception:
            pass
    _clear()
    yield
    _clear()


@pytest.fixture(autouse=True)
def _workspace_files_stay_out_of_the_repository(monkeypatch, tmp_path_factory):
    """A test that names no workspace folder gets a temporary one. Without this
    the default is `data/usecases` in the repository, and a test that makes the
    platform write a workspace file leaves it there."""
    import os
    if "USECASES_DIR" not in os.environ:
        monkeypatch.setenv("USECASES_DIR", str(tmp_path_factory.mktemp("usecases")))


@pytest.fixture()
def open_workspace(tmp_path, monkeypatch, api_app):
    """Give the API one open workspace over a temporary folder.

    Call it with the workspace id; it creates the folder under a temporary
    USECASES_DIR, points the API's workspace context at it (with local file
    storage, as a real context has) and returns the folder.
    """
    from types import SimpleNamespace

    from apps.api.deps import get_ctx
    from backend.workspace import WorkspaceStorage

    def _open(workspace_id: str, name: str = "Test Workspace", description: str = "") -> Path:
        monkeypatch.setenv("USECASES_DIR", str(tmp_path))
        root = tmp_path / workspace_id
        root.mkdir()
        ctx = SimpleNamespace(id=workspace_id, name=name, graphdb_repository=workspace_id,
                              description=description,
                              storage=WorkspaceStorage.local(str(root)))
        api_app.dependency_overrides[get_ctx] = lambda: ctx
        return root

    return _open
