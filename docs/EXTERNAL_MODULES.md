# External modules

The platform has one external module: the **onboarding agent**. It lives in its
own repo ([`digicities-onboarding-agent`](https://github.com/uesl-empa/digicities-onboarding-agent))
and does not ship with the platform. The REST API imports it at run time and
offers it through the `/api/workspaces/{id}/agent/...` endpoints, which the
website's Onboarding Agent chat uses.

Earlier versions loaded "UI modules" into the Streamlit app through a
`module.yaml` manifest, each with its own sidebar entry. The Streamlit app has
been removed, and that mechanism with it. A `module.yaml` is no longer read.

## How the agent is loaded

- `apps/api/agent.py` puts the folder named by `MODULES_DIR` (default
  `/app/data/modules`) on the Python path and imports the `onboarding_agent`
  package from it. So that folder must contain the `onboarding_agent/` package
  directly.
- `docker-compose.override.yml` mounts a folder of your machine at
  `/app/data/modules`. Which folder is set by `MODULES_HOST_PATH` in `.env`.
  Without it, the empty bundled `./modules/` folder is mounted.
- On start, the same override installs the module's `requirements.txt` into the
  `api` container, then starts the API.

Without the agent mounted, the rest of the API works as usual. Only the agent
endpoints fail, because the import fails.

## Setting it up for development

```bash
git clone https://github.com/uesl-empa/digicities-platform.git
git clone https://github.com/uesl-empa/digicities-onboarding-agent.git

cd digicities-platform
cp .env.example .env
echo "MODULES_HOST_PATH=../digicities-onboarding-agent" >> .env
docker compose up -d --build
```

The agent needs a key for a language model. Set it in `.env` (for example
`ANTHROPIC_API_KEY`, `MISTRAL_API_KEY` or `OPENAI_API_KEY`), or enter it in the
website's agent settings. `LLM_MODEL` sets the default model.

After changing the agent's code, restart the API: `docker restart digicities-api`.
The API runs without auto-reload on purpose, because agent chats and builds
live in its memory and a reload would end them.

## Rules for code in the module

The module runs inside the API process, so it can import `backend.*`. The same
rules apply to it as to the platform's own code:

- **Query with explicit `FROM` clauses** (`backend.graphdb.graphs.from_clause`).
  A query without them returns nothing on Fuseki, which has no union default graph.
- **Never write to the default graph.** Use the canonical named graphs.
- **Route file reads and writes through `ctx.storage`**, so the module works on
  both local and NextCloud storage.
- Extra dependencies go in the module's own `requirements.txt`. Keep them
  permissively licensed.
