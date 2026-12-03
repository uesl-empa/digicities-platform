# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The local↔remote workspace mirror (phase 2 of the NextCloud plan).

Both sides are real directories here — the "remote" is a WorkspaceStorage over
the local filesystem wearing a non-"file" protocol label, which is exactly the
surface the WebDAV backend exposes (walk_files/read/write/delete). What's
under test is the sync semantics: manifest-based change detection, deletion
propagation, the never-delete-unsynced-local-work rule, throttling, and the
hard no-op for local-fs workspaces.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import fsspec
import pytest

from backend.workspace import mirror
from backend.workspace.storage import WorkspaceStorage


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A fake remote + a USECASES_DIR sandbox + a ctx wearing both."""
    remote_dir = tmp_path / "remote" / "ws1"
    remote_dir.mkdir(parents=True)
    local_base = tmp_path / "usecases"
    monkeypatch.setenv("USECASES_DIR", str(local_base))
    storage = WorkspaceStorage(fsspec.filesystem("file"),
                               str(remote_dir).replace("\\", "/"), "webdav")
    ctx = SimpleNamespace(id="ws1", storage=storage)
    mirror._last_pull.clear()
    return SimpleNamespace(ctx=ctx, remote=remote_dir,
                           local=local_base / "ws1")


def _w(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_pull_downloads_new_files_and_throttles(env):
    _w(env.remote / "ingestion" / "input" / "ws1.xlsx", "workbook")
    r = mirror.pull(env.ctx)
    assert r["pulled"] == ["ingestion/input/ws1.xlsx"]
    assert (env.local / "ingestion" / "input" / "ws1.xlsx").read_text() == "workbook"

    _w(env.remote / "docs" / "late.md", "added after")
    assert mirror.pull(env.ctx)["skipped"] is True       # inside the TTL window
    r = mirror.pull(env.ctx, force=True)
    assert r["pulled"] == ["docs/late.md"]


def test_pull_sees_remote_edits_and_keeps_unpushed_local_work(env):
    _w(env.remote / "ingestion" / "input" / "ws1.xlsx", "v1")
    mirror.pull(env.ctx, force=True)
    # user edits the workbook in the NextCloud web UI (size changes)
    _w(env.remote / "ingestion" / "input" / "ws1.xlsx", "v2 edited in nextcloud")
    # meanwhile the server wrote something it hasn't pushed yet
    _w(env.local / "scenarios" / "fresh.ttl", "not yet pushed")

    r = mirror.pull(env.ctx, force=True)
    assert r["pulled"] == ["ingestion/input/ws1.xlsx"]
    assert (env.local / "ingestion" / "input" / "ws1.xlsx").read_text() \
        == "v2 edited in nextcloud"
    assert (env.local / "scenarios" / "fresh.ttl").exists()   # pull never deletes


def test_pull_mirrors_remote_deletion_of_synced_unchanged_files(env):
    _w(env.local / "services" / "Svc.ttl", "svc")
    mirror.push(env.ctx)
    (env.remote / "services" / "Svc.ttl").unlink()       # deleted on NextCloud

    r = mirror.pull(env.ctx, force=True)
    assert "-services/Svc.ttl" in r["pulled"]
    assert not (env.local / "services" / "Svc.ttl").exists()


def test_pull_never_deletes_locally_modified_files(env):
    _w(env.local / "services" / "Svc.ttl", "svc")
    mirror.push(env.ctx)
    (env.remote / "services" / "Svc.ttl").unlink()
    time.sleep(0.01)
    _w(env.local / "services" / "Svc.ttl", "svc — modified locally since")

    mirror.pull(env.ctx, force=True)
    assert (env.local / "services" / "Svc.ttl").exists()  # local edit wins
    # …and the next push re-publishes it
    r = mirror.push(env.ctx)
    assert "services/Svc.ttl" in r["pushed"]
    assert (env.remote / "services" / "Svc.ttl").exists()


def test_mirror_failures_are_soft(env, monkeypatch):
    _w(env.local / "scenarios" / "s.ttl")

    def _boom(*a, **k):
        raise ConnectionError("nextcloud down")
    monkeypatch.setattr(env.ctx.storage, "walk_files", _boom)
    assert "error" in mirror.pull(env.ctx, force=True)    # returned, not raised
    monkeypatch.setattr(env.ctx.storage, "write_bytes", _boom)
    assert "error" in mirror.push(env.ctx)


# ── provisioning publishes the local working copy before it loads ────────────
def _stub_triplestore(monkeypatch, prov, uploads):
    """Everything ensure_workspace_repo touches outside the workspace files."""
    class _Backend:
        auth = None

        def dataset_exists(self, repo_id):
            return True

    monkeypatch.setattr(prov, "get_backend", lambda: _Backend())
    monkeypatch.setattr(prov, "_schema_files", lambda storage: [Path("no-such-core.ttl")])
    monkeypatch.setattr(prov, "clear_default_graph", lambda repo_id, base_url=None: True)
    monkeypatch.setattr(prov, "clear_graph", lambda repo_id, graph_iri, base_url=None: True)
    monkeypatch.setattr(prov, "_collections_fingerprint", lambda repo_id, *pred: None)
    monkeypatch.setattr(prov, "_stamp_collections_fingerprint", lambda repo_id, fp, *pred: None)

    def upload(repo_id, graph_iri, ttl_content, replace=True, base_url=None):
        uploads[graph_iri] = ttl_content
        return True

    monkeypatch.setattr(prov, "upload_ttl_to_graph", upload)


def test_provisioning_loads_fresh_local_writes_not_the_stale_remote(env, monkeypatch):
    from backend.graphdb.graphs import CLASSES_AND_ATTRIBUTES_GRAPH
    from backend.workspace import graphdb_provisioning as prov

    # The remote holds the previous build; the mirror is in sync with it.
    _w(env.remote / "ingestion" / "output" / "ws1.ttl", '<urn:m1> <urn:p> "stale" .\n')
    mirror.pull(env.ctx, force=True)
    time.sleep(0.01)
    # A caller (the onboarding agent) writes the new build into the LOCAL
    # working copy and loads before pushing.
    _w(env.local / "ingestion" / "output" / "ws1.ttl",
       '<urn:m1> <urn:p> "fresh build, rewritten" .\n')
    _w(env.local / "ingestion" / "output" / "added.ttl", '<urn:m2> <urn:p> "added" .\n')

    uploads: dict[str, str] = {}
    _stub_triplestore(monkeypatch, prov, uploads)
    ctx = SimpleNamespace(id="ws1", name="WS1", graphdb_repository="ws1",
                          storage=env.ctx.storage)

    assert prov.ensure_workspace_repo(ctx) is True

    loaded = uploads[CLASSES_AND_ATTRIBUTES_GRAPH]
    assert "fresh build, rewritten" in loaded and "added" in loaded
    assert "stale" not in loaded
    assert "ingestion/output/added.ttl" in ctx.storage.glob("ingestion/output/*.ttl")


def test_provisioning_publish_is_a_noop_locally_and_never_fatal(env, tmp_path, monkeypatch, capsys):
    from backend.workspace import graphdb_provisioning as prov

    def boom(ctx):
        raise RuntimeError("push exploded")

    monkeypatch.setattr(mirror, "push", boom)
    # Local-filesystem workspace: the mirror is not involved at all.
    local_ctx = SimpleNamespace(id="w", storage=WorkspaceStorage.local(str(tmp_path / "w")))
    prov._publish_local_working_copy(local_ctx)
    assert "push exploded" not in capsys.readouterr().out
    # Remote-backed: a failing push is reported and swallowed.
    prov._publish_local_working_copy(env.ctx)
    assert "push exploded" in capsys.readouterr().out
