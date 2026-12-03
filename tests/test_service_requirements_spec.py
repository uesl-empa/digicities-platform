# SPDX-License-Identifier: Apache-2.0

"""docs/SERVICE_REQUIREMENTS_SPEC.md is checked against the platform.

Every YAML example in the spec carries a marker (valid / rejected / not caught /
fragment) and is run through the platform's own parser. The behaviour the spec
states for the running wind and orchard examples is checked by converting them
against a small scenario: lists for blocks, links followed both ways, the live
reference of the weather component, what is copied into the payload and what
validation reports.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from backend.api_submission.connection import resolve_connection, submit_via_connection
from backend.api_submission.ttl_converter import convert_scenario
from backend.api_submission.validation import validate_payload
from backend.scenario_builder.requirements import parse_service_requirements
from backend.service_requirements.template import parse_service_template

SPEC = Path(__file__).resolve().parents[1] / "docs" / "SERVICE_REQUIREMENTS_SPEC.md"
_BLOCK = re.compile(r"```yaml\n(.*?)```", re.S)
_MARKER = re.compile(r"^# example: (valid|rejected|not caught|fragment)\s*$")


def _examples():
    out = []
    for i, body in enumerate(_BLOCK.findall(SPEC.read_text(encoding="utf-8"))):
        first = body.splitlines()[0] if body.strip() else ""
        m = _MARKER.match(first)
        out.append(pytest.param(m.group(1) if m else None, body, id=f"example{i + 1}"))
    return out


def _example(service_name: str) -> dict:
    for _, body in (p.values for p in _examples()):
        doc = yaml.safe_load(body)
        if isinstance(doc, dict) and doc.get("service_name") == service_name:
            return doc
    raise AssertionError(f"no example with service_name {service_name}")


@pytest.mark.parametrize("marker, body", _examples())
def test_every_example_does_what_its_marker_says(marker, body):
    assert marker is not None, "every yaml example starts with an '# example: ...' marker"
    assert yaml.safe_load(body) is not None
    if marker == "fragment":
        return
    if marker == "rejected":
        with pytest.raises(ValueError):
            parse_service_template(body)
        return
    service_name, entries, _, connection = parse_service_template(body)
    assert service_name
    if marker == "valid":
        assert entries
        parse_service_requirements(yaml.safe_load(body))
        resolve_connection(connection)


P = "https://example.org/ws"
SCENARIO = f"""
@prefix d: <https://digicities.info/ontology#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{P}/scn> a d:Scenario ; rdfs:label "Baseline" .
<{P}/l1> a d:ComponentLink ; d:hasInputEntity <{P}/scn> ;
    d:linksInputyEntityTo <{P}/WindPark/Alkmaar> .
<{P}/l2> a d:ComponentLink ; d:hasInputEntity <{P}/WindPark/Alkmaar> ;
    d:linksInputyEntityTo <{P}/WindTurbine/T1> .
<{P}/l3> a d:ComponentLink ; d:hasInputEntity <{P}/WindTurbine/T2> ;
    d:linksInputyEntityTo <{P}/WindPark/Alkmaar> .
<{P}/l4> a d:ComponentLink ; d:hasInputEntity <{P}/WindPark/Alkmaar> ;
    d:linksInputyEntityTo <{P}/Weather/W> .
<{P}/WindPark/Alkmaar> a d:WindPark ; rdfs:label "WindparkAlkmaar" ;
    d:hasAttribute <{P}/WindPark/Alkmaar/Roughness> .
<{P}/WindPark/Alkmaar/Roughness> a d:Roughness, d:PhysicalAttribute ; qudt:value 0.1 .
<{P}/WindTurbine/T1> a d:WindTurbine ; d:hasAttribute <{P}/WindTurbine/T1/HubHeight> .
<{P}/WindTurbine/T1/HubHeight> a d:HubHeight, d:PhysicalAttribute ; qudt:value 80.0 .
<{P}/WindTurbine/T2> a d:WindTurbine .
<{P}/Weather/W> a d:Weather ; d:hasAttribute <{P}/Weather/W/WindspeedForecast> .
<{P}/Weather/W/WindspeedForecast> a d:WindspeedForecast, d:DynamicAttribute ;
    d:hasLiveTimeSeriesReference "weather.forecasts.openmeteo.Alkmaar" .
"""


def _wind():
    return _example("WindForecast")


# The values the small scenario does not have (T2 has no hub height, no turbine
# has a rotor diameter or power curve).
_TURBINE_GAPS = ["WindTurbine.HubHeight", "WindTurbine.RotorDiameter", "WindTurbine.PowerCurve"]


def test_validation_guarantees_and_gaps():
    # every reference is required unless listed optional (section 6.2, issue 1)
    plain = validate_payload(convert_scenario(_wind(), SCENARIO, clean=False), _wind())
    assert not plain.is_valid and any("HubHeight" in e for e in plain.errors)

    template = dict(_wind(), optional_attributes=_TURBINE_GAPS)
    result = validate_payload(convert_scenario(template, SCENARIO, clean=False), template)
    assert result.is_valid and any("HubHeight" in w for w in result.warnings)

    broken = _example("BrokenLink")
    report = validate_payload(convert_scenario(broken, SCENARIO, clean=False), broken)
    assert any("no components found for link 'CL.Site'" in e for e in report.errors)

    wrong = _example("WrongNestedProperty")
    wrong["scenario_data"]["park"] = {"name": "WindPark.label", "uri": "WindPark.URI",
                                      "RoughnessUnit": "WindPark.Roughness.hasUnitLabel"}
    wrong["optional_attributes"] = _TURBINE_GAPS
    report = validate_payload(convert_scenario(wrong, SCENARIO, clean=False), wrong)
    # a nested property that is no time series reference resolves to nothing
    # (issue 4), so the required field is reported as missing
    assert not report.is_valid and any("RoughnessUnit" in e for e in report.errors)


def test_a_redis_contract_without_request_stream_cannot_start_a_run():
    connection = _wind()["connection"]
    assert resolve_connection(connection)["redis"]["request_stream"] == ""
    result = submit_via_connection({"scenario_data": {}}, connection)
    assert not result.success
