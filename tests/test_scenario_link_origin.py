# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A scenario link says which real link it restates.

The replica connects things with properties: two components, a component and
its attribute, and an instance has the connections of the catalogue entry it
is derived from. A scenario's ComponentLink between two things the replica
connects states ``mirrorsLink <that property>``; one without it is assumed
for the scenario. Checked on invented data, against the REAL vendored core.
"""
from __future__ import annotations

from rdflib import Graph, URIRef

from backend.ontology_kinds import with_core
from backend.scenario_builder import build_scenario_ttl
from backend.scenario_builder.link_origin import (
    annotate_text, classify_links, drop_self_links, mirrored_link, stated_connections,
)
from backend.scenario_builder.variant import build_variant_ttl

D = "https://digicities.info/ontology#"
P = "https://digicities.info/proj/garden"
GARDEN, BED, SHED, TAP = f"{P}/Garden/G1", f"{P}/Bed/B1", f"{P}/Shed/S1", f"{P}/Tap/T1"
SPRINKLER, MODEL, HOSE = f"{P}/Sprinkler/SP1", f"{P}/Sprinkler/model_x", f"{P}/Hose/H1"
SCN = f"{P}/Summer"
MIRRORS = URIRef(f"{D}mirrorsLink")

ONTOLOGY = f"""
@prefix dici_onto: <{D}> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
dici_onto:Garden rdfs:subClassOf dici_onto:Component .
dici_onto:Bed rdfs:subClassOf dici_onto:Component .
dici_onto:Shed rdfs:subClassOf dici_onto:Component .
dici_onto:Tap rdfs:subClassOf dici_onto:Component .
dici_onto:wateredFrom rdfs:subPropertyOf dici_onto:linksComponent .
dici_onto:laidOutIn rdfs:subPropertyOf dici_onto:linksComponent .
dici_onto:plantedBy a <http://www.w3.org/2002/07/owl#ObjectProperty> .
dici_onto:Sprinkler rdfs:subClassOf dici_onto:Component .
dici_onto:Hose rdfs:subClassOf dici_onto:Component .
dici_onto:feeds rdfs:subPropertyOf dici_onto:linksComponent .
dici_onto:Width rdfs:subClassOf dici_onto:ComponentAttribute, dici_onto:SimpleValueAttribute .
dici_onto:hasBedWidthAttribute rdfs:subPropertyOf dici_onto:hasAttribute .
"""

# The bed is laid out in the garden and watered from the tap; the gardener's
# shed is recorded on it too, by a property that is no component link. The
# shed and the garden are not connected. The hose feeds a sprinkler model, and
# the sprinkler in the garden is one of that model.
REPLICA = f"""
@prefix dici_onto: <{D}> .
<{GARDEN}> a dici_onto:Garden .
<{BED}> a dici_onto:Bed ; dici_onto:laidOutIn <{GARDEN}> ; dici_onto:wateredFrom <{TAP}> ;
    dici_onto:linksComponent <{TAP}> ; dici_onto:plantedBy <{SHED}> .
<{SHED}> a dici_onto:Shed .
<{TAP}> a dici_onto:Tap .
<{BED}> dici_onto:hasAttribute <{BED}/Width> ; dici_onto:hasBedWidthAttribute <{BED}/Width> .
<{BED}/Width> a dici_onto:Width, dici_onto:SimpleValueAttribute ; dici_onto:hasAttributeValue 2 .
<{MODEL}> a dici_onto:Sprinkler .
<{SPRINKLER}> a dici_onto:Sprinkler ; dici_onto:derivedFromCatalogue <{MODEL}> .
<{HOSE}> a dici_onto:Hose ; dici_onto:feeds <{MODEL}> .
"""


def _g(*ttls: str) -> Graph:
    g = Graph()
    for ttl in ttls:
        g.parse(data=ttl, format="turtle")
    return g


ONTO, REP = _g(ONTOLOGY), _g(REPLICA)
VIEW = with_core(_g(ONTOLOGY, REPLICA))


def _scenario(links: list) -> str:
    return build_scenario_ttl("Summer", "garden", [GARDEN, BED, SHED, TAP], links)


def _kinds(ttl: str) -> list:
    return [(e["source"], e["target"], e["kind"], e["mirrors"], bool(e["problem"]))
            for e in classify_links(_g(ttl), REP, URIRef(SCN), ontology_graph=ONTO)]


def test_the_mirrored_link_is_the_named_property_whichever_way_it_is_stored():
    u = URIRef
    assert mirrored_link(VIEW, REP, u(BED), u(GARDEN)) == u(f"{D}laidOutIn")
    assert mirrored_link(VIEW, REP, u(GARDEN), u(BED)) == u(f"{D}laidOutIn")
    # a named property wins over linksComponent stated between the same two
    assert mirrored_link(VIEW, REP, u(TAP), u(BED)) == u(f"{D}wateredFrom")
    # any property the replica states between the two is a connection
    assert mirrored_link(VIEW, REP, u(SHED), u(BED)) == u(f"{D}plantedBy")
    # to an attribute it is the attribute's own property, not the general one above it
    assert mirrored_link(VIEW, REP, u(BED), u(f"{BED}/Width")) == u(f"{D}hasBedWidthAttribute")
    # nothing between the two, and nothing from a thing to itself
    assert mirrored_link(VIEW, REP, u(GARDEN), u(SHED)) is None
    assert mirrored_link(VIEW, REP, u(BED), u(BED)) is None


def test_an_instance_has_the_connections_of_its_catalogue_entry():
    u = URIRef
    # The hose feeds the model; the sprinkler is of that model: the hose feeds it.
    assert stated_connections(VIEW, REP, u(HOSE), u(SPRINKLER)) == [(u(f"{D}feeds"), u(MODEL))]
    assert stated_connections(VIEW, REP, u(SPRINKLER), u(HOSE)) == [(u(f"{D}feeds"), u(MODEL))]
    # The sprinkler and its own model are connected by what the replica says: derived from.
    assert stated_connections(VIEW, REP, u(SPRINKLER), u(MODEL)) == [
        (u(f"{D}derivedFromCatalogue"), None)]
    ttl = build_scenario_ttl("Summer", "garden", [HOSE, SPRINKLER], [(HOSE, SPRINKLER)])
    annotated, added = annotate_text(ttl, REP, ontology_graph=ONTO)
    assert [a["mirrors"] for a in added] == [f"{D}feeds"]
    (entry,) = classify_links(_g(annotated), REP, u(SCN), ontology_graph=ONTO)
    assert (entry["kind"], entry["through"], entry["problem"]) == ("real", MODEL, None)


def test_a_link_from_a_thing_to_itself_is_reported():
    ttl = build_scenario_ttl("Summer", "garden", [BED], [(BED, BED)])
    assert annotate_text(ttl, REP, ontology_graph=ONTO)[1] == []
    (entry,) = classify_links(_g(ttl), REP, URIRef(SCN), ontology_graph=ONTO)
    assert entry["kind"] == "assumed" and "itself" in entry["problem"]


def test_a_written_scenario_states_what_each_link_mirrors():
    ttl = _scenario([(SCN, GARDEN), (GARDEN, BED), (TAP, BED), (GARDEN, SHED)])
    assert _kinds(ttl) == [
        (SCN, GARDEN, "membership", None, False),
        (GARDEN, BED, "assumed", None, True),       # the replica links them: not yet said
        (TAP, BED, "assumed", None, True),
        (GARDEN, SHED, "assumed", None, False),     # the replica does not: a true assumption
    ]
    annotated, added = annotate_text(ttl, REP, ontology_graph=ONTO)
    assert [a["mirrors"] for a in added] == [f"{D}laidOutIn", f"{D}wateredFrom"]
    assert _kinds(annotated) == [
        (SCN, GARDEN, "membership", None, False),
        (GARDEN, BED, "real", f"{D}laidOutIn", False),
        (TAP, BED, "real", f"{D}wateredFrom", False),
        (GARDEN, SHED, "assumed", None, False),
    ]
    # Everything else in the scenario is as it was written.
    before, after = _g(ttl), _g(annotated)
    assert set(after) - set(before) == {(s, p, o) for s, p, o in after if p == MIRRORS}
    assert set(before) <= set(after)
    # Said once: a second pass adds nothing and returns the text as it is.
    assert annotate_text(annotated, REP, ontology_graph=ONTO) == (annotated, [])


def test_a_link_that_names_what_it_mirrors_is_left_as_written_and_checked():
    ttl = _scenario([{"source": GARDEN, "target": SHED, "mirrors": f"{D}laidOutIn"},
                     {"source": TAP, "target": BED, "mirrors": "wateredFrom"}])
    assert annotate_text(ttl, REP, ontology_graph=ONTO)[1] == []
    by_target = {e["target"]: e for e in
                 classify_links(_g(ttl), REP, URIRef(SCN), ontology_graph=ONTO)}
    assert by_target[BED]["kind"] == "real" and by_target[BED]["problem"] is None
    # The shed is not laid out in the garden: the link says something the replica does not.
    assert by_target[SHED]["kind"] == "real"
    assert "does not connect" in by_target[SHED]["problem"]


def test_a_variant_keeps_what_its_parents_links_mirror():
    base, _ = annotate_text(_scenario([(SCN, GARDEN), (GARDEN, BED), (GARDEN, SHED)]),
                            REP, ontology_graph=ONTO)
    variant, _ = build_variant_ttl(_g(base), REP, SCN, "Wider", "garden",
                                   [{"attribute": f"{BED}/Width", "value": 3}],
                                   ontology_graph=ONTO)
    got = [(e["source"], e["target"], e["kind"]) for e in classify_links(
        _g(variant), REP, URIRef(f"{P}/Wider"), ontology_graph=ONTO)]
    assert sorted(got) == sorted([(f"{P}/Wider", GARDEN, "membership"),
                                  (GARDEN, BED, "real"), (GARDEN, SHED, "assumed")])


def test_links_from_a_thing_to_itself_can_be_removed_and_nothing_else_is():
    ttl = build_scenario_ttl("Summer", "garden", [GARDEN, BED],
                             [(SCN, GARDEN), (GARDEN, BED), (BED, BED)])
    cleaned, dropped = drop_self_links(ttl)
    assert dropped == [f"{SCN}/ComponentLink_3"]
    before, after = _g(ttl), _g(cleaned)
    assert set(before) - set(after) == set(before.triples((URIRef(dropped[0]), None, None)))
    assert set(after) <= set(before)
    # nothing to remove: the text comes back as it was written
    assert drop_self_links(cleaned) == (cleaned, [])
