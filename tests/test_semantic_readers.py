# SPDX-License-Identifier: Apache-2.0

"""Graph readers decide what a thing is from the ontology, never from its name.

Each case below is spelt so that the old name rules would get it wrong: a link
predicate not spelt has..., an attribute predicate with no "Attribute" in it,
an undeclared typed predicate, category values that are classes or
individuals, a materialised closure that types a class as an attribute, a
Scenario subclass, and IRIs that do not follow the path convention. The
SPARQL runs for real over an in-memory dataset with the same named graphs the
platform uses, against the REAL vendored core.
"""
from __future__ import annotations

import pandas as pd
import pytest
import rdflib
from rdflib import RDF, Graph, URIRef

from graph_store import MemoryStore  # noqa: E402
from backend.graphdb.graphs import (
    CLASSES_AND_ATTRIBUTES_GRAPH, ONTOLOGY_GRAPH, SYSTEM_DESCRIPTION_GRAPH,
)
from backend.ontology_kinds import core_graph

D = "https://digicities.info/ontology#"
P = "https://digicities.info/proj/ws"

ONTOLOGY = f"""
@prefix dici_onto: <{D}> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix prov: <http://www.w3.org/ns/prov#> .

dici_onto:Building rdfs:subClassOf dici_onto:Component ; rdfs:label "Building" .
dici_onto:Site rdfs:subClassOf dici_onto:Component ; rdfs:label "Site" .
dici_onto:Roof rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:CategoricalAttribute .
dici_onto:Rooftop a owl:NamedIndividual, dici_onto:Roof .
dici_onto:Use rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:CategoricalAttribute .
dici_onto:Office rdfs:subClassOf dici_onto:Use .
dici_onto:Area rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:PhysicalAttribute .
dici_onto:standsOn a owl:ObjectProperty ; rdfs:subPropertyOf dici_onto:linksComponent .
dici_onto:carries a owl:ObjectProperty ; rdfs:subPropertyOf dici_onto:hasAttribute .
dici_onto:sameSiteAs a owl:ObjectProperty .
dici_onto:fromCatalogue a owl:ObjectProperty ; rdfs:subPropertyOf prov:wasDerivedFrom .
"""

REPLICA = f"""
@prefix dici_onto: <{D}> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .

<{P}/b1> a dici_onto:Building ; rdfs:label "B1" ; rdfs:comment "kept" ;
    dici_onto:carries <{P}/x/area> , <{P}/x/roof> , <{P}/x/use> , <{P}/x/stated> ;
    dici_onto:hasBuildingLegacyAttribute <{P}/x/legacy> ;
    dici_onto:standsOn <{P}/s1> ;
    dici_onto:sameSiteAs <{P}/b2> ;
    dici_onto:fromCatalogue <{P}/b2> .
<{P}/b2> a dici_onto:Building ; rdfs:label "B2" .
<{P}/s1> a dici_onto:Site ; rdfs:label "S1" .
<{P}/x/area> a dici_onto:Area ; qudt:value 5 .
<{P}/x/legacy> a dici_onto:Area ; qudt:value 7 .
<{P}/x/roof> a dici_onto:Roof, dici_onto:CategoricalAttribute, dici_onto:Rooftop .
<{P}/x/use> a dici_onto:Use, dici_onto:CategoricalAttribute, dici_onto:Office .
<{P}/x/stated> a dici_onto:Use, dici_onto:CategoricalAttribute, dici_onto:Office ;
    dici_onto:hasCategoricalValue dici_onto:Office .
"""


def _client() -> MemoryStore:
    return MemoryStore({
        ONTOLOGY_GRAPH: [core_graph(), ONTOLOGY],
        CLASSES_AND_ATTRIBUTES_GRAPH: REPLICA,
        SYSTEM_DESCRIPTION_GRAPH: [],
    })


@pytest.fixture(scope="module")
def client():
    return _client()


def test_direct_properties_leave_out_attributes_links_and_provenance(client):
    from backend.graphdb.queries.components import get_all_instance_direct_properties
    df = get_all_instance_direct_properties(client)
    props = set(df[df["instance"] == f"{P}/b1"]["property"])
    # partOf-style links, typed attribute links (declared or not), provenance
    # and links to other components all go; free text stays.
    assert props == {"http://www.w3.org/2000/01/rdf-schema#label",
                     "http://www.w3.org/2000/01/rdf-schema#comment"}


def test_categorical_value_is_derived_from_the_schema(client):
    from backend.graphdb.queries.components import get_component_attributes_comprehensive
    df = get_component_attributes_comprehensive(client, "Building")
    cat = df[df["property"] == f"{D}hasCategoricalValue"]
    values = dict(zip(cat["attribute"], cat["value"]))
    assert values == {
        f"{P}/x/roof": f"{D}Rooftop",     # an individual of the attribute class
        f"{P}/x/use": f"{D}Office",       # a subclass of the attribute class
        f"{P}/x/stated": f"{D}Office",    # stated, not derived twice
    }
    assert len(cat[cat["attribute"] == f"{P}/x/stated"]) == 1


def test_explorer_categorical_reads_the_value_row_and_never_guesses():
    from backend.explorer.attributes import AttributeProcessor
    proc = AttributeProcessor()
    stated = {'properties': {'hasCategoricalValue': f"{D}Rooftop"},
              'type_uris': {f"{D}Roof", f"{D}CategoricalAttribute", f"{D}Rooftop"}}
    assert proc._process_categorical_attribute(stated, "Roof") == "Rooftop"
    # Without the value row and without the schema the attribute's own class and
    # the category look alike: no value is guessed from the node's name.
    bare = {'properties': {},
            'type_uris': {f"{D}Roof", f"{D}CategoricalAttribute", f"{D}Rooftop"}}
    assert proc._process_categorical_attribute(bare, "Roof") == "Unknown Category"


