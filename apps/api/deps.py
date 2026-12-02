"""Shared request dependencies for the Digicities REST API.

The platform's backend functions all take a ``WorkspaceContext`` (id + name +
storage + graphdb repository). The Streamlit app rebuilds that from
``st.session_state`` on every rerun; a stateless HTTP API instead resolves it
per request from the workspace registry, keyed by the ``{workspace_id}`` in the
route. This is the single seam every endpoint shares.
"""
from __future__ import annotations

import os
import pathlib
from functools import lru_cache

from fastapi import Depends, HTTPException, Path

from backend.workspace import WorkspaceContext, load_registry
from backend.graphdb.client import UnifiedGraphDBClient
from .auth_local import current_user_optional


def ws_root(ctx: WorkspaceContext) -> pathlib.Path:
    """The folder on this machine that holds this workspace's files: the
    workspace's own folder when it is stored locally, its working copy when it
    is stored remotely. The rule is ``backend.workspace.mirror.local_root``;
    routers must not derive a path themselves.
    """
    from backend.workspace import mirror
    return mirror.local_root(ctx)


def ws_storage(ctx: WorkspaceContext):
    """This workspace's files as a storage over :func:`ws_root`. What routers
    hand to backend code that takes a storage: every request then reads and
    writes the same local files, whether it uses paths or a storage."""
    from backend.workspace import mirror
    return mirror.local_storage(ctx)


def get_ctx(workspace_id: str = Path(..., description="workspace id"),
            user: "dict | None" = Depends(current_user_optional)) -> WorkspaceContext:
    """Resolve a workspace's context, or 404.

    Reads the in-memory registry cache (refreshed in the background) instead of
    re-scanning the filesystem on every request; the cache falls back to a direct
    registry lookup on a miss, so a just-created workspace is never missed. A signed-in
    user may only reach workspaces they can see (own + shared + granted); with auth off
    (no user) every workspace is reachable — unchanged behaviour.
    """
    from .registry_cache import by_id as _cached_by_id
    ctx = _cached_by_id(workspace_id)
    from .auth_local import auth_required
    if user is None and auth_required():
        raise HTTPException(status_code=401, detail="Sign in to access workspaces.")
    if ctx is None:
        raise HTTPException(status_code=404, detail=f"workspace '{workspace_id}' not found")
    from backend.db import workspaces_repo
    # Admins bypass visibility (they administer every project's workspaces).
    allowed = (None if user and user.get("is_admin")
               else workspaces_repo.visible_to(user["id"] if user else None))  # None = no filter
    if allowed is not None and workspace_id not in allowed:
        # 404 (not 403) so a private workspace's existence isn't leaked — for anon callers too.
        raise HTTPException(status_code=404, detail=f"workspace '{workspace_id}' not found")
    # Remote-backed workspace → refresh the local working copy (throttled,
    # fail-soft; a no-op for local storage). The mirror's READ seam: every
    # route that goes on to touch ws_root sees fresh files.
    from backend.workspace import mirror
    mirror.pull(ctx)
    return ctx


def _graph_base_url() -> str:
    # Same resolution order the platform + agent use: explicit FUSEKI/GRAPHDB url,
    # else the in-network default. Set by docker-compose in the container.
    return os.getenv("FUSEKI_URL") or os.getenv("GRAPHDB_URL") or "http://localhost:3030"


@lru_cache(maxsize=16)
def _client_for(repo: str, base_url: str) -> UnifiedGraphDBClient:
    # Cached per (repo, url) so repeated queries reuse one authenticated session,
    # exactly as onboarding_agent/qa/tools.py does for the agent's Q&A.
    return UnifiedGraphDBClient(token="local", selected_repo=repo, base_url=base_url)


def graph_client(ctx: WorkspaceContext) -> UnifiedGraphDBClient:
    """A GraphDB/Fuseki client bound to this workspace's repository."""
    repo = ctx.graphdb_repository or ctx.id
    return _client_for(repo, _graph_base_url())
