# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Lazy triplestore provisioning for workspaces.

Backend-agnostic: works against both Apache Jena Fuseki (the v0.3 default) and
Ontotext GraphDB Free (opt-in via $TRIPLESTORE_BACKEND=graphdb). The triplestore
abstraction in backend/triplestore/ encapsulates the per-server REST differences
so this module stays focused on the workspace-aware logic.

When a user opens a registered workspace, this module makes sure the
triplestore has a dataset for it and that the workspace's TTLs are loaded into
the canonical named graphs. Idempotent — safe to call on every workspace open.

Layout inside each workspace's dataset:

    <http://ontology_dici_onto>   ← core ontology + its domain modules + workspace's ontology/extensions/*.ttl
    <http://classes_and_attributes> ← workspace's ingestion/output/*.ttl (component
                                      instances + attributes; this is also where the
                                      Replica Builder's "Upload to GraphDB" writes, so
                                      it persists instances to ingestion/output/ to
                                      survive the PUT/replace below)
    <http://system_description>   ← component-to-component links (replica-built; NOT
                                    written here, so re-provisioning never wipes them)
    <http://scenarios>            ← workspace's scenarios/*.ttl
    <http://services>             ← workspace's services/*.ttl (requirements +
                                    configuration profiles)
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import requests

from backend.triplestore import get_backend
from backend.graphdb.graphs import (
    ONTOLOGY_GRAPH,
    CLASSES_AND_ATTRIBUTES_GRAPH,
    SCENARIOS_GRAPH,
    COLLECTIONS_GRAPH,
    SERVICES_GRAPH,
    INFERRED_OF,
)

from .context import WorkspaceContext


# Graph layout written by ensure_workspace_repo.
#
# Every authored section goes to its OWN named graph and nothing is written to
# the default graph. This keeps the dataset cleanly partitioned (replacing the
# ontology is a single PUT to <ontology_dici_onto> that leaves instances and
# links untouched) and keeps the platform portable: queries name the graphs
# they read via FROM clauses (see backend.graphdb.graphs.from_clause), so they
# return the same result on Fuseki, RDF4J, GraphDB or Oxigraph regardless of
# each store's default-graph/union semantics.
#
# The named graph IRIs are load-bearing and defined once in
# backend.graphdb.graphs:
#   <ontology_dici_onto>     core ontology + domain modules + workspace extensions (schema)
#   <classes_and_attributes> component instances + their attributes
#   <system_description>     component-to-component links (replica-built; NOT
#                            written here so re-provisioning never wipes links)
#   <scenarios>              scenario graphs
#   <collections>            derived sets/statistics — CLEARED here on every
#                            reload (stale once the instance data changes)


def _ontology_dir() -> Path:
    """The vendored ontology provisioning loads (core + modules), platform side."""
    here = Path(__file__).resolve()
    repo_root = here.parents[2]  # backend/workspace/graphdb_provisioning.py → repo_root
    return repo_root / "services" / "graphdb" / "ontology"


def _core_ttl_path() -> Path:
    """Resolve the vendored core ontology TTL on the platform side."""
    return _ontology_dir() / "dici_onto_core.ttl"


def _schema_files(storage) -> list:
    """The core and the domain modules the workspace uses (its card's
    ``ontology_modules``, else every vendored module). A module the card names
    that is not vendored stops provisioning: the graph would miss its classes."""
    from backend import ontology_modules
    return ontology_modules.files(_ontology_dir(), ontology_modules.workspace_modules(storage))


# ---------------------------------------------------------------------------
# Thin convenience wrappers — kept exported for backwards compatibility, now
# delegate to the active triplestore backend.
# ---------------------------------------------------------------------------

def repository_exists(repo_id: str, base_url: Optional[str] = None) -> bool:
    return get_backend().dataset_exists(repo_id)


def create_repository(repo_id: str, label: str, base_url: Optional[str] = None) -> bool:
    return get_backend().create_dataset(repo_id, label=label)


def delete_repository(repo_id: str, base_url: Optional[str] = None) -> bool:
    return get_backend().delete_dataset(repo_id)


def clear_all_graphs(repo_id: str, base_url: Optional[str] = None) -> bool:
    """Empty a dataset completely: the default graph AND every named graph.

    ``CLEAR ALL`` is standard SPARQL 1.1 and behaves the same on both backends.
    The dataset itself survives, so the workspace stays open and usable; callers
    that want the core ontology back afterwards re-run ``ensure_workspace_repo``.
    """
    backend = get_backend()
    try:
        r = requests.post(
            backend.update_url(repo_id),
            data={"update": "CLEAR ALL"},
            auth=getattr(backend, "auth", None),
            timeout=120,
        )
        if r.status_code in (200, 204):
            return True
        print(f"[graphdb_provisioning] CLEAR ALL on {repo_id} returned HTTP {r.status_code}: {r.text[:200]}")
        return False
    except requests.RequestException as exc:
        print(f"[graphdb_provisioning] CLEAR ALL on {repo_id} failed: {exc}")
        return False


def upload_ttl_to_graph(
    repo_id: str,
    graph_iri: str,
    ttl_content: str,
    replace: bool = True,
    base_url: Optional[str] = None,
) -> bool:
    """PUT (replace) or POST (append) TTL into a named graph in the given dataset.

    Uses the active triplestore backend's auth credentials when present
    (Fuseki typically requires admin auth for writes; GraphDB Free is usually
    unauthenticated in local dev).
    """
    backend = get_backend()
    url = backend.graph_store_url(repo_id, graph_iri)
    method = "PUT" if replace else "POST"
    try:
        r = requests.request(
            method, url,
            data=ttl_content.encode("utf-8"),
            headers={"Content-Type": "text/turtle"},
            auth=getattr(backend, "auth", None),
            timeout=120,
        )
        if r.status_code not in (200, 201, 204):
            print(f"[graphdb_provisioning] upload to {repo_id}/{graph_iri} returned HTTP {r.status_code}: {r.text[:200]}")
            return False
        return True
    except requests.RequestException as exc:
        print(f"[graphdb_provisioning] upload to {repo_id}/{graph_iri} failed: {exc}")
        return False


# Bookkeeping marker inside the collections graph: which authored-replica
# fingerprint the materialized collections were derived from. Plain URNs, not
# ontology terms — internal invalidation state, never domain vocabulary.
_COLLECTIONS_META_SUBJECT = "urn:digicities:collections"
_COLLECTIONS_META_PRED = "urn:digicities:replicaFingerprint"


def _replica_fingerprint(ctx, schema_paths) -> str:
    """Content hash of the AUTHORED replica sources (vendored core and the
    workspace's domain modules, workspace extensions, instance TTLs). Hashes the
    file bytes, not parsed graphs — blank-node labels make graph serializations
    unstable across runs. A module added or dropped changes it too."""
    import hashlib
    h = hashlib.sha256()
    for schema_path in schema_paths:
        h.update(Path(schema_path).name.encode("utf-8"))
        try:
            h.update(Path(schema_path).read_bytes())
        except OSError:
            pass
    for pattern in ("ontology/extensions/*.ttl", "ingestion/output/*.ttl"):
        try:
            for rel in sorted(ctx.storage.glob(pattern)):
                h.update(str(rel).encode("utf-8"))
                try:
                    h.update(ctx.storage.read_text(rel).encode("utf-8"))
                except Exception:
                    pass
        except Exception:
            pass
    return h.hexdigest()


def _collections_fingerprint(repo_id: str, pred: str = _COLLECTIONS_META_PRED) -> Optional[str]:
    """The fingerprint the current collections graph was derived from, or None."""
    backend = get_backend()
    query = (f"SELECT ?v WHERE {{ GRAPH <{COLLECTIONS_GRAPH}> {{ "
             f"<{_COLLECTIONS_META_SUBJECT}> <{pred}> ?v }} }}")
    try:
        r = requests.get(
            backend.query_url(repo_id), params={"query": query},
            headers={"Accept": "application/sparql-results+json"},
            auth=getattr(backend, "auth", None), timeout=30)
        if r.status_code != 200:
            return None
        bindings = r.json().get("results", {}).get("bindings", [])
        return bindings[0]["v"]["value"] if bindings else None
    except Exception:
        return None


def _stamp_collections_fingerprint(repo_id: str, fingerprint: str,
                                   pred: str = _COLLECTIONS_META_PRED) -> None:
    backend = get_backend()
    update = (f"INSERT DATA {{ GRAPH <{COLLECTIONS_GRAPH}> {{ "
              f'<{_COLLECTIONS_META_SUBJECT}> <{pred}> '
              f'"{fingerprint}" }} }}')
    try:
        requests.post(backend.update_url(repo_id), data={"update": update},
                      auth=getattr(backend, "auth", None), timeout=30)
    except requests.RequestException as exc:
        print(f"[graphdb_provisioning] fingerprint stamp on {repo_id} failed: {exc}")


def _collections_client(repo_id: str):
    from backend.graphdb.client import UnifiedGraphDBClient
    return UnifiedGraphDBClient(token="local", selected_repo=repo_id,
                                base_url=get_backend().base_url)


def _collection_definitions(ctx, repo_id: str) -> list:
    """What the workspace's collections are made from: the definitions on file
    and those of the collections the graph holds now. Never raises: a
    provisioning run must not fail over derived data."""
    from backend.collections import definitions
    found = list(definitions.load(ctx.storage))
    try:
        found += definitions.from_graph(_collections_client(repo_id))
    except Exception as exc:  # debt-ok: derived data must never fail provisioning; reported
        print(f"[graphdb_provisioning] {ctx.id}: collections could not be listed "
              f"before the reload: {type(exc).__name__}: {exc}")
    return found


def _recompute_collections(ctx, repo_id: str, definitions_found: list) -> None:
    """Work the collections out again after the graph was reloaded. Never raises."""
    if not definitions_found:
        return
    from backend.collections import definitions
    try:
        result = definitions.recompute(_collections_client(repo_id), ctx.id, definitions_found)
    except Exception as exc:  # debt-ok: derived data must never fail provisioning; reported
        print(f"[graphdb_provisioning] {ctx.id}: collections not recomputed: "
              f"{type(exc).__name__}: {exc}")
        return
    print(f"[graphdb_provisioning] {ctx.id}: recomputed {len(result['done'])} collection(s)"
          + "".join(f"; could not recompute {f['attribute']}: {f['error']}"
                    for f in result["failed"]))


def clear_graph(repo_id: str, graph_iri: str, base_url: Optional[str] = None) -> bool:
    """Empty one named graph with ``CLEAR SILENT GRAPH`` (no-op if absent)."""
    backend = get_backend()
    try:
        r = requests.post(
            backend.update_url(repo_id),
            data={"update": f"CLEAR SILENT GRAPH <{graph_iri}>"},
            auth=getattr(backend, "auth", None),
            timeout=60,
        )
        if r.status_code in (200, 204):
            return True
        print(f"[graphdb_provisioning] CLEAR GRAPH <{graph_iri}> on {repo_id} "
              f"returned HTTP {r.status_code}: {r.text[:200]}")
        return False
    except requests.RequestException as exc:
        print(f"[graphdb_provisioning] CLEAR GRAPH <{graph_iri}> on {repo_id} failed: {exc}")
        return False


def clear_default_graph(repo_id: str, base_url: Optional[str] = None) -> bool:
    """Empty the dataset's default graph with a SPARQL ``CLEAR DEFAULT`` update.

    Backend-agnostic and safe: ``CLEAR DEFAULT`` removes only the default
    (unnamed) graph, leaving every named graph intact. (A Graph-Store PUT to the
    default endpoint is NOT safe here — on GraphDB the default endpoint is
    ``/statements`` with no context, where a PUT replaces the whole repository.)
    """
    backend = get_backend()
    url = backend.update_url(repo_id)
    try:
        r = requests.post(
            url,
            data={"update": "CLEAR DEFAULT"},
            auth=getattr(backend, "auth", None),
            timeout=60,
        )
        if r.status_code in (200, 204):
            return True
        print(f"[graphdb_provisioning] CLEAR DEFAULT on {repo_id} returned HTTP {r.status_code}: {r.text[:200]}")
        return False
    except requests.RequestException as exc:
        print(f"[graphdb_provisioning] CLEAR DEFAULT on {repo_id} failed: {exc}")
        return False


# ---------------------------------------------------------------------------
# Per-workspace provisioning
# ---------------------------------------------------------------------------

def closed_sections(schema_raw, instances_raw, services_raw) -> dict:
    """{graph IRI: graph} for the closed sections, asserted and inferred apart.

    The closure is computed as before: the schema on its own, the instances
    and the services each together with the schema. What a section asserts is
    written to its graph as asserted (minus the schema it repeats); what the
    closure adds is written to the section's inferred companion
    (``INFERRED_OF``). An inferred triple already asserted elsewhere in the
    same section is not repeated.
    """
    import rdflib
    from .inference import materialize

    def closure(*parts) -> "rdflib.Graph":
        g = rdflib.Graph()
        for part in parts:
            g += part
        materialize(g, profile="rdfs-plus")
        return g

    schema_closed = closure(schema_raw)
    out = {ONTOLOGY_GRAPH: schema_raw,
           INFERRED_OF[ONTOLOGY_GRAPH]: schema_closed - schema_raw}
    for graph_iri, raw in ((CLASSES_AND_ATTRIBUTES_GRAPH, instances_raw),
                           (SERVICES_GRAPH, services_raw)):
        asserted = raw - schema_closed
        inferred = (closure(schema_raw, raw) - schema_closed) - raw if len(raw) else rdflib.Graph()
        out[graph_iri] = asserted
        out[INFERRED_OF[graph_iri]] = inferred
    return out


def _write_graph(repo_id: str, graph_iri: str, graph) -> bool:
    """Replace a named graph with ``graph`` (a PUT of an empty graph empties
    it, so a stale companion never survives)."""
    return upload_ttl_to_graph(repo_id, graph_iri, graph.serialize(format="turtle"),
                               replace=True)


def refresh_inferred(client) -> bool:
    """Recompute every inferred companion from the asserted graphs now in the
    store. Call after replacing an asserted section outside provisioning (the
    ontology manager's upload, the replica builder's), so no inference outlives
    the triples it came from. Returns False when a read or write failed."""
    from backend.graphdb.queries.graph_io import construct_named_graph

    repo_id = getattr(client, "repository", None)
    if not repo_id:
        raise ValueError("refresh_inferred needs a client bound to a repository")
    asserted = {}
    for graph_iri in (ONTOLOGY_GRAPH, CLASSES_AND_ATTRIBUTES_GRAPH, SERVICES_GRAPH):
        graph = construct_named_graph(client, graph_iri, inferred=False)
        if graph is None:
            print(f"[graphdb_provisioning] refresh_inferred: <{graph_iri}> could not be read")
            return False
        asserted[graph_iri] = graph
    sections = closed_sections(asserted[ONTOLOGY_GRAPH],
                               asserted[CLASSES_AND_ATTRIBUTES_GRAPH],
                               asserted[SERVICES_GRAPH])
    ok = True
    for graph_iri in INFERRED_OF.values():
        ok = _write_graph(repo_id, graph_iri, sections[graph_iri]) and ok
    return ok


def _publish_local_working_copy(ctx: WorkspaceContext) -> None:
    """Mirror-backed workspaces: push the local working copy before loading.

    For a remote-backed workspace (NextCloud) the working store is the local
    copy (backend.workspace.mirror.local_root); files a caller just wrote
    there reach ``ctx.storage`` only on the next push. The
    loads below read ``ctx.storage``, so without this a load right after a
    local write (e.g. the onboarding agent's build) would put the PREVIOUS
    remote copy into the graph. Callers should still push themselves; this is
    defense in depth. A no-op for local-filesystem workspaces and never fatal:
    on failure the load continues with whatever the remote holds.
    """
    try:
        from . import mirror            # lazy: mirror imports only .context
        if not mirror.enabled(ctx):
            return
        result = mirror.push(ctx)
    except Exception as exc:
        print(f"[graphdb_provisioning] {getattr(ctx, 'id', '?')}: publishing the local "
              f"working copy before load failed (loading the remote copy): {exc}")
        return
    if result.get("error"):
        print(f"[graphdb_provisioning] {getattr(ctx, 'id', '?')}: publishing the local "
              f"working copy before load failed (loading the remote copy): {result['error']}")
    elif result.get("pushed") or result.get("deleted"):
        print(f"[graphdb_provisioning] {getattr(ctx, 'id', '?')}: published "
              f"{len(result.get('pushed') or [])} changed / "
              f"{len(result.get('deleted') or [])} deleted local file(s) before loading")


def ensure_workspace_repo(ctx: WorkspaceContext, base_url: Optional[str] = None) -> bool:
    """Make sure the triplestore has a dataset for this workspace and that its
    canonical TTLs are loaded. Returns True if the dataset is usable after
    the call.

    Idempotent: when the dataset already exists, re-uploads the workspace's
    current ontology extensions / instance data / scenarios so any file edits
    show up in SPARQL queries without manual intervention.
    """
    repo_id = ctx.graphdb_repository
    if not repo_id:
        return False

    # Load what was just written, not a stale remote copy (no-op locally).
    _publish_local_working_copy(ctx)

    backend = get_backend()
    if not backend.dataset_exists(repo_id):
        if not backend.create_dataset(repo_id, label=f"Workspace: {ctx.name}"):
            return False

    # Build each authored section (schema / instances / scenarios) as its own
    # in-memory rdflib graph, materialize the RDFS-Plus closure, and PUT each to
    # its own named graph. Materializing at write time means application queries
    # can rely on inferred triples (subClassOf*/subPropertyOf*/inverseOf/sameAs/
    # ...) being physically present regardless of whether the active backend
    # materializes inference itself.

    import rdflib

    def _parse_glob(target: rdflib.Graph, pattern: str, kind: str) -> None:
        try:
            for rel in ctx.storage.glob(pattern):
                try:
                    target.parse(data=ctx.storage.read_text(rel), format="turtle")
                except Exception as exc:
                    print(f"[graphdb_provisioning] {kind} {rel} load skipped: {exc}")
        except Exception as exc:
            print(f"[graphdb_provisioning] {kind} listing failed: {exc}")

    # --- Build each authored section as its own graph and write it to its own
    #     named graph. Nothing is written to the default graph: readers name the
    #     graphs they need via FROM clauses, so transitivity is handled by SPARQL
    #     property paths (subClassOf*/subPropertyOf*) at query time — the pattern
    #     the Replica/Scenario Builders already use against these named graphs. ---

    # Schema: core ontology + the workspace's domain modules + its extensions,
    # authored into <ontology_dici_onto>.
    schema_raw = rdflib.Graph()
    schema_paths = _schema_files(ctx.storage)
    for onto_path in schema_paths:
        if onto_path.exists():
            try:
                schema_raw.parse(source=str(onto_path), format="turtle")
            except Exception as exc:
                print(f"[graphdb_provisioning] ontology {onto_path.name} load skipped: {exc}")
    _parse_glob(schema_raw, "ontology/extensions/*.ttl", "extension")

    # Instances: component data, authored into <classes_and_attributes>.
    instances_raw = rdflib.Graph()
    _parse_glob(instances_raw, "ingestion/output/*.ttl", "instance")

    # Scenarios → <scenarios> (kept as authored; no module reads them by name yet).
    scenarios = rdflib.Graph()
    _parse_glob(scenarios, "scenarios/*.ttl", "scenario")

    # Services → <services>: requirements and configuration profiles. Closed
    # under the schema like the instances (an extension's ModelType ⊑
    # ConfigurationAttribute types its parameter nodes), minus the schema.
    services_raw = rdflib.Graph()
    _parse_glob(services_raw, "services/*.ttl", "service")

    # Every attribute link the data uses is declared, whichever route wrote it.
    from backend.workspace.attribute_links import declare_attribute_links
    declare_attribute_links(ctx.storage, schema_raw, instances_raw + scenarios, ctx.id)

    # --- Materialize the RDFS-Plus closure and keep it apart from what was
    #     asserted: each closed section is written as asserted, and what the
    #     closure adds goes to its inferred companion (graphs.INFERRED_OF), so
    #     readers can still rely on inferred triples (they read both by
    #     default) while "which link did the user choose" stays answerable. ---
    sections = closed_sections(schema_raw, instances_raw, services_raw)
    print(f"[graphdb_provisioning] {ctx.id}: "
          + ", ".join(f"<{g}> {len(t)}" for g, t in sections.items()))

    # Keep the default graph empty. Earlier (pre-named-graph) provisioning runs
    # dumped the full merged graph into the default graph; clear it so no reader
    # can pick up stale data and the dataset stays cleanly partitioned across
    # named graphs. CLEAR DEFAULT touches only the default graph, never the
    # named ones (so replica links in <system_description> are safe).
    if clear_default_graph(repo_id):
        print(f"[graphdb_provisioning] {ctx.id}: cleared default graph")
    else:
        print(f"[graphdb_provisioning] {ctx.id}: clearing default graph failed (non-fatal)")

    # --- Write each section to its named graph (PUT/replace, idempotent). The
    #     ontology write is fatal (queries are useless without the schema); the
    #     instance/scenario writes are best-effort. <system_description> is left
    #     alone here so re-provisioning on workspace open never wipes the links
    #     the Replica Builder writes there. ---
    if not _write_graph(repo_id, ONTOLOGY_GRAPH, sections[ONTOLOGY_GRAPH]):
        return False                     # queries are useless without the schema
    for graph_iri, graph in [(SCENARIOS_GRAPH, scenarios)] + [
            (g, t) for g, t in sections.items() if g != ONTOLOGY_GRAPH]:
        if not _write_graph(repo_id, graph_iri, graph):
            print(f"[graphdb_provisioning] {ctx.id}: named-graph write to <{graph_iri}> failed (non-fatal)")

    # Collections are DERIVED from the authored replica — but a plain
    # workspace reopen re-uploads IDENTICAL data, and collections must survive
    # it (this ensure runs on every open; wiping unconditionally would erase
    # them the moment anyone opens the workspace). So: fingerprint the
    # authored sources and clear only when the content actually changed.
    # (<system_description> links are UI-written, not file-derived, so they
    # are outside the fingerprint — a collection stale by links alone is
    # recomputed from the Collections view.)
    # When the content DID change (or the dataset is new and holds none), the
    # collections are worked out again from their definitions: the ones on
    # file (workspace_meta/collections.json) and the ones the graph still held.
    fingerprint = _replica_fingerprint(ctx, schema_paths)
    previous = _collections_fingerprint(repo_id)
    if previous == fingerprint:
        print(f"[graphdb_provisioning] {ctx.id}: replica unchanged — "
              f"derived <{COLLECTIONS_GRAPH}> preserved")
    else:
        definitions = _collection_definitions(ctx, repo_id)
        if clear_graph(repo_id, COLLECTIONS_GRAPH):
            print(f"[graphdb_provisioning] {ctx.id}: cleared derived "
                  f"<{COLLECTIONS_GRAPH}> (authored replica changed)")
        _stamp_collections_fingerprint(repo_id, fingerprint)
        _recompute_collections(ctx, repo_id, definitions)

    # Opening/provisioning IS working on the workspace — record it so the
    # landing page's last-updated stamp reflects graph-only sessions too.
    from .deletion import touch_workspace_activity
    touch_workspace_activity(ctx.storage)

    return True
