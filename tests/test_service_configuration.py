# SPDX-License-Identifier: Apache-2.0
"""Service configuration: a model's settings live with its service, not on the
components, and the explorer can show them behind a toggle.

The wind forecaster's simulation file (wake model type, wake decay constant k,
turbulence intensity, simulation name) and its stream addresses are boundary
conditions of the model run. The onboarding agent used to make them a
`WindSimulationConfig` component, or attributes on the park. With core v0.5.0
they are `ConfigurationAttribute` values in a `ServiceConfiguration` profile
of the service, which `appliesTo` the park.

Deterministic: an in-memory rdflib dataset loaded with the REAL vendored core
stands in for the triplestore.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

rdflib = pytest.importorskip("rdflib")

from graph_store import MemoryStore  # noqa: E402
from backend.graphdb.graphs import (  # noqa: E402
    CLASSES_AND_ATTRIBUTES_GRAPH,
    ONTOLOGY_GRAPH,
    SERVICES_GRAPH,
)

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "data" / "ontology" / "dici_onto_core.ttl"
P = "https://digicities.info/proj/ws"

EXTENSION = """
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
dici_onto:WindPark a owl:Class ; rdfs:subClassOf dici_onto:Location ; rdfs:label "Wind Park" .
dici_onto:Roughness a owl:Class ; rdfs:subClassOf dici_onto:PhysicalAttribute ; rdfs:label "Roughness" .
dici_onto:hasWindParkRoughnessAttribute a owl:ObjectProperty ;
    rdfs:subPropertyOf dici_onto:hasAttribute .
dici_onto:ModelType a owl:Class ;
    rdfs:subClassOf dici_onto:CategoricalAttribute, dici_onto:ConfigurationAttribute ;
    rdfs:label "Model Type" .
dici_onto:WakeDecayConstant a owl:Class ;
    rdfs:subClassOf dici_onto:PhysicalAttribute, dici_onto:ConfigurationAttribute ;
    rdfs:label "Wake Decay Constant" .
dici_onto:OutputStream a owl:Class ;
    rdfs:subClassOf dici_onto:SimpleValueAttribute, dici_onto:ConfigurationAttribute ;
    rdfs:label "Output Stream" .
dici_onto:Bastankhah_PorteAgel_2014 a owl:NamedIndividual ; rdfs:label "Bastankhah_PorteAgel_2014" .
"""

REPLICA = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
<{P}/WindPark/Alkmaar> a dici_onto:WindPark ; rdfs:label "Alkmaar" ;
    dici_onto:hasWindParkRoughnessAttribute <{P}/WindPark/Alkmaar/Roughness> .
<{P}/WindPark/Alkmaar/Roughness> a dici_onto:Roughness, dici_onto:PhysicalAttribute ;
    qudt:value 1.0 .
<{P}/WindPark/Other> a dici_onto:WindPark ; rdfs:label "Other" .
"""

SERVICES = f"""
@prefix dici_onto: <https://digicities.info/ontology#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
<{P}/services/WindForecast> a dici_onto:Service ; rdfs:label "WindForecast" ;
    dici_onto:hasConfiguration <{P}/services/WindForecast/config/simulation_alkmaar>,
                               <{P}/services/WindForecast/config/runtime> .
<{P}/services/WindForecast/config/simulation_alkmaar> a dici_onto:ServiceConfiguration ;
    rdfs:label "simulation_alkmaar" ;
    dici_onto:appliesTo <{P}/WindPark/Alkmaar> ;
    dici_onto:hasConfigurationParameter <{P}/services/WindForecast/config/simulation_alkmaar/ModelType>,
        <{P}/services/WindForecast/config/simulation_alkmaar/WakeDecayConstant> .
<{P}/services/WindForecast/config/simulation_alkmaar/ModelType> a dici_onto:ModelType ;
    dici_onto:hasCategoricalValue dici_onto:Bastankhah_PorteAgel_2014 .
<{P}/services/WindForecast/config/simulation_alkmaar/WakeDecayConstant> a dici_onto:WakeDecayConstant ;
    qudt:value 0.0324555 .
<{P}/services/WindForecast/config/runtime> a dici_onto:ServiceConfiguration ;
    rdfs:label "runtime" ;
    dici_onto:hasConfigurationParameter <{P}/services/WindForecast/config/runtime/OutputStream> .
<{P}/services/WindForecast/config/runtime/OutputStream> a dici_onto:OutputStream ;
    dici_onto:hasAttributeValue "windforecast.eolica.Alkmaar" .
"""


def _client() -> MemoryStore:
    return MemoryStore({
        ONTOLOGY_GRAPH: [CORE, EXTENSION],
        CLASSES_AND_ATTRIBUTES_GRAPH: REPLICA,
        SERVICES_GRAPH: SERVICES,
    })


@pytest.fixture(scope="module")
def client():
    return _client()


    # the runtime profile applies to no component: it never lands on a park


def test_the_service_view_lists_every_profile(client):
    from backend.explorer import get_service_configurations
    profiles = {p["profile"]: p for p in get_service_configurations(client)}
    assert set(profiles) == {"simulation_alkmaar", "runtime"}
    assert profiles["simulation_alkmaar"]["applies_to"] == [f"{P}/WindPark/Alkmaar"]
    assert profiles["runtime"]["applies_to"] == []
    assert profiles["runtime"]["parameters"] == [
        {"parameter": "OutputStream", "value": "windforecast.eolica.Alkmaar"}]
    assert {p["service"] for p in profiles.values()} == {"WindForecast"}


def test_component_table_endpoint_flags_the_config_columns(client, monkeypatch):
    """What the React explorer receives: config columns listed separately (the
    toggle hides them), values in the rows, per-instance detail for the panel."""
    pytest.importorskip("fastapi")
    import apps.api.explorer as api
    monkeypatch.setattr(api, "graph_client", lambda ctx: client)
    out = api.component_table("Wind Park", all_levels=False, ctx=None)
    assert out["has_config"] is True
    assert set(out["config_columns"]) == {"ModelType (WindForecast)",
                                          "WakeDecayConstant (WindForecast)"}
    assert set(out["config_columns"]) <= set(out["columns"])
    assert "Roughness" in out["columns"]                 # real attributes untouched
    alk = next(r for r in out["rows"] if r.get("instance_id") == "Alkmaar")
    assert alk["WakeDecayConstant (WindForecast)"] == "0.0324555"
    assert {r["parameter"] for r in out["configuration"]["Alkmaar"]} == {
        "ModelType", "WakeDecayConstant"}


