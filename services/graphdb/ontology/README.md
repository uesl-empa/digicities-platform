# Vendored ontology

Snapshot of the [Digicities ontology](https://github.com/uesl-empa/digicities-ontology) used to seed the triplestore container (Apache Jena Fuseki by default, or GraphDB with the opt-in overlay) on first boot. The pinned version is recorded in [`VERSION`](VERSION).

## Files

| File | Source | License |
|---|---|---|
| `dici_onto_core.ttl` | [digicities-ontology](https://github.com/uesl-empa/digicities-ontology) `core/dici_onto_core.ttl`: the core, which names no domain | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| `modules/<name>/dici_onto_<name>.ttl` | [digicities-ontology](https://github.com/uesl-empa/digicities-ontology) `modules/<name>/`: a domain module built on the core (energy first) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| `qudt_units.txt` | [QUDT](https://www.qudt.org/) (Topquadrant Inc.) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |

`init.sh` loads the core and every module here into the seeded dataset. Provisioning loads the core and the modules a workspace's card names (`ontology_modules`; no key = all) into that workspace's graph.

The same files are mirrored under `data/ontology/` for local-mode tooling (the Ontology Manager UI), which additionally vendors the generated term index (`term-index.{json,md}` from the ontology repo's `docs/`). Keep all copies in sync when bumping the version — see the platform README's *Ontology* section for the refresh recipe.

## Why a vendored copy?

A fresh `docker compose up` should bootstrap the triplestore without network access to GitHub. Pinning a version (rather than always pulling latest) also means platform releases are reproducible — a given platform release always boots with its pinned ontology version (recorded in `VERSION`).
