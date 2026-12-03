# Architecture

Three layers, one rule:

```
+----------------------------------------------------+
|  Website (React)            ← separate repo         |
|    digicities-frontend                              |
+----------------------------------------------------+
                       │ HTTP (/api/...)
                       ▼
+----------------------------------------------------+
|  apps/api/                  ← REST API (FastAPI)    |
|    main.py, one router file per module              |
+----------------------------------------------------+
                       │ imports
                       ▼
+----------------------------------------------------+
|  backend/                   ← pure Python           |
|    graphdb/  triplestore/  workspace/               |
|    ontology_manager/  replica_builder/              |
|    scenario_builder/  service_requirements/         |
|    api_submission/  collections/  explorer/         |
|    data_products/  auth/  db/  nextcloud/           |
+----------------------------------------------------+
                       │ talks to
                       ▼
+----------------------------------------------------+
|  Fuseki (RDF/SPARQL)   ·  NextCloud (WebDAV)        |
|  Postgres (workspace list, accounts)                |
|  external services (HTTP/Redis)                     |
+----------------------------------------------------+
```

**The rule**: `backend/` holds the logic and imports no user-interface or web framework. Every backend module can be called from a notebook, a script, an API route or a test. `tests/test_architecture.py` checks this.

The platform used to ship a Streamlit app in `apps/streamlit/`. It has been removed. The only user interface is the React website in the separate [`digicities-frontend`](https://github.com/uesl-empa/digicities-frontend) repo, and it reaches the platform only through the REST API.

## Where the logic lives

- `backend/<module>/` holds every function that changes the triplestore, parses TTL, generates RDF, calls an external service, or implements a rule.
- `apps/api/<module>.py` is a thin router: it resolves the workspace from the URL, calls the backend, and returns JSON. See [`apps/api/README.md`](../apps/api/README.md) for the endpoint list.
- The website holds no domain logic. It calls the API and shows the result.

The tutorial notebooks under `tutorial/` import from `backend.*` directly. They show what using the backend without the API or the website looks like.

## Backend packages and their API routers

| Backend subpackage | API router | What it does |
|---|---|---|
| `backend/graphdb/`, `backend/triplestore/` | `apps/api/queries.py`, `apps/api/main.py` (`…/query`) | The triplestore client (Fuseki or GraphDB), the named graphs, SPARQL execution and recommended queries. |
| `backend/workspace/` | `apps/api/main.py` (`/api/workspaces…`), `apps/api/files.py` | The workspace registry, creation, deletion, provisioning into the triplestore, inference, storage (local or NextCloud) and the mirror. |
| `backend/ontology_manager/` | `apps/api/ontology.py` | Create, read, update and delete on a workspace's ontology extensions (`OntologyFunctions`). |
| `backend/replica_builder/` | `apps/api/replica.py` | Workbook to replica TTL (`process_excel_to_ttl`), and the in-app replica model. |
| `backend/scenario_builder/` | `apps/api/scenario.py` | Scenario TTL generation (`build_scenario_ttl`), drafts, requirements checks, publishing and reload. |
| `backend/service_requirements/` | `apps/api/service.py` | Service contracts: reading them, the requirements TTL, the template YAML, validation. |
| `backend/api_submission/` | `apps/api/submission.py` | The scenario-to-payload converter (`ttl_converter.py`), payload validation, and the HTTP and Redis transports (`transports.py`). |
| `backend/explorer/` | `apps/api/explorer.py` | Instance tables, attribute processing, curves, units and currencies, provenance, and the service configuration that applies to an instance (`configuration.py`). |
| `backend/collections/` | `apps/api/collections.py` | Sets, grouped sets and descriptive statistics, and the aggregates a service template asks for (`ensure_template_aggregates`, e.g. `Tree.WeightMean`), written to the `<http://collections>` graph. |
| `backend/data_products/` | `apps/api/data_products.py` | Data product listings and TTL parsing. |
| `backend/auth/`, `backend/db/` | `apps/api/auth.py`, `apps/api/auth_local.py` | Token checks (Keycloak), local accounts, and the Postgres metadata database (workspace list, users, access). |
| (the onboarding agent, a mounted module) | `apps/api/agent.py` | The agent lives in its own repo and is imported from `MODULES_DIR`. See [`EXTERNAL_MODULES.md`](EXTERNAL_MODULES.md). |

## Building another frontend

Any client that speaks HTTP can drive the platform. The contract is the OpenAPI description (`apps/api/openapi.json`, also served at `/openapi.json`, with interactive docs at `/docs`). A script or notebook on the same machine can skip the API and import `backend.*` directly.

## Graph layout per workspace

Each workspace has its own triplestore dataset, partitioned into named graphs
(defined once in `backend/graphdb/graphs.py`; the default graph stays empty):

| Named graph | Holds | Written by |
|---|---|---|
| `<http://ontology_dici_onto>` | core ontology + the workspace's domain modules + workspace extensions | provisioning, from the vendored core and modules (`ontology_modules` on the workspace card; no key = all) and `ontology/extensions/*.ttl` |
| `<http://classes_and_attributes>` | component instances and their attributes | provisioning, from `ingestion/output/*.ttl` |
| `<http://system_description>` | component-to-component links | the Replica Builder |
| `<http://scenarios>` | scenarios | provisioning, from `scenarios/*.ttl` |
| `<http://services>` | service requirements and configuration profiles | provisioning, from `services/*.ttl` |
| `<http://collections>` | derived sets, statistics and aggregates | `backend/collections` (cleared when the replica changes) |

Data about the system (components and their attributes) and the settings a model
runs with are kept apart on purpose. A value that sets a boundary condition of a
model run is a `ConfigurationAttribute` in a `ServiceConfiguration` profile of the
service, in `<http://services>`, never an attribute of a component.

## Runtime layout

| Component | Where it runs | Default port |
|---|---|---|
| Fuseki (default triplestore) | Docker (`docker-compose.yml`) | 3030 |
| GraphDB (optional overlay) | Docker (`docker-compose.graphdb.yml`) | 7201 |
| REST API (`apps/api`) | Docker (`docker-compose.yml`, `api` service) | 8000 |
| Postgres (workspace list, accounts) | Docker (`docker-compose.yml`) | 5432 |
| Website (React, `digicities-frontend`) | `npm run dev` in that repo for development; the `proxy` service of `docker-compose.deploy.yml` on a server | 5173 (development), 80/443 (server) |
| NextCloud (optional) | Docker (`docker-compose.nextcloud.yml` overlay) | 8080 |
| Keycloak (optional) | external; only used when `API_AUTH_ENABLED` is set | — |

Storage backend for workspaces is selected by `STORAGE_BACKEND=local` (default, files under `data/`) or `=nextcloud` (WebDAV via `NEXTCLOUD_*` env vars). The same backend code paths are used in both modes.
