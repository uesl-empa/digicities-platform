# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A value reaches the replica, and then the payload, as the workbook writes it.

Workbook to replica:
- An empty cell writes nothing: no attribute, typed and holding nothing.
- A simple value keeps its form: a whole number stays whole, a fraction a
  decimal, a yes/no a boolean, text stays text. A number written as text is
  read as that number; a code with a leading zero stays text.
- A measured value keeps the form the cell gives it too: a count of 6 stays
  whole, 1.59 stays a decimal.
- Infinity ("no limit") is a valid xsd:double, never an invalid decimal.
- A date is typed as what it is: a date, a time stamp (its offset kept), or
  text when it is neither.
- A price series keeps its currency; a kind of source is the value the
  ontology declares for it.

Replica to payload:
- A moment is sent in the precision the graph holds it in.
- A count asked for in its own unit stays whole; converted, it is a decimal.
- An identifier is sent as the text it holds.
- Infinity is sent as the text "inf" / "-inf", and the payload stays strict JSON.
"""
from __future__ import annotations

import datetime
import json
import math

import pytest

rdflib = pytest.importorskip("rdflib")
openpyxl = pytest.importorskip("openpyxl")

from rdflib import XSD, URIRef  # noqa: E402

from backend.api_submission.ttl_converter import convert_scenario  # noqa: E402
from workbook_schema import build_replica  # noqa: E402

PROJ = "https://x.org/p"
D = rdflib.Namespace("https://digicities.info/ontology#")
QUDT_VALUE = URIRef("http://qudt.org/schema/qudt/value")
QUDT_UNIT = URIRef("http://qudt.org/schema/qudt/unit")

# ── workbook to replica: simple values, empty cells, series ─────────────────

PIPES = {"Pipe": (
    [("id",), ("label", "Annotation"), ("Price", "Historic", "KiloW-HR"),
     ("Number", "SimpleValue"), ("BuildYear", "SimpleValue"), ("Ratio", "SimpleValue"),
     ("Open", "SimpleValue"), ("Code", "SimpleValue"),
     ("Mode", "SimpleValue"), ("Tag", "SimpleValue"), ("Share", "SimpleValue")],
    [("p1", "Pipe 1", "resources/price.csv", 23, 2030, 0.5, False, "A7", "1", "007", "0.25"),
     ("p2", "Pipe 2")],
)}


@pytest.fixture(scope="module")
def pipes(tmp_path_factory) -> rdflib.Graph:
    return build_replica(tmp_path_factory.mktemp("pipes"), PROJ, PIPES)[0]


def _attributes(graph, row) -> set:
    return {str(a).rsplit("/", 1)[-1] for a in graph.objects(URIRef(f"{PROJ}/Pipe/{row}"), D.hasAttribute)}


def test_an_empty_cell_writes_no_attribute(pipes):
    assert _attributes(pipes, "p2") == set()
    assert (URIRef(f"{PROJ}/Pipe/p2/Price"), None, None) not in pipes


def test_a_series_cell_with_a_file_still_writes_its_series(pipes):
    assert "Price" in _attributes(pipes, "p1")
    node = URIRef(f"{PROJ}/Pipe/p1/Price")
    assert str(next(pipes.objects(node, D.hasHistoricTimeSeriesReference))) == "resources/price.csv"


# Each row: column -> (datatype, value). A datatype of None means plain text,
# compared as text; a decimal is compared as a float.
@pytest.mark.parametrize("columns", [
    pytest.param({"Number": (XSD.integer, 23), "BuildYear": (XSD.integer, 2030)},
                 id="a whole number stays a whole number"),
    pytest.param({"Ratio": (XSD.decimal, 0.5)}, id="a fraction stays a decimal"),
    pytest.param({"Open": (XSD.boolean, False)}, id="a yes or no stays a yes or no"),
    pytest.param({"Code": (None, "A7")}, id="text stays text"),
    pytest.param({"Mode": (XSD.integer, 1), "Tag": (None, "007"), "Share": (XSD.decimal, 0.25)},
                 id="a number written as text is that number and a code stays text"),
])
def test_a_simple_value_keeps_the_form_the_cell_gives_it(pipes, columns):
    for name, (datatype, want) in columns.items():
        value = next(pipes.objects(URIRef(f"{PROJ}/Pipe/p1/{name}"), D.hasAttributeValue))
        if datatype is None:
            assert str(value) == want
        elif datatype == XSD.decimal:
            assert value.datatype == XSD.decimal and float(value) == want
        elif datatype == XSD.boolean:
            assert value.datatype == XSD.boolean and value.toPython() is want
        else:
            assert value.datatype == datatype and value.toPython() == want


# ── workbook to replica: infinity, currency, kinds of source, dates ──────────

def test_infinity_is_a_valid_double(tmp_path):
    # A workbook carries infinity as text: a spreadsheet has no infinite
    # number, and openpyxl writes float('inf') as an empty cell.
    g, _, _ = build_replica(tmp_path, PROJ, {"Pump": (
        [("id",), ("MaxFlow", "Physical", "KiloW"), ("Rating", "SimpleValue")],
        [("P1", "inf", "inf"), ("P2", 40, "-inf")])})
    values = {str(s).rsplit("/", 2)[-2] + "." + str(s).rsplit("/", 1)[-1]: o
              for p in (QUDT_VALUE, D.hasAttributeValue) for s, _, o in g.triples((None, p, None))}
    for key in ("P1.MaxFlow", "P1.Rating", "P2.Rating"):
        lit = values[key]
        assert lit.datatype == XSD.double, (key, lit.n3())
        assert math.isinf(lit.toPython())
    assert values["P2.Rating"].toPython() < 0
    assert values["P2.MaxFlow"].datatype == XSD.integer      # a whole number stays whole
    assert float(values["P2.MaxFlow"]) == 40.0


def test_a_price_series_keeps_its_currency(tmp_path):
    g, _, _ = build_replica(tmp_path, PROJ, {"Pump": (
        [("id",), ("Tariff", "Historic", "KiloW-HR", None, "GBP"), ("Load", "Historic", "KiloW")],
        [("P1", "resources/Pump_P1_Tariff.csv", "resources/Pump_P1_Load.csv")])})
    series = {str(s).split("/Pump/P1/")[1].split("/")[0].removesuffix("_historic"): s
              for s in g.subjects(rdflib.RDF.type, D.TimeSeries)}
    assert set(series) == {"Tariff", "Load"}
    assert str(g.value(series["Tariff"], D.currency)) == "http://qudt.org/vocab/currency/GBP"
    assert g.value(series["Load"], D.currency) is None
    assert g.value(series["Tariff"], QUDT_UNIT) is not None


def test_a_kind_of_source_is_the_value_the_ontology_declares(tmp_path):
    """A Reference sheet's ReferenceType names a declared value of ReferenceType
    (found by its label), as a categorical cell does; core's DOI stays as written."""
    kind = URIRef(f"{D.ReferenceType}/OnboardedFile")

    def declare_the_kind(schema):
        schema.add((kind, rdflib.RDF.type, rdflib.OWL.NamedIndividual))
        schema.add((kind, rdflib.RDF.type, D.ReferenceType))
        schema.add((kind, rdflib.RDFS.label, rdflib.Literal("OnboardedFile")))

    g, _, _ = build_replica(tmp_path, PROJ, {
        "Pipe": ([("id",)], [("p1",)]),
        "Reference": ([("id",), ("description",), ("ReferenceType",)],
                      [("r1", "a file", "OnboardedFile"), ("r2", "a paper", "DOI")]),
    }, declare=declare_the_kind)
    assert next(g.objects(URIRef(f"{PROJ}/Reference/r1"), D.hasReferenceType)) == kind
    assert next(g.objects(URIRef(f"{PROJ}/Reference/r2"), D.hasReferenceType)) == D.DOI


def test_an_access_date_is_typed_as_what_it_is(tmp_path):
    """A date, or a time stamp at midnight, is an xsd:date; a time stamp with a
    time of day an xsd:dateTime; text that is neither stays text."""
    dates = {"r1": "2023-09-06 00:00:00", "r2": "2025-05-26T14:30:00",
             "r3": datetime.datetime(2025, 9, 19), "r4": "06.09.2023", "r5": "spring 2024"}
    g, _, _ = build_replica(tmp_path, PROJ, {
        "Machine": ([("id",)], [("M1",)]),
        "Reference": ([("id",), ("description",), ("AccessDate",)],
                      [(rid, f"source {rid}", date) for rid, date in dates.items()]),
    })
    got = {str(s).rsplit("/", 1)[-1]: o
           for s, o in g.subject_objects(URIRef("http://purl.org/dc/terms/dateAccessed"))}
    assert (str(got["r1"]), got["r1"].datatype) == ("2023-09-06", XSD.date)
    assert (str(got["r2"]), got["r2"].datatype) == ("2025-05-26T14:30:00", XSD.dateTime)
    assert (str(got["r3"]), got["r3"].datatype) == ("2025-09-19", XSD.date)
    assert (str(got["r4"]), got["r4"].datatype) == ("2023-09-06", XSD.date)
    assert (str(got["r5"]), got["r5"].datatype) == ("spring 2024", None)
    assert not any(o.ill_typed for o in got.values())


# ── workbook to replica to payload: moments and counts ──────────────────────

LOTS_PROJ = "https://digicities.info/proj/lots"
LOTS = {"Lot": (
    [("id",), ("label", "Annotation"), ("Picked", "Event"), ("Departed", "Event"), ("Built", "Event"),
     ("Bins", "Physical", "UNITLESS"), ("Mass", "Physical", "TONNE")],
    [("l1", "Lot 1", "2026-10-05", "2026-10-08T06:10:00+02:00", 1990, 6, 1.59)],
)}


@pytest.fixture(scope="module")
def lots(tmp_path_factory):
    return build_replica(tmp_path_factory.mktemp("lots"), LOTS_PROJ, LOTS)


def _lot(name):
    return URIRef(f"{LOTS_PROJ}/Lot/l1/{name}")


def test_a_time_stamp_keeps_its_offset_in_the_graph(lots):
    g = lots[0]
    v = next(g.objects(_lot("Departed"), D.hasTemporalValue))
    assert v.datatype == XSD.dateTime and str(v) == "2026-10-08T06:10:00+02:00"
    assert (_lot("Departed"), D.hasTemporalPrecision, D.DateTime) in g


def test_a_count_with_a_unit_stays_a_whole_number_in_the_graph(lots):
    g = lots[0]
    bins, mass = (next(g.objects(_lot(n), QUDT_VALUE)) for n in ("Bins", "Mass"))
    assert bins.datatype == XSD.integer and bins.toPython() == 6
    assert mass.datatype == XSD.decimal and float(mass) == 1.59


def test_each_moment_and_the_count_are_sent_as_written(lots):
    _g, ttl, onto = lots
    scenario = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{LOTS_PROJ}/Baseline> a dici_onto:Scenario ; rdfs:label "Baseline" .
<{LOTS_PROJ}/CL_0> a dici_onto:ComponentLink ; dici_onto:hasInputEntity <{LOTS_PROJ}/Baseline> ;
    dici_onto:linksInputyEntityTo <{LOTS_PROJ}/Lot/l1> ; dici_onto:usedInScenario <{LOTS_PROJ}/Baseline> .
"""
    t = {"service_name": "lots", "scenario_data": {"lots": {"link": "CL.Scenario.Lot", "template": {
        "uri": "Lot.URI", "picked": "Lot.Picked", "departed": "Lot.Departed", "built": "Lot.Built",
        "bins": "Lot.Bins", "bins_asked": {"ref": "Lot.Bins", "unit": "UNITLESS"},
        "mass_kg": {"ref": "Lot.Mass", "unit": "KiloGM"}}}}}
    lot = convert_scenario(t, ttl + scenario, ontology_graph=onto)["scenario_data"]["lots"][0]
    assert (lot["picked"], lot["departed"], lot["built"]) == ("2026-10-05", "2026-10-08T06:10:00+02:00", "1990")
    for name in ("bins", "bins_asked"):            # asked in its own unit, it stays whole
        assert lot[name] == 6 and isinstance(lot[name], int)
    assert lot["mass_kg"] == pytest.approx(1590.0)


# ── replica to payload: identifiers and infinity ─────────────────────────────

P = "https://digicities.info/proj/held/"
HELD = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <{P}> .

ex:Baseline a dici_onto:Scenario ; rdfs:label "Baseline" .
ex:CL_1 a dici_onto:ComponentLink ; dici_onto:hasInputEntity ex:Baseline ;
    dici_onto:linksInputyEntityTo ex:boiler ; dici_onto:usedInScenario ex:Baseline .
ex:CL_2 a dici_onto:ComponentLink ; dici_onto:hasInputEntity ex:Baseline ;
    dici_onto:linksInputyEntityTo ex:ccgt ; dici_onto:usedInScenario ex:Baseline .

ex:boiler a dici_onto:EnergyConverter ; rdfs:label "boiler at H1" ;
    dici_onto:hasIdentifier ex:boiler_TechId .
ex:boiler_TechId a dici_onto:TechId, dici_onto:IdentifierAttribute ;
    dici_onto:identifierValue "007" .
dici_onto:TechId rdfs:subClassOf dici_onto:IdentifierAttribute .

ex:ccgt a dici_onto:EnergyConverter ; rdfs:label "ccgt" ;
    dici_onto:hasAttribute ex:ccgt_CapMax2030, ex:ccgt_CapMax2040, ex:ccgt_Floor .
ex:ccgt_CapMax2030 a dici_onto:CapMax2030, dici_onto:PhysicalAttribute ; qudt:value "1000000.0"^^xsd:double .
ex:ccgt_CapMax2040 a dici_onto:CapMax2040, dici_onto:PhysicalAttribute ; qudt:value "INF"^^xsd:double .
ex:ccgt_Floor a dici_onto:Floor, dici_onto:PhysicalAttribute ; qudt:value "-INF"^^xsd:double .
dici_onto:CapMax2030 rdfs:subClassOf dici_onto:PhysicalAttribute .
dici_onto:CapMax2040 rdfs:subClassOf dici_onto:PhysicalAttribute .
dici_onto:Floor rdfs:subClassOf dici_onto:PhysicalAttribute .
"""


def _converters(fields: dict) -> dict:
    """The payload of a registration reading ``fields`` of every converter, and
    its converters by the last part of their URI."""
    template = {"service_name": "held", "scenario_data": {"converters": {
        "link": "CL.Scenario.EnergyConverter",
        "template": {"uri": "EnergyConverter.URI", **fields}}}}
    payload = convert_scenario(template, HELD)
    json.dumps(payload, allow_nan=False)          # strict JSON: no Infinity / NaN numbers
    return {c.pop("uri").rsplit("/", 1)[-1]: c for c in payload["scenario_data"]["converters"]}


def test_an_identifier_arrives_as_its_text():
    assert _converters({"tech_id": "EnergyConverter.TechId"})["boiler"]["tech_id"] == "007"


def test_infinity_is_the_text_inf_and_the_payload_stays_strict_json():
    sent = _converters({"cap_2030": "EnergyConverter.CapMax2030", "cap_2040": "EnergyConverter.CapMax2040",
                        "floor": "EnergyConverter.Floor"})
    assert sent["ccgt"] == {"cap_2030": 1000000.0, "cap_2040": "inf", "floor": "-inf"}
