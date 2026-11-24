# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Tests for ``backend.api_submission.ttl_converter.convert_scenario``.

The whole submission pipeline flows through this converter: it walks a
scenario's ComponentLink graph and applies a service template's attribute →
ontology-term mapping to produce the payload a service receives.

The fixtures are built with the platform's own machinery so the conventions
are the real ones, not hand-approximations:

* the service template comes from ``backend.service_requirements``
  (``entries_from_type_tree`` + ``build_service_template``) — the CL.X.Y link
  patterns and ``<Type>.<attr>`` references the shipped templates use;
* the scenario TTL comes from ``backend.scenario_builder.emitter`` driven by a
  ``ScenarioDraft`` — the same graph shape the Scenario Builder publishes
  (``has<Type><attr>Attribute`` predicates, ComponentLink nodes, dual-typed
  attribute instances).
"""
from __future__ import annotations

import pytest

pytest.importorskip("rdflib")
pytest.importorskip("yaml")

from backend.api_submission.ttl_converter import convert_scenario  # noqa: E402
from backend.scenario_builder import emitter  # noqa: E402
from backend.scenario_builder.draft import ScenarioDraft  # noqa: E402
from backend.service_requirements import (  # noqa: E402
    build_service_template,
    entries_from_type_tree,
)

WS = "convert_ws"
BLD_URI = f"https://digicities.info/proj/{WS}/Building/B1"
HP_URI = f"https://digicities.info/proj/{WS}/HeatPump/HP1"
HP2_URI = f"https://digicities.info/proj/{WS}/HeatPump/HP_unlinked"


def _template() -> dict:
    """A real generated template: Building root (floorArea + extras) with a
    HeatPump child (cop) hanging off a CL.Building.HeatPump link."""
    entries = entries_from_type_tree([
        ("Building", None, ["floorArea", "heatingSupply", "commissioningDate",
                            "manufacturer", "height"]),
        ("HeatPump", "Building", ["cop"]),
    ])
    return build_service_template(
        "demo_service", entries,
        description="test description",
        connection={"url": "http://svc:9000/run", "transport": "http"},
    )


def _building() -> dict:
    return {
        "uri": BLD_URI,
        "type": "Building",
        "label": "Building One",
        "source": "ttl_use_case",
        "workspace_id": WS,
        "attributes": {
            "floorArea": {"value": 420.5, "unit": "m",
                          "attribute_type": "PhysicalAttribute"},
            "manufacturer": {"value": "ACME", "unit": "text",
                             "attribute_type": "PhysicalAttribute"},
            "heatingSupply": {"value": "ElectricallyHeated",
                              "category_value": "ElectricallyHeated",
                              "unit": "category",
                              "attribute_type": "CategoricalAttribute"},
            "commissioningDate": {"value": "2019-06",
                                  "temporal_value": "2019-06",
                                  "temporal_precision": "YearMonth",
                                  "unit": "temporal",
                                  "attribute_type": "EventAttribute"},
            # note: no "height" attribute — the template asks for it anyway
        },
    }


def _heat_pump(uri: str = HP_URI, label: str = "Heat Pump One") -> dict:
    return {
        "uri": uri,
        "type": "HeatPump",
        "label": label,
        "source": "ttl_use_case",
        "workspace_id": WS,
        "attributes": {
            "cop": {"value": 3.5, "unit": "dimensionless",
                    "attribute_type": "PhysicalAttribute"},
        },
    }


# The emitter only writes attributes named here — the Scenario Builder's
# "required attributes" contract — so list everything the template reads.
REQUIRED = {
    "Building": ["floorArea", "manufacturer", "heatingSupply",
                 "commissioningDate"],
    "HeatPump": ["cop"],
}


def _scenario_ttl(extra_components=(), extra_links=()) -> str:
    required = REQUIRED
    draft = ScenarioDraft(
        scenario_name="Convert Scenario",
        workspace_id=WS,
        workspace_name="Convert Workspace",
        service_name="demo_service",
        ttl_specificity="High",
        required_attributes=required,
        components=[_building(), _heat_pump(), *extra_components],
        links=[
            {"source": "scenario", "target": BLD_URI,
             "link_type": "scenario_automatic"},
            {"source": BLD_URI, "target": HP_URI, "link_type": "contains"},
            *extra_links,
        ],
    )
    return emitter.generate_full_ttl(draft)


@pytest.fixture(scope="module")
def payload():
    return convert_scenario(_template(), _scenario_ttl())


# ── header fields ────────────────────────────────────────────────────────────
def test_service_name_and_description_pass_through(payload):
    assert payload["service_name"] == "demo_service"
    assert payload["description"] == "test description"


def test_connection_block_is_stripped_from_payload(payload):
    """'connection' is registration metadata, never part of the payload."""
    assert "connection" not in payload


def test_scenario_uri_and_label_resolve(payload):
    sd = payload["scenario_data"]
    assert sd["uri"] == f"https://digicities.info/proj/{WS}/Convert_Scenario"
    assert sd["label"] == "Convert Scenario"


# ── root component resolution ────────────────────────────────────────────────
def test_root_component_resolves_as_array_with_uri_name(payload):
    buildings = payload["scenario_data"]["building"]
    assert isinstance(buildings, list) and len(buildings) == 1
    assert buildings[0]["uri"] == BLD_URI
    assert buildings[0]["name"] == "Building One"


def test_scalar_attribute_resolves_to_typed_python_value(payload):
    b = payload["scenario_data"]["building"][0]
    assert b["floorArea"] == 420.5  # xsd:decimal → float
    assert b["manufacturer"] == "ACME"  # string literal stays str


def test_categorical_attribute_resolves_to_category_value(payload):
    """The category class (not the attribute's own kind class) is the value."""
    b = payload["scenario_data"]["building"][0]
    assert b["heatingSupply"] == "ElectricallyHeated"


def test_event_attribute_is_sent_in_its_precision(payload):
    """A month the graph holds (`2019-06`) is sent as that month, not cut to
    `01-01-2019`."""
    b = payload["scenario_data"]["building"][0]
    assert b["commissioningDate"] == "2019-06"


def test_missing_attribute_is_omitted(payload):
    """The template asks for Building.height; the instance has no height
    attribute, so the key is dropped rather than emitted as null."""
    assert "height" not in payload["scenario_data"]["building"][0]


# ── CL.Parent.Child link walking ─────────────────────────────────────────────
def test_child_link_resolves_linked_component(payload):
    hps = payload["scenario_data"]["building"][0]["heatPump"]
    assert isinstance(hps, list) and len(hps) == 1
    assert hps[0]["uri"] == HP_URI
    assert hps[0]["cop"] == 3.5


def test_unlinked_component_of_right_type_is_excluded():
    """A second HeatPump instance with no ComponentLink to the Building must
    not appear in the CL.Building.HeatPump results."""
    ttl = _scenario_ttl(extra_components=[_heat_pump(HP2_URI, "Unlinked HP")])
    result = convert_scenario(_template(), ttl)
    hps = result["scenario_data"]["building"][0]["heatPump"]
    assert [hp["uri"] for hp in hps] == [HP_URI]


def test_reverse_direction_link_also_resolves():
    """Link direction is symmetric: HeatPump→Building resolves the same as
    Building→HeatPump."""
    draft = ScenarioDraft(
        scenario_name="Convert Scenario", workspace_id=WS,
        workspace_name="Convert Workspace",
        required_attributes=REQUIRED,
        components=[_building(), _heat_pump()],
        links=[
            {"source": "scenario", "target": BLD_URI,
             "link_type": "scenario_automatic"},
            {"source": HP_URI, "target": BLD_URI, "link_type": "serves"},
        ],
    )
    result = convert_scenario(_template(), emitter.generate_full_ttl(draft))
    hps = result["scenario_data"]["building"][0]["heatPump"]
    assert [hp["uri"] for hp in hps] == [HP_URI]


# ── cleaning and error behavior ──────────────────────────────────────────────
def test_cleaning_drops_every_unresolved_template_reference():
    """Pin the cleaner's contract: the raw payload keeps unresolved references
    (validation reports them), the cleaned one drops them all — the
    ``.URI``/``.label`` placeholders AND plain ``<Type>.<attr>`` references
    that found no component, which used to reach services as literal strings."""
    template = _template()
    template["scenario_data"]["ghost"] = {"uri": "Ghost.URI",
                                          "power": "Ghost.power"}
    ttl = _scenario_ttl()

    raw = convert_scenario(template, ttl, clean=False)
    assert raw["scenario_data"]["ghost"] == {"uri": "Ghost.URI",
                                             "power": "Ghost.power"}

    cleaned = convert_scenario(template, ttl)
    assert "ghost" not in cleaned["scenario_data"]
    # Resolved data next to it is untouched.
    assert cleaned["scenario_data"]["building"][0]["manufacturer"] == "ACME"


def test_cleaner_with_template_only_drops_the_reference_at_its_position():
    from backend.api_submission.ttl_converter import clean_placeholder_values

    template = {
        "service_name": "svc",
        "scenario_data": {"machine": {
            "link": "CL.Scenario.Machine",
            "template": {"uri": "Machine.URI", "height": "Machine.Height",
                         "maker": "Machine.Manufacturer"},
            "part": {"link": "CL.Machine.Part",
                     "template": {"size": "Part.Size"}},
        }},
    }
    raw = {"service_name": "svc", "scenario_data": {"machine": [
        {"uri": "urn:m1", "height": "Machine.Height",      # unresolved
         "maker": "Acme.Industries",                        # real data, dotted
         "part": [{"size": "Part.Size"}, {"size": 3.0}]},
    ]}}
    cleaned = clean_placeholder_values(raw, template)
    (m,) = cleaned["scenario_data"]["machine"]
    assert "height" not in m
    assert m["maker"] == "Acme.Industries"
    assert m["part"] == [{"size": 3.0}]


def test_cleaner_needs_the_template():
    from backend.api_submission.ttl_converter import clean_placeholder_values

    # Without the template nothing tells a reference from data.
    with pytest.raises(TypeError):
        clean_placeholder_values({"a": "Machine.Height"})


def test_cleaner_keeps_free_text_that_mentions_uri_or_label():
    from backend.api_submission.ttl_converter import clean_placeholder_values

    template = {"service_name": "svc", "scenario_data": {
        "note": "See Building.URI and the Site.label column",
        "machine": {"link": "CL.Scenario.Machine",
                    "template": {"uri": "Machine.URI", "comment": "Machine.Comment"}}}}
    raw = {"service_name": "svc", "scenario_data": {
        "note": "See Building.URI and the Site.label column",
        "machine": [{"uri": "urn:m1", "comment": "copied from old.URI field"},
                    {"uri": "Machine.URI"}]}}
    cleaned = clean_placeholder_values(raw, template)
    assert cleaned["scenario_data"]["note"] == "See Building.URI and the Site.label column"
    # the unresolved Machine.URI is removed; free text with ".URI" stays
    assert cleaned["scenario_data"]["machine"] == [
        {"uri": "urn:m1", "comment": "copied from old.URI field"}]


def test_no_scenario_in_ttl_raises():
    ttl = """
    @prefix dici_onto: <https://digicities.info/ontology#> .
    <urn:b1> a dici_onto:Building .
    """
    with pytest.raises(ValueError, match="No scenario found"):
        convert_scenario(_template(), ttl)


# ── generic hasAttribute must not borrow another attribute's value ───────────
_GP = "https://x.org/p"
_GENERIC_TTL = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
<urn:s> a dici_onto:Scenario .
<urn:cl1> a dici_onto:ComponentLink ; dici_onto:hasInputEntity <urn:s> ;
    dici_onto:linksInputyEntityTo <{_GP}/Machine/M1> .
<urn:cl2> a dici_onto:ComponentLink ; dici_onto:hasInputEntity <urn:s> ;
    dici_onto:linksInputyEntityTo <{_GP}/Machine/M2> .
<{_GP}/Machine/M1> a dici_onto:Machine ;
    dici_onto:hasAttribute <{_GP}/Machine/M1/PerformanceCurve>, <{_GP}/Machine/M1/RatedPower> .
<{_GP}/Machine/M1/PerformanceCurve> a dici_onto:PerformanceCurve, dici_onto:CurveAttribute ;
    dici_onto:hasDataPoints "[[3.0, 0.0], [4.0, 5.0]]" .
<{_GP}/Machine/M1/RatedPower> a dici_onto:RatedPower, dici_onto:PhysicalAttribute ;
    qudt:value "5.0"^^xsd:decimal .
<{_GP}/Machine/M2> a dici_onto:Machine ;
    dici_onto:hasAttribute <{_GP}/Machine/M2/Height> .
<{_GP}/Machine/M2/Height> qudt:value "7.0"^^xsd:decimal .
"""

_GENERIC_TEMPLATE = {"service_name": "svc", "scenario_data": {"machine": {
    "uri": "Machine.URI",
    "power": "Machine.RatedPower",
    "height": "Machine.Height",
    "height_ref": "Machine.Height.hasHistoricTimeSeriesReference",
}}}


def test_generic_has_attribute_only_returns_the_named_attribute():
    """M1 links two attributes through the generic hasAttribute and has no
    Height. Height must come back missing, never as the curve or the power
    that happen to be linked first."""
    raw = convert_scenario(_GENERIC_TEMPLATE, _GENERIC_TTL, clean=False)
    by_uri = {m["uri"]: m for m in raw["scenario_data"]["machine"]}
    m1 = by_uri[f"{_GP}/Machine/M1"]
    assert m1["power"] == 5.0
    assert "height" not in m1 and "height_ref" not in m1


def test_untyped_attribute_node_is_not_guessed_from_its_uri_path():
    """M2's Height node has no rdf:type, so nothing says it IS a Height. Its
    IRI ends in /Height, which the converter used to take as the answer; the
    value now stays unresolved instead of being read off the IRI."""
    raw = convert_scenario(_GENERIC_TEMPLATE, _GENERIC_TTL, clean=False)
    m2 = {m["uri"]: m for m in raw["scenario_data"]["machine"]}[f"{_GP}/Machine/M2"]
    assert m2.get("height") in (None, "Machine.Height") and "power" not in m2


def test_typed_attribute_resolves_by_class_not_by_predicate_name():
    """The attribute is found because its node IS a Height (subclass of the
    named class included), reached through an attribute edge whose name says
    nothing (a typed predicate the old code would have had to spell)."""
    ttl = _GENERIC_TTL.replace(
        f"<{_GP}/Machine/M2/Height> qudt:value",
        f"<{_GP}/Machine/M2/Height> a dici_onto:TowerHeight, dici_onto:PhysicalAttribute ;"
        f" dici_onto:hasHistoricTimeSeriesReference \"h.csv\" ; qudt:value") + f"""
dici_onto:TowerHeight <http://www.w3.org/2000/01/rdf-schema#subClassOf> dici_onto:Height .
<{_GP}/Machine/M2> dici_onto:hasTowerAttribute <{_GP}/Machine/M2/Height> .
"""
    raw = convert_scenario(_GENERIC_TEMPLATE, ttl, clean=False)
    m2 = {m["uri"]: m for m in raw["scenario_data"]["machine"]}[f"{_GP}/Machine/M2"]
    assert m2["height"] == 7.0 and "power" not in m2
    assert m2["height_ref"] == "h.csv"


def test_nested_reference_request_is_met_by_a_subproperty():
    """A template asking for the generic hasTimeSeriesReference gets the
    live reference (a subproperty in the core), not a guess by name."""
    ttl = _GENERIC_TTL.replace(
        f"<{_GP}/Machine/M1/RatedPower> a dici_onto:RatedPower, dici_onto:PhysicalAttribute ;",
        f"<{_GP}/Machine/M1/RatedPower> a dici_onto:RatedPower, dici_onto:PhysicalAttribute ;"
        f" dici_onto:hasLiveTimeSeriesReference \"stream.power\" ;")
    template = {"service_name": "svc", "scenario_data": {"machine": {
        "uri": "Machine.URI", "ref": "Machine.RatedPower.hasTimeSeriesReference",
        "typo": "Machine.RatedPower.LiveTimeSeriesReference"}}}
    raw = convert_scenario(template, ttl, clean=False)
    m1 = {m["uri"]: m for m in raw["scenario_data"]["machine"]}[f"{_GP}/Machine/M1"]
    assert m1["ref"] == "stream.power"
    # Not a core property: nothing is read for it (the old substring match
    # answered it).
    assert m1.get("typo") in (None, "Machine.RatedPower.LiveTimeSeriesReference")
