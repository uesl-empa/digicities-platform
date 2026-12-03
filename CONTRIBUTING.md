# Contributing to Digicities

Thanks for your interest in contributing. Digicities is young as an open-source project. Contributions of any size are welcome.

## Getting set up

```bash
git clone https://github.com/uesl-empa/digicities-platform.git
cd digicities-platform
cp .env.example .env
docker compose up -d
```

Verify the stack is healthy:

```bash
curl http://localhost:8000/health                     # the REST API
curl http://localhost:3030/$/ping                     # Fuseki: 'pong' (GraphDB overlay: :7201)
```

If you plan to edit Python, also install the project locally:

```bash
conda create -n digicities python=3.11 && conda activate digicities
pip install -r requirements.txt -r apps/api/requirements.txt
pip install -e .
```

The website is a separate repo, [`digicities-frontend`](https://github.com/uesl-empa/digicities-frontend). Run `npm ci && npm run dev` there to see your change in the browser (http://localhost:5173).

### Working with notebooks

The tutorial notebooks under `tutorial/` are tracked **without** cell outputs or execution metadata. Running them shouldn't produce a noisy diff. We enforce this with [`nbstripout`](https://github.com/kynan/nbstripout) via a git filter declared in `.gitattributes`. Install it once after cloning:

```bash
pip install nbstripout
nbstripout --install
```

That's it. `git add` on any `.ipynb` will now strip outputs and execution counts before staging. If you ever want to share a fully-executed notebook (for a bug report, say), pass it as a file directly rather than committing it.

## Repository layout

The layout is documented in [`AGENTS.md`](AGENTS.md) (the repo map). The two things worth internalising before you start:

- **`backend/` is the source of truth** for logic. Pure Python, no user-interface or web-framework imports. Add new functionality here first.
- **`apps/api/` is the REST API.** Thin routers that resolve the workspace, call `backend/` and return JSON. Don't put logic there. The user interface is the website in `digicities-frontend`; this repo has none.

If a feature works without an HTTP request, it belongs in `backend/`.

## Testing a change

Before opening a PR:

```bash
# 1. The test suite passes (tests that need running services are skipped by default)
python -m pytest -q

# 2. Stack is up and the API answers
docker compose up -d
curl http://localhost:8000/health

# 3. Optional: the user's path in every workspace, through the API the website uses.
#    It also asks the onboarding agent a question, so the agent must be mounted.
python scripts/smoke_check.py http://localhost:8000
```

If you added, changed or removed an API route, regenerate `apps/api/openapi.json` as the docstring of `tests/test_openapi_contract.py` says.

If you changed something in `backend/graphdb/`, also re-run Alpine Village's upload/query path from tutorial notebook 01.

## Commit and PR conventions

- **One logical change per PR.** Smaller is better. If you find yourself touching twenty files, consider splitting.
- **Commit messages**: imperative mood (`add ...`, `fix ...`, `remove ...`), with a body explaining *why* if it isn't obvious.
- **Don't amend commits that have been pushed.** Create a new commit instead.
- **Don't commit `.env` (or any local `*.env`), `data/namespaces/`, `__pycache__/`.** They're gitignored, but double-check with `git status` before pushing.
- **Don't re-introduce hardcoded credentials or production URLs.** Every external endpoint should be an env var with no default pointing at a real deployment.
- **Disclose AI assistance.** If a commit was developed or adapted with an AI coding assistant, add a `Co-Authored-By: <Model name> <email>` trailer naming the model used (e.g. `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`). The project follows this convention for full transparency about how the code was produced; please do the same.

## What's in scope for contributions

Likely to merge quickly:

- Bug fixes in `backend/` (the `TTLParser`'s over-eager attribute detection is a known one. See the note in `tutorial/05_data_products.ipynb`).
- Documentation fixes in the tutorial notebooks.
- New adapters under `backend/api_submission/` for other optimisation APIs.
- Ontology extensions authored in a workspace's `ontology/extensions/` (or upstreamed to the [`digicities-ontology`](https://github.com/uesl-empa/digicities-ontology) repo if reusable).

Discuss first:

- Changes to the REST API's routes (they are a published contract, see `apps/api/openapi.json`).
- Changes to the ontology schema.
- New top-level directories or packaging changes.

## Reporting bugs

Open an issue with:

- What you were trying to do.
- What happened instead.
- The command you ran (and the `DEBUG [GraphDB]:` log lines if it's a query failure. The backend client prints them to stdout.)
- Your `.env` with any secrets redacted.

## License

By contributing, you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE), the same license as the rest of the project. Apache 2.0 includes an explicit patent grant from contributors to users, which is one of the main reasons the project picked it over MIT.
