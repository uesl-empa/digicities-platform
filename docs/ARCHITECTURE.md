# Architecture

Two layers, one rule:

```
+----------------------------------------------------+
|  apps/streamlit/                  ← UI shells       |
|    app.py                                           |
|    components/<module>.py        (thin Streamlit)   |
+----------------------------------------------------+
                       │ imports
                       ▼
+----------------------------------------------------+
|  backend/                         ← pure Python     |
|    graphdb/                                         |
|    ontology_manager/                                |
|    replica_builder/                                 |
|    assumptions/                                     |
|    data_products/                                   |
|    api_submission/                                  |
+----------------------------------------------------+
                       │ talks to
                       ▼
+----------------------------------------------------+
|  Fuseki (RDF/SPARQL)   ·  NextCloud (WebDAV)        |
|  Keycloak (optional)   ·  external services (HTTP/Redis) |
+----------------------------------------------------+
```

**The rule**: `backend/` never imports `streamlit`. Verified — there are no `import streamlit` references inside `backend/`. This means every backend module is callable from a notebook, a CLI, a FastAPI handler, or a test, without dragging a UI runtime in.

## Are the functions hardcoded into Streamlit?

No, not for the core domain logic. The pattern is:

- `backend/<module>/` — every function that mutates GraphDB, parses TTL, generates RDF, calls an external API, or implements a business rule.
- `apps/streamlit/components/<module>.py` (or a sibling subfolder) — a Streamlit shell that builds the form, calls the backend, and renders the result.

The tutorial notebooks under `tutorial/` exercise this directly — they import from `backend.*` and never touch Streamlit. That's the proof the layering holds for the documented happy paths.

## Per-module status

| Backend subpackage | UI component | Coupling |
|---|---|---|
| `backend/graphdb/` | `components/graphdb.py` | **Thin shell.** UI injects a Keycloak token refresher + error toasts; all SPARQL execution stays in backend. |
| `backend/ontology_manager/` | `components/ontology_manager/` | **Thin shell.** UI delegates every CRUD call to `OntologyFunctions`. |
| `backend/replica_builder/` | `components/replica_builder/` | **Mostly thin.** TTL generation (`process_excel_to_ttl`, `generate_attribute_ttl`) lives in backend. Some attribute-form rendering helpers in the UI build small TTL fragments inline. |
| `backend/scenario_builder/` | `components/scenario_builder/` | **Mostly thin.** Headless scenario TTL generation (`build_scenario_ttl`) lives in backend; the interactive scenario-editing forms are in the UI shell. |
| `backend/assumptions/` | `components/assumptions/` | **Mostly thin.** The assumption/manual-modification engines and thin-scenario TTL generation (`thin_scenario_ttl.py`, emitting `supersedesAttribute` overrides) live in backend; the UI shell is the load-baseline / apply / export forms. |
| `backend/data_products/` | `components/data_products/` | **Medium.** TTL parsing is in backend; NextCloud I/O and path resolution are in the UI shell. |
| `backend/api_submission/` | `components/api_submission_module/` | **Medium.** Generic HTTP/Redis transports + the TTL→payload converter are in backend (`transports.py`, `ttl_converter.py`); the UI inlines service registration and result rendering. |
| `backend/explorer/` | `components/component_explorer.py` | **Thin shell.** Instance fetching, attribute processing, curve parsing, unit/currency mapping, provenance and the service configuration that applies to an instance (`configuration.py`) live in backend; the UI renders the table, plots and debug panels. The REST API (`apps/api`) consumes the same backend package. |
| `backend/collections/` | `components/collections_explorer.py` | **Thin shell.** Sets, grouped sets and descriptive statistics, and the aggregates a service template asks for (`ensure_template_aggregates`, e.g. `Tree.WeightMean`), are computed in backend and written to the `<http://collections>` graph. |

## UI-only modules (no backend twin, by design)

These don't have a `backend/` counterpart because they're *about* the UI shell, not domain logic:

- `components/auth.py` — Keycloak login flow / `AUTH_DISABLED` shortcut.
- `components/workspace_selector.py` — workspace picker for the sidebar.
- `components/system_status.py` — read-only diagnostic sidebar (GraphDB, NextCloud, ontology, services).
- `components/nextcloud_client.py` / `nextcloud_global_client.py` / `nextcloud_module.py` — WebDAV client + browse panel.

## Known leaks

Places where logic *should* migrate into `backend/` but currently sits in a Streamlit file. Contributors picking up these areas should consider extracting first:

1. **`components/query_manager.py`** — embeds SPARQL execution, Nextcloud query-file I/O, and session caching directly. No `backend/query_manager/` module exists yet. ~300 LOC.
2. **`components/service_requirements_builder.py`** — ontology-parsing SPARQL queries embedded; rdflib used directly from the UI.

These are pragmatic tech-debt items, not architectural commitments — they were faster to ship as Streamlit-first and will move to `backend/` when they grow a second consumer (notebook, CLI, or API).

## Building a non-Streamlit frontend

You can replace `apps/streamlit/` wholesale today for the modules with a clear backend twin (graphdb, ontology_manager, replica_builder, assumptions, data_products, api_submission). For the leaky modules above, the SPARQL strings and orchestration would need to be lifted out of the Streamlit file into a backend module first — straightforward but not free.

The `tutorial/` notebooks are the reference for what "using the backend without the UI" looks like.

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
| Streamlit | Docker (`docker-compose.yml`) | 8501 |
| REST API (`apps/api`, used by the React frontend) | Docker (`docker-compose.yml`, `api` service) | 8000 |
| NextCloud (optional) | Docker (`docker-compose.nextcloud.yml` overlay) | 8080 |
| Keycloak (optional) | external; off by default via `AUTH_DISABLED=true` | — |

Storage backend for workspaces is selected by `STORAGE_BACKEND=local` (default, files under `data/`) or `=nextcloud` (WebDAV via `NEXTCLOUD_*` env vars). The same backend code paths are used in both modes.
