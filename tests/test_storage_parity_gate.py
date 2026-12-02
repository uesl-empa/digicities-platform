# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Where a workspace's files are is decided in one place.

``backend.workspace.mirror.local_root`` is the rule: a workspace stored on this
machine is read and written in its own folder, wherever the registry says that
is; a workspace stored remotely (NextCloud) in its working copy under
``USECASES_DIR``, which the mirror keeps in step with the remote store. The
API's ``ws_root`` and ``ws_storage`` are that rule and nothing else.

Before there was one rule, the API read ``USECASES_DIR/<id>`` while the
registry, the storage and provisioning read the workspace's own folder: a
workspace registered anywhere else (the bundled demo) showed different files
on different pages.

The gates below keep it one rule: no new file may work out a workspace folder
from ``USECASES_DIR`` itself, and no API module may reach for the context's
storage directly.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parent.parent

# Files that may name USECASES_DIR: the rule itself, the registry that
# discovers workspaces there, creation, host-path display, seeding, and two
# command-line fallbacks that run without a workspace context.
USECASES_DERIVERS = {
    "backend/workspace/mirror.py",
    "backend/workspace/paths.py",
    "backend/workspace/creation.py",
    "backend/workspace/registry.py",
    "backend/workspace/seed.py",
    "backend/ontology_manager/functions/base.py",
    "backend/replica_builder/cli.py",
}

_SCAN_DIRS = ("apps/api", "backend")


def _source_files():
    for d in _SCAN_DIRS:
        for p in (REPO_ROOT / d).rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            yield p


def _rel(p: Path) -> str:
    return p.relative_to(REPO_ROOT).as_posix()


def _ctx(storage):
    return SimpleNamespace(id="a-workspace", storage=storage)


def test_a_local_workspace_is_read_in_its_own_folder_wherever_that_is(tmp_path, monkeypatch):
    from backend.workspace import WorkspaceStorage, mirror

    monkeypatch.setenv("USECASES_DIR", str(tmp_path / "usecases"))
    own = tmp_path / "somewhere" / "else"
    own.mkdir(parents=True)
    ctx = _ctx(WorkspaceStorage.local(str(own)))

    assert mirror.local_root(ctx) == own
    assert mirror.local_storage(ctx) is ctx.storage


def test_a_remote_workspace_is_read_in_its_working_copy(tmp_path, monkeypatch):
    from backend.workspace import mirror

    monkeypatch.setenv("USECASES_DIR", str(tmp_path / "usecases"))
    ctx = _ctx(SimpleNamespace(protocol="webdav", root="remote/a-workspace"))

    assert mirror.local_root(ctx) == tmp_path / "usecases" / "a-workspace"
    local = mirror.local_storage(ctx)
    assert local.protocol == "file"
    assert Path(local.root) == tmp_path / "usecases" / "a-workspace"


def test_the_api_reads_and_writes_through_the_one_rule(tmp_path, monkeypatch):
    from apps.api import deps
    from backend.workspace import WorkspaceStorage, mirror

    monkeypatch.setenv("USECASES_DIR", str(tmp_path / "usecases"))
    own = tmp_path / "registered"
    own.mkdir()
    ctx = _ctx(WorkspaceStorage.local(str(own)))

    assert deps.ws_root(ctx) == mirror.local_root(ctx) == own
    assert deps.ws_storage(ctx) is mirror.local_storage(ctx)


def test_no_api_module_reaches_for_the_storage_itself():
    """A router that reads `ctx.storage` reads the remote store on a NextCloud
    workspace while the others read the working copy. `ws_storage(ctx)` is the
    way. (main.py and registry_cache.py only ask how a workspace is stored, to
    label it.)"""
    pattern = re.compile(r"ctx\.storage|getattr\(\s*ctx\s*,\s*[\"']storage[\"']")
    labelled = {"apps/api/main.py", "apps/api/registry_cache.py"}
    found = {_rel(p) for p in (REPO_ROOT / "apps" / "api").rglob("*.py")
             if "__pycache__" not in p.parts
             and pattern.search(p.read_text(encoding="utf-8", errors="ignore"))}
    assert found <= labelled, sorted(found - labelled)


def test_usecases_dir_derivations_are_frozen():
    pattern = re.compile(r"USECASES_DIR|/app/data/usecases")
    found = {_rel(p) for p in _source_files()
             if pattern.search(p.read_text(encoding="utf-8", errors="ignore"))}
    new = found - USECASES_DERIVERS
    gone = USECASES_DERIVERS - found
    assert not new, (
        f"NEW USECASES_DIR derivation(s): {sorted(new)}. The local workspace "
        "folder is decided by backend.workspace.mirror.local_root (the API's "
        "ws_root / ws_storage): use that.")
    assert not gone, (
        f"{sorted(gone)} no longer touch USECASES_DIR — shrink the allowlist.")
