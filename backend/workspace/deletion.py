# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Empty or remove a workspace.

Two operations, deliberately distinct:

* ``clear_workspace(ctx)`` — the workspace survives but its *contents* go: every
  file in it (data, replica, extension, services, scenarios, series, queries,
  notebooks, the agent's chats and its copy of an uploaded folder), in the store
  and in the server's working copy, and every triple in its triplestore dataset.
  Only its card, ``workspace_meta/metadata.json``, is kept; the folder layout is
  put back and the core ontology reloaded, so the workspace is exactly the state
  a freshly created one is in, under the same id, name and owners.

* ``delete_workspace(ws_id)`` — the workspace goes: its storage tree, its
  triplestore dataset, and its ``workspaces.yaml`` entry if it has one.

Both are destructive and irreversible; the caller is responsible for confirming
with the user first. Both refuse to touch a bundled demo workspace, because those
ship with the repo and deleting one would modify the checkout rather than user data.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

import yaml

from .context import WorkspaceContext
from .graphdb_provisioning import clear_all_graphs, delete_repository, ensure_workspace_repo
from .registry import (
    BUNDLED_DEMO_IDS,
    DEFAULT_REGISTRY,
    _registry_path,
    load_registry,
)
from .storage import WORKSPACE_META, WorkspaceStorage

# What a clear keeps: the workspace's card (name, description, tags drive the
# landing-page card; without it the workspace would vanish from discovery), and
# in the working copy the user's saved model key, which is a setting, not content.
CARD = f"{WORKSPACE_META}/metadata.json"
_KEPT_LOCAL = {".agent-keys.json"}


class WorkspaceProtected(Exception):
    """Raised when the target is a bundled demo workspace, which must not be touched."""


def _guard(ws_id: str) -> None:
    if ws_id in set(BUNDLED_DEMO_IDS):
        raise WorkspaceProtected(
            f"'{ws_id}' is a bundled demo workspace that ships with the platform — "
            "it can't be cleared or deleted. Copy it to a new workspace instead."
        )


def clear_workspace(ctx: WorkspaceContext, *, reload_core: bool = True) -> dict:
    """Empty a workspace to the state a new one is in, keeping its id and card.

    Every file but the card goes, in the store and, for a remote-backed workspace,
    in the server's working copy too (the agent and the converter read that copy;
    left alone, a later push would put the old files back). The folder layout is
    put back, the triplestore dataset emptied and the core ontology reloaded.

    Returns ``{"files_deleted": int, "graphs_cleared": bool, "core_reloaded": bool,
    "failed": [paths that could not be removed]}``.
    """
    _guard(ctx.id)
    storage = ctx.storage
    deleted, failed = 0, []
    from . import mirror
    if mirror.enabled(ctx):
        # The working copy first, then a push: the mirror's own deletion
        # propagation removes from the store every file it synced and keeps its
        # manifest true. The store is then emptied of anything it never saw.
        deleted, failed = _empty_store(WorkspaceStorage.local(str(mirror.local_root(ctx))),
                                       keep=_KEPT_LOCAL | {mirror.MANIFEST_NAME})
        mirror.push(ctx)
    n, bad = _empty_store(storage)
    deleted, failed = max(deleted, n), failed + bad     # the same files, counted once

    try:
        storage.ensure_canonical_layout()
    except Exception as exc:
        failed.append(f"(folder layout: {exc})")

    cleared = clear_all_graphs(ctx.graphdb_repository or ctx.id)
    reloaded = False
    if reload_core and cleared:
        # ensure_workspace_repo re-reads the (now empty) folders, so this restores
        # the core ontology and leaves the instance/scenario graphs empty.
        try:
            reloaded = bool(ensure_workspace_repo(ctx))
        except Exception as exc:
            print(f"[workspace.clear] core reload failed for {ctx.id}: {exc}")

    return {"files_deleted": deleted, "graphs_cleared": cleared, "core_reloaded": reloaded,
            "failed": failed}


def _empty_store(storage, keep: set = frozenset()) -> tuple[int, list[str]]:
    """Remove everything under ``storage`` but the card (and any top-level name in
    ``keep``). Returns ``(files removed, paths that could not be removed)``."""
    root = storage.root.replace("\\", "/").rstrip("/")

    def rel(path) -> str:
        p = str(path).replace("\\", "/").rstrip("/")
        return p[len(root) + 1:] if p.startswith(root + "/") else p.rsplit("/", 1)[-1]  # debt-ok: a file path, not a name

    try:
        files = [f for f in storage.walk_files() if f != CARD and f.split("/")[0] not in keep]
    except Exception:
        files = []
    failed: list[str] = []
    for entry in storage.ls(""):
        name = rel(entry)
        if name in keep:
            continue
        targets = ([e for e in storage.ls(WORKSPACE_META) if rel(e) != CARD]
                   if name == WORKSPACE_META else [entry])
        for target in targets:
            try:
                storage.fs.rm(target, recursive=True)
            except Exception as exc:
                failed.append(f"{rel(target)} ({type(exc).__name__})")
    return len(files), failed


def delete_workspace(
    ws_id: str,
    *,
    drop_dataset: bool = True,
    ctx: Optional[WorkspaceContext] = None,
) -> dict:
    """Remove a workspace entirely: files, triplestore dataset, registry entry.

    ``drop_dataset=False`` keeps the triplestore dataset (useful when the same
    dataset is shared, or when you want the data to outlive the folder).

    Returns a summary: ``{"files_removed": bool, "dataset_dropped": bool,
    "registry_entry_removed": bool}``.
    """
    _guard(ws_id)

    if ctx is None:
        ctx = load_registry().by_id(ws_id)
    if ctx is None:
        raise ValueError(f"No workspace named '{ws_id}'.")

    files_removed = _remove_storage_tree(ctx)

    # A remote-backed workspace also keeps a server-local mirror copy — remove
    # it too, or a stale working tree lingers under the local usecases root
    # after the durable store is gone.
    try:
        from . import mirror
        if mirror.enabled(ctx):
            import shutil
            shutil.rmtree(mirror.local_root(ctx), ignore_errors=True)
    except Exception:
        pass

    dataset_dropped = False
    if drop_dataset:
        dataset_dropped = delete_repository(ctx.graphdb_repository or ws_id)

    registry_removed = _remove_from_yaml(ws_id)

    # A NextCloud workspace is discovered live from the server, so the cached
    # listing has to be dropped or the deleted workspace reappears until restart.
    try:
        from .registry import clear_nextcloud_discovery_cache
        clear_nextcloud_discovery_cache()
    except Exception:
        pass

    return {
        "files_removed": files_removed,
        "dataset_dropped": dataset_dropped,
        "registry_entry_removed": registry_removed,
    }


def _remove_storage_tree(ctx: WorkspaceContext) -> bool:
    """Delete the workspace's whole folder. Local uses shutil (fast, handles
    non-empty trees); other backends fall back to the fsspec recursive remove."""
    storage = ctx.storage
    try:
        if getattr(storage, "protocol", "") == "file":
            root = Path(storage.root)
            if root.exists():
                shutil.rmtree(root)
            return True
        storage.fs.rm(storage.root, recursive=True)
        return True
    except Exception as exc:
        print(f"[workspace.delete] removing storage for {ctx.id} failed: {exc}")
        return False


def _remove_from_yaml(ws_id: str) -> bool:
    """Drop the workspace's entry from workspaces.yaml. Local workspaces are
    auto-discovered from the folder and usually have no entry, so a miss is
    normal and not an error."""
    path = _registry_path() or DEFAULT_REGISTRY
    if not path.exists():
        return False
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return False
    entries = list(data.get("workspaces") or [])
    kept = [e for e in entries if (e or {}).get("id") != ws_id]
    if len(kept) == len(entries):
        return False
    data["workspaces"] = kept
    try:
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        return True
    except Exception as exc:
        print(f"[workspace.delete] updating {path} failed: {exc}")
        return False


def workspace_last_updated(root) -> "float | None":
    """Newest file modification time (epoch seconds) anywhere in a workspace
    tree, or None when unreadable/empty.

    The honest "last worked on" signal: every route that touches a workspace —
    Replica Builder, Ontology Manager, the onboarding agent, scenario/service
    writes — lands in a file under the root. Hidden folders are skipped and the
    walk is capped so a pathological tree can't stall the landing page."""
    import os
    latest = None
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            seen += 1
            if seen > 20000:
                return latest
            try:
                m = os.path.getmtime(os.path.join(dirpath, name))
            except OSError:
                continue
            if latest is None or m > latest:
                latest = m
    return latest


def touch_workspace_activity(storage) -> None:
    """Stamp 'someone worked on this workspace now' (workspace_meta/.last_activity).

    File edits update the workspace tree by themselves, but GRAPH-ONLY activity
    (opening/provisioning, materializing collections) writes nothing to disk —
    without this marker the landing page's last-updated stamp would sit at the
    last file edit forever. The marker is an ordinary file, so
    workspace_last_updated picks it up with no special casing. Best-effort:
    activity stamping must never break the operation it rides on."""
    try:
        from datetime import datetime, timezone
        storage.write_text("workspace_meta/.last_activity",
                           datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    except Exception:
        pass
