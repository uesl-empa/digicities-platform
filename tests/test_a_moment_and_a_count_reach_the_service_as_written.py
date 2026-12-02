# SPDX-License-Identifier: Apache-2.0

"""A moment and a count reach the service as the workbook writes them.

- Every moment was sent as `01-01-<year>`: a lot picked on 2026-10-05, a trip
  that left at 06:10, a building of 1990 all became the 1st of January of
  their year (a reader taking the year before the first dash got the year 1).
  A moment is now sent as the graph holds it, in its precision.
- A time stamp with its offset (`2026-10-08T06:10:00+02:00`) matched none of
  the replica's formats and was written as text of unknown precision. It is a
  time stamp, its offset kept.
- A count with a unit (6 bins, unit UNITLESS) was written as the decimal 6.0
  and sent as 6.0. A measured value keeps the form the cell gives it, as a
  simple value does: 6 stays whole, 1.59 stays a decimal. Asked for in its own
  unit it stays whole too; converted into another, it is a decimal.
"""
from __future__ import annotations

from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib")
openpyxl = pytest.importorskip("openpyxl")

from workbook_schema import declare_workbook  # noqa: E402
from backend.api_submission.ttl_converter import convert_scenario  # noqa: E402
from backend.replica_builder.utils.create_class_and_attribute_graph import (  # noqa: E402
    process_excel_to_ttl,
)

PROJ = "https://digicities.info/proj/lots"
D = rdflib.Namespace("https://digicities.info/ontology#")
COLS = [("id", None, None), ("label", "Annotation", None), ("Picked", "Event", None),
        ("Departed", "Event", None), ("Built", "Event", None), ("Bins", "Physical", "UNITLESS"),
        ("Mass", "Physical", "TONNE")]
ROW = ("l1", "Lot 1", "2026-10-05", "2026-10-08T06:10:00+02:00", 1990, 6, 1.59)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("moments")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Lot"
    for c, (name, kind, unit) in enumerate(COLS, start=1):
        ws.cell(row=1, column=c, value=name)
        ws.cell(row=2, column=c, value=kind)
        ws.cell(row=3, column=c, value=unit)
    for c, v in enumerate(ROW, start=1):
        ws.cell(row=7, column=c, value=v)
    xlsx, ttl = tmp / "wb.xlsx", tmp / "wb.ttl"
    wb.save(xlsx)
    onto = declare_workbook(xlsx, tmp / "ws")
    process_excel_to_ttl(PROJ, str(xlsx), str(ttl), ontology=onto)
    return rdflib.Graph().parse(ttl, format="turtle"), ttl.read_text(encoding="utf-8"), onto


def _node(g, name):
    return rdflib.URIRef(f"{PROJ}/Lot/l1/{name}")


def test_a_time_stamp_keeps_its_offset_in_the_graph(built):
    g = built[0]
    v = next(g.objects(_node(g, "Departed"), D.hasTemporalValue))
    assert v.datatype == rdflib.XSD.dateTime and str(v) == "2026-10-08T06:10:00+02:00"
    assert (_node(g, "Departed"), D.hasTemporalPrecision, D.DateTime) in g


def test_a_count_with_a_unit_stays_a_whole_number_in_the_graph(built):
    g = built[0]
    bins, mass = (next(g.objects(_node(g, n), rdflib.URIRef("http://qudt.org/schema/qudt/value")))
                  for n in ("Bins", "Mass"))
    assert bins.datatype == rdflib.XSD.integer and bins.toPython() == 6
    assert mass.datatype == rdflib.XSD.decimal and float(mass) == 1.59


def test_each_moment_and_the_count_are_sent_as_written(built):
    _g, ttl, onto = built
    scenario = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<{PROJ}/Baseline> a dici_onto:Scenario ; rdfs:label "Baseline" .
<{PROJ}/CL_0> a dici_onto:ComponentLink ; dici_onto:hasInputEntity <{PROJ}/Baseline> ;
    dici_onto:linksInputyEntityTo <{PROJ}/Lot/l1> ; dici_onto:usedInScenario <{PROJ}/Baseline> .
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
