"""Digicities REST API — an HTTP seam over the platform's in-process backend.

The platform's capabilities (provision a workspace's graph, build a replica,
build a scenario, query the graph, submit to a model) live as plain Python in
``backend.*`` and today are only reachable in-process from the Streamlit app.
This service exposes the same functions over HTTP so a separate front-end
(``digicities-frontend``, React) can drive them.

Round one deliberately covers only the paths the onboarding agent already
exercises headlessly — proof the backend runs without Streamlit. Run with::

    uvicorn apps.api.main:app --reload --port 8000

Endpoints that are fully wired to the backend are live; the remaining ones are
declared with the exact backend call they will wrap and return 501 until the
request/response contract is pinned down with the frontend.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Optional

# Windows consoles default to a legacy codepage (cp1252); backend progress
# prints use emoji and must never crash a request over an un-encodable glyph.
# No-op on UTF-8 terminals/containers.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from backend.workspace import WorkspaceContext, load_registry, ensure_workspace_repo

from .auth import require_auth
from .deps import get_ctx, graph_client
from .explorer import router as explorer_router
from .queries import router as queries_router
from .ontology import router as ontology_router
from .replica import router as replica_router
from .collections import router as collections_router
from .service import router as service_router
from .scenario import router as scenario_router
from .submission import router as submission_router
from .agent import router as agent_router
from .data_products import router as data_products_router
from .files import router as files_router

# Tag metadata shown as group headers in Swagger UI (/docs) and ReDoc
# (/redoc). Order here sets the display order.
openapi_tags = [
    {"name": "meta",
     "description": "Service liveness."},
    {"name": "workspaces",
     "description": "List, create, inspect and delete workspaces. A workspace "
                    "bundles one use case: its files, its ontology extension and "
                    "its graph. Every other group below is scoped under "
                    "`/api/workspaces/{workspace_id}`."},
    {"name": "graph",
     "description": "Provision the workspace graph (load its TTL with RDFS-plus "
                    "materialisation) and run SPARQL SELECT queries over it."},
    {"name": "explorer",
     "description": "Digital Replica Explorer reads: component types with "
                    "instance counts, and per-type instance/attribute tables "
                    "including catalogue-entry marking."},
    {"name": "queries",
     "description": "The workspace's saved SPARQL query library."},
    {"name": "ontology",
     "description": "Ontology Manager: inspect core and extension terms; author "
                    "extension components, attributes, links, categories, named "
                    "individuals and mappings; export and publish the extension "
                    "TTL."},
    {"name": "replica",
     "description": "Replica Builder: turn an Excel workbook (uploaded or built "
                    "in-app) into the workspace's replica TTL; read the current "
                    "TTL and project config."},
    {"name": "collections",
     "description": "Materialised sets and grouped sets over replica instances, "
                    "with aggregate stats."},
    {"name": "service",
     "description": "Service Requirements Builder: the component/attribute "
                    "palette a service can require, plus requirements TTL and "
                    "service-template YAML authoring."},
    {"name": "scenario",
     "description": "Scenario Builder: instance palette, saved scenarios, and "
                    "scenario TTL builds."},
    {"name": "submission",
     "description": "Convert a scenario into a service payload and submit it to "
                    "the service's endpoint."},
    {"name": "data-products",
     "description": "Processed data products (private and open): metadata, "
                    "components, and parsed resources (CSV, GeoJSON, EPW)."},
    {"name": "files",
     "description": "Read-only browsing of the workspace's files "
                    "(traversal-guarded, small files only)."},
    {"name": "agent",
     "description": "Onboarding-agent sessions: lifecycle, model selection, "
                    "file uploads, chat turns, and token streaming over SSE."},
]

app = FastAPI(
    title="Digicities API",
    version="0.1.0",
    description=(
        "HTTP access to the Digicities platform backend: the same functions the "
        "Streamlit app calls in-process, exposed for the React frontend "
        "(`digicities-frontend`) and any other client.\n\n"
        "Almost every route is scoped to a workspace via "
        "`/api/workspaces/{workspace_id}`; start with **workspaces** to find or "
        "create one.\n\n"
        "Authentication is off by default (open local mode). With "
        "`API_AUTH_ENABLED` set, every route requires an "
        "`Authorization: Bearer <token>` header (Keycloak token; see "
        "`apps/api/auth.py`)."
    ),
    openapi_tags=openapi_tags,
    # Optional bearer-token auth on every route — a no-op until
    # API_AUTH_ENABLED is set (see apps/api/auth.py). Reads the raw request
    # header, so the OpenAPI snapshot is unaffected.
    dependencies=[Depends(require_auth)],
)

# Mirror WRITE seam: after any successful mutating request on a workspace
# route, publish the local working copy to the workspace's remote storage
# (no-op for local-fs workspaces — see backend/workspace/mirror.py). The
# agent's SSE stream mutates over GET and outlives this middleware, so it
# pushes for itself at stream end (apps/api/agent.py).
_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def _mirror_push_after_write(request, call_next):
    response = await call_next(request)
    if request.method in _MUTATING and response.status_code < 400:
        parts = request.url.path.split("/")
        # /api/workspaces/<id>/...
        if len(parts) > 4 and parts[1] == "api" and parts[2] == "workspaces":
            try:
                from starlette.concurrency import run_in_threadpool

                from backend.workspace import mirror
                from .registry_cache import by_id as _cached_by_id
                ctx = _cached_by_id(parts[3])
                if ctx is not None:
                    # mirror.push walks the workspace tree and PUTs each changed file
                    # over WebDAV — blocking disk + network. This middleware is async,
                    # and Starlette gives async middleware no threadpool of its own
                    # (only sync endpoints/dependencies get one), so calling it
                    # directly stalled the single uvicorn event loop for the whole
                    # push: no other request, health check or SSE stream got served
                    # meanwhile. The pull side is already safe — it hangs off get_ctx,
                    # a sync dependency FastAPI offloads by itself.
                    await run_in_threadpool(mirror.push, ctx)
            except Exception as exc:              # never take the response down
                print(f"[mirror] middleware push skipped: {exc}")
    return response


# The React app is served from a different origin in dev. CORS_ORIGINS is a
# comma-separated allow-list of origins; the default "*" keeps dev open —
# set it to the deployed frontend origin(s) before this leaves a laptop.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(explorer_router)
app.include_router(queries_router)
app.include_router(ontology_router)
app.include_router(replica_router)
app.include_router(collections_router)
app.include_router(service_router)
app.include_router(scenario_router)
app.include_router(submission_router)
app.include_router(agent_router)
app.include_router(data_products_router)
app.include_router(files_router)

from .auth_local import router as auth_router, current_user_optional, auth_required  # noqa: E402
app.include_router(auth_router)


@app.on_event("startup")
def _start_workspace_cache() -> None:
    # Bring the metadata DB up (migrations, else create_all), seed the admin + check the
    # JWT secret, then load the workspace registry into the in-memory cache and keep it fresh
    # in the background (requests read the cache instead of re-scanning the filesystem).
    try:
        from backend.db.migrate import ensure_schema
        ensure_schema()
    except Exception:
        pass
    from .auth_local import InsecureConfiguration, bootstrap
    try:
        bootstrap()
    except InsecureConfiguration:
        # Enforced login on the public dev secret protects nothing — refuse to serve
        # rather than come up looking protected. The rest here is best-effort
        # housekeeping and stays tolerant.
        raise
    except Exception:
        pass
    from .registry_cache import start_background
    start_background()
    # Publish any change that never reached NextCloud (a push that didn't run, a
    # workspace that was mis-registered as local) — in the background, so a slow
    # NextCloud never delays startup.
    import threading

    def _catch_up() -> None:
        try:
            from backend.workspace import mirror
            from .registry_cache import all_contexts
            mirror.push_all(all_contexts())
        except Exception as exc:                       # never take startup down
            print(f"[mirror] startup catch-up skipped: {exc}")

    threading.Thread(target=_catch_up, name="mirror-catch-up", daemon=True).start()


def _storage_kind(ctx) -> str:
    """How a workspace is stored, for its card: the bundled demo ships in the image."""
    from backend.workspace.registry import BUNDLED_DEMO_IDS
    if ctx.id in BUNDLED_DEMO_IDS:
        return "bundled"
    proto = getattr(getattr(ctx, "storage", None), "protocol", "file")
    return "local" if proto == "file" else "nextcloud"


# ── models ────────────────────────────────────────────────────────────────────
class WorkspaceSummary(BaseModel):
    id: str
    name: str
    graphdb_repository: str = ""
    description: str = ""
    updated_at: float | None = None  # epoch seconds; the landing page sorts by this
    created_date: str = ""  # "created_date" from workspace_meta/metadata.json (YYYY-MM-DD; often absent)
    protected: bool = False  # bundled demo — delete refuses these
    storage: str = ""  # 'nextcloud' | 'local' | 'bundled' — where its files live


class WorkspaceListPage(BaseModel):
    """Opt-in paginated shape (returned when ``page``/``page_size`` is passed) —
    the plain list stays the default response so existing callers (the sidebar
    workspace switcher, in particular) keep seeing every workspace unchanged."""
    items: list[WorkspaceSummary]
    total: int
    page: int
    page_size: int


class QueryRequest(BaseModel):
    query: str
    infer: bool = True


class QueryResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    count: int


# ── meta ──────────────────────────────────────────────────────────────────────
@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    out = {"status": "ok"}
    # The onboarding-agent commit baked into this image (the GitLab build sets
    # AGENT_COMMIT), so "which agent is live?" is answerable without kubectl.
    agent_commit = os.getenv("AGENT_COMMIT")
    if agent_commit:
        out["agent_commit"] = agent_commit
    return out


@app.get("/api/ontology/modules", tags=["meta"])
def ontology_modules_available() -> dict[str, Any]:
    """The domain modules of the ontology this installation vendors, beside the
    core (which names no domain). A workspace names the ones it uses when it is
    created (``ontology_modules``); a workspace that names none uses them all.
    Each comes with the label, description and version its own header states."""
    from backend import ontology_modules
    return {"modules": ontology_modules.describe()}


def _sort_workspaces(out: list[WorkspaceSummary], sort: str) -> None:
    """In place, matching the frontend's own (pre-pagination) client sort exactly:
    the chosen key, then bundled demos pinned first (stable, so it layers on top)."""
    if sort == "name":
        out.sort(key=lambda w: (w.name or w.id).lower())
    elif sort == "created":
        out.sort(key=lambda w: w.created_date or "", reverse=True)
    else:
        out.sort(key=lambda w: w.updated_at or 0, reverse=True)
    out.sort(key=lambda w: w.protected, reverse=True)


@app.get("/api/workspaces", tags=["workspaces"])
def list_workspaces(
    user: dict | None = Depends(current_user_optional),
    page: int | None = Query(None, ge=1),
    page_size: int | None = Query(None, ge=1, le=200),
    sort: str = Query("updated", pattern="^(updated|name|created)$"),
) -> "list[WorkspaceSummary] | WorkspaceListPage":
    """The workspaces the caller may see (their own + shared + granted).

    With no signed-in user (auth off) this is every workspace — unchanged behaviour.
    ``updated_at`` is the same activity-aware stamp the Streamlit landing page sorts by,
    read from the background-refreshed cache (not recomputed per request — see
    ``registry_cache``, whose per-workspace disk/network cost made this endpoint slow
    once there were dozens of workspaces).

    Pass NO ``page``/``page_size`` (the default) to get the plain, full, sorted list —
    the shape every existing caller (incl. the sidebar workspace switcher) expects.
    Pass both to get a ``{items, total, page, page_size}`` page instead — what the
    Workspaces landing page uses so it doesn't have to hold everyone's workspaces
    in the DOM/state at once.
    """
    from backend.workspace.registry import BUNDLED_DEMO_IDS
    if user is None and auth_required():
        raise HTTPException(status_code=401, detail="Sign in to see your workspaces.")
    from backend.db import workspaces_repo
    from .registry_cache import all_contexts, summary_for
    allowed = (None if user and user.get("is_admin")                     # admins see all
               else workspaces_repo.visible_to(user["id"] if user else None))  # None = show all
    out = []
    for c in all_contexts():
        if allowed is not None and c.id not in allowed:
            continue
        s = summary_for(c)
        out.append(WorkspaceSummary(
            id=c.id, name=c.name,
            graphdb_repository=c.graphdb_repository or "",
            description=c.description or "",
            updated_at=s["updated_at"], created_date=s["created_date"],
            protected=c.id in BUNDLED_DEMO_IDS, storage=_storage_kind(c),
        ))
    _sort_workspaces(out, sort)
    if page is None and page_size is None:
        return out
    p, ps = page or 1, page_size or 10
    start = (p - 1) * ps
    return WorkspaceListPage(items=out[start:start + ps], total=len(out), page=p, page_size=ps)


class CreateWorkspace(BaseModel):
    name: str
    workspace_id: str = ""
    description: str = ""
    workspace_type: str = ""
    location: str = ""
    visibility: str = "private"        # 'private' (owner-only) | 'shared'
    # The ontology's domain modules the workspace uses (GET /api/ontology/modules);
    # left out: every vendored module, [] the core alone.
    ontology_modules: Optional[list[str]] = None


@app.post("/api/workspaces", response_model=WorkspaceSummary, tags=["workspaces"])
def create_workspace(body: CreateWorkspace,
                     user: dict | None = Depends(current_user_optional)) -> WorkspaceSummary:
    """Create a new workspace (files in the installation's store + graph dataset). A signed-in user becomes the
    owner and picks private/shared; with auth off it stays unowned + shared (as today)."""
    if user is None and auth_required():
        raise HTTPException(status_code=401, detail="Sign in to create a workspace.")
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Workspace name is required.")
    from backend.workspace import create_workspace as _create
    try:
        ctx = _create(
            body.name.strip(),
            workspace_id=body.workspace_id.strip() or None,
            description=body.description,
            workspace_type=body.workspace_type,
            location=body.location,
            # No per-workspace choice: the installation's store (STORAGE_BACKEND —
            # NextCloud on a deployment, a local folder for testing).
            provision_graph=True,
            ontology_modules=body.ontology_modules,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Create failed: {exc}") from exc
    try:                                    # so the new workspace is visible immediately
        from .registry_cache import refresh, revive
        revive(ctx.id)                      # it may reuse the id of one just deleted
        refresh()
        if user:                            # record ownership + chosen visibility
            from backend.db import workspaces_repo
            workspaces_repo.set_owner(ctx.id, user["id"], body.visibility)
    except Exception:
        pass
    return WorkspaceSummary(
        id=ctx.id, name=ctx.name,
        graphdb_repository=ctx.graphdb_repository or "",
        description=ctx.description or "", storage=_storage_kind(ctx),
    )


@app.get("/api/storage", tags=["workspaces"])
def storage_info() -> dict[str, str]:
    """Where this installation keeps workspace files — shown when creating a workspace.
    ``{backend: nextcloud|local, label, location}``: the NextCloud host (never
    credentials), or the folder on your drive when testing locally."""
    from backend.workspace.storage_mode import describe_storage
    return describe_storage()


class ShareBody(BaseModel):
    email: str


@app.post("/api/workspaces/{workspace_id}/share", tags=["workspaces"])
def share_workspace(body: ShareBody, ctx: WorkspaceContext = Depends(get_ctx),
                    user: dict | None = Depends(current_user_optional)) -> dict[str, Any]:
    """Grant another user **editor** access to this workspace (owner-only)."""
    from backend.db import users_repo, workspaces_repo
    if not ((user and user.get("is_admin"))
            or workspaces_repo.can_edit(ctx.id, user["id"] if user else None)):
        raise HTTPException(status_code=403, detail="Only the owner can share this workspace.")
    target = users_repo.get_by_email(body.email)
    if not target:
        raise HTTPException(status_code=404, detail="No account with that email.")
    workspaces_repo.grant_editor(ctx.id, target["id"])
    return {"workspace_id": ctx.id, "granted_to": target["email"], "role": "editor"}


class AssignBody(BaseModel):
    """All fields optional — only what's present changes. ``members`` is declarative:
    the editor ACL becomes exactly that list (grants and revokes in one call)."""
    owner_email: str | None = None
    visibility: str | None = None          # 'private' | 'shared'
    members: list[str] | None = None       # emails


@app.post("/api/workspaces/{workspace_id}/assign", tags=["workspaces"])
def assign_workspace(body: AssignBody, ctx: WorkspaceContext = Depends(get_ctx),
                     user: dict | None = Depends(current_user_optional)) -> dict[str, Any]:
    """Set a workspace's owner / visibility / member list in one call (admin or owner).

    The project-onboarding tool: after creating a project's accounts, point each of its
    workspaces at an owner, make them private, and list every member once —
    ``{"owner_email": "lead@x.io", "visibility": "private", "members": ["a@x.io", ...]}``.
    Unknown member emails are skipped and reported back, not an error."""
    from backend.db import users_repo, workspaces_repo
    row = workspaces_repo.get(ctx.id)
    is_admin = bool(user and user.get("is_admin"))
    is_owner = bool(user and row and row.get("owner_id") == user["id"])
    unowned = row is None or row.get("owner_id") is None
    if not (is_admin or is_owner or (unowned and user)):
        raise HTTPException(status_code=403, detail="Only an admin or the owner can assign this workspace.")
    unknown: list[str] = []
    if body.owner_email is not None:
        owner = users_repo.get_by_email(body.owner_email)
        if not owner:
            raise HTTPException(status_code=404, detail=f"No account with email {body.owner_email!r}.")
        workspaces_repo.set_owner(ctx.id, owner["id"],
                                  body.visibility or (row or {}).get("visibility") or "private")
    elif body.visibility is not None:
        workspaces_repo.set_visibility(ctx.id, body.visibility)
    if body.members is not None:
        ids = []
        for email in body.members:
            u = users_repo.get_by_email(email)
            (ids.append(u["id"]) if u else unknown.append(email))
        workspaces_repo.set_members(ctx.id, ids)
    out = workspaces_repo.get(ctx.id) or {}
    member_ids = workspaces_repo.members(ctx.id)
    member_emails = [u["email"] for uid in member_ids if (u := users_repo.get_user(uid))]
    owner_u = users_repo.get_user(out.get("owner_id")) if out.get("owner_id") else None
    return {"workspace_id": ctx.id, "owner": owner_u["email"] if owner_u else None,
            "visibility": out.get("visibility"), "members": member_emails, "unknown": unknown}


@app.get("/api/workspaces/{workspace_id}/info", tags=["workspaces"])
def workspace_info(ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Fuller workspace info for the sidebar panel (type/location/path/status)."""
    from backend.workspace import read_workspace_metadata, workspace_last_updated
    from .deps import ws_root
    root = ws_root(ctx)
    # Same reader the Streamlit landing page uses (backend.workspace.metadata),
    # so both frontends see identical metadata for a workspace.
    meta: dict[str, Any] = read_workspace_metadata(ctx)
    return {
        "name": ctx.name,
        "id": ctx.id,
        "type": meta.get("type", ""),
        "location": meta.get("location", ""),
        "user": "local_user",
        "path": str(root) if root.exists() else None,
        "repository": ctx.graphdb_repository or ctx.id,
        "description": ctx.description or meta.get("description", ""),
        "nextcloud": False,
        "triplestore": True,
        "updated_at": workspace_last_updated(root) if root.exists() else None,
        "ontology_modules": _workspace_modules(meta),
    }


def _workspace_modules(meta: dict) -> list[str]:
    """The domain modules a workspace uses: its card's choice, else every vendored one."""
    from backend import ontology_modules
    names = ontology_modules.from_metadata(meta)
    return ontology_modules.available() if names is None else names


@app.get("/api/workspaces/{workspace_id}", response_model=WorkspaceSummary, tags=["workspaces"])
def get_workspace(ctx: WorkspaceContext = Depends(get_ctx)) -> WorkspaceSummary:
    from backend.workspace import read_workspace_metadata, workspace_last_updated
    from backend.workspace.registry import BUNDLED_DEMO_IDS
    from .deps import ws_root
    root = ws_root(ctx)
    meta = read_workspace_metadata(ctx)
    return WorkspaceSummary(
        id=ctx.id, name=ctx.name,
        graphdb_repository=ctx.graphdb_repository or "",
        description=ctx.description or "",
        updated_at=workspace_last_updated(root) if root.exists() else None,
        created_date=str(meta.get("created") or meta.get("created_date") or ""),
        protected=ctx.id in BUNDLED_DEMO_IDS,
    )


@app.delete("/api/workspaces/{workspace_id}", tags=["workspaces"])
def delete_workspace(drop_dataset: bool = True,
                     ctx: WorkspaceContext = Depends(get_ctx),
                     user: dict | None = Depends(current_user_optional)) -> dict[str, Any]:
    """Delete a workspace: its files, its triplestore dataset, its registration.

    Wraps ``backend.workspace.delete_workspace`` — the exact call behind the
    Streamlit landing page's danger zone. Owner, editor or admin only, as for a
    clear: seeing a workspace (shared with you) is not leave to delete it.
    Bundled demos are refused (403). ``drop_dataset=false`` keeps the
    triplestore dataset (mirrors the Streamlit "keep the triplestore dataset"
    checkbox).
    """
    from backend.db import workspaces_repo
    if not ((user and user.get("is_admin"))
            or workspaces_repo.can_edit(ctx.id, user["id"] if user else None)):
        raise HTTPException(status_code=403, detail="Only the owner or an editor can delete this workspace.")
    from backend.workspace import WorkspaceProtected, delete_workspace as _delete
    try:
        result = _delete(ctx.id, drop_dataset=drop_dataset, ctx=ctx)
    except WorkspaceProtected as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not result.get("files_removed"):
        # Folder still on disk (e.g. a file is open in another program) —
        # surface it as a conflict so the client doesn't report success.
        raise HTTPException(
            status_code=409,
            detail=f"Could not remove the files of '{ctx.id}' — "
                   "they may be open in another program.",
        )
    # Gone from the listing (and from lookups) now, not at the next refresh.
    from .registry_cache import forget
    forget(ctx.id)
    return {"workspace": ctx.id, **result}


class ClearBody(BaseModel):
    confirm: str                           # the workspace id, typed back


@app.post("/api/workspaces/{workspace_id}/clear", tags=["workspaces"])
def clear_workspace(body: ClearBody, ctx: WorkspaceContext = Depends(get_ctx),
                    user: dict | None = Depends(current_user_optional)) -> dict[str, Any]:
    """Empty a workspace to a clean slate, keeping its id, card and owners.

    Wraps ``backend.workspace.clear_workspace``: every file goes (data, replica,
    extension, services, scenarios, series, queries, notebooks, the agent's chats),
    the graph is emptied and the core ontology reloaded, and the workspace's open
    agent chats are closed. ``confirm`` must be the workspace id (the UI has it
    typed back). Owner, editor or admin only; bundled demos are refused (403).
    """
    if body.confirm.strip() != ctx.id:
        raise HTTPException(status_code=400, detail=f"Type the workspace id `{ctx.id}` to confirm.")
    from backend.db import workspaces_repo
    if not ((user and user.get("is_admin"))
            or workspaces_repo.can_edit(ctx.id, user["id"] if user else None)):
        raise HTTPException(status_code=403, detail="Only the owner or an editor can clear this workspace.")
    from backend.workspace import WorkspaceProtected, clear_workspace as _clear
    from .agent import forget_workspace
    chats_closed = forget_workspace(ctx.id)
    try:
        result = _clear(ctx)
    except WorkspaceProtected as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if result["failed"] or not result["graphs_cleared"]:
        raise HTTPException(
            status_code=409,
            detail=(f"'{ctx.id}' was only partly cleared: "
                    + ("; ".join(result["failed"][:5]) or "the triplestore did not confirm the clear")
                    + ". Close any program holding its files and clear it again."))
    return {"workspace": ctx.id, "chats_closed": chats_closed, **result}


# ── provision (load + materialise the workspace graph) ─────────────────────────
@app.post("/api/workspaces/{workspace_id}/provision", tags=["graph"])
def provision(ctx: WorkspaceContext = Depends(get_ctx)) -> dict[str, Any]:
    """Load the workspace's TTL into its graph with RDFS-plus materialisation.

    Wraps ``backend.workspace.ensure_workspace_repo`` — the exact call the
    Streamlit app makes on workspace open and the agent makes after a build.
    """
    ok = ensure_workspace_repo(ctx)
    return {"workspace": ctx.id, "provisioned": bool(ok)}


# ── query the graph ────────────────────────────────────────────────────────────
@app.post("/api/workspaces/{workspace_id}/query", response_model=QueryResponse, tags=["graph"])
def query(req: QueryRequest, ctx: WorkspaceContext = Depends(get_ctx)) -> QueryResponse:
    """Run a SPARQL SELECT over the workspace's named graphs.

    Wraps ``UnifiedGraphDBClient.sparql_api_query`` — the same client the
    agent's Q&A uses.
    """
    client = graph_client(ctx)
    try:
        df = client.sparql_api_query(req.query, infer=req.infer, out_format="df")
    except Exception as exc:  # surface the store's error rather than a bare 500
        raise HTTPException(status_code=400, detail=f"query failed: {exc}") from exc
    if df is None or getattr(df, "empty", True):
        return QueryResponse(columns=[], rows=[], count=0)
    cols = [str(c) for c in df.columns]
    rows = df.astype(object).where(df.notna(), None).to_dict(orient="records")
    return QueryResponse(columns=cols, rows=rows, count=len(rows))
