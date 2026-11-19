# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A replica says what the workbook says: no more, and in the same form.

- An empty cell writes nothing. A series column left empty on a row used to
  write the attribute anyway, typed and holding nothing, so the graph claimed
  the record had a price, a demand or an availability that the data does not
  give it.
- A whole number stays a whole number and a yes/no stays a yes/no. A simple
  value used to become a decimal whatever it was: a house number 23 became
  23.0, a year 2030 became 2030.0, and a check valve that is not there became
  the number 0.0.
"""
from __future__ import annotations

from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib")
openpyxl = pytest.importorskip("openpyxl")

from workbook_schema import declare_workbook  # noqa: E402
from backend.replica_builder.utils.create_class_and_attribute_graph import (  # noqa: E402
    process_excel_to_ttl,
)

PROJ = "https://x.org/p"
D = rdflib.Namespace("https://digicities.info/ontology#")


def _workbook(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pipe"
    cols = [("id", None, None), ("label", "Annotation", None),
            ("Price", "Historic", "KiloW-HR"), ("Number", "SimpleValue", None),
            ("BuildYear", "SimpleValue", None), ("Ratio", "SimpleValue", None),
            ("Open", "SimpleValue", None), ("Code", "SimpleValue", None)]
    for c, (name, kind, unit) in enumerate(cols, start=1):
        ws.cell(row=1, column=c, value=name)
        ws.cell(row=2, column=c, value=kind)
        ws.cell(row=3, column=c, value=unit)
    rows = [("p1", "Pipe 1", "resources/price.csv", 23, 2030, 0.5, False, "A7"),
            ("p2", "Pipe 2", None, None, None, None, None, None)]
    for r, row in enumerate(rows, start=7):
        for c, v in enumerate(row, start=1):
            ws.cell(row=r, column=c, value=v)
    wb.save(path)
    return path


@pytest.fixture(scope="module")
def graph(tmp_path_factory) -> rdflib.Graph:
    tmp = tmp_path_factory.mktemp("values")
    xlsx = _workbook(tmp / "wb.xlsx")
    ttl = tmp / "wb.ttl"
    process_excel_to_ttl(PROJ, str(xlsx), str(ttl), ontology=declare_workbook(xlsx, tmp / "ws"))
    return rdflib.Graph().parse(ttl, format="turtle")


def _attrs(graph, row):
    return {str(a).rsplit("/", 1)[-1] for a in graph.objects(rdflib.URIRef(f"{PROJ}/Pipe/{row}"), D.hasAttribute)}


def _value(graph, row, name):
    node = rdflib.URIRef(f"{PROJ}/Pipe/{row}/{name}")
    return next(graph.objects(node, D.hasAttributeValue))


def test_an_empty_cell_writes_no_attribute(graph):
    assert _attrs(graph, "p2") == set()
    assert (rdflib.URIRef(f"{PROJ}/Pipe/p2/Price"), None, None) not in graph


def test_a_series_cell_with_a_file_still_writes_its_series(graph):
    assert "Price" in _attrs(graph, "p1")
    node = rdflib.URIRef(f"{PROJ}/Pipe/p1/Price")
    assert str(next(graph.objects(node, D.hasHistoricTimeSeriesReference))) == "resources/price.csv"


def test_a_whole_number_stays_a_whole_number(graph):
    for name, want in (("Number", 23), ("BuildYear", 2030)):
        v = _value(graph, "p1", name)
        assert v.datatype == rdflib.XSD.integer and v.toPython() == want


def test_a_fraction_stays_a_decimal(graph):
    v = _value(graph, "p1", "Ratio")
    assert v.datatype == rdflib.XSD.decimal and float(v) == 0.5


def test_a_yes_or_no_stays_a_yes_or_no(graph):
    v = _value(graph, "p1", "Open")
    assert v.datatype == rdflib.XSD.boolean and v.toPython() is False


def test_text_stays_text(graph):
    assert str(_value(graph, "p1", "Code")) == "A7"


def test_a_kind_of_source_is_the_value_the_ontology_declares(tmp_path):
    """A Reference sheet's ReferenceType names a declared value of ReferenceType
    (found by its label), as a categorical cell does; core's DOI stays as written."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pipe"
    ws.cell(row=1, column=1, value="id")
    ws.cell(row=7, column=1, value="p1")
    ref = wb.create_sheet("Reference")
    for c, name in enumerate(["id", "description", "ReferenceType"], start=1):
        ref.cell(row=1, column=c, value=name)
    for r, row in enumerate([("r1", "a file", "OnboardedFile"), ("r2", "a paper", "DOI")], start=7):
        for c, v in enumerate(row, start=1):
            ref.cell(row=r, column=c, value=v)
    xlsx = tmp_path / "wb.xlsx"
    wb.save(xlsx)
    onto = declare_workbook(xlsx, tmp_path / "ws")
    kind = rdflib.URIRef(f"{D.ReferenceType}/OnboardedFile")
    onto.add((kind, rdflib.RDF.type, rdflib.OWL.NamedIndividual))
    onto.add((kind, rdflib.RDF.type, D.ReferenceType))
    onto.add((kind, rdflib.RDFS.label, rdflib.Literal("OnboardedFile")))
    ttl = tmp_path / "wb.ttl"
    process_excel_to_ttl(PROJ, str(xlsx), str(ttl), ontology=onto)
    g = rdflib.Graph().parse(ttl, format="turtle")
    assert next(g.objects(rdflib.URIRef(f"{PROJ}/Reference/r1"), D.hasReferenceType)) == kind
    assert next(g.objects(rdflib.URIRef(f"{PROJ}/Reference/r2"), D.hasReferenceType)) == D.DOI


def test_a_whole_number_written_as_text_is_a_whole_number_and_a_code_stays_text(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pipe"
    for c, (name, kind) in enumerate([("id", None), ("Mode", "SimpleValue"), ("Tag", "SimpleValue"),
                                      ("Share", "SimpleValue")], start=1):
        ws.cell(row=1, column=c, value=name)
        ws.cell(row=2, column=c, value=kind)
    for c, v in enumerate(["p1", "1", "007", "0.25"], start=1):
        ws.cell(row=7, column=c, value=v)
    xlsx = tmp_path / "wb.xlsx"
    wb.save(xlsx)
    ttl = tmp_path / "wb.ttl"
    process_excel_to_ttl(PROJ, str(xlsx), str(ttl), ontology=declare_workbook(xlsx, tmp_path / "ws"))
    g = rdflib.Graph().parse(ttl, format="turtle")
    mode, tag, share = (_value(g, "p1", n) for n in ("Mode", "Tag", "Share"))
    assert mode.datatype == rdflib.XSD.integer and mode.toPython() == 1
    assert str(tag) == "007"
    assert share.datatype == rdflib.XSD.decimal and float(share) == 0.25
