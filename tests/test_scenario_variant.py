# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A scenario based on another, with some values overridden.

The variant writer (``backend.scenario_builder.variant``) and the reader that
materialises a scenario are checked together, on invented data: what the
writer states, the reader must give back. Every scenario of a workspace lives
in one graph, so a variant must see its own overrides and nobody else's.
Runs against the REAL vendored core.
"""
from __future__ import annotations

import pytest
from rdflib import Graph, URIRef

from backend.graphdb.queries.scenarios import (
    ScenarioMaterializationError, materialize_scenario_graphs,
)
from backend.scenario_builder.variant import (
    VariantError, build_variant_ttl, overridable_attributes,
)

D = "https://digicities.info/ontology#"
QUDT = "http://qudt.org/schema/qudt/"
P = "https://digicities.info/proj/ws"
PUMP, TANK = f"{P}/Pump/P1", f"{P}/Tank/T1"
FLOW, CURVE, MODE, COUNT = (f"{PUMP}/FlowRate", f"{PUMP}/PumpCurve", f"{PUMP}/DriveMode",
                            f"{PUMP}/StageCount")
BASE = f"{P}/Base"
USED, SUP = URIRef(f"{D}usedInScenario"), URIRef(f"{D}supersedesAttribute")

ONTOLOGY = f"""
@prefix dici_onto: <{D}> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
dici_onto:Pump rdfs:subClassOf dici_onto:Component .
dici_onto:Tank rdfs:subClassOf dici_onto:Component .
dici_onto:FlowRate rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:PhysicalAttribute .
dici_onto:StageCount rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:SimpleValueAttribute .
dici_onto:PumpCurve rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:CurveAttribute .
dici_onto:DriveMode rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:CategoricalAttribute .
<{D}DriveMode/Fixed> a owl:NamedIndividual, dici_onto:DriveMode ; skos:notation "fixed" .
<{D}DriveMode/Variable> a owl:NamedIndividual, dici_onto:DriveMode ; skos:notation "variable" .
dici_onto:hasPumpAttribute rdfs:subPropertyOf dici_onto:hasAttribute .
"""

REPLICA = f"""
@prefix dici_onto: <{D}> .
@prefix qudt: <{QUDT}> .
@prefix unit: <http://qudt.org/vocab/unit/> .
<{PUMP}> a dici_onto:Pump ;
    dici_onto:hasPumpAttribute <{FLOW}>, <{CURVE}>, <{MODE}>, <{COUNT}> .
<{TANK}> a dici_onto:Tank .
<{FLOW}> a dici_onto:FlowRate, dici_onto:PhysicalAttribute ;
    qudt:value 2.0 ; qudt:unit unit:M3-PER-HR ;
    dici_onto:hasReference <{P}/Reference/datasheet> .
<{COUNT}> a dici_onto:StageCount, dici_onto:SimpleValueAttribute ;
    dici_onto:hasAttributeValue 3 .
<{CURVE}> a dici_onto:PumpCurve, dici_onto:CurveAttribute ;
    dici_onto:hasDataPoints "[[0, 1], [1, 2]]" .
<{MODE}> a dici_onto:DriveMode, dici_onto:CategoricalAttribute ;
    dici_onto:hasCategoricalValue <{D}DriveMode/Fixed> .
"""

BASELINE = f"""
@prefix dici_onto: <{D}> .
<{BASE}> a dici_onto:Scenario ; dici_onto:builtForService "pump_model" .
<{PUMP}> dici_onto:usedInScenario <{BASE}> .
<{TANK}> dici_onto:usedInScenario <{BASE}> .
<{BASE}/ComponentLink_1> a dici_onto:ComponentLink ; dici_onto:usedInScenario <{BASE}> ;
    dici_onto:hasInputEntity <{BASE}> ; dici_onto:linksInputyEntityTo <{TANK}> .
<{BASE}/ComponentLink_2> a dici_onto:ComponentLink ; dici_onto:usedInScenario <{BASE}> ;
    dici_onto:hasInputEntity <{TANK}> ; dici_onto:linksInputyEntityTo <{PUMP}> .
"""


def _graph(*ttls: str) -> Graph:
    g = Graph()
    for ttl in ttls:
        g.parse(data=ttl, format="turtle")
    return g


ONTO, REP = _graph(ONTOLOGY), _graph(REPLICA)


def _variant(scn: Graph, name: str, overrides: list, based_on: str = BASE) -> list:
    """Write a variant into ``scn`` (as a saved scenario file would be) and
    return its change summaries."""
    ttl, changes = build_variant_ttl(scn, REP, based_on, name, "ws", overrides,
                                     ontology_graph=ONTO, assumption="a larger impeller")
    scn.parse(data=ttl, format="turtle")
    return changes


def _read(scn: Graph, name: str) -> Graph:
    return _graph(materialize_scenario_graphs(scn, REP, f"{P}/{name}", ontology_graph=ONTO))


def _values(out: Graph, attr_class: str, predicate: str = f"{QUDT}value") -> set:
    nodes = {o for o in out.objects(URIRef(PUMP), URIRef(f"{D}hasPumpAttribute"))
             if (o, URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
                 URIRef(f"{D}{attr_class}")) in out}
    return {v if isinstance(v, URIRef) else v.toPython()
            for n in nodes for v in out.objects(n, URIRef(predicate))}


def test_an_override_replaces_the_value_and_keeps_classes_and_unit():
    scn = _graph(BASELINE)
    changes = _variant(scn, "Faster", [{"attribute": FLOW, "value": 3.5}])
    out = _read(scn, "Faster")
    assert {float(v) for v in _values(out, "FlowRate")} == {3.5}
    node = URIRef(changes[0]["override"])
    assert (node, URIRef(f"{QUDT}unit"), URIRef("http://qudt.org/vocab/unit/M3-PER-HR")) in out
    assert changes[0]["was"] == "2.0" and changes[0]["unit"].endswith("M3-PER-HR")
    # The datasheet is where the replaced value came from, not this one.
    assert not list(out.objects(node, URIRef(f"{D}hasReference")))
    # What it does not override it inherits.
    assert _values(out, "StageCount", f"{D}hasAttributeValue") == {3}


def test_a_variant_states_the_structure_of_its_parent_for_itself():
    scn = _graph(BASELINE)
    _variant(scn, "Faster", [{"attribute": FLOW, "value": 3.5}])
    new = URIRef(f"{P}/Faster")
    out = _read(scn, "Faster")
    assert (new, URIRef(f"{D}basedOn"), URIRef(BASE)) in out
    assert set(out.objects(URIRef(PUMP), USED)) == {new}
    ends = {(str(next(out.objects(ln, URIRef(f"{D}hasInputEntity")))),
             str(next(out.objects(ln, URIRef(f"{D}linksInputyEntityTo")))))
            for ln in out.subjects(USED, new) if "/ComponentLink_" in str(ln)}
    assert ends == {(str(new), TANK), (TANK, PUMP)}
    assert "pump_model" in {str(o) for o in out.objects(new, URIRef(f"{D}builtForService"))}
    assert [str(o) for o in out.objects(new, URIRef(f"{D}assumptionApplied"))] == [
        "a larger impeller"]


def test_two_variants_of_one_attribute_each_see_their_own_value():
    scn = _graph(BASELINE)
    _variant(scn, "Faster", [{"attribute": FLOW, "value": 3}])
    _variant(scn, "Fastest", [{"attribute": FLOW, "value": 4}])
    assert {float(v) for v in _values(_read(scn, "Faster"), "FlowRate")} == {3.0}
    assert {float(v) for v in _values(_read(scn, "Fastest"), "FlowRate")} == {4.0}
    assert {float(v) for v in _values(_read(scn, "Base"), "FlowRate")} == {2.0}


def test_a_variant_of_a_variant_inherits_and_the_nearest_override_wins():
    scn = _graph(BASELINE)
    _variant(scn, "Y2030", [{"attribute": FLOW, "value": 3},
                            {"attribute": COUNT, "value": 4}])
    changes = _variant(scn, "Y2040", [{"attribute": FLOW, "value": 5}],
                       based_on=f"{P}/Y2030")
    out = _read(scn, "Y2040")
    assert {float(v) for v in _values(out, "FlowRate")} == {5.0}
    assert _values(out, "StageCount", f"{D}hasAttributeValue") == {4}      # inherited
    # It supersedes the replica attribute, not the parent's override.
    assert changes[0]["attribute"] == FLOW and float(changes[0]["was"]) == 3.0


def test_the_parents_override_may_be_named_instead_of_the_replica_attribute():
    scn = _graph(BASELINE)
    first = _variant(scn, "Y2030", [{"attribute": FLOW, "value": 3}])
    changes = _variant(scn, "Y2040", [{"attribute": first[0]["override"], "value": 5}],
                       based_on=f"{P}/Y2030")
    assert changes[0]["attribute"] == FLOW
    assert {float(v) for v in _values(_read(scn, "Y2040"), "FlowRate")} == {5.0}


def test_an_attribute_may_be_named_by_its_component_and_class():
    scn = _graph(BASELINE)
    changes = _variant(scn, "Faster",
                       [{"component": PUMP, "attribute": "FlowRate", "value": "3.5"}])
    assert changes[0]["attribute"] == FLOW


def test_a_category_must_be_a_declared_value():
    scn = _graph(BASELINE)
    changes = _variant(scn, "VarSpeed", [{"attribute": MODE, "value": "variable"}])
    assert changes[0]["was"] == "fixed" and changes[0]["value"] == "variable"
    out = _read(scn, "VarSpeed")
    assert _values(out, "DriveMode", f"{D}hasCategoricalValue") == {
        URIRef(f"{D}DriveMode/Variable")}
    with pytest.raises(VariantError, match="fixed, variable"):
        _variant(scn, "Odd", [{"attribute": MODE, "value": "turbo"}])


@pytest.mark.parametrize("overrides, why", [
    ([{"attribute": FLOW, "value": "fast"}], "holds a number"),
    ([{"attribute": FLOW, "value": True}], "holds a number"),
    ([{"attribute": FLOW}], "states no value"),
    ([{"attribute": CURVE, "value": 1}], "no single value"),
    ([{"attribute": f"{TANK}/Volume", "value": 1}], "not an attribute of a component"),
    ([{"component": PUMP, "attribute": "Volume", "value": 1}], "no attribute of class"),
    ([{"attribute": FLOW, "value": 3}, {"component": PUMP, "attribute": "FlowRate",
                                        "value": 4}], "twice"),
    ([], "at least one"),
])
def test_what_cannot_be_written_is_refused_with_the_reason(overrides, why):
    with pytest.raises(VariantError, match=why):
        _variant(_graph(BASELINE), "Bad", overrides)


def test_an_existing_name_and_a_missing_parent_are_refused():
    scn = _graph(BASELINE)
    _variant(scn, "Faster", [{"attribute": FLOW, "value": 3}])
    with pytest.raises(VariantError, match="already exists"):
        _variant(scn, "Faster", [{"attribute": FLOW, "value": 4}])
    with pytest.raises(VariantError, match="not found"):
        _variant(scn, "Other", [{"attribute": FLOW, "value": 4}], based_on=f"{P}/Nowhere")


def test_the_reader_refuses_two_overrides_of_one_attribute_in_one_scenario():
    clash = f"""
        @prefix dici_onto: <{D}> .
        @prefix qudt: <{QUDT}> .
        <{P}/Clash> a dici_onto:Scenario .
        <{PUMP}> dici_onto:usedInScenario <{P}/Clash> .
        <{FLOW}_a> a dici_onto:FlowRate ; qudt:value 3.0 ;
            dici_onto:supersedesAttribute <{FLOW}> ; dici_onto:usedInScenario <{P}/Clash> .
        <{FLOW}_b> a dici_onto:FlowRate ; qudt:value 4.0 ;
            dici_onto:supersedesAttribute <{FLOW}> ; dici_onto:usedInScenario <{P}/Clash> .
    """
    with pytest.raises(ScenarioMaterializationError, match="twice"):
        _read(_graph(BASELINE, clash), "Clash")


def _listed(scn: Graph, scenario: str = BASE) -> dict:
    return {a["attribute"]: a
            for c in overridable_attributes(scn, REP, scenario, ontology_graph=ONTO)
            for a in c["attributes"]}


def test_the_listing_gives_the_value_in_force_and_leaves_out_what_cannot_be_overridden():
    scn = _graph(BASELINE)
    _variant(scn, "Faster", [{"attribute": FLOW, "value": 3.5}])
    base, faster = _listed(scn), _listed(scn, f"{P}/Faster")
    assert set(base) == {FLOW, MODE, COUNT}        # the curve is not offered
    flow = base[FLOW]
    assert (flow["name"], flow["kind"], flow["value"], flow["overridden"]) == (
        "FlowRate", "number", "2.0", False)
    assert flow["unit"] == "http://qudt.org/vocab/unit/M3-PER-HR"
    # The variant's entry names the replica attribute and shows its own value.
    assert faster[FLOW]["value"] == "3.5" and faster[FLOW]["overridden"]
    assert not faster[COUNT]["overridden"]
    mode = base[MODE]
    assert (mode["kind"], mode["value"], mode["choices"]) == (
        "category", "fixed", ["fixed", "variable"])
    components = overridable_attributes(scn, REP, BASE, ontology_graph=ONTO)
    assert [(c["uri"], c["label"], c["type"]) for c in components] == [(PUMP, "P1", "Pump")]
    with pytest.raises(VariantError, match="not found"):
        overridable_attributes(scn, REP, f"{P}/Nowhere", ontology_graph=ONTO)


def test_everything_the_listing_offers_can_be_overridden_as_offered():
    scn = _graph(BASELINE)
    overrides = []
    for a in _listed(scn).values():
        value = {"number": 7, "text": "other"}.get(a["kind"]) or next(
            ch for ch in a["choices"] if ch != a["value"])
        overrides.append({"attribute": a["attribute"], "value": value})
    changes = _variant(scn, "All", overrides)
    assert len(changes) == 3
    after = _listed(scn, f"{P}/All")
    def same(a: dict, value) -> object:      # a number is the same however it is written
        return float(value) if a["kind"] == "number" else value

    assert {k: same(a, a["value"]) for k, a in after.items()} == {
        c["attribute"]: same(after[c["attribute"]], c["value"]) for c in changes}
    assert all(a["overridden"] for a in after.values())
