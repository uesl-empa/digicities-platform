# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""One reader for every contract consumer (SERVICE_REQUIREMENTS_SPEC.md section 13).

The Scenario Builder's completeness gate, payload validation, the converter and
its clean step read a contract through ``backend.service_requirements.contract``:

* issue 1: "required" has one default everywhere, required unless listed optional;
* issue 2: the control lists hold references (``T.A``), never payload field names;
* issue 3: the control lists never reach the payload (see the spec test);
* issue 9: free text that mentions ``.URI`` / ``.label`` is data;
* issue 12: one reference shape.
"""
from __future__ import annotations

import pytest
from rdflib import Graph

from backend.api_submission.ttl_converter import (
    _is_unresolved_placeholder, clean_placeholder_values, convert_scenario,
)
from backend.api_submission.validation import _is_reference, validate_payload
from backend.scenario_builder.requirements import extract_required_attributes_enhanced
from backend.service_requirements.contract import (
    is_reference, parse_link, parse_reference, required_references,
)

CONTRACT = {
    "service_name": "Heat",
    "optional_attributes": ["Site.Height", "Building.Roof"],
    "derived_attributes": ["Building.AreaMean"],
    "scenario_data": {
        "uri": "Scenario.URI",
        "building": {
            "uri": "Building.URI",
            "Height": "Building.Height",
            "Roof": "Building.Roof",
            "AreaMean": "Building.AreaMean",
            "Load_live": "Building.Load.hasLiveTimeSeriesReference",
            "site": {
                "link": "CL.Building.Site",
                "template": {"uri": "Site.URI", "Height": "Site.Height"},
            },
        },
    },
}


def _payload(**missing):
    site = {"uri": "urn:s1", "Height": 12.0}
    building = {"uri": "urn:b1", "Height": 30.0, "Roof": "Flat", "AreaMean": 2.0,
                "Load_live": "load.stream", "site": [site]}
    for field in missing:
        (site if field.startswith("site_") else building).pop(field.removeprefix("site_"))
    return {"service_name": "Heat", "scenario_data": {"uri": "urn:scn", "building": [building]}}


def test_gate_and_validation_require_the_same_references():
    """Issue 1: a reference the gate requires is an error when missing in
    validation; one the gate exempts is a warning."""
    required, _ = extract_required_attributes_enhanced(CONTRACT)
    assert required["Building"] == ["Height", "Load", "Load.hasLiveTimeSeriesReference", "URI"]
    assert required["Site"] == ["URI"]
    assert {r.text for r in required_references(CONTRACT)} == {
        "Scenario.URI", "Building.URI", "Building.Height",
        "Building.Load.hasLiveTimeSeriesReference", "Site.URI"}

    for field, blocks in [("Height", True), ("Load_live", True),
                          ("Roof", False), ("AreaMean", False), ("site_Height", False)]:
        vr = validate_payload(_payload(**{field: None}), CONTRACT)
        assert vr.is_valid is not blocks, field
        assert (len(vr.errors) == 1) is blocks, (field, vr.errors)


def test_the_lists_hold_references_not_field_names():
    """Issue 2: Site.Height is optional, Building.Height is not, though both
    payload fields are called Height."""
    assert validate_payload(_payload(site_Height=None), CONTRACT).is_valid
    vr = validate_payload(_payload(Height=None), CONTRACT)
    assert not vr.is_valid
    assert vr.missing_fields == ["scenario_data.building[1].Height"]


def test_an_optional_attribute_exempts_its_nested_reference():
    contract = dict(CONTRACT, optional_attributes=["Building.Load"])
    assert validate_payload(_payload(Load_live=None), contract).is_valid
    required, nested = extract_required_attributes_enhanced(contract)
    assert "Load" not in required["Building"] and "Building" not in nested


@pytest.mark.parametrize("leaf, ref", [
    ("Building.Height", True),
    ("Building.Load.hasLiveTimeSeriesReference", True),
    ("building_v2.height", True),       # a local name may start lower-case (grammar)
    ("Acme.Industries", True),          # the shape; only the context makes it data
    ("CL.Building.Site", False),        # a link, never a reference
    ("v1.2", False),
    ("e.g. a sentence", False),
    ("Building.", False),
    ("Building", False),
    (4.2, False),
])
def test_one_reference_shape_for_every_reader(leaf, ref):
    """Issue 12: the converter, the validator and the clean step agree."""
    assert is_reference(leaf) is ref
    assert (parse_reference(leaf) is not None) is ref
    assert _is_reference(leaf) is ref
    if isinstance(leaf, str):
        assert _is_unresolved_placeholder(leaf, leaf) is ref


def test_links_have_exactly_three_parts():
    assert parse_link("CL.Building.Site") == ("Building", "Site")
    assert parse_link("CL.Building") is None
    assert parse_link("CL.A.B.C") is None
    assert parse_link("Building.Height") is None


def test_free_text_mentioning_uri_or_label_reaches_the_service():
    """Issue 9: the clean step decides by the template's reference, not by a
    substring."""
    contract = {"service_name": "S", "description": "Reads Building.URI",
                "scenario_data": {"note": "Join on Site.label, see docs",
                                  "uri": "Scenario.URI"}}
    raw = {"service_name": "S", "description": "Reads Building.URI",
           "scenario_data": {"note": "Join on Site.label, see docs", "uri": "urn:scn"}}
    assert clean_placeholder_values(raw, contract) == raw


def test_an_identity_field_of_a_scenario_subclass_is_the_scenario():
    """The converter asks the ontology which class is a Scenario instead of
    comparing the reference to the text "Scenario.URI"."""
    onto = Graph().parse(data="""
        @prefix d: <https://digicities.info/ontology#> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        d:Retrofit rdfs:subClassOf d:Scenario .
    """, format="turtle")
    ttl = """
        @prefix d: <https://digicities.info/ontology#> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        <urn:scn> a d:Scenario ; rdfs:label "Base" .
    """
    contract = {"service_name": "S", "scenario_data": {
        "uri": "Retrofit.URI", "name": "Scenario.label", "id": "Scenario.uri"}}
    data = convert_scenario(contract, ttl, ontology_graph=onto)["scenario_data"]
    assert data == {"uri": "urn:scn", "name": "Base", "id": "urn:scn"}


def test_the_bundled_demo_is_complete_and_sends_its_categories():
    """Under "required unless optional" the bundled energy-simulation demo must
    still validate. Its categories are written the older way (the node is typed
    with a category class under the attribute class), and ElectricallyHeated
    sits under both DHWSupply and HeatingSupply, so each field must read the
    node typed with its own attribute class."""
    from pathlib import Path

    import yaml
    from rdflib import URIRef
    from rdflib.namespace import RDF

    from backend.graphdb.queries.scenarios import materialize_scenario_graphs

    ws = Path(__file__).resolve().parents[1] / "demo_workspaces" / "energy-simulation"
    contract = yaml.safe_load((ws / "services" / "demo_energy_simulator.yaml").read_text(encoding="utf-8"))
    replica = Graph().parse(ws / "ingestion" / "output" / "energy_sim_buildings.ttl")
    onto = Graph().parse(ws / "ontology" / "extensions" / "energy_sim_extension.ttl")
    expected = {"energy_sim_baseline.ttl": ("GasHeated", "GasHeated"),
                "energy_sim_retrofit.ttl": ("AirHeated", "ElectricallyHeated")}
    for name, (heating, dhw) in expected.items():
        scn = Graph().parse(ws / "scenarios" / name)
        suri = next(scn.subjects(RDF.type, URIRef("https://digicities.info/ontology#Scenario")))
        ttl = materialize_scenario_graphs(scn, replica, suri, ontology_graph=onto)
        raw = convert_scenario(contract, ttl, clean=False, ontology_graph=onto)
        report = validate_payload(raw, contract)
        assert report.is_valid, (name, report.errors)
        (building,) = raw["scenario_data"]["location"][0]["buildings"]
        assert (building["HeatingSupply"], building["DHWSupply"]) == (heating, dhw), name
        assert building["SIA2024BuildingType"] == "MFH"


def test_a_class_listed_as_optional_may_have_no_instances():
    """A registration that serves several scenarios reads classes some of them
    lack (a storage case has no generators): listed as optional, the class's
    empty list is noted, not an error. An unlisted class's empty list still is."""
    contract = {"service_name": "Plant", "optional_attributes": ["EnergyGenerator"],
                "scenario_data": {
                    "generators": {"link": "CL.Scenario.EnergyGenerator",
                                   "template": {"uri": "EnergyGenerator.URI"}},
                    "storages": {"link": "CL.Scenario.EnergyStorage",
                                 "template": {"uri": "EnergyStorage.URI"}}}}
    vr = validate_payload({"scenario_data": {"generators": [], "storages": [{"uri": "s1"}]}},
                          contract)
    assert vr.is_valid and any("no EnergyGenerator in this scenario" in w for w in vr.warnings)
    vr = validate_payload({"scenario_data": {"generators": [{"uri": "g1"}], "storages": []}},
                          contract)
    assert not vr.is_valid and "no components found for link 'CL.Scenario.EnergyStorage'" in vr.errors[0]


def test_a_link_listed_as_optional_may_be_empty_on_a_record():
    """A record that names what it is linked to may be linked to nothing of a
    class (a flow from a technology type no hub builds): with that one link listed
    as optional, its empty list is noted, not an error. The class itself stays
    required everywhere else, and an unlisted link's empty list still is an error."""
    contract = {"service_name": "Hub",
                "optional_attributes": ["CL.Flow.Technology"],
                "scenario_data": {
                    "technologies": {"link": "CL.Scenario.Technology",
                                     "template": {"uri": "Technology.URI"}},
                    "flows": {"link": "CL.Scenario.Flow",
                              "template": {"uri": "Flow.URI",
                                           "technologyOfFlow": {
                                               "link": "CL.Flow.Technology",
                                               "template": {"uri": "Technology.URI"}},
                                           "demandOfFlow": {
                                               "link": "CL.Flow.Demand",
                                               "template": {"uri": "Demand.URI"}}}}}}
    flows = [{"uri": "f1", "technologyOfFlow": [{"uri": "t1"}], "demandOfFlow": [{"uri": "d1"}]},
             {"uri": "f2", "technologyOfFlow": [], "demandOfFlow": [{"uri": "d1"}]}]
    payload = {"scenario_data": {"technologies": [{"uri": "t1"}], "flows": flows}}
    vr = validate_payload(payload, contract)
    assert vr.is_valid and any("linked to no Technology" in w for w in vr.warnings)
    flows[1]["demandOfFlow"] = []
    vr = validate_payload(payload, contract)
    assert not vr.is_valid and "no components found for link 'CL.Flow.Demand'" in vr.errors[0]
    flows[1]["demandOfFlow"] = [{"uri": "d1"}]
    payload["scenario_data"]["technologies"] = []
    vr = validate_payload(payload, contract)
    assert not vr.is_valid and "CL.Scenario.Technology" in vr.errors[0]


# ── a field nothing reads is named, not dropped in silence ───────────────────
def _contract(block):
    return {"service_name": "S", "scenario_data": {"site": {"uri": "Site.URI", "units": block}}}


def test_a_field_beside_a_links_template_is_named():
    from backend.service_requirements.contract import unsent_fields

    faults = unsent_fields(_contract({
        "link": "CL.Site.Unit",
        "template": {"uri": "Unit.URI"},
        "capacity": "Unit.Capacity",                 # read by nothing
    }))
    assert len(faults) == 1
    assert "scenario_data.site.units.capacity" in faults[0] and "CL.Site.Unit" in faults[0]


def test_a_link_block_beside_a_template_is_nested_records_and_is_fine():
    from backend.service_requirements.contract import unsent_fields

    assert unsent_fields(_contract({
        "link": "CL.Site.Unit",
        "template": {"uri": "Unit.URI", "capacity": "Unit.Capacity"},
        "parts": {"link": "CL.Unit.Part", "template": {"uri": "Part.URI"}},
        "optional_attributes": ["Unit.Capacity"],
    })) == []


def test_it_is_found_however_deep_it_sits():
    from backend.service_requirements.contract import unsent_fields

    faults = unsent_fields(_contract({
        "link": "CL.Site.Unit",
        "template": {"uri": "Unit.URI",
                     "parts": {"link": "CL.Unit.Part", "template": {"uri": "Part.URI"},
                               "mass": {"ref": "Part.Mass", "unit": "KiloGM"}}},
    }))
    assert len(faults) == 1 and "parts.mass" in faults[0]


def test_payload_validation_reports_it_as_a_fault_of_the_registration():
    from backend.api_submission.validation import validate_payload

    template = _contract({"link": "CL.Site.Unit", "template": {"uri": "Unit.URI"},
                          "capacity": "Unit.Capacity"})
    payload = {"service_name": "S",
               "scenario_data": {"site": [{"uri": "x/Site/a", "units": [{"uri": "x/Unit/u"}]}]}}
    check = validate_payload(payload, template)
    assert not check.is_valid
    assert any(e.startswith("Registration:") and "capacity" in e for e in check.errors)
