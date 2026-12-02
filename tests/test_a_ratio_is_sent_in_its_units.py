# SPDX-License-Identifier: Apache-2.0

"""A ratio value (kg per kWh) is sent in its units, and converts like any value.

A ratio of two units QUDT lists but whose quotient it does not (`kg/kWh`) is
held as a CustomPhysicalRatio: no `qudt:unit` on the value, its numerator and
denominator stated on its class (`hasRatioUnits`). The converter read only
`qudt:unit`, so the value went out with no unit, and a field asking for it in
`KiloGM-PER-KiloW-HR` refused it ("not a QUDT unit the platform can convert"):
the emission factor of every two-buildings and three-regions tool run was left
out. A ratio's unit is now its numerator per its denominator, and a code QUDT
does not list but writes as one listed unit per another converts by the two.
"""
from __future__ import annotations

import pytest

pytest.importorskip("rdflib")

from rdflib import Graph  # noqa: E402

from backend.api_submission.ttl_converter import convert_scenario  # noqa: E402
from backend.unit_conversion import UnitRefused, convert, unit_factor  # noqa: E402

P = "https://digicities.info/proj/ratio/"
PREFIXES = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix unit: <http://qudt.org/vocab/unit/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <{P}> .
"""
SCHEMA = PREFIXES + """
dici_onto:SootPerHeat a <http://www.w3.org/2002/07/owl#Class> ;
    rdfs:subClassOf dici_onto:CustomPhysicalRatioAttribute ;
    dici_onto:hasRatioUnits [ dici_onto:numeratorUnit unit:KiloGM ;
                              dici_onto:denominatorUnit unit:KiloW-HR ] .
"""
TTL = PREFIXES + """
ex:Baseline a dici_onto:Scenario ; rdfs:label "Baseline" .
ex:peat a dici_onto:EnergyCarrier ; rdfs:label "peat" ; dici_onto:hasAttribute ex:peat_soot .
ex:peat_soot a dici_onto:SootPerHeat, dici_onto:CustomPhysicalRatioAttribute ;
    qudt:value "0.2"^^xsd:decimal ; dici_onto:hasUnitLabel "KiloGM/KiloW-HR" .
ex:CL_0 a dici_onto:ComponentLink ; dici_onto:hasInputEntity ex:Baseline ;
    dici_onto:linksInputyEntityTo ex:peat ; dici_onto:usedInScenario ex:Baseline .
"""


def _sent(field) -> tuple:
    t = {"service_name": "ratio", "scenario_data": {"carriers": {
        "link": "CL.Scenario.EnergyCarrier",
        "template": {"uri": "EnergyCarrier.URI", "soot": field}}}}
    out = convert_scenario(t, TTL, ontology_graph=Graph().parse(data=SCHEMA, format="turtle"))
    carrier = out["scenario_data"]["carriers"][0]
    unit = ((out.get("units") or {}).get("scenario_data") or {}).get("carriers")
    return carrier.get("soot"), (unit[0] or {}).get("soot") if unit else None


def test_a_ratio_is_sent_with_its_two_units():
    assert _sent("EnergyCarrier.SootPerHeat") == (0.2, "KiloGM-PER-KiloW-HR")


@pytest.mark.parametrize("asked, value", [
    ("KiloGM-PER-KiloW-HR", 0.2), ("GM-PER-KiloW-HR", 200.0), ("KiloGM-PER-MegaW-HR", 200.0)])
def test_a_ratio_is_given_in_the_unit_asked_for(asked, value):
    assert _sent({"ref": "EnergyCarrier.SootPerHeat", "unit": asked}) == (pytest.approx(value), asked)


def test_a_ratio_is_refused_where_another_kind_of_quantity_is_asked():
    assert _sent({"ref": "EnergyCarrier.SootPerHeat", "unit": "KiloW"})[0] is None


def test_a_code_written_as_one_unit_per_another_has_their_factor():
    mult, offset, dims = unit_factor("KiloGM-PER-KiloW-HR")
    assert (mult, offset, dims) == (pytest.approx(1 / 3.6e6), 0.0, "A0E0L-2I0M0H0T2D0")
    assert convert(1.0, "KiloW-HR-PER-KiloW-HR", "PERCENT") == pytest.approx(100.0)
    with pytest.raises(UnitRefused):
        convert(1.0, "KiloW-PER-DEG_C", "KiloW-PER-K")      # an offset unit has no ratio
