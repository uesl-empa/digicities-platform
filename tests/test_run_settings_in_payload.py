# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A payload carries the run settings a service needs to run the data.

The settings of a run (a start, a number of steps, a discount rate, a solver)
live in the workspace's service configuration profiles, never in a scenario, so
a payload used to carry none of them and a service outside the platform could
not run the data it was sent. Every profile is now sent in a top-level
``configuration`` list, its units under ``units.configuration``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("rdflib")

from backend.api_submission.run_settings import workspace_run_settings  # noqa: E402
from backend.api_submission.ttl_converter import convert_scenario, finish_payload  # noqa: E402

from tests.test_units_in_contract import TTL, template  # noqa: E402

SERVICES = """
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix unit: <http://qudt.org/vocab/unit/> .
@prefix s: <https://x.org/p/services/> .

s:svc a dici_onto:Service ; rdfs:label "my_service" ; dici_onto:hasConfiguration s:run .
s:run a dici_onto:ServiceConfiguration ; rdfs:label "run" ;
    dici_onto:configures s:svc ;
    dici_onto:hasConfigurationParameter s:run_start, s:run_steps, s:run_rate .
s:run_start a dici_onto:ConfigurationAttribute, dici_onto:SimpleValueAttribute, dici_onto:Start ;
    dici_onto:hasAttributeValue "2030-01-01T00:00" .
s:run_steps a dici_onto:ConfigurationAttribute, dici_onto:PhysicalAttribute, dici_onto:TimeSteps ;
    qudt:unit unit:NUM ; qudt:value 4 .
s:run_rate a dici_onto:ConfigurationAttribute, dici_onto:PhysicalAttribute, dici_onto:DiscountRate ;
    qudt:unit unit:UNITLESS ; qudt:value 0.05 .
"""

SCHEMA = """
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
dici_onto:Start rdfs:subClassOf dici_onto:ConfigurationAttribute .
dici_onto:TimeSteps rdfs:subClassOf dici_onto:ConfigurationAttribute .
dici_onto:DiscountRate rdfs:subClassOf dici_onto:ConfigurationAttribute .
"""


class Storage:
    """The two calls the reader makes of a workspace's storage."""

    def __init__(self, root: Path):
        self.root = root

    def glob(self, pattern):
        return [p.relative_to(self.root).as_posix() for p in self.root.glob(pattern)]

    def read_text(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")


def _settings(tmp_path, text=SERVICES):
    import rdflib
    (tmp_path / "services").mkdir()
    (tmp_path / "services" / "svc.ttl").write_text(text, encoding="utf-8")
    return workspace_run_settings(Storage(tmp_path), rdflib.Graph().parse(data=SCHEMA, format="turtle"))


def _payload(t, settings):
    return finish_payload(convert_scenario(t, TTL, clean=False), t, settings)


def test_the_run_settings_are_sent_with_their_units(tmp_path):
    p = _payload(template(CapMax="EnergyConverter.CapMax"), _settings(tmp_path))
    assert p["configuration"] == [{
        "profile": "run", "service": "my_service", "applies_to": [],
        "settings": {"Start": "2030-01-01T00:00", "TimeSteps": 4, "DiscountRate": 0.05}}]
    assert p["units"]["configuration"] == [{"settings": {"TimeSteps": "NUM", "DiscountRate": "UNITLESS"}}]
    assert p["scenario_data"]["boilers"][0]["CapMax"] == 0.1      # the data is unchanged


def test_a_registration_can_say_it_wants_no_run_settings(tmp_path):
    t = {**template(CapMax="EnergyConverter.CapMax"), "configuration_in_payload": False}
    assert "configuration" not in _payload(t, _settings(tmp_path))


def test_a_workspace_with_no_settings_sends_none(tmp_path):
    p = _payload(template(CapMax="EnergyConverter.CapMax"), _settings(tmp_path, text=""))
    assert "configuration" not in p
    assert "configuration" not in p.get("units", {})


def test_a_service_file_that_does_not_parse_is_said(tmp_path):
    (tmp_path / "services").mkdir()
    (tmp_path / "services" / "bad.ttl").write_text("this is not turtle", encoding="utf-8")
    skipped = []
    assert workspace_run_settings(Storage(tmp_path), skipped=skipped) == ([], [])
    assert skipped and skipped[0]["file"] == "services/bad.ttl"


def test_a_setting_is_sent_under_the_key_its_source_gives_it(tmp_path):
    # `Year` is a core value, so its class is `YearSetting`; the tool reads `Year`.
    text = SERVICES.replace("s:run_start, s:run_steps, s:run_rate", "s:run_year").replace(
        "s:run_start a", "s:run_year a dici_onto:ConfigurationAttribute, dici_onto:SimpleValueAttribute, "
        "dici_onto:YearSetting ;\n    rdfs:label \"Year\" ; dici_onto:hasAttributeValue 2030 .\ns:run_start a")
    p = _payload(template(CapMax="EnergyConverter.CapMax"), _settings(tmp_path, text=text))
    assert p["configuration"][0]["settings"] == {"Year": 2030}
