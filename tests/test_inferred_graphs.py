# SPDX-License-Identifier: Apache-2.0

"""Inferred triples live in their own graph; one switch decides what a query reads.

A wind-shaped workspace on the REAL vendored core: the user links each turbine
to its park with ``hasLocation``. The closure adds ``locationOf`` /
``linksComponent`` / ``a Component`` / ``hasAttribute``; those
must land in the inferred companion, never next to the link the user chose,
while every reader that relied on them still finds them.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import rdflib

from graph_store import MemoryStore  # noqa: E402
from backend import ontology_modules
import pytest

from backend.graphdb.graphs import (
    CLASSES_AND_ATTRIBUTES_GRAPH,
    INFERRED_OF,
    ONTOLOGY_GRAPH,
    SERVICES_GRAPH,
    SYSTEM_DESCRIPTION_GRAPH,
    from_clause,
    graph_union,
    read_scope,
)

CORE = Path(__file__).resolve().parents[1] / "data" / "ontology" / "dici_onto_core.ttl"
D = rdflib.Namespace("https://digicities.info/ontology#")
P = "https://digicities.info/proj/ws"
CA_INF = INFERRED_OF[CLASSES_AND_ATTRIBUTES_GRAPH]

EXTENSION = """
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
dici_onto:WindTurbine a owl:Class ; rdfs:subClassOf dici_onto:Turbine .
dici_onto:WindPark a owl:Class ; rdfs:subClassOf dici_onto:Location .
dici_onto:HubHeight a owl:Class ; rdfs:subClassOf dici_onto:TurbineAttribute .
dici_onto:hasWindTurbineHubHeightAttribute a owl:ObjectProperty ;
    rdfs:subPropertyOf dici_onto:hasTurbineAttribute ;
    rdfs:domain dici_onto:WindTurbine ; rdfs:range dici_onto:HubHeight .
"""

REPLICA = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
<{P}/WindPark/Alkmaar> a dici_onto:WindPark .
""" + "".join(f"""
<{P}/WindTurbine/T{i}> a dici_onto:WindTurbine ;
    dici_onto:hasLocation <{P}/WindPark/Alkmaar> ;
    dici_onto:hasWindTurbineHubHeightAttribute <{P}/WindTurbine/T{i}/HubHeight> .
<{P}/WindTurbine/T{i}/HubHeight> a dici_onto:HubHeight, dici_onto:PhysicalAttribute ;
    qudt:value {80 + i}.0 .
""" for i in (1, 2))

T1, PARK = rdflib.URIRef(f"{P}/WindTurbine/T1"), rdflib.URIRef(f"{P}/WindPark/Alkmaar")


def _raw():
    schema = rdflib.Graph()                 # the core and its modules (a turbine is energy)
    for part in ontology_modules.files(CORE.parent):
        schema.parse(source=str(part), format="turtle")
    schema.parse(data=EXTENSION, format="turtle")
    return schema, rdflib.Graph().parse(data=REPLICA, format="turtle"), rdflib.Graph()


@pytest.fixture(scope="module")
def sections():
    from backend.workspace.graphdb_provisioning import closed_sections
    return closed_sections(*_raw())


def test_one_switch_decides_the_scope():
    assert read_scope(CLASSES_AND_ATTRIBUTES_GRAPH) == [CLASSES_AND_ATTRIBUTES_GRAPH, CA_INF]
    assert read_scope(CLASSES_AND_ATTRIBUTES_GRAPH, inferred=False) == [CLASSES_AND_ATTRIBUTES_GRAPH]
    # a graph the platform never closes has no companion
    assert read_scope(SYSTEM_DESCRIPTION_GRAPH) == [SYSTEM_DESCRIPTION_GRAPH]
    assert from_clause(f"<{ONTOLOGY_GRAPH}>").count("FROM <") == 2
    assert from_clause(ONTOLOGY_GRAPH, inferred=False) == f"FROM <{ONTOLOGY_GRAPH}>\n"
    assert "UNION" in graph_union(SERVICES_GRAPH, "?s ?p ?o")
    assert "UNION" not in graph_union(SERVICES_GRAPH, "?s ?p ?o", inferred=False)


class _Counting(MemoryStore):
    """Counts the queries. ``closed=False`` leaves out the inferred companions,
    as on a workspace built before the closure."""

    def __init__(self, sections, closed=True):
        super().__init__({g: graph for g, graph in sections.items()
                          if closed or g not in INFERRED_OF.values()})
        # the links the Replica Builder writes; none here, but the graph is read
        self.ds.graph(rdflib.URIRef(SYSTEM_DESCRIPTION_GRAPH)).add(
            (rdflib.URIRef("urn:test:links"), rdflib.RDFS.comment, rdflib.Literal("none")))
        self.asked = 0

    def sparql_api_query(self, query: str, out_format: str = "df") -> pd.DataFrame:
        self.asked += 1
        return super().sparql_api_query(query, out_format)


@pytest.mark.parametrize("name, column, expected", [
    ("workspace_attribute_types", "attrType", {str(D.HubHeight), str(D.PhysicalAttribute)}),
    ("workspace_component_types", "componentType", {str(D.WindTurbine), str(D.WindPark)}),
])
def test_collection_options_read_the_closure_and_match_the_path_form(sections, name, column, expected):
    """The Collections options read the closure's edges and the types each
    record states, and give exactly what the property-path form gives on a
    workspace built before the closure."""
    from backend.collections import queries
    closed, unclosed = _Counting(sections), _Counting(sections, closed=False)
    got, before = getattr(queries, name)(closed), getattr(queries, name)(unclosed)
    assert closed.asked == 2 and unclosed.asked == 2   # is it closed? then one query
    assert set(got[column]) == expected
    rows = lambda df: sorted(map(tuple, df.astype(str).values.tolist()))
    assert rows(got) == rows(before)


def test_refresh_recomputes_only_the_companions(sections, monkeypatch):
    import backend.graphdb.queries.graph_io as graph_io
    import backend.workspace.graphdb_provisioning as gp

    asserted = {g: sections[g] for g in INFERRED_OF}
    monkeypatch.setattr(graph_io, "construct_named_graph",
                        lambda client, g, inferred=True: asserted[g])
    written = {}
    monkeypatch.setattr(gp, "upload_ttl_to_graph",
                        lambda repo, g, ttl, replace=True: written.__setitem__(g, ttl) or True)

    class _Client:
        repository = "ws"

    assert gp.refresh_inferred(_Client())
    assert set(written) == set(INFERRED_OF.values())
    again = rdflib.Graph().parse(data=written[CA_INF], format="turtle")
    assert (PARK, D.locationOf, T1) in again and (T1, D.hasLocation, PARK) not in again


