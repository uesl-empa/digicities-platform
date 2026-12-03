# SPDX-License-Identifier: Apache-2.0

"""The payload carries the unit of every value the data states one for.

The values keep the tool's own shape and stay plain numbers and strings; a
top-level ``units`` block of the same shape gives each one's unit (a QUDT code;
for a cost what it is per and its currency). What the service does with them is
up to the service. A field that names its unit is sent in it, and the block says
so. ``units_in_payload: false`` leaves the block out.
"""
from __future__ import annotations

import json

import pytest
import yaml

pytest.importorskip("rdflib")

from backend.api_submission.ttl_converter import (  # noqa: E402
    convert_scenario, finish_payload, split_units,
)
from backend.api_submission.validation import validate_payload  # noqa: E402

from tests.test_units_in_contract import TTL, template  # noqa: E402

SERIES = "EnergyCarrierFlow.Demand.hasHistoricTimeSeriesReference"


def payload(t):
    return convert_scenario(t, TTL)


def test_a_tools_own_units_key_is_never_overwritten():
    t = template(CapMax="EnergyConverter.CapMax")
    t["units"] = "SI"
    assert payload(t)["units"] == "SI"


def test_validation_reads_the_raw_payload_as_before_and_the_api_path_gives_the_same_payload():
    t = template(CapMax="EnergyConverter.CapMax", Demand=SERIES)
    raw = convert_scenario(t, TTL, clean=False)
    assert validate_payload(raw, t).is_valid
    assert finish_payload(raw, t) == payload(t)
    # The raw output dumps as plain JSON and YAML (the Convert tab shows it).
    assert json.loads(json.dumps(raw))["scenario_data"]["boilers"][0]["CapMax"] == 0.1
    assert "CapMax: 0.1" in yaml.dump(raw) and "resources/gas_demand.csv" in yaml.dump(raw)
    assert yaml.safe_dump(json.loads(json.dumps(raw)))


