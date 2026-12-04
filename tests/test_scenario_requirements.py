# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""What a service registration requires of the instances in a scenario.

The scenario builder reads a registration and works out, per class, which
attributes an instance must hold to be complete. The rules:

- Every attribute a block reads is required. A series reference is required
  in two forms: the attribute, and its dotted path.
- An attribute listed under ``optional_attributes`` stays in the payload but
  is not required: an instance without it is kept, not dropped.
- An attribute listed under ``derived_attributes`` is computed at convert
  time, so no stored instance holds it and it is not required either.
- A flow's two ends (``hasSource`` / ``hasDestination``) are links, never
  required attributes.
"""
from __future__ import annotations

import copy

import pytest

from backend.scenario_builder.emitter import get_filtered_components_for_ttl
from backend.scenario_builder.requirements import (
    drop_optional_requirements,
    extract_all_required_component_types,
    extract_component_links,
    extract_required_attributes_enhanced,
    parse_service_requirements,
)
from backend.service_requirements.contract import parse_reference, required_references

# Link-rooted registration: a CL.Scenario root with template-nested children.
DEMO = {
    "service_name": "demo_energy_simulator",
    "connection": {"transport": "http", "url": "http://x", "method": "POST"},
    "scenario_data": {
        "uri": "Scenario.URI",
        "name": "Scenario.label",
        "location": {
            "link": "CL.Scenario.Location",
            "template": {
                "uri": "Location.URI",
                "weather_data": "Location.WeatherEPW",
                "buildings": {
                    "link": "CL.Location.Building",
                    "template": {
                        "uri": "Building.URI",
                        "SIA2024BuildingType": "Building.SIA2024BuildingType",
                        "GroundFloorArea": "Building.GroundFloorArea",
                    },
                },
            },
        },
    },
}

# A series reference (dotted) inside a sibling-style child block.
WIND = {
    "service_name": "wind_forecaster",
    "scenario_data": {
        "site": {
            "name": "GlobalWindAtlasSite.label",
            "turbines": {
                "link": "CL.GlobalWindAtlasSite.WindTurbine",
                "template": {
                    "rated_power": "WindTurbine.RatedPower",
                    "history": "WindTurbine.Power.hasHistoricTimeSeriesReference",
                },
            },
        },
    },
}

# A list-style block: two plain attributes and one series.
ROADS = {
    "service_name": "TrafficForecast",
    "scenario_data": {
        "roadSegment": [{
            "Length": "RoadSegment.Length",
            "Capacity": "RoadSegment.Capacity",
            "HistoricVehicleCount":
                "RoadSegment.HistoricVehicleCount.hasHistoricTimeSeriesReference",
        }],
    },
}

# The same kind of block written as a mapping under an implicit root.
ROADS_AS_MAPPING = {
    "service_name": "Traffic",
    "scenario_data": {
        "uri": "Scenario.URI",
        "roadSegment": {
            "uri": "RoadSegment.URI",
            "Length": "RoadSegment.Length",
            "VehicleCount": "RoadSegment.VehicleCount.hasHistoricTimeSeriesReference",
        },
    },
}

ORCHARD = {
    "service_name": "Orchard",
    "scenario_data": {"tree": {
        "uri": "Tree.URI", "Variety": "Tree.Variety", "WeightMean": "Tree.WeightMean"}},
    "derived_attributes": ["Tree.WeightMean"],
}

FLOWS = {"scenario_data": {"flows": {"link": "CL.Junction.EnergyCarrierFlow", "template": {
    "uri": "EnergyCarrierFlow.URI", "source": "EnergyCarrierFlow.hasSource",
    "destination": "EnergyCarrierFlow.hasDestination", "efficiency": "EnergyCarrierFlow.FlowOutEff"}}}}

ALL_OF_A_ROAD = ["Capacity", "HistoricVehicleCount",
                 "HistoricVehicleCount.hasHistoricTimeSeriesReference", "Length"]
SERIES_OF_A_ROAD = {"RoadSegment": {"HistoricVehicleCount": ["hasHistoricTimeSeriesReference"]}}


def _roads(*optional, **more_blocks):
    doc = copy.deepcopy(ROADS)
    doc["scenario_data"].update(more_blocks)
    doc["optional_attributes"] = list(optional)
    return doc


# Each row: the registration, what each class must hold (a list is compared in
# order, a set as a set, None means the class has no requirement at all), and
# the series paths per class (None: not looked at).
@pytest.mark.parametrize("registration, required, nested", [
    pytest.param(DEMO, {"Building": {"URI", "SIA2024BuildingType", "GroundFloorArea"},
                        "Location": {"URI", "WeatherEPW"}}, {},
                 id="every attribute a block reads is required"),
    pytest.param(WIND, {"WindTurbine": {"RatedPower", "Power", "Power.hasHistoricTimeSeriesReference"}},
                 {"WindTurbine": {"Power": ["hasHistoricTimeSeriesReference"]}},
                 id="a series is required as the attribute and as its path"),
    pytest.param(ROADS, {"RoadSegment": ALL_OF_A_ROAD}, SERIES_OF_A_ROAD,
                 id="without optional attributes everything is required"),
    pytest.param(ROADS_AS_MAPPING,
                 {"RoadSegment": ["Length", "URI", "VehicleCount",
                                  "VehicleCount.hasHistoricTimeSeriesReference"]},
                 {"RoadSegment": {"VehicleCount": ["hasHistoricTimeSeriesReference"]}},
                 id="without optional attributes everything in a mapping block is required"),
    pytest.param(_roads("RoadSegment.Capacity"),
                 {"RoadSegment": ["HistoricVehicleCount",
                                  "HistoricVehicleCount.hasHistoricTimeSeriesReference", "Length"]}, None,
                 id="an optional plain attribute is not required"),
    pytest.param(_roads("RoadSegment.HistoricVehicleCount"), {"RoadSegment": ["Capacity", "Length"]}, {},
                 id="an optional series drops its path too"),
    pytest.param(dict(ROADS_AS_MAPPING, optional_attributes=["RoadSegment.VehicleCount"]),
                 {"RoadSegment": ["Length", "URI"]}, {},
                 id="an optional series in a mapping block drops its path too"),
    pytest.param(_roads("RoadSegment.Length", "RoadSegment.Capacity", "RoadSegment.HistoricVehicleCount"),
                 {"RoadSegment": None}, None,
                 id="a class with nothing left required is not listed"),
    pytest.param(_roads("RoadSegment.Length", roadNetwork=[{"Length": "RoadNetwork.Length"}]),
                 {"RoadSegment": ["Capacity", "HistoricVehicleCount",
                                  "HistoricVehicleCount.hasHistoricTimeSeriesReference"],
                  "RoadNetwork": ["Length"]}, None,
                 id="another class's attribute of the same name stays required"),
    pytest.param(_roads("RoadSegment.Nonexistent"), {"RoadSegment": ALL_OF_A_ROAD}, None,
                 id="an optional attribute the registration does not read changes nothing"),
    pytest.param(_roads("RoadSegment", "", "."), {"RoadSegment": ALL_OF_A_ROAD}, None,
                 id="a malformed optional entry is ignored"),
    pytest.param(ORCHARD, {"Tree": ["URI", "Variety"]}, None,
                 id="a derived attribute is not required"),
    pytest.param(FLOWS, {"EnergyCarrierFlow": ["FlowOutEff", "URI"]}, None,
                 id="a flow's ends are not required attributes"),
])
def test_what_a_registration_requires_of_each_class(registration, required, nested):
    got, got_nested = extract_required_attributes_enhanced(copy.deepcopy(registration))
    for cls, want in required.items():
        if want is None:
            assert cls not in got
        elif isinstance(want, set):
            assert set(got[cls]) == want
        else:
            assert got[cls] == want
    if nested is not None:
        assert got_nested == nested


def test_optional_entries_that_match_nothing_leave_caller_built_requirements_alone():
    """The same rule applied to requirement sets a caller built itself: an entry
    for an unknown class, a bare class name, or an unknown attribute removes nothing."""
    req = {"A": ["x", "y"]}
    drop_optional_requirements({"optional_attributes": ["B.x", "A", "A.z"]}, req)
    assert req == {"A": ["x", "y"]}


def test_an_instance_missing_only_an_optional_value_stays_in_the_scenario():
    registration = dict(ROADS_AS_MAPPING, optional_attributes=["RoadSegment.VehicleCount"])
    required, _ = extract_required_attributes_enhanced(registration)
    components = [{"uri": "u1", "type": "RoadSegment",
                   "attributes": {"URI": {"value": "u1"}, "Length": {"value": 1}},
                   "nested_properties": {}}]
    assert [c["uri"] for c in get_filtered_components_for_ttl(components, required)] == ["u1"]


def test_a_flow_end_is_read_as_a_link_not_an_attribute():
    ref = parse_reference("EnergyCarrierFlow.hasSource")
    assert ref.flow_end == "hassource" and ref.attribute is None and ref.attribute_ref is None
    assert parse_reference("EnergyCarrierFlow.FlowOutEff").flow_end is None
    texts = {r.text for r in required_references(FLOWS)}
    assert texts == {"EnergyCarrierFlow.URI", "EnergyCarrierFlow.FlowOutEff"}


def test_component_links_are_found_at_any_depth():
    assert extract_component_links(DEMO) == ["CL.Location.Building", "CL.Scenario.Location"]


def test_the_required_component_types_leave_out_the_scenario():
    types = extract_all_required_component_types(DEMO)
    assert "Scenario" not in types
    assert {"Location", "Building"} <= set(types)


def test_the_parsed_requirements_carry_the_service_its_links_and_its_classes():
    out = parse_service_requirements(DEMO)
    assert out["service_name"] == "demo_energy_simulator"
    assert out["component_links"] == ["CL.Location.Building", "CL.Scenario.Location"]
    assert "Building" in out["requirements_by_class"]
    assert out["nested_requirements"] == {}
