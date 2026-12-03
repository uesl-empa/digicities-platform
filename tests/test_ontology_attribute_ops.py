# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Tests for the Ontology Manager's attribute operations
(``backend.ontology_manager.functions.attribute_ops``).

``OntologyFunctions`` is constructed headlessly the same way the REST API
does it (``apps/api/ontology.py`` + ``deps.py``): a ``WorkspaceStorage``
rooted at a tmp workspace, no GraphDB client. Each test scaffolds a fresh
extension through the same backend path the extension/create endpoint uses,
edits it, and asserts on the resulting TTL with rdflib — never string
matching.
"""
from __future__ import annotations

import pytest

rdflib = pytest.importorskip("rdflib")
from rdflib import OWL, RDF, RDFS, Namespace, URIRef  # noqa: E402

from backend.ontology_manager import OntologyFunctions  # noqa: E402
from backend.workspace.storage import WorkspaceStorage  # noqa: E402

DICI = Namespace("https://digicities.info/ontology#")
UNIT = Namespace("http://qudt.org/vocab/unit/")
EXT = "test_ext.ttl"


@pytest.fixture()
def funcs(tmp_path):
    """Headless OntologyFunctions over a tmp workspace with one fresh extension."""
    of = OntologyFunctions(storage=WorkspaceStorage.local(str(tmp_path)),
                           workspace_id="test_ws")
    ok, msg = of.create_new_extension("test_ext")
    assert ok, msg
    ok, msg = of.load_extension_and_update(EXT)
    assert ok, msg
    return of


def _ext_graph(funcs) -> "rdflib.Graph":
    """Parse the persisted extension file — what actually got written to disk."""
    return funcs.load_extension(EXT)


def test_the_core_may_leave_a_physical_attributes_unit_to_its_modules(tmp_path, monkeypatch):
    """A workspace's attribute serves one domain and states its unit (above). The
    core names no domain: a general physical attribute of it may have none, and
    each module gives the unit of its domain."""
    import shutil
    onto = tmp_path / "onto"
    shutil.copytree(OntologyFunctions._resolve_global_ontology_dir(), onto)
    monkeypatch.setenv("ONTOLOGY_DIR", str(onto))
    of = OntologyFunctions(storage=WorkspaceStorage.local(str(tmp_path / "ws")), workspace_id="ws")
    ok, msg = of.add_attribute("CORE_ONTOLOGY_MODIFICATION", "Physical", "Throughput Rate")
    assert ok, msg
    core = rdflib.Graph().parse(onto / "dici_onto_core.ttl", format="turtle")
    assert (DICI.ThroughputRate, RDFS.subClassOf, DICI.PhysicalAttribute) in core
    assert list(core.objects(DICI.ThroughputRate, DICI.hasDefaultUnit)) == []
    # every other kind that needs a unit still needs one, in the core too
    ok, msg = of.add_attribute("CORE_ONTOLOGY_MODIFICATION", "Geospatial", "Footprint Outline")
    assert not ok and "QUDT unit is required" in msg


def test_add_event_attribute_requires_precision(funcs):
    ok, msg = funcs.add_attribute(EXT, "Event", "InstallDate")
    assert not ok
    assert "Temporal precision is required" in msg


def test_add_custom_ratio_attribute_writes_ratio_units(funcs):
    ok, msg = funcs.add_attribute(EXT, "CustomPhysicalRatio", "HeatLossRate",
                                  x_unit="KiloW", y_qudt_unit="K")
    assert ok, msg
    g = _ext_graph(funcs)
    ratio_nodes = list(g.objects(DICI.HeatLossRate, DICI.hasRatioUnits))
    assert len(ratio_nodes) == 1
    assert (ratio_nodes[0], DICI.numeratorUnit, UNIT.KiloW) in g
    assert (ratio_nodes[0], DICI.denominatorUnit, UNIT.K) in g


# ── default unit management ──────────────────────────────────────────────────
def test_set_default_unit_replaces_existing(funcs):
    funcs.add_attribute(EXT, "Physical", "PanelArea", qudt_unit="M2")
    ok, msg = funcs.set_default_unit(EXT, "PanelArea", "KiloW")
    assert ok, msg
    g = _ext_graph(funcs)
    units = list(g.objects(DICI.PanelArea, DICI.hasDefaultUnit))
    assert units == [UNIT.KiloW]  # replaced, not appended


def test_set_default_unit_rejects_unknown_code(funcs):
    funcs.add_attribute(EXT, "Physical", "PanelArea", qudt_unit="M2")
    ok, msg = funcs.set_default_unit(EXT, "PanelArea", "NotAUnit")
    assert not ok
    assert "not a recognised QUDT unit code" in msg


def test_get_component_attributes_reads_linked_range(funcs):
    funcs.add_component(EXT, "SolarPanel", str(DICI.Component))
    funcs.add_attribute(EXT, "Physical", "PanelArea", qudt_unit="M2")
    funcs.link_attribute(EXT, str(DICI.SolarPanel), str(DICI.PanelArea))
    attrs = funcs.get_component_attributes(EXT, str(DICI.SolarPanel))
    assert str(DICI.PanelArea) in [a["class"] for a in attrs]


# ── removal ──────────────────────────────────────────────────────────────────
def test_remove_attribute_erases_every_reference(funcs):
    funcs.add_component(EXT, "SolarPanel", str(DICI.Component))
    funcs.add_attribute(EXT, "Physical", "PanelArea", qudt_unit="M2")
    funcs.link_attribute(EXT, str(DICI.SolarPanel), str(DICI.PanelArea))

    ok, msg = funcs.remove_attribute(EXT, str(DICI.PanelArea))
    assert ok, msg
    g = _ext_graph(funcs)
    assert not list(g.triples((DICI.PanelArea, None, None)))
    assert not list(g.triples((None, None, DICI.PanelArea)))
    # The specific link predicate goes with it (found by domain, range and
    # general predicate).
    assert not list(g.triples((DICI.hasSolarPanelPanelAreaAttribute, None, None)))


# ── categorical attributes + named individuals ───────────────────────────────
def test_named_individual_roundtrip(funcs):
    funcs.add_attribute(EXT, "Categorical", "HeatingSupply")
    ok, msg = funcs.add_named_individual(EXT, "District Heating",
                                         str(DICI.HeatingSupply))
    assert ok, msg

    g = _ext_graph(funcs)
    from backend.ontology_kinds import value_iri
    # label whitespace collapses into the id; the value sits under its attribute
    ind = value_iri(DICI.HeatingSupply, "DistrictHeating")
    assert (ind, RDF.type, OWL.NamedIndividual) in g
    assert (ind, RDF.type, DICI.HeatingSupply) in g
    assert [str(o) for o in g.objects(ind, RDFS.label)] == ["District Heating"]

    # readable back through the query side (runs on the merged temp graph)
    individuals = funcs.get_named_individuals(EXT, str(DICI.HeatingSupply))
    assert [i["uri"] for i in individuals] == [str(ind)]

    ok, msg = funcs.remove_named_individual(EXT, str(ind))
    assert ok, msg
    assert not list(_ext_graph(funcs).triples((ind, None, None)))


def test_categorical_attribute_visible_in_explorer_queries(funcs):
    funcs.add_attribute(EXT, "Categorical", "HeatingSupply")
    cats = funcs.get_categorical_attributes(EXT)
    assert str(DICI.HeatingSupply) in [c["class"] for c in cats]
    # and in the untyped attribute explorer as well
    attrs = funcs.explore_attributes(EXT)
    assert str(DICI.HeatingSupply) in [a["class"] for a in attrs]


def test_attribute_category_membership_roundtrip(funcs):
    funcs.add_attribute(EXT, "Physical", "PanelArea", qudt_unit="M2")
    ok, msg = funcs.add_attribute_to_category(
        EXT, str(DICI.PanelArea), str(DICI.GeospatialAttribute))
    assert ok, msg
    g = _ext_graph(funcs)
    assert (DICI.PanelArea, RDFS.subClassOf, DICI.GeospatialAttribute) in g

    ok, msg = funcs.remove_attribute_from_category(
        EXT, str(DICI.PanelArea), str(DICI.GeospatialAttribute))
    assert ok, msg
    g = _ext_graph(funcs)
    assert (DICI.PanelArea, RDFS.subClassOf, DICI.GeospatialAttribute) not in g
