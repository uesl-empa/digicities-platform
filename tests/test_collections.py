# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Collections module: statistics registry + materializer triple shapes.

The registry tests are pure. The materializer tests run against an in-memory
fake client (recorded SPARQL updates + canned SELECT results), so the triple
shapes and the surgical-replace updates are pinned without a triplestore.
"""
from __future__ import annotations

import re

import pandas as pd
import pytest
import rdflib
from rdflib import Namespace, RDF

from backend.collections import (
    BOOLEAN, CATEGORICAL, NUMERIC,
    CollectionError, MixedFamilyError, compute_stats, sniff_family,
)
from backend.collections import materializer
from backend.graphdb.graphs import COLLECTIONS_GRAPH

D = Namespace("https://digicities.info/ontology#")


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------


def test_mixed_family_fails_loudly():
    with pytest.raises(MixedFamilyError):
        compute_stats(NUMERIC, ["31.5", "north"])


def test_empty_set_fails_loudly():
    with pytest.raises(CollectionError):
        compute_stats(NUMERIC, [])


def test_categorical_stats_and_frequency_bins():
    stats, bins = compute_stats(CATEGORICAL, ["a", "b", "a", "c"])
    assert stats["count"] == 4 and stats["distinctCount"] == 3
    assert stats["mode"] == ["a"]
    assert bins[0] == {"label": "a", "frequency": 2}


def test_boolean_family_sniff_and_stats():
    assert sniff_family(["true", "false", "true"]) == BOOLEAN
    stats, bins = compute_stats(BOOLEAN, ["true", "false", "true"])
    assert stats["count"] == 3
    assert {b["label"]: b["frequency"] for b in bins} == {"true": 2, "false": 1}


def test_sniff_numeric_vs_categorical():
    assert sniff_family(["1.5", "2"]) == NUMERIC
    assert sniff_family(["8600", "8610"]) == NUMERIC   # numeric-looking codes
    assert sniff_family(["north", "south"]) == CATEGORICAL


# ---------------------------------------------------------------------------
# materializer (fake client)
# ---------------------------------------------------------------------------

class FakeClient:
    """Records sparql_update calls; serves canned SELECT DataFrames."""

    def __init__(self, frames):
        self.frames = frames          # substring → DataFrame
        self.updates = []

    def sparql_api_query(self, query, out_format="df", **kw):
        for key, df in self.frames.items():
            if key in query:
                return df
        return pd.DataFrame()

    def sparql_update(self, statement):
        self.updates.append(statement)


def _inserted_graph(client) -> rdflib.Graph:
    """Parse the INSERT DATA payload back into a graph."""
    inserts = [u for u in client.updates if u.startswith("INSERT DATA")]
    assert len(inserts) == 1
    body = re.search(r"GRAPH <[^>]+> \{\n(.*)\n\}", inserts[0], re.S).group(1)
    g = rdflib.Graph()
    g.parse(data=body, format="nt")
    return g


def test_materialize_grouped_set():
    schema_target = pd.DataFrame({"base": [
        "https://digicities.info/ontology#FloorArea",
        "https://digicities.info/ontology#PhysicalAttribute",
        "https://digicities.info/ontology#Attribute"]})
    schema_group = pd.DataFrame({"base": [
        "https://digicities.info/ontology#SiteType",
        "https://digicities.info/ontology#CategoricalAttribute",
        "https://digicities.info/ontology#Attribute"]})

    def schema_router(query):
        return schema_target if "FloorArea" in query else schema_group

    grouped = pd.DataFrame({
        "attr": ["https://p/B1/FloorArea", "https://p/B2/FloorArea"],
        "numValue": ["412.0", "185.0"],
        "simpleValue": [None, None], "catValue": [None, None], "catLabel": [None, None],
        "gNumValue": [None, None], "gSimpleValue": [None, None],
        "gCatValue": ["https://digicities.info/ontology#Urban",
                      "https://digicities.info/ontology#Rural"],
        "gCatLabel": ["Urban", "Rural"],
    })

    class Router(FakeClient):
        def sparql_api_query(self, query, out_format="df", **kw):
            if "rdfs:subClassOf* ?base" in query:
                return schema_router(query)
            return grouped

    client = Router({})
    iri = materializer.materialize_grouped_set(
        client, "ws",
        "https://digicities.info/ontology#FloorArea",
        "https://digicities.info/ontology#SiteType")

    g = _inserted_graph(client)
    gset = rdflib.URIRef(iri)
    assert (gset, RDF.type, D.GroupedSet) in g
    assert (gset, D.groupedBy, D.SiteType) in g
    groups = list(g.objects(gset, D.hasGroup))
    assert len(groups) == 2
    # every group Set: key + own stats + membership
    for member_set in groups:
        key = str(g.value(member_set, D.groupKey))
        assert key in ("Urban", "Rural")
        stats = g.value(member_set, D.hasDescriptiveStatistics)
        assert int(g.value(stats, D["count"])) == 1
        assert len(list(g.subjects(D.aggregatedIn, member_set))) == 1


def test_group_by_continuous_rejected():
    schema_numeric = pd.DataFrame({"base": [
        "https://digicities.info/ontology#FloorArea",
        "https://digicities.info/ontology#PhysicalAttribute",
        "https://digicities.info/ontology#Attribute"]})

    class Router(FakeClient):
        def sparql_api_query(self, query, out_format="df", **kw):
            if "rdfs:subClassOf* ?base" in query:
                return schema_numeric        # BOTH attributes numeric
            return pd.DataFrame({
                "attr": ["https://p/B1/FloorArea"], "numValue": ["412.0"],
                "simpleValue": [None], "catValue": [None], "catLabel": [None],
                "gNumValue": ["98.0"], "gSimpleValue": [None],
                "gCatValue": [None], "gCatLabel": [None],
            })

    with pytest.raises(CollectionError, match="continuous"):
        materializer.materialize_grouped_set(
            Router({}), "ws",
            "https://digicities.info/ontology#FloorArea",
            "https://digicities.info/ontology#HubHeight")


def test_component_grouping_projects_mean_as_attribute():
    """The projected aggregate takes the exact authored-attribute shape, so
    Component.attribute service requests (District.FloorAreaMean) resolve
    through the ordinary converter patterns."""
    schema_target = pd.DataFrame({"base": [
        "https://digicities.info/ontology#FloorArea",
        "https://digicities.info/ontology#PhysicalAttribute",
        "https://digicities.info/ontology#Attribute"]})
    grouped = pd.DataFrame({
        "attr": ["https://p/B1/FloorArea", "https://p/B2/FloorArea"],
        "numValue": ["100.0", "200.0"],
        "simpleValue": [None] * 2, "catValue": [None] * 2, "catLabel": [None] * 2,
        "unit": ["http://qudt.org/vocab/unit/M2"] * 2,
        "unitLabel": ["M2"] * 2,
        "container": ["https://p/District/DNorth"] * 2,
        "containerLabel": ["North district"] * 2,
    })

    class Router(FakeClient):
        def sparql_api_query(self, query, out_format="df", **kw):
            if "rdfs:subClassOf* dici_onto:Component" in query:
                return pd.DataFrame({"n": [1]})
            if "rdfs:subClassOf* ?base" in query:
                return schema_target
            return grouped

    client = Router({})
    materializer.materialize_grouped_set(
        client, "ws",
        "https://digicities.info/ontology#FloorArea",
        "https://digicities.info/ontology#District")

    g = _inserted_graph(client)
    QUDT = Namespace("http://qudt.org/schema/qudt/")
    container = rdflib.URIRef("https://p/District/DNorth")
    node = rdflib.URIRef("https://p/District/DNorth/FloorAreaMean")
    # authored-attribute shape: both edge styles + dual typing + qudt value/unit
    assert (container, D.hasAttribute, node) in g
    assert (container, D.hasDistrictFloorAreaMeanAttribute, node) in g
    assert (node, RDF.type, D.FloorAreaMean) in g
    assert (node, RDF.type, D.AggregateAttribute) in g
    assert (node, RDF.type, D.PhysicalAttribute) in g
    val = g.value(node, QUDT.value)
    assert float(val) == pytest.approx(150.0)
    # xsd:double, never xsd:decimal: decimal literals bound by DELETE templates
    # don't reliably match their stored form on Fuseki/TDB, which strands
    # undeletable orphan values on recompute/delete.
    assert val.datatype == rdflib.XSD.double, val.datatype
    assert g.value(node, QUDT.unit) == rdflib.URIRef("http://qudt.org/vocab/unit/M2")
    # provenance back to the group Set + which statistic
    agg_set = g.value(node, D.aggregateOf)
    assert agg_set is not None and (agg_set, RDF.type, D.Set) in g
    assert str(g.value(node, D.statisticUsed)) == "mean"
    # the aggregate class is declared (in the collections graph)
    assert (D.FloorAreaMean, rdflib.RDFS.subClassOf, D.AggregateAttribute) in g


# The workspace ontology's declarations of the orchard's aggregate classes.
_WEIGHT_DECLARATIONS = pd.DataFrame({
    "cls": [f"{D}WeightMean", f"{D}WeightStandardDeviation", f"{D}WeightCount"],
    "base": [f"{D}Weight"] * 3,
    "stat": [f"{D}mean", f"{D}standardDeviation", f"{D}count"]})


class _AggregateRouter(FakeClient):
    """Serves the aggregate declarations, the component check, the attribute's
    base types and the grouped member values."""

    def __init__(self, grouped, schema_target, declarations):
        super().__init__({})
        self.grouped, self.schema_target, self.declarations = grouped, schema_target, declarations
        self.queries = []

    def sparql_api_query(self, query, out_format="df", **kw):
        self.queries.append(query)
        if "dici_onto:aggregatesAttribute ?base" in query:
            return self.declarations
        if "rdfs:subClassOf* dici_onto:Component" in query:
            return pd.DataFrame({"n": [1]})
        if "rdfs:subClassOf* ?base" in query:
            return self.schema_target
        return self.grouped


def test_template_aggregates_of_one_attribute_are_projected_together():
    """A service asking for the mean AND the standard deviation (and the count)
    of one attribute per container gets all three. Ensuring them one by one
    replaced the shared collection each time, so only the last one survived
    and the others converted to null."""
    schema_target = pd.DataFrame({"base": [
        "https://digicities.info/ontology#Weight",
        "https://digicities.info/ontology#PhysicalAttribute",
        "https://digicities.info/ontology#Attribute"]})
    grouped = pd.DataFrame({
        "attr": ["https://p/Apple/1/Weight", "https://p/Apple/2/Weight",
                 "https://p/Apple/3/Weight"],
        "numValue": ["100.0", "140.0", "180.0"],
        "simpleValue": [None] * 3, "catValue": [None] * 3, "catLabel": [None] * 3,
        "unit": ["http://qudt.org/vocab/unit/GM"] * 3,
        "unitLabel": ["GM"] * 3,
        "container": ["https://p/Tree/T01"] * 3,
        "containerLabel": ["T01"] * 3,
    })

    client = _AggregateRouter(grouped, schema_target, _WEIGHT_DECLARATIONS)
    template = {"scenario_data": {"tree": {
        "uri": "Tree.URI",
        "WeightMean": "Tree.WeightMean",
        "WeightStandardDeviation": "Tree.WeightStandardDeviation",
        "WeightCount": "Tree.WeightCount"}},
        "derived_attributes": ["Tree.WeightMean", "Tree.WeightStandardDeviation",
                               "Tree.WeightCount"]}
    ensured = materializer.ensure_template_aggregates(client, "ws", template)

    assert len(ensured) == 1                       # one collection, one pass
    g = _inserted_graph(client)                    # exactly one INSERT
    QUDT = Namespace("http://qudt.org/schema/qudt/")
    tree = "https://p/Tree/T01"
    values = {s: float(g.value(rdflib.URIRef(f"{tree}/Weight{s}"), QUDT.value))
              for s in ("Mean", "StandardDeviation", "Count")}
    assert values == pytest.approx({"Mean": 140.0, "StandardDeviation": 40.0, "Count": 3})
    gm = rdflib.URIRef("http://qudt.org/vocab/unit/GM")
    assert g.value(rdflib.URIRef(f"{tree}/WeightMean"), QUDT.unit) == gm
    assert g.value(rdflib.URIRef(f"{tree}/WeightStandardDeviation"), QUDT.unit) == gm
    # a count is a number of apples, not grams
    assert g.value(rdflib.URIRef(f"{tree}/WeightCount"), QUDT.unit) is None


def _apple_weights():
    return pd.DataFrame({
        "attr": ["https://p/Apple/1/Weight", "https://p/Apple/2/Weight"],
        "numValue": ["100.0", "140.0"],
        "simpleValue": [None] * 2, "catValue": [None] * 2, "catLabel": [None] * 2,
        "unit": ["http://qudt.org/vocab/unit/GM"] * 2, "unitLabel": ["GM"] * 2,
        "container": ["https://p/Tree/T01"] * 2, "containerLabel": ["T01"] * 2,
    })


_WEIGHT_BASES = pd.DataFrame({"base": [f"{D}Weight", f"{D}PhysicalAttribute", f"{D}Attribute"]})


def test_an_undeclared_derived_value_is_reported():
    client = _AggregateRouter(_apple_weights(), _WEIGHT_BASES,
                              pd.DataFrame(columns=["cls", "base", "stat"]))
    template = {"scenario_data": {"tree": {"m": "Tree.WeightMean"}},
                "derived_attributes": ["Tree.WeightMean"]}
    problems = []
    assert materializer.ensure_template_aggregates(client, "ws", template,
                                                   problems=problems) == []
    assert [p["reference"] for p in problems] == ["Tree.WeightMean"]
    assert "not declared as an aggregate" in problems[0]["error"]
    assert client.updates == []


def test_a_statistic_the_platform_does_not_project_is_reported():
    decl = pd.DataFrame({"cls": [f"{D}WeightMode"], "base": [f"{D}Weight"],
                         "stat": [f"{D}mode"]})
    client = _AggregateRouter(_apple_weights(), _WEIGHT_BASES, decl)
    template = {"scenario_data": {"tree": {"m": "Tree.WeightMode"}},
                "derived_attributes": ["Tree.WeightMode"]}
    problems = []
    assert materializer.ensure_template_aggregates(client, "ws", template,
                                                   problems=problems) == []
    assert "does not project" in problems[0]["error"]


def _population_client(existing=()):
    """A workspace with two linked populations on `Tree`: apple Weight and
    apple Diameter. ``existing`` are collection IRIs already materialized."""
    # per (attribute type, container): how many linked components carry it
    groups = pd.DataFrame({
        "attrType": [f"{D}Diameter", f"{D}Weight", f"{D}Weight"],
        "container": ["https://p/Tree/T01", "https://p/Tree/T01", "https://p/Tree/T02"],
        "n": ["3", "3", "1"]})
    types = pd.DataFrame({"container": ["https://p/Tree/T01", "https://p/Tree/T02"],
                          "containerType": [f"{D}Tree", f"{D}Tree"]})

    def grouped(attr):
        return pd.DataFrame({
            "attr": [f"https://p/Apple/{i}/{attr}" for i in (1, 2, 3)],
            "numValue": ["60.0", "70.0", "80.0"],
            "simpleValue": [None] * 3, "catValue": [None] * 3, "catLabel": [None] * 3,
            "unit": ["http://qudt.org/vocab/unit/MilliM"] * 3, "unitLabel": ["MilliM"] * 3,
            "container": ["https://p/Tree/T01"] * 3, "containerLabel": ["T01"] * 3})

    class Router(FakeClient):
        def sparql_api_query(self, query, out_format="df", **kw):
            if "COUNT(DISTINCT ?owner)" in query:
                return groups
            if "VALUES ?container" in query:
                return types
            if "FILTER(?kind IN" in query:
                return pd.DataFrame({"collection": list(existing)})
            if "rdfs:subClassOf* dici_onto:Component" in query:
                return pd.DataFrame({"n": [1]})
            if "rdfs:subClassOf* ?base" in query:
                return pd.DataFrame({"base": [f"{D}PhysicalAttribute", f"{D}Attribute"]})
            return grouped("Diameter" if "#Diameter>" in query else "Weight")

    return Router({})


def test_a_collection_a_service_made_is_not_replaced_by_its_bare_population():
    base = materializer._collections_base("ws")
    client = _population_client(existing=[f"{base}/WeightByTree"])
    made = materializer.materialize_populations(client, "ws")
    assert made == [f"{base}/DiameterByTree"]
    assert not any("WeightByTree" in u for u in client.updates)


def test_population_discovery_failing_never_raises():
    class Broken(FakeClient):
        def sparql_api_query(self, query, out_format="df", **kw):
            raise RuntimeError("triplestore down")
    assert materializer.materialize_populations(Broken({}), "ws") == []


def test_component_grouping_with_no_links_fails_loudly():
    schema_target = pd.DataFrame({"base": [
        "https://digicities.info/ontology#HubHeight",
        "https://digicities.info/ontology#PhysicalAttribute",
        "https://digicities.info/ontology#Attribute"]})

    class Router(FakeClient):
        def sparql_api_query(self, query, out_format="df", **kw):
            if "rdfs:subClassOf* dici_onto:Component" in query:
                return pd.DataFrame({"n": [1]})
            if "rdfs:subClassOf* ?base" in query:
                return schema_target
            return pd.DataFrame()          # no linked containers

    with pytest.raises(CollectionError, match="nothing to group"):
        materializer.materialize_component_grouped_set(
            Router({}), "ws",
            "https://digicities.info/ontology#HubHeight",
            "https://digicities.info/ontology#WindPark")


def test_unsupported_base_type_rejected():
    schema = pd.DataFrame({"base": [
        "https://digicities.info/ontology#PowerCurve",
        "https://digicities.info/ontology#CurveAttribute",
        "https://digicities.info/ontology#Attribute"]})
    client = FakeClient({"rdfs:subClassOf* ?base": schema})
    with pytest.raises(CollectionError, match="not scalar"):
        materializer.materialize_set(
            client, "ws", "https://digicities.info/ontology#PowerCurve")


def test_core_ontology_declares_collections_tbox():
    from backend.ontology_manager.functions import OntologyFunctions
    import os
    from pathlib import Path
    repo_root = Path(__file__).resolve().parents[1]
    g = rdflib.Graph()
    g.parse(str(repo_root / "data" / "ontology" / "dici_onto_core.ttl"),
            format="turtle")
    assert (D.Set, rdflib.RDFS.subClassOf, D.Collection) in g
    assert (D.GroupedSet, rdflib.RDFS.subClassOf, D.Collection) in g
    assert (D.aggregatedIn, rdflib.RDFS.range, D.Set) in g
    assert (D.hasMember, rdflib.OWL.inverseOf, D.aggregatedIn) in g


def _member_router(closure_rows, fail=False):
    schema_target = pd.DataFrame({"base": [
        "https://digicities.info/ontology#HubHeight",
        "https://digicities.info/ontology#PhysicalAttribute",
        "https://digicities.info/ontology#Attribute"]})

    class Router(FakeClient):
        queries: list = []

        def sparql_api_query(self, query, out_format="df", **kw):
            if "rdfs:subClassOf* dici_onto:Component" in query:
                return pd.DataFrame({"n": [1]})
            if "rdfs:subClassOf* ?base" in query:
                return schema_target
            self.queries.append(query)
            if fail:
                raise TimeoutError("Read timed out. (read timeout=30)")
            if "?edge rdfs:subPropertyOf* dici_onto:hasAttribute" in query:
                return pd.DataFrame()                    # the path form: not reached
            return closure_rows
    return Router({})


def test_a_query_that_does_not_answer_is_not_nothing_to_group():
    client = _member_router(pd.DataFrame(), fail=True)
    with pytest.raises(CollectionError, match="could not be read: .*timed out"):
        materializer.materialize_component_grouped_set(
            client, "ws", "https://digicities.info/ontology#HubHeight",
            "https://digicities.info/ontology#WindPark")
