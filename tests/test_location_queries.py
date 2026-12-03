# SPDX-License-Identifier: Apache-2.0

"""Where a component is, asked of the ontology's place predicates, not one name.

Core v0.6.0 gives ``locatedIn`` its own inverse, so ``hasLocation`` no longer
brings ``locatedIn`` with it. The direct place query used to ask for
``locatedIn`` only and found ``hasLocation`` links through that collapse; it now
names every core place predicate and says which one it found.
"""
from __future__ import annotations

import pytest

rdflib = pytest.importorskip("rdflib")

from graph_store import MemoryStore  # noqa: E402
from backend.graphdb.graphs import (CLASSES_AND_ATTRIBUTES_GRAPH, ONTOLOGY_GRAPH,  # noqa: E402
                                    SYSTEM_DESCRIPTION_GRAPH)
from backend.graphdb.queries import system_description as sd  # noqa: E402
from backend.ontology_kinds import core_graph  # noqa: E402
from backend.scenario_builder.link_discovery import discover_component_links  # noqa: E402

D = rdflib.Namespace("https://digicities.info/ontology#")
P = "https://x.org/p/"

DATA = f"""
@prefix d: <https://digicities.info/ontology#> .
<{P}WindPark/A> a d:WindPark .
<{P}WindTurbine/T1> a d:WindTurbine ; d:hasLocation <{P}WindPark/A> .
<{P}WindTurbine/T2> a d:WindTurbine ; d:locatedIn <{P}WindPark/A> .
"""

EXTENSION = """
@prefix d: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
d:WindTurbine rdfs:subClassOf d:Turbine .
d:WindPark rdfs:subClassOf d:Location .
"""


def _store() -> MemoryStore:
    return MemoryStore({
        ONTOLOGY_GRAPH: [core_graph(), EXTENSION],
        CLASSES_AND_ATTRIBUTES_GRAPH: DATA,
        SYSTEM_DESCRIPTION_GRAPH: [],
    })


def test_the_link_property_offer_is_the_cores_link_tree():
    from backend.replica_builder.model import DEFAULT_LINK_PROPERTIES
    assert {"locatedIn", "locationContains", "hasLocation", "partOf"} <= set(DEFAULT_LINK_PROPERTIES)
    assert "connectedTo" not in DEFAULT_LINK_PROPERTIES       # not a core term


FLOWS = f"""
@prefix d: <https://digicities.info/ontology#> .
<{P}Location/H1> a d:Location .
<{P}Junction/H1_gas> a d:Junction ; d:locatedAt <{P}Location/H1> .
<{P}EnergyCarrier/gas> a d:EnergyCarrier .
<{P}Network/supply> a d:Network .
<{P}EnergyCarrierFlow/buy> a d:EnergyCarrierFlow ;
    d:hasSource <{P}Network/supply> ; d:hasDestination <{P}Junction/H1_gas> ;
    d:linksComponent <{P}EnergyCarrier/gas> .
"""


def _flow_store():
    store = _store()
    ca = store.ds.graph(rdflib.URIRef(CLASSES_AND_ATTRIBUTES_GRAPH))
    ca.remove((None, None, None))
    ca.parse(data=FLOWS, format="turtle")
    return store


def test_a_flow_requirement_is_offered_once_per_pair():
    from backend.scenario_builder.link_discovery import match_links_to_requirements
    matched = match_links_to_requirements(
        discover_component_links(_flow_store()),
        ["CL.EnergyCarrierFlow.Network", "CL.EnergyCarrierFlow.Junction",
         "CL.EnergyCarrierFlow.EnergyCarrier", "CL.Junction.Location"])
    pairs = {pat: [(m["suggested_source"].rsplit("/", 1)[-1], m["suggested_target"].rsplit("/", 1)[-1],
                    m["link_property"]) for m in ms] for pat, ms in matched.items()}
    assert pairs["CL.EnergyCarrierFlow.Network"] == [("buy", "supply", "hasSource")]
    assert pairs["CL.EnergyCarrierFlow.Junction"] == [("buy", "H1_gas", "hasDestination")]
    assert pairs["CL.EnergyCarrierFlow.EnergyCarrier"] == [("buy", "gas", "linksComponent")]
    assert [p[:2] for p in pairs["CL.Junction.Location"]] == [("H1_gas", "H1")]
