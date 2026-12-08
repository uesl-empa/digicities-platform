# Digicities REST API (`apps/api`)

An HTTP layer over the platform's in-process `backend.*` functions. The website
(`digicities-frontend`, React) drives the platform through it, and it is the
only thing the platform's Docker image runs.

Every module of the website is served: workspaces, explorer, query manager,
ontology manager, replica builder, service requirements, scenario builder,
API submission, collections, data products, workspace file browsing, and the
onboarding agent (with SSE streaming).

## Run

```bash
pip install -r apps/api/requirements.txt          # on top of the platform's own deps
uvicorn apps.api.main:app --reload --port 8000    # PYTHONPATH must include the repo root
```

Interactive docs (Swagger UI) at `http://localhost:8000/docs`, a reference view
(ReDoc) at `http://localhost:8000/redoc`, and the raw OpenAPI spec at
`http://localhost:8000/openapi.json`. Endpoint groups and routes carry their own
descriptions there, so `/docs` is the place to explore and try the API.

Or run the whole stack: `docker compose up` starts the `api` service on :8000
next to the triplestore and the metadata database (healthchecked at `/health`).

The service reads the same env the platform does, plus its own knobs:

| Env | Default | Meaning |
|-----|---------|---------|
| `FUSEKI_URL` / `GRAPHDB_URL` | `http://localhost:3030` | triplestore |
| `USECASES_DIR` | `/app/data/usecases` | workspace file root |
| `MODULES_DIR` | `/app/data/modules` | mounted onboarding-agent module |
| `LLM_MODEL` | `sonnet` | agent default model |
| `CORS_ORIGINS` | `*` | comma-separated origin allow-list; set to the deployed frontend origin(s) |
| `API_AUTH_ENABLED` | off | truthy → every route requires a valid Bearer token (Keycloak) |
| `AGENT_SESSION_CAP` | `32` | LRU cap on in-memory agent sessions (evicted sessions drop their upload dirs) |

## Endpoints

All workspace-scoped paths start with `/api/workspaces/{id}`, shortened to `…` here.

| Method | Path | Wraps |
|--------|------|-------|
| GET  | `/health` | — |
| GET  | `/api/workspaces` | `load_registry()` + `workspace_last_updated` (newest first) |
| POST | `/api/workspaces` | `backend.workspace.create_workspace`; optional `ontology_modules` (the domain modules the workspace uses; left out = every vendored one, `[]` = the core alone; an unknown name is a 400) |
| GET  | `/api/ontology/modules` | `backend.ontology_modules.describe`: the domain modules vendored beside the core, each with the label, description and version its header states |
| GET  | `…` | `registry.by_id` |
| GET  | `…/info` | workspace metadata + activity stamp for the sidebar; `ontology_modules` is the modules the workspace uses |
| POST | `…/provision` | `ensure_workspace_repo` |
| POST | `…/query` | `UnifiedGraphDBClient.sparql_api_query` |
| GET  | `…/components`, `…/components/{name}` | Digital Replica Explorer reads; the table also returns `config_columns` / `configuration` / `has_config` (service configuration parameters that apply to the instances, hidden behind a toggle in the UI) |
| GET  | `…/configurations` | every service configuration profile: its service, the components it applies to, its parameters |
| GET  | `…/recommendations` | Instance Inspector recommendations |
| *    | `…/ontology/…` (24 routes) | `OntologyFunctions` — extensions, components, attributes, links, categories, named individuals, mappings, export, publish, upload; checked against the core and the workspace's modules (`…/ontology/meta` returns them as `ontology_modules`) |
| GET  | `…/replica/config`, `…/replica/ttl` | replica project URI / current TTL |
| POST | `…/replica/import` | `process_excel_to_ttl` (multipart .xlsx) |
| POST | `…/replica/generate` | in-app model → workbook → `process_excel_to_ttl` |
| GET  | `…/service/palette` | component types + attributes a service can require |
| POST | `…/service/requirements` | requirements TTL → `services/{Name}.ttl` |
| POST | `…/service/template` | service-template YAML → `services/{Name}.yaml` |
| GET  | `…/scenario/instances`, `…/scenario/list`, `…/scenario/ttl` | scenario palette / saved scenarios |
| GET  | `…/scenario/draft`, `…/scenario/materialized` | a saved scenario as a builder draft (load it back to edit) / as a self-contained TTL |
| DELETE | `…/scenario` | delete a saved scenario (file + its triples) |
| POST | `…/scenario/build` | `backend.scenario_builder.build_scenario_ttl` |
| GET | `…/scenario/links?name=` | `backend.scenario_builder.link_origin.scenario_links`: each link of a saved scenario as membership, real (the replica's link it mirrors) or assumed |
| POST | `…/scenario/links/annotate` | `link_origin.annotate_scenario_file`: state `mirrorsLink` on a saved scenario's links that lack it |
| GET | `…/scenario/overridable?name=` | `backend.scenario_builder.variant.list_overridable`: per component, the attributes a variant may override, with the value in force, unit and a category's values |
| POST | `…/scenario/variant` | `backend.scenario_builder.variant.write_variant`: a scenario based on a saved one, with attribute values overridden (`supersedesAttribute`, `basedOn`) |
| GET  | `…/submission/templates`, `…/submission/scenarios` | submission inputs |
| POST | `…/submission/convert` | `ensure_template_aggregates` (derived statistics the template asks for), then merge the scenario with the replica + collections and `convert_scenario` |
| POST | `…/submission/submit` | HTTP submit to the service endpoint |
| GET  | `…/collections`, `…/collections/options`, `…/collections/{name}` | `backend.collections` reads |
| POST | `…/collections` | `materialize_set` / `materialize_grouped_set` |
| DELETE | `…/collections/{name}` | `delete_collection` |
| GET  | `…/data-products` | `backend.data_products.DataProductProcessor` listings (private + open) |
| GET  | `…/data-products/{name}` | processed product: metadata + components + resources |
| GET  | `…/data-products/{name}/resource?path=` | one resource, parsed (CSV rows capped / GeoJSON / EPW-text head) |
| GET  | `…/files?path=` | workspace directory listing (name, type, size, mtime; traversal-guarded) |
| GET  | `…/files/content?path=` | small-file fetch (≤ 2 MB, guessed content type; traversal-guarded) |
| GET  | `…/agent/models`, `…/agent/chats`, `…/agent/state` | onboarding agent (headless `AgentSession`) |
| POST | `…/agent/session`, `…/agent/model`, `…/agent/message`, `…/agent/upload` | agent lifecycle + turns |
| GET/POST | `…/agent/message/stream` | SSE: `token` events, then `result`, then `done` (POST body variant for long messages — GET stays for EventSource) |

## Design notes

- **Stateless context.** `apps/api/deps.py::get_ctx` resolves the
  `WorkspaceContext` per request from the workspace registry, keyed by the `{workspace_id}` in the route. Workspace file
  paths come from `deps.ws_root` — routers must not re-derive them.
- **No logic in the routers.** Endpoints call `backend.*`, exactly as the
  onboarding agent and the tutorial notebooks do. The API adds a layer, it
  doesn't fork the backend.
- **Routes are plain `def`, never `async def`.** FastAPI runs a `def` route in a
  worker thread. An `async def` route that does blocking work (an upload's
  minutes-long proposal, a workbook conversion) stalls the single event loop: the
  health probe times out and the API is restarted. `tests/test_api_routers.py`
  fails on any coroutine route.
- **Agent sessions are in-memory and single-process.** One uvicorn worker only;
  sessions are lost on a restart or redeploy, and the LRU cap
  (`AGENT_SESSION_CAP`) evicts the oldest. The React chat recovers: on a stream
  error it checks `…/agent/state`, and a 404 reopens the chat from its saved
  conversation. A turn that fails reports `result["error"]` alongside the
  transcript. Multi-worker support is not built.
- **CORS is dev-open** (`allow_origins=["*"]`). Tighten to the deployed
  frontend origin before this leaves a laptop.
