# Workspace layout, canonical specification

A **workspace** is a folder with a defined structure that the Digicities platform reads and writes. A workspace can be backed by:

- The local filesystem (a regular directory, often a git-tracked usecase repo).
- NextCloud (a top-level folder under a NextCloud user account).
- Any other backend supported by [`fsspec`](https://filesystem-spec.readthedocs.io/) (S3, GCS, FTP, ...) in principle. Only local and NextCloud are exercised today.

Whichever backend a workspace uses, the **subfolder layout below is identical**. This makes a workspace portable. Snapshot it as a git repo, sync it to NextCloud, and back, without any platform-side adapter code.

This is the v0.2 contract. Earlier versions diverged between NextCloud and local-filesystem layouts. That divergence is gone.

> ℹ️ **Note on the `energy-simulation` examples below.** Throughout this document `energy-simulation` refers to the bundled **demo workspace** (four buildings wired to the `demo_energy_simulator` service). It's a worked example used to illustrate the workspace layout.

## Folder structure

```
<workspace-root>/
├── ontology/
│   ├── extensions/          # extension TTLs authored by this workspace
│   ├── exports/             # merged ontology exports (core + extensions)
│   ├── temp/                # editor scratch files (Ontology Manager working state)
│   └── mappings/
│       ├── input/           # mapping-rule input TTLs
│       └── output/          # mapping-rule generated outputs
├── ingestion/
│   ├── input/               # source Excel workbooks (.xlsx)
│   └── output/              # converted TTL files
├── scenarios/               # scenario TTLs (one per scenario)
├── services/                # service templates (YAML) + requirements and configuration (TTL)
├── queries/                 # SPARQL templates (one per .rq file)
├── private_data_products/   # data product manifests + bundled resources
│   └── <product_name>/
│       ├── <product_name>.ttl
│       └── resources/       # CSVs, GeoJSON, etc. referenced by the manifest
├── timeseries/              # CSV time-series files referenced by attributes
├── notebooks/               # analysis notebooks (Jupyter)
├── docs/                    # workspace documentation (about.md, etc.)
└── workspace_meta/          # workspace name, description, thumbnail image
    ├── metadata.json
    └── image.{png,jpg}      # optional thumbnail
```

Every subfolder above is **always present**, even if empty. The platform may auto-create missing folders on first access. Empty folders may contain a `.gitkeep`.

## Why these folders, in this shape

- **`ontology/`**: schema is conceptually one thing. Grouping its subdirs reflects that.
- **`ingestion/`**: separates "raw input" (Excel) from "ontology-typed output" (TTL). The output is the canonical, queryable form. The input is the human-edited source.
- **`scenarios/`, `services/`, `queries/`**: three flat dirs, one file per item. No subdirectories, to keep navigation simple. A service has a `<Name>.yaml` template (the payload it wants) and a `<Name>.ttl` with its requirements and its configuration profiles (the settings its model runs with); the TTL is loaded into the workspace's `<http://services>` graph when the workspace opens.
- **`private_data_products/`**: each data product is a folder so its manifest and resources stay together. "Private" distinguishes from `global/open_data_products/` on NextCloud (publicly shared).
- **`timeseries/`**: large CSVs that data products reference. Separated so the data-product folder itself stays small.
- **`workspace_meta/`**: anything that's *about* the workspace rather than *in* it.

## Required vs optional

| Folder | Required at workspace creation? |
|---|---|
| `ontology/extensions/` | Yes (may be empty) |
| `ontology/exports/`, `ontology/temp/`, `ontology/mappings/{input,output}/` | Yes (may be empty) |
| `ingestion/{input,output}/` | Yes (may be empty) |
| `scenarios/`, `services/`, `queries/` | Yes (may be empty) |
| `private_data_products/` | Yes (may be empty) |
| `timeseries/` | Yes (may be empty) |
| `notebooks/` | Optional (recommended) |
| `docs/` | Optional (recommended) |
| `workspace_meta/` | Optional |

The Digicities platform's local-mode bootstrap (`services/graphdb/init.sh` and the workspace-discovery code) treats any folder with a populated `ontology/extensions/`, `ingestion/output/`, or `scenarios/` as a valid workspace.

## Workspace-meta convention

`workspace_meta/metadata.json`:

```json
{
  "id": "energy-simulation",
  "name": "Energy Simulation (demo)",
  "description": "Bundled demo — four buildings wired to the demo_energy_simulator service.",
  "created": "2026-05-25",
  "tags": ["demo", "energy", "example"]
}
```

`ontology_modules` (optional) names the domain modules of the ontology the workspace uses beside the core, for example `["energy"]`; `[]` is the core alone. Without the key the workspace uses every module the platform vendors, which is how every workspace made before the split reads. Provisioning loads the core and these modules into the workspace's graph, the Ontology Manager checks extensions against them, and the onboarding agent maps against them. A name the platform does not vendor is refused (`GET /api/ontology/modules` lists them). Set it when creating the workspace (`POST /api/workspaces`); changing it later changes what the next provisioning loads.

`workspace_meta/image.png` (or `.jpg`): optional thumbnail rendered in the workspace switcher. About 400 by 300 px.

The onboarding agent keeps its own records here too, so a later chat (or a restarted server) can pick up where the last one left off:

| File | What it holds |
|---|---|
| `onboarding_chats/*.json` | Saved agent conversations, including the mapping and the decisions. Reopening a chat restores them. |
| `onboarding_source/` | The uploaded working folder, kept so files can be added after a restart. |
| `service_identity.json` | The registered service's name and any payload field renames. |
| `service_io.json` | The service's streams and their direction (what it reads, what it writes). |
| `service_config.json` | Configuration files the agent read, recorded as found (secrets redacted). Settings that became configuration profiles are in `services/<Name>.ttl`. |
| `service_contract.json` | The running service's request shape, when the folder shipped one. |
| `payload_check.json` | The last completeness check of the baseline payload. |

## Backends honouring this layout

### Local filesystem

Any path on disk. The workspace registry entry looks like:

```yaml
- id: energy-simulation
  name: Energy Simulation (demo)
  backend: local
  path: /home/you/digicities-opensource/usecases/energy-simulation
```

Inside that path, the folders above are present.

### NextCloud

A top-level folder on the NextCloud user's account, named by the workspace id. The registry entry looks like:

```yaml
- id: energy-simulation
  name: Energy Simulation (demo)
  backend: nextcloud
  nextcloud_root: energy-simulation
```

The platform's `WorkspaceStorage` adapter joins the root with the canonical subpaths (`energy-simulation/ontology/extensions/...` etc.) and uses `fsspec`'s `webdav` filesystem under the hood.

### Other (S3, GCS, FTP, ...)

`fsspec` supports many backends. A workspace registry entry can in principle point at any of them:

```yaml
- id: energy-simulation
  name: Energy Simulation (demo)
  backend: fsspec
  protocol: s3
  root: my-bucket/digicities-workspaces/energy-simulation
```

Not exercised in v0.2. Local and NextCloud are the only tested paths. The abstraction admits it for free.

## Portability flows

The point of one canonical layout is that a workspace can move between backends with a directory copy:

- **NextCloud to git repo**: `rclone copy nextcloud:energy-simulation /usecases/energy-simulation && cd /usecases/energy-simulation && git init && git add . && git commit -m "Snapshot from NextCloud"`.
- **Git repo to NextCloud**: `git clone <repo> /tmp/energy-simulation && rclone copy /tmp/energy-simulation nextcloud:energy-simulation`.
- **Platform-mediated**: the platform offers a *Sync to git folder* / *Sync from git folder* button (deferred to v0.3) that does the equivalent through the storage abstraction.

## Migration from pre-v0.2 layouts

Pre-v0.2 the usecase template used `extensions/` (no `ontology/` prefix), `ingestion/`, `queries/` at the top level. v0.2 nests extensions under `ontology/extensions/`. The platform's workspace loader will continue to recognise the old `extensions/` path for one release as a compatibility shim, with a warning. Tutorial seed (`tutorial/sample_data/nextcloud/`) and the usecase-template repo are migrated in this release.
