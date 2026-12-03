# Demo workspaces

Self-contained example workspaces shipped with the platform so that a fresh `docker compose up` has something to show. Each subdirectory is a full, valid workspace following [`docs/WORKSPACE_LAYOUT.md`](../docs/WORKSPACE_LAYOUT.md).

`docker-compose.override.yml` mounts this directory into the `api` container at `/app/data/usecases` (the container's `USECASES_DIR`), so anything you drop here shows up in the workspace list.

## What's here

| Workspace | What it models |
|---|---|
| `energy-simulation/` | The energy-simulation pipeline demo: buildings + scenarios wired to the bundled `demo_energy_simulator` service (convert → submit → dashboard, fully offline). Always available. See `docs/GETTING_STARTED.md`. |

## Pointing at your own usecases instead

Set `USECASES_HOST_PATH` in `.env` to the directory that holds them, then run `docker compose up -d` again:

```
USECASES_HOST_PATH=../usecases
```

Without it, this directory is mounted.

The platform discovers any subfolder with a populated `ontology/extensions/`, `ingestion/output/`, or `scenarios/` directory.
