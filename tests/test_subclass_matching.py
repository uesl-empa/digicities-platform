# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A requirement on a class is met by instances of its subclasses.

James 2026-10-10: class matching accepts subclasses everywhere
(``rdfs:subClassOf*``). A service that needs an EnergyConverter takes a PV
system, which must still carry the attributes the requirement lists. The
hierarchy is the workspace extension (which places the workspace's classes
under core) plus the REAL vendored core. Names never decide: neither a
spelling variant of an attribute nor a field name's suffix.
"""
from __future__ import annotations

from rdflib import Graph

from backend.scenario_builder.emitter import (
    get_filtered_components_for_ttl,
    validate_enhanced_component_attributes,
)
from backend.scenario_builder.semantics import requirement_classes, requirements_for

D = "https://digicities.info/ontology#"

EXTENSION = Graph().parse(data=f"""
    @prefix dici_onto: <{D}> .
    @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
    dici_onto:PV rdfs:subClassOf dici_onto:EnergyConverter .
    dici_onto:RooftopPV rdfs:subClassOf dici_onto:PV .
    dici_onto:Building rdfs:subClassOf dici_onto:Component .
    dici_onto:RatedPower rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:PhysicalAttribute .
    dici_onto:PeakPower rdfs:subClassOf dici_onto:RatedPower .
""", format="turtle")

REQUIRED = {"EnergyConverter": ["RatedPower"]}


def _comp(uri, ctype, **attrs):
    attributes = {"URI": {"value": uri}, "label": {"value": uri}}
    attributes.update({k: {"value": v} for k, v in attrs.items()})
    return {"uri": uri, "type": ctype, "label": uri, "attributes": attributes,
            "nested_properties": {}}


# ── Scenario Builder completeness gate (spec issue 5) ─────────────────────────
def test_a_pv_system_meets_a_requirement_on_energy_converter():
    complete = _comp("pv1", "PV", RatedPower=8.0)
    incomplete = _comp("pv2", "PV")
    deeper = _comp("pv3", "RooftopPV")
    other = _comp("b1", "Building")
    kept = get_filtered_components_for_ttl(
        [complete, incomplete, deeper, other], REQUIRED, EXTENSION)
    assert [c["uri"] for c in kept] == ["pv1", "b1"]
    missing = validate_enhanced_component_attributes([incomplete, deeper], REQUIRED, EXTENSION)
    assert [(m["component"], m["missing_attribute"]) for m in missing] == [
        ("pv2", "RatedPower"), ("pv3", "RatedPower")]


def test_a_reference_to_another_class_is_not_an_attribute_of_the_block():
    """``WindTurbineType.X`` contains the text ``WindTurbine`` but names
    another class: it is not an attribute of the WindTurbine block."""
    from backend.service_requirements.template import extract_attributes_from_dict
    attrs = extract_attributes_from_dict({
        "hub": "WindTurbine.HubHeight",
        "kind": "WindTurbineType.Model",
    }, "WindTurbine")
    assert attrs == {"HubHeight": ["Static"]}


# ── marking an instance offered under a class above its own ──────────────────
def test_the_distance_to_the_requirement_class_counts_subclass_steps():
    from backend.scenario_builder.semantics import (
        requirement_distances, subclass_marker, subclass_note)
    assert requirement_distances("EnergyConverter", REQUIRED, EXTENSION) == {"EnergyConverter": 0}
    assert requirement_distances("PV", REQUIRED, EXTENSION) == {"EnergyConverter": 1}
    assert requirement_distances("RooftopPV", REQUIRED, EXTENSION) == {"EnergyConverter": 2}
    assert requirement_distances("Building", REQUIRED, EXTENSION) == {}
    assert [subclass_marker(d) for d in (0, 1, 2)] == ["", "*", "**"]
    assert subclass_note("EnergyConverter", 0) == ""
    assert subclass_note("EnergyConverter", 1) == "subclass of EnergyConverter (1 level)"
    assert subclass_note("EnergyConverter", 2) == "subclass of EnergyConverter (2 levels)"


def test_the_shortest_subclass_path_counts():
    """A class reachable along a short and a long path is as far as the
    short one."""
    from backend.scenario_builder.semantics import requirement_distances
    g = Graph().parse(data=f"""
        @prefix dici_onto: <{D}> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        dici_onto:HybridPV rdfs:subClassOf dici_onto:RooftopPV, dici_onto:EnergyConverter .
        dici_onto:RooftopPV rdfs:subClassOf dici_onto:PV .
        dici_onto:PV rdfs:subClassOf dici_onto:EnergyConverter .
    """, format="turtle")
    assert requirement_distances("HybridPV", REQUIRED, g) == {"EnergyConverter": 1}
