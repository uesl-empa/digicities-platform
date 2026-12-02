# SPDX-License-Identifier: Apache-2.0
"""A workspace's ontology is the core and the domain modules it uses.

Since ontology 0.10.0 the core names no domain and each domain is a module beside
it. These tests hold the platform to the rules, on an invented ontology folder
(a core with ``Thing``, a ``garden`` module with ``Hedge`` under it):

- a workspace card without ``ontology_modules`` uses every vendored module, so
  every workspace made before the split keeps its ontology; ``[]`` is the core
  alone; a module name that is not vendored is refused, never skipped;
- provisioning loads the core and exactly the workspace's modules;
- the Ontology Manager checks an extension against the core and the workspace's
  modules, but a core modification writes the core file alone: a module's terms
  never end up in the core;
- a workspace created with modules records them; an unknown one stops creation;
- the API lists the vendored modules, each as its own header describes it.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import rdflib
from rdflib import RDFS, URIRef

from backend import ontology_modules
from backend.workspace.storage import WorkspaceStorage

D = "https://digicities.info/ontology#"
CORE = """@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://digicities.info/ontology> a owl:Ontology ; owl:versionInfo "0.10.0" .
dici_onto:Component a owl:Class ; rdfs:label "Component" .
dici_onto:Location a owl:Class ; rdfs:label "Location" ; rdfs:subClassOf dici_onto:Component .
"""
GARDEN = """@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://digicities.info/ontology/garden> a owl:Ontology ;
    owl:imports <https://digicities.info/ontology> .
dici_onto:Hedge a owl:Class ; rdfs:label "Hedge" ; rdfs:subClassOf dici_onto:Location .
"""


@pytest.fixture()
def onto(tmp_path) -> Path:
    d = tmp_path / "onto"
    (d / "modules" / "garden").mkdir(parents=True)
    (d / "dici_onto_core.ttl").write_text(CORE, encoding="utf-8")
    (d / "modules" / "garden" / "dici_onto_garden.ttl").write_text(GARDEN, encoding="utf-8")
    (d / "imports").mkdir()
    return d


def _workspace(tmp_path, card=None) -> WorkspaceStorage:
    root = tmp_path / "ws"
    (root / "workspace_meta").mkdir(parents=True, exist_ok=True)
    if card is not None:
        (root / "workspace_meta" / "metadata.json").write_text(json.dumps(card), encoding="utf-8")
    return WorkspaceStorage.local(str(root))


def _classes(paths) -> set:
    g = rdflib.Graph()
    for p in paths:
        g.parse(p, format="turtle")
    return {str(s)[len(D):] for s in g.subjects(RDFS.label, None) if str(s).startswith(D)}


# ── which files ───────────────────────────────────────────────────────────────
def test_a_card_without_modules_uses_every_vendored_module(onto, tmp_path):
    names = ontology_modules.workspace_modules(_workspace(tmp_path, {"name": "w"}))
    assert names is None
    assert _classes(ontology_modules.files(onto, names)) == {"Component", "Location", "Hedge"}


def test_an_empty_list_is_the_core_alone(onto, tmp_path):
    names = ontology_modules.workspace_modules(_workspace(tmp_path, {"ontology_modules": []}))
    assert names == []
    assert _classes(ontology_modules.files(onto, names)) == {"Component", "Location"}


def test_a_module_that_is_not_vendored_is_refused(onto):
    with pytest.raises(ValueError, match="unknown ontology module"):
        ontology_modules.files(onto, ["orchard"])


def test_a_card_that_names_modules_wrongly_is_refused(tmp_path):
    with pytest.raises(ValueError):
        ontology_modules.workspace_modules(_workspace(tmp_path, {"ontology_modules": "garden"}))


def test_a_session_can_set_the_modules_in_force(onto):
    assert _classes(ontology_modules.files(onto)) == {"Component", "Location", "Hedge"}
    with ontology_modules.use_modules([]):
        assert _classes(ontology_modules.files(onto)) == {"Component", "Location"}
    assert ontology_modules.active() is None


def test_the_vendored_ontology_has_an_energy_module():
    assert "energy" in ontology_modules.available()
    g = ontology_modules.graph()
    assert (URIRef(D + "EnergyConsumer"), RDFS.subClassOf, URIRef(D + "Component")) in g
    with ontology_modules.use_modules([]):
        assert (URIRef(D + "EnergyConsumer"), None, None) not in ontology_modules.graph()


# ── provisioning ──────────────────────────────────────────────────────────────
def test_provisioning_loads_the_core_and_the_workspaces_modules(onto, tmp_path, monkeypatch):
    from backend.workspace import graphdb_provisioning as prov
    monkeypatch.setattr(prov, "_ontology_dir", lambda: onto)
    assert _classes(prov._schema_files(_workspace(tmp_path, {}))) == {"Component", "Location", "Hedge"}
    alone = _workspace(tmp_path, {"ontology_modules": []})
    assert _classes(prov._schema_files(alone)) == {"Component", "Location"}


# ── the Ontology Manager ──────────────────────────────────────────────────────
def _funcs(onto, storage, monkeypatch):
    from backend.ontology_manager import create_ontology_functions
    monkeypatch.setenv("ONTOLOGY_DIR", str(onto))
    return create_ontology_functions(storage=storage, workspace_id="ws")


def test_an_extension_builds_on_the_workspaces_modules(onto, tmp_path, monkeypatch):
    from backend.ontology_manager import apply_extension_instructions
    ops = {"version": 1, "workspace": "ws", "extension": "ext",
           "instructions": [{"op": "add_component", "name": "Hawthorn", "parent": "Hedge"}]}
    with_garden = _workspace(tmp_path, {"ontology_modules": ["garden"]})
    _funcs(onto, with_garden, monkeypatch)
    report = apply_extension_instructions(ops, storage=with_garden, workspace_id="ws")
    assert report["ok"], report["results"]

    core_only = _workspace(tmp_path / "other", {"ontology_modules": []})
    funcs = _funcs(onto, core_only, monkeypatch)
    assert (URIRef(D + "Hedge"), None, None) not in funcs.load_core_ontology()
    report = apply_extension_instructions(ops, storage=core_only, workspace_id="ws")
    assert not report["ok"], "a parent from a module the workspace does not use was accepted"


def test_a_core_modification_never_writes_module_terms_into_the_core(onto, tmp_path, monkeypatch):
    from backend.ontology_manager import OntologyFunctions, apply_extension_instructions
    storage = _workspace(tmp_path, {})
    funcs = _funcs(onto, storage, monkeypatch)
    assert (URIRef(D + "Hedge"), None, None) in funcs.load_core_ontology()
    report = apply_extension_instructions(
        {"version": 1, "workspace": "ws", "extension": OntologyFunctions.CORE_TARGET,
         "instructions": [{"op": "add_component", "name": "Plot", "parent": "Location"}]},
        storage=storage, workspace_id="ws")
    assert report["ok"], report["results"]
    core = rdflib.Graph().parse(onto / "dici_onto_core.ttl", format="turtle")
    assert (URIRef(D + "Plot"), RDFS.subClassOf, URIRef(D + "Location")) in core
    assert (URIRef(D + "Hedge"), None, None) not in core


# ── creation and the API ──────────────────────────────────────────────────────
def test_a_new_workspace_records_its_modules_and_refuses_unknown_ones(tmp_path, monkeypatch):
    from backend.workspace import creation
    monkeypatch.setenv("USECASES_DIR", str(tmp_path))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setattr(creation, "workspace_id_exists", lambda ws_id: False)
    ctx = creation.create_workspace("Orchard", provision_graph=False, ontology_modules=["energy"])
    card = json.loads(ctx.storage.read_text("workspace_meta/metadata.json"))
    assert card["ontology_modules"] == ["energy"]
    ctx = creation.create_workspace("Plain", provision_graph=False)
    assert "ontology_modules" not in json.loads(ctx.storage.read_text("workspace_meta/metadata.json"))
    with pytest.raises(ValueError, match="unknown ontology module"):
        creation.create_workspace("Wrong", provision_graph=False, ontology_modules=["orchard"])
    assert not (tmp_path / "wrong").exists()


def test_a_module_is_described_by_its_own_header(onto):
    # the invented module's header gives no label: it is shown by its name
    assert ontology_modules.describe(onto) == [
        {"name": "garden", "label": "garden", "description": "", "version": ""}]
    f = onto / "modules" / "garden" / "dici_onto_garden.ttl"
    f.write_text(GARDEN.replace("owl:imports", 'rdfs:label "Gardens"@en ; rdfs:comment "Hedges and beds."@en ;'
                                ' owl:versionInfo "0.1.0" ; owl:imports'), encoding="utf-8")
    assert ontology_modules.describe(onto) == [
        {"name": "garden", "label": "Gardens", "description": "Hedges and beds.", "version": "0.1.0"}]


def test_the_api_lists_the_vendored_modules():
    from fastapi.testclient import TestClient
    from apps.api.main import app
    body = TestClient(app).get("/api/ontology/modules").json()
    energy = next(m for m in body["modules"] if m["name"] == "energy")
    assert energy["label"] and energy["description"] and energy["version"]


def test_a_default_unit_comes_from_the_workspaces_modules(tmp_path):
    """The core leaves a general attribute's unit to its modules: a workspace that
    uses the energy module stamps a flow rate given without a unit in kW, one on
    the core alone stamps nothing and keeps the value's own unit."""
    from backend.replica_builder.utils.default_units import load_workspace_default_units
    if "energy" not in ontology_modules.available():
        pytest.skip("the vendored ontology has no energy module")
    energy = load_workspace_default_units(storage=_workspace(tmp_path / "a", {"ontology_modules": ["energy"]}))
    core_only = load_workspace_default_units(storage=_workspace(tmp_path / "b", {"ontology_modules": []}))
    assert energy.get("FlowRate") == "KiloW" and energy.get("StorageCapacity") == "KiloW-HR"
    assert "FlowRate" not in core_only and "StorageCapacity" not in core_only
    assert core_only.get("Efficiency") == energy.get("Efficiency")    # the core's own units stay


# ── asking often is cheap; an edit is still seen ─────────────────────────────
def test_asking_again_soon_does_not_look_at_the_files(onto, monkeypatch):
    """The explorer asks once per attribute: thousands of times for one large
    workspace. Looking at the files each time took minutes on a mounted folder."""
    first = ontology_modules.graph(onto)
    looked = []
    real = ontology_modules.files
    monkeypatch.setattr(ontology_modules, "files", lambda *a, **k: looked.append(1) or real(*a, **k))
    for _ in range(500):
        assert ontology_modules.graph(onto) is first
    assert looked == []


def test_an_edited_module_is_seen_after_the_recheck_time(onto, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(ontology_modules.time, "monotonic", lambda: clock[0])
    assert (URIRef(D + "Shrub"), None, None) not in ontology_modules.graph(onto)
    f = onto / "modules" / "garden" / "dici_onto_garden.ttl"
    f.write_text(GARDEN + 'dici_onto:Shrub a owl:Class ; rdfs:label "Shrub" .\n', encoding="utf-8")
    import os
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 10))
    clock[0] += ontology_modules.RECHECK_SECONDS + 1
    assert (URIRef(D + "Shrub"), None, None) in ontology_modules.graph(onto)
