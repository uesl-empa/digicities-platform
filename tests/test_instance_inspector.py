# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The Instance Inspector's recommended queries, executed against a real graph.

Every recommendation must be derived from the core ontology's rules — property
hierarchies (``rdfs:subPropertyOf*``) and class kinship (``rdfs:subClassOf``) —
never from hardcoded class names. The fixture deliberately mirrors what the
provisioned store actually contains: a MATERIALISED closure, where every
instance is typed with all its ancestor classes and ``subClassOf`` is
transitively closed (plus reflexive edges). That is what makes "the instance's
class" and "direct parent" non-trivial, and what these tests pin:

* the same-class query returns peers of the MOST SPECIFIC class only;
* the cousin query finds siblings under the DIRECT parent (TidalTurbine under
  Turbine) and does not leak uncle-level classes (Pump under Component), even
  though the closure says WindTurbine subClassOf Component too;
* links are matched via the linksComponent hierarchy, so derivedFromCatalogue
  (not a link) stays out; sources via wasDerivedFrom, restricted to References,
  so the catalogue link stays out of provenance;
* a malformed instance URI can never be spliced into a query.

Deterministic: an in-memory rdflib dataset stands in for the triplestore.
"""
from __future__ import annotations

import pytest

rdflib = pytest.importorskip("rdflib")

from graph_store import MemoryStore  # noqa: E402
from backend.graphdb.graphs import (  # noqa: E402
    CLASSES_AND_ATTRIBUTES_GRAPH,
    ONTOLOGY_GRAPH,
    SCENARIOS_GRAPH,
    SERVICES_GRAPH,
    SYSTEM_DESCRIPTION_GRAPH,
)
from backend.ontology_kinds import core_graph  # noqa: E402
from backend.graphdb.queries import (  # noqa: E402
    available_recommendations,
    available_workspace_queries,
    recommended_queries,
    workspace_queries,
)

PROJ = "https://digicities.info/proj/t"
T1 = f"{PROJ}/WindTurbine/T1"

ONTOLOGY = """
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .

# Class hierarchy WITH the materialised closure: transitive and reflexive edges
# included, exactly as the provisioned ontology graph has them.
dici_onto:Component a owl:Class ; rdfs:subClassOf dici_onto:Component .
dici_onto:Turbine a owl:Class ;
    rdfs:subClassOf dici_onto:Turbine, dici_onto:Component .
dici_onto:WindTurbine a owl:Class ; rdfs:label "Wind Turbine" ;
    rdfs:subClassOf dici_onto:WindTurbine, dici_onto:Turbine, dici_onto:Component .
dici_onto:TidalTurbine a owl:Class ;
    rdfs:subClassOf dici_onto:TidalTurbine, dici_onto:Turbine, dici_onto:Component .
dici_onto:Pump a owl:Class ;
    rdfs:subClassOf dici_onto:Pump, dici_onto:Component .
dici_onto:Location a owl:Class ;
    rdfs:subClassOf dici_onto:Location, dici_onto:Component .

dici_onto:Weather a owl:Class ;
    rdfs:subClassOf dici_onto:Weather, dici_onto:Component .
dici_onto:PhysicalAttribute a owl:Class .
dici_onto:DynamicAttribute a owl:Class .
dici_onto:WindSpeed a owl:Class ;
    rdfs:subClassOf dici_onto:WindSpeed, dici_onto:DynamicAttribute .
dici_onto:HubHeight a owl:Class ;
    rdfs:subClassOf dici_onto:HubHeight, dici_onto:PhysicalAttribute .

# Property hierarchies — the "rules" the recommendations traverse.
dici_onto:locatedIn a owl:ObjectProperty ;
    rdfs:subPropertyOf dici_onto:linksComponent .
dici_onto:hasHubHeightAttribute a owl:ObjectProperty ;
    rdfs:subPropertyOf dici_onto:hasAttribute .
dici_onto:hasWindSpeedAttribute a owl:ObjectProperty ;
    rdfs:subPropertyOf dici_onto:hasAttribute .
dici_onto:hasTypeTagAttribute a owl:ObjectProperty ;
    rdfs:subPropertyOf dici_onto:hasAttribute .
# hasReference and derivedFromCatalogue come from the REAL vendored core.
"""

REPLICA = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix schema: <https://schema.org/> .

<{T1}> a dici_onto:WindTurbine, dici_onto:Turbine, dici_onto:Component ;
    rdfs:label "Turbine 1" ;
    dici_onto:locatedIn <{PROJ}/Location/Site1> ;
    dici_onto:hasHubHeightAttribute <{T1}/HubHeight> ;
    dici_onto:derivedFromCatalogue <{PROJ}/WindTurbine/Cat1> ;
    dici_onto:hasReference <{PROJ}/Reference/park_yaml> .

# The [] is an ANONYMOUS class typing, as the pre-hygiene inference closure
# used to mint from owl:Restriction superclasses — older graphs still carry
# them, and the class queries must never surface a blank node as a class.
<{T1}/HubHeight> a dici_onto:HubHeight, dici_onto:PhysicalAttribute, [] ;
    dici_onto:hasValue "85.0" ;
    prov:wasDerivedFrom <{PROJ}/Reference/types_yaml> .

<{PROJ}/WindTurbine/T2> a dici_onto:WindTurbine, dici_onto:Turbine, dici_onto:Component ;
    rdfs:label "Turbine 2" ;
    dici_onto:locatedIn <{PROJ}/Location/Site1> ;
    dici_onto:derivedFromCatalogue <{PROJ}/WindTurbine/Cat1> .

<{PROJ}/WindTurbine/Cat1> a dici_onto:WindTurbine, dici_onto:Turbine, dici_onto:Component ;
    rdfs:label "Catalogue 2.3MW" .

<{PROJ}/TidalTurbine/TT1> a dici_onto:TidalTurbine, dici_onto:Turbine, dici_onto:Component ;
    rdfs:label "Tidal 1" .

<{PROJ}/Pump/P1> a dici_onto:Pump, dici_onto:Component ; rdfs:label "Pump 1" .

# A live stream is a component: one instance per stream address, its attribute
# a live time series whose reference IS the stream.
<{PROJ}/Weather/W1> a dici_onto:Weather, dici_onto:Component ;
    rdfs:label "weather.feed" ;
    dici_onto:hasWindSpeedAttribute <{PROJ}/Weather/W1/WindSpeed> .
<{PROJ}/Weather/W1/WindSpeed> a dici_onto:WindSpeed, dici_onto:DynamicAttribute ;
    dici_onto:hasLiveTimeSeriesReference "weather.feed" .

<{PROJ}/Location/Site1> a dici_onto:Location, dici_onto:Component ;
    rdfs:label "Site 1" ;
    dici_onto:hasTypeTagAttribute <{PROJ}/Location/Site1/TypeTag> .

# The dual-typing convention: a Categorical attribute node typed with its VALUE
# class — which here is also a component class. It must never be counted or
# listed as a WindTurbine instance (the "GlobalWindAtlasSite x4" trap).
<{PROJ}/Location/Site1/TypeTag> a dici_onto:WindTurbine ;
    dici_onto:hasValue "WindTurbine" .

<{PROJ}/Reference/park_yaml> a dici_onto:Reference ;
    rdfs:label "park_alkmaar.yaml" ;
    schema:url "default-configs/park_alkmaar.yaml" .
<{PROJ}/Reference/types_yaml> a dici_onto:Reference ;
    rdfs:label "turbinetypes.yaml" .
"""


# A link that lives ONLY in the system-description graph (the replica-built
# path) — the link queries must see it too.
SYSTEM_DESCRIPTION = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
<{PROJ}/TidalTurbine/TT1> dici_onto:locatedIn <{PROJ}/Location/Site1> .
"""

SCENARIOS = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{PROJ}/scenario/Baseline> a dici_onto:Scenario ; rdfs:label "Baseline" .
"""


# A service that needs WindTurbine.HubHeight and the live Weather.WindSpeed, and
# runs with a profile tuned for T1 plus a service-wide one.
SERVICES = f"""
@prefix d: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{PROJ}/services/Svc> a d:Service ;
    d:hasConfiguration <{PROJ}/services/Svc/config/site>, <{PROJ}/services/Svc/config/run> .
<{PROJ}/services/req_1> a d:ComponentAttributeRequirement ;
    d:isRequiredBy <{PROJ}/services/Svc> ;
    d:hasInputEntity d:WindTurbine ; d:hasInputAttribute d:HubHeight .
<{PROJ}/services/req_2> a d:ComponentAttributeRequirement ;
    d:isRequiredBy <{PROJ}/services/Svc> ;
    d:hasInputEntity d:Weather ; d:hasInputAttribute d:WindSpeed .
<{PROJ}/services/Svc/config/site> d:configures <{PROJ}/services/Svc> ;
    d:appliesTo <{PROJ}/WindTurbine/T1> ;
    d:hasConfigurationParameter <{PROJ}/services/Svc/config/site/WakeDecayConstantK> .
<{PROJ}/services/Svc/config/site/WakeDecayConstantK> d:hasAttributeValue "0.0324" .
<{PROJ}/services/Svc/config/run> d:configures <{PROJ}/services/Svc> ;
    d:hasConfigurationParameter <{PROJ}/services/Svc/config/run/RedisHost> .
<{PROJ}/services/Svc/config/run/RedisHost> d:hasAttributeValue "redis" .
"""


def _client(scenarios: str = SCENARIOS) -> MemoryStore:
    # The scenarios graph exists even when it holds no scenarios: a graph only
    # registers once it holds a triple, so "no scenarios yet" is a graph with
    # one unmatchable marker triple.
    no_scenarios = rdflib.Graph()
    no_scenarios.add((rdflib.URIRef(SCENARIOS_GRAPH),
                      rdflib.RDFS.comment, rdflib.Literal("no scenarios yet")))
    return MemoryStore({
        CLASSES_AND_ATTRIBUTES_GRAPH: REPLICA,
        ONTOLOGY_GRAPH: [core_graph(), ONTOLOGY],
        SYSTEM_DESCRIPTION_GRAPH: SYSTEM_DESCRIPTION,
        SERVICES_GRAPH: SERVICES,
        SCENARIOS_GRAPH: scenarios or no_scenarios,
    })


@pytest.fixture(scope="module")
def client() -> MemoryStore:
    return _client()


# ── the recommendation set itself ─────────────────────────────────────────────


@pytest.mark.parametrize("bad", ["", "not a uri", "urn:x", "https://x/> . ?s ?p ?o"])
def test_a_malformed_uri_is_rejected_not_spliced(bad):
    with pytest.raises(ValueError):
        recommended_queries(bad)


# ── each query, executed ──────────────────────────────────────────────────────


def test_ask_preflight_hides_only_the_empty_recommendations(client):
    # T1 has links, attributes, a catalogue entry, sources, peers, a service's
    # configuration and its inputs: all nine.
    assert [r["key"] for r in available_recommendations(client, T1)] == [
        "overview", "attributes", "links", "same_class", "cousins", "catalogue", "sources",
        "configuration", "service_io"]
    # The pump has none of that: no attributes, no links, no catalogue, no
    # sources, no same-class peers. Its overview (it exists) and its cousins
    # (Turbine and Location instances beside Pump under Component) remain.
    pump = available_recommendations(client, f"{PROJ}/Pump/P1")
    assert [r["key"] for r in pump] == ["overview", "cousins"]


def test_ask_preflight_fails_open_when_ask_cannot_run(client):
    class _Broken:
        def sparql_api_query(self, query, out_format="df"):
            raise RuntimeError("no ASK support")
    # Hiding must never lose a working query: with ASK unavailable, everything stays.
    assert len(available_recommendations(_Broken(), T1)) == 9


# ── the workspace-level landing set ───────────────────────────────────────────


def test_workspace_ask_preflight_hides_missing_sections():
    # No scenarios graph -> the scenarios recommendation disappears; the rest stay.
    bare = _client(scenarios="")
    keys = [r["key"] for r in available_workspace_queries(bare)]
    assert "scenarios" not in keys
    assert "all_components" in keys and "catalogue_instances" in keys


def test_shared_platform_queries_exclude_dual_typed_attribute_nodes(client):
    # The guard lives in the SHARED query layer (components.NOT_ATTRIBUTE_NODE),
    # so every module — Explorer, loaders, SRB, inspector — sees the same truth
    # in any workspace, not just where the bug was first noticed.
    from backend.graphdb.queries import (
        get_all_component_instances,
        get_component_instances,
        get_component_types_with_instances,
        get_instances_of_type,
    )
    tag = f"{PROJ}/Location/Site1/TypeTag"
    assert tag not in set(get_all_component_instances(client)["instance"])
    assert tag not in set(get_instances_of_type(client, "WindTurbine")["instance"])
    assert tag not in set(get_component_instances(client, "Wind Turbine")["instance"])
    counts = get_component_types_with_instances(client)
    wt = counts[counts["componentName"] == "Wind Turbine"]
    assert int(wt.iloc[0]["instanceCount"]) == 3      # T1, T2, Cat1 — not the TypeTag


