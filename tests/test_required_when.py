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


def test_a_rule_naming_a_class_the_registration_does_not_list_is_reported():
    contract = copy.deepcopy(CONTRACT)
    contract["required_when"]["Shipment.SignedReceipt"] = {"destination": "Kiosk"}
    v = validate_payload(PAYLOAD, contract)
    assert any("lists no Kiosk" in e for e in v.errors), v.errors


def test_a_rule_with_an_unknown_end_is_reported():
    contract = copy.deepcopy(CONTRACT)
    contract["required_when"]["Shipment.SignedReceipt"] = {"via": "Shop"}
    v = validate_payload(PAYLOAD, contract)
    assert any("'via'" in e for e in v.errors), v.errors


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
