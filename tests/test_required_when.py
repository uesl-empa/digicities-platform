# SPDX-License-Identifier: Apache-2.0
"""A value required only of the records with a given class at one end.

One list of shipments: those into a shop need a signed receipt, those out of
the depot need a dispatch time, none needs both. ``required_when`` says so; the
payload check then refuses a shipment into a shop with no receipt, and asks
nothing of the others. Invented data, no study folder. Deterministic.
"""
from __future__ import annotations

import copy

from backend.api_submission.validation import validate_payload
from backend.service_requirements.contract import exempt_references, payload_template

P = "https://p/"

CONTRACT = {
    "service_name": "shipments",
    "scenario_data": {
        "shops": {"link": "CL.Scenario.Shop", "template": {"uri": "Shop.URI"}},
        "depots": {"link": "CL.Scenario.Depot", "template": {"uri": "Depot.URI"}},
        "shipments": {"link": "CL.Scenario.Shipment", "template": {
            "uri": "Shipment.URI",
            "source": "Shipment.hasSource",
            "destination": "Shipment.hasDestination",
            "Receipt": "Shipment.SignedReceipt",
            "Dispatched": "Shipment.DispatchTime"}},
    },
    "required_when": {
        "Shipment.SignedReceipt": {"destination": "Shop"},
        "Shipment.DispatchTime": {"source": "Depot"},
    },
}

PAYLOAD = {
    "service_name": "shipments",
    "scenario_data": {
        "shops": [{"uri": P + "Shop/s1"}],
        "depots": [{"uri": P + "Depot/d1"}],
        "shipments": [
            {"uri": P + "Shipment/a", "source": [P + "Depot/d1"], "destination": [P + "Hub/h"],
             "Receipt": None, "Dispatched": "07:00"},
            {"uri": P + "Shipment/b", "source": [P + "Hub/h"], "destination": [P + "Shop/s1"],
             "Receipt": "yes", "Dispatched": None},
        ],
    },
}


def test_each_record_holds_what_its_ends_ask_for():
    v = validate_payload(PAYLOAD, CONTRACT)
    assert v.is_valid, v.errors
    assert not v.warnings            # what does not apply to a shipment is not asked of it


def test_a_record_lacking_what_its_end_asks_for_is_refused():
    payload = copy.deepcopy(PAYLOAD)
    payload["scenario_data"]["shipments"][1]["Receipt"] = None
    v = validate_payload(payload, CONTRACT)
    assert not v.is_valid
    assert len(v.errors) == 1
    assert "shipments[2].Receipt" in v.errors[0] and "destination is a Shop" in v.errors[0]


def test_the_rule_never_reaches_the_payload():
    assert "required_when" not in payload_template(CONTRACT)


def test_a_rule_naming_a_class_the_registration_does_not_list_is_reported():
    contract = copy.deepcopy(CONTRACT)
    contract["required_when"]["Shipment.SignedReceipt"] = {"destination": "Kiosk"}
    v = validate_payload(PAYLOAD, contract)
    assert any("lists no Kiosk" in e for e in v.errors), v.errors


def test_a_rule_on_a_block_without_that_end_is_reported():
    contract = copy.deepcopy(CONTRACT)
    del contract["scenario_data"]["shipments"]["template"]["destination"]
    v = validate_payload(PAYLOAD, contract)
    assert any("does not ask for the destination" in e for e in v.errors), v.errors


def test_a_rule_with_an_unknown_end_is_reported():
    contract = copy.deepcopy(CONTRACT)
    contract["required_when"]["Shipment.SignedReceipt"] = {"via": "Shop"}
    v = validate_payload(PAYLOAD, contract)
    assert any("'via'" in e for e in v.errors), v.errors


def test_the_scenario_builder_keeps_records_the_rule_does_not_cover():
    """The completeness gate reads the plain rule only: a value some records
    need is not required of all, so no record is dropped for lacking it."""
    assert {"Shipment.SignedReceipt", "Shipment.DispatchTime"} <= exempt_references(CONTRACT)


def test_a_contract_without_rules_is_read_as_before():
    contract = copy.deepcopy(CONTRACT)
    del contract["required_when"]
    v = validate_payload(PAYLOAD, contract)
    assert len(v.errors) == 2         # every value required of every record, as today


def test_a_field_listed_optional_is_not_pulled_under_its_attribute_rule():
    """`Shipment.DispatchTime` is required out of a depot; its series field,
    listed optional by its own reference, is not."""
    contract = copy.deepcopy(CONTRACT)
    contract["scenario_data"]["shipments"]["template"]["DispatchedSeries"] = \
        "Shipment.DispatchTime.hasHistoricTimeSeriesReference"
    contract["optional_attributes"] = ["Shipment.DispatchTime.hasHistoricTimeSeriesReference"]
    payload = copy.deepcopy(PAYLOAD)
    for s in payload["scenario_data"]["shipments"]:
        s["DispatchedSeries"] = None
    v = validate_payload(payload, contract)
    assert v.is_valid, v.errors


def test_a_rule_on_a_value_is_met_by_either_of_its_forms():
    """`Shipment.DispatchTime` out of a depot: given as a time or as a series,
    either one meets the rule; neither is refused."""
    contract = copy.deepcopy(CONTRACT)
    contract["scenario_data"]["shipments"]["template"]["DispatchedSeries"] = \
        "Shipment.DispatchTime.hasHistoricTimeSeriesReference"
    payload = copy.deepcopy(PAYLOAD)
    a = payload["scenario_data"]["shipments"][0]
    a["Dispatched"], a["DispatchedSeries"] = None, "resources/dispatch.csv"
    payload["scenario_data"]["shipments"][1]["DispatchedSeries"] = None
    assert validate_payload(payload, contract).is_valid
    a["DispatchedSeries"] = None
    v = validate_payload(payload, contract)
    assert len(v.errors) == 2 and all("shipments[1]" in e for e in v.errors), v.errors
