# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A reference's access date is typed as what it is.

A source read through a table gives a date as a time stamp at midnight
(`2023-09-06 00:00:00`). It was written as `"2023-09-06 00:00:00"^^xsd:date`,
which is no date, so every tool reading the graph refused the literal. A date,
or a time stamp at midnight, is now an xsd:date; a time stamp with a time of
day an xsd:dateTime; text that is neither stays text.
"""
from __future__ import annotations

import datetime
from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib")
openpyxl = pytest.importorskip("openpyxl")

from workbook_schema import declare_workbook  # noqa: E402
from backend.replica_builder.utils.create_class_and_attribute_graph import (  # noqa: E402
    process_excel_to_ttl,
)

PROJ = "https://x.org/p"
DATES = {"r1": "2023-09-06 00:00:00", "r2": "2025-05-26T14:30:00", "r3": datetime.datetime(2025, 9, 19),
         "r4": "06.09.2023", "r5": "spring 2024"}


def _workbook(path: Path) -> Path:
    wb = openpyxl.Workbook()
    m = wb.active
    m.title = "Machine"
    m.cell(row=1, column=1, value="id")
    m.cell(row=7, column=1, value="M1")
    ref = wb.create_sheet("Reference")
    for c, name in enumerate(("id", "description", "AccessDate"), start=1):
        ref.cell(row=1, column=c, value=name)
    for r, (rid, date) in enumerate(DATES.items(), start=7):
        ref.cell(row=r, column=1, value=rid)
        ref.cell(row=r, column=2, value=f"source {rid}")
        ref.cell(row=r, column=3, value=date)
    wb.save(path)
    return path


def test_an_access_date_is_typed_as_what_it_is(tmp_path):
    xlsx = _workbook(tmp_path / "wb.xlsx")
    ttl = tmp_path / "wb.ttl"
    process_excel_to_ttl(PROJ, str(xlsx), str(ttl), ontology=declare_workbook(xlsx, tmp_path / "ws"))
    g = rdflib.Graph().parse(ttl, format="turtle")
    XSD = rdflib.XSD
    got = {str(s).rsplit("/", 1)[-1]: o for s, o in g.subject_objects(rdflib.URIRef("http://purl.org/dc/terms/dateAccessed"))}
    assert (str(got["r1"]), got["r1"].datatype) == ("2023-09-06", XSD.date)
    assert (str(got["r2"]), got["r2"].datatype) == ("2025-05-26T14:30:00", XSD.dateTime)
    assert (str(got["r3"]), got["r3"].datatype) == ("2025-09-19", XSD.date)
    assert (str(got["r4"]), got["r4"].datatype) == ("2023-09-06", XSD.date)
    assert (str(got["r5"]), got["r5"].datatype) == ("spring 2024", None)
    assert not any(o.ill_typed for o in got.values())
