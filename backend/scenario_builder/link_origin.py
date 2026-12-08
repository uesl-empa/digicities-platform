# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Which links of a scenario exist outside it.

The replica connects things with properties: two components with a
``linksComponent`` sub-property (``MFH_1 locatedIn TownCentre``), a component
and its attribute with an attribute property. An instance also has the
connections of the catalogue entry it is derived from. A scenario connects
things with ``ComponentLink`` nodes, which may restate such a connection or
state one the replica does not hold. A ComponentLink that restates one says
so with ``mirrorsLink <the property>``; one without it is assumed for the
scenario.

One function decides how the replica connects two things
(:func:`stated_connections`). Every writer states it through
:func:`annotate_text`, and :func:`classify_links` compares what a saved
scenario states with what the replica holds now.
"""
from __future__ import annotations

from typing import Optional

from rdflib import Graph, Namespace, URIRef
from rdflib.graph import ReadOnlyGraphAggregate
from rdflib.namespace import RDF

from backend.graphdb.queries.scenarios import scenario_structure
from backend.ontology_kinds import core_graph, is_scenario_class, is_subproperty_of

DICI = Namespace("https://digicities.info/ontology#")


def _catalogue_entries(view, replica: Graph, node: URIRef) -> list:
    """The catalogue entries ``node`` is derived from."""
    return sorted({o for p, o in replica.predicate_objects(node)
                   if isinstance(p, URIRef) and isinstance(o, URIRef)
                   and is_subproperty_of(view, p, DICI.derivedFromCatalogue)}, key=str)


def stated_connections(view, replica: Graph, source: URIRef, target: URIRef) -> list:
    """Every way the replica connects ``source`` and ``target``, best first, as
    ``(property, through)``.

    A connection is a property stated between the two in either direction. An
    instance also has the connections of the catalogue entry it is derived
    from; ``through`` is then that entry, else None. Best first: stated
    between the two themselves, a ``linksComponent`` sub-property, the more
    specific of two properties one of which is under the other, the one
    running from ``source`` to ``target``, then by IRI."""
    if source == target:
        return []
    of_source = _catalogue_entries(view, replica, source)
    of_target = _catalogue_entries(view, replica, target)
    ends = [(source, target, None)]
    ends += [(c, target, c) for c in of_source if c != target]
    ends += [(source, c, c) for c in of_target if c != source]
    ends += [(a, b, a) for a in of_source for b in of_target if a != b]
    found = []
    for s, o, through in ends:
        for backwards, (a, b) in enumerate(((s, o), (o, s))):
            found += [(p, through, backwards) for p in replica.predicates(a, b)
                      if isinstance(p, URIRef)]
    props = {p for p, _, _ in found}

    def rank(item) -> tuple:
        p, through, backwards = item
        general = any(q != p and is_subproperty_of(view, q, p) for q in props)
        return (through is not None, not is_subproperty_of(view, p, DICI.linksComponent),
                general, backwards, str(p), str(through or ""))

    out = []
    for p, through, _ in sorted(found, key=rank):
        if (p, through) not in out:
            out.append((p, through))
    return out


def mirrored_link(view, replica: Graph, source: URIRef, target: URIRef) -> Optional[URIRef]:
    """The property a link between ``source`` and ``target`` mirrors: the best
    of :func:`stated_connections`, or None when the replica connects them by
    nothing."""
    held = stated_connections(view, replica, source, target)
    return held[0][0] if held else None


def classify_links(scenario_graph: Graph, replica: Graph, scenario: URIRef,
                   *, ontology_graph: Optional[Graph] = None) -> list:
    """One entry per ComponentLink of ``scenario``, ordered by IRI:
    ``{"link", "source", "target", "kind", "mirrors", "in_replica", "through",
    "problem"}``.

    ``kind`` is what the scenario states: ``membership`` (from the scenario to
    a component), ``real`` (the link names what it mirrors) or ``assumed``.
    ``in_replica`` is the property by which the replica connects the two now,
    and ``through`` the catalogue entry it is inherited from, if any.
    ``problem`` says where the two disagree: the link names a property the
    replica does not connect them by, or the replica connects them and the
    link does not say so. A link from a thing to itself is a problem too."""
    scn = scenario_graph
    view = ReadOnlyGraphAggregate(
        [g for g in (scn, replica, ontology_graph) if g is not None] + [core_graph()])
    _, links = scenario_structure(scn, scenario)
    out = []
    for link in sorted(links, key=str):
        source = next(iter(sorted(scn.objects(link, DICI.hasInputEntity), key=str)), None)
        target = next(iter(sorted(scn.objects(link, DICI.linksInputyEntityTo), key=str)), None)
        if not isinstance(source, URIRef) or not isinstance(target, URIRef):
            continue
        stated = sorted((o for o in scn.objects(link, DICI.mirrorsLink)
                         if isinstance(o, URIRef)), key=str)
        entry = {"link": str(link), "source": str(source), "target": str(target),
                 "mirrors": str(stated[0]) if stated else None,
                 "in_replica": None, "through": None, "problem": None}
        if source == scenario or any(is_scenario_class(view, t)
                                     for t in scn.objects(source, RDF.type)):
            entry["kind"] = "membership"
            if stated:
                entry["problem"] = ("a link from a scenario to a component states membership "
                                    "and mirrors nothing")
            out.append(entry)
            continue
        held = stated_connections(view, replica, source, target)
        if held:
            entry["in_replica"] = str(held[0][0])
            entry["through"] = str(held[0][1]) if held[0][1] is not None else None
        entry["kind"] = "real" if stated else "assumed"
        wrong = [p for p in stated if p not in {q for q, _ in held}]
        if source == target:
            entry["problem"] = "the link runs from a thing to itself"
        elif wrong:
            entry["problem"] = (f"the link says it mirrors {wrong[0]}, by which the replica "
                                "does not connect the two")
        elif held and not stated:
            entry["problem"] = (f"the replica connects the two by {held[0][0]}; the link does "
                                "not say so")
        out.append(entry)
    return out


def annotate_text(ttl_text: str, replica: Graph,
                  *, ontology_graph: Optional[Graph] = None) -> tuple:
    """``(ttl, added)``: the scenario Turtle with ``mirrorsLink`` stated on
    every ComponentLink that has none and whose two ends the replica
    connects. ``added`` lists ``{"link", "mirrors"}``. A link that already names
    what it mirrors is left as written; the text is returned unchanged when
    nothing is added."""
    scn = Graph().parse(data=ttl_text, format="turtle")
    added = []
    for scenario in sorted(scn.subjects(RDF.type, DICI.Scenario), key=str):
        for entry in classify_links(scn, replica, scenario, ontology_graph=ontology_graph):
            if entry["kind"] == "assumed" and entry["in_replica"]:
                added.append({"link": entry["link"], "mirrors": entry["in_replica"]})
    if not added:
        return ttl_text, []
    return ttl_text.rstrip("\n") + "\n\n" + mirrors_block(
        [(a["link"], a["mirrors"]) for a in added]), added


def mirrors_block(pairs) -> str:
    """Turtle stating ``<link> mirrorsLink <property>`` for each pair, to put
    after a scenario's own Turtle. It declares the one prefix it uses."""
    g = Graph()
    g.bind("dici_onto", DICI)
    for link, prop in pairs:
        g.add((URIRef(str(link)), DICI.mirrorsLink, URIRef(str(prop))))
    return ("# What these links mirror: the link the replica states between the same "
            "components.\n" + g.serialize(format="turtle").strip("\n") + "\n")


def drop_self_links(ttl_text: str) -> tuple:
    """``(ttl, dropped)``: the scenario Turtle without the ComponentLinks that
    run from a thing to itself, and their IRIs. Such a link connects nothing.
    The text is returned as it is when there is none; otherwise the document
    is written out again, so its layout and comments are not kept."""
    g = Graph().parse(data=ttl_text, format="turtle")
    dropped = sorted(
        (link for link in set(g.subjects(RDF.type, DICI.ComponentLink))
         if set(g.objects(link, DICI.hasInputEntity))
         and set(g.objects(link, DICI.hasInputEntity))
         == set(g.objects(link, DICI.linksInputyEntityTo))), key=str)
    if not dropped:
        return ttl_text, []
    for link in dropped:
        g.remove((link, None, None))
    return g.serialize(format="turtle"), [str(link) for link in dropped]


def _workspace(storage) -> tuple:
    """``(replica graph, workspace schema, skipped files)`` of the workspace
    behind ``storage``."""
    from backend.api_submission.materialize import workspace_schema
    from backend.scenario_builder.variant import load_turtle

    skipped: list = []
    replica = (load_turtle(storage, "ingestion/output/*.ttl", skipped)
               if storage.exists("ingestion/output") else Graph())
    return replica, workspace_schema(storage, skipped=skipped), skipped


def annotate_for_workspace(storage, ttl_text: str) -> tuple:
    """:func:`annotate_text` against the replica of the workspace behind
    ``storage``: ``(ttl, added, skipped_files)``."""
    replica, schema, skipped = _workspace(storage)
    ttl, added = annotate_text(ttl_text, replica, ontology_graph=schema)
    return ttl, added, skipped


def _scenario_file(storage, scenario_file: str) -> str:
    rel = f"scenarios/{scenario_file}"
    if "/" in scenario_file or "\\" in scenario_file or not storage.exists(rel):
        raise FileNotFoundError(f"The scenario file {scenario_file} was not found.")
    return rel


def scenario_links(storage, scenario_file: str) -> dict:
    """The links of the saved scenario ``scenarios/<scenario_file>`` as
    :func:`classify_links` gives them: ``{"scenario_uri", "links",
    "skipped_files"}``. Raises FileNotFoundError when there is no such file."""
    rel = _scenario_file(storage, scenario_file)
    scn = Graph().parse(data=storage.read_text(rel), format="turtle")
    replica, schema, skipped = _workspace(storage)
    scenarios = sorted(scn.subjects(RDF.type, DICI.Scenario), key=str)
    links = [e for s in scenarios
             for e in classify_links(scn, replica, s, ontology_graph=schema)]
    return {"scenario_uri": str(scenarios[0]) if scenarios else None,
            "links": links, "skipped_files": skipped}


def annotate_scenario_file(storage, scenario_file: str, *, save: bool = True,
                           drop_self: bool = False) -> dict:
    """State ``mirrorsLink`` on the links of a saved scenario that lack it
    (:func:`annotate_text`); with ``drop_self`` also remove the links that run
    from a thing to itself (:func:`drop_self_links`). The file is written when
    something changed and ``save`` is on. Returns ``{"ttl", "added",
    "dropped", "saved", "skipped_files"}``."""
    rel = _scenario_file(storage, scenario_file)
    text, dropped = storage.read_text(rel), []
    if drop_self:
        text, dropped = drop_self_links(text)
    ttl, added, skipped = annotate_for_workspace(storage, text)
    changed = bool(added or dropped)
    if changed and save:
        storage.write_text(rel, ttl)
    return {"ttl": ttl, "added": added, "dropped": dropped, "saved": changed and save,
            "skipped_files": skipped}


__all__ = ["annotate_for_workspace", "annotate_scenario_file", "annotate_text",
           "classify_links", "drop_self_links", "mirrored_link", "mirrors_block", "scenario_links",
           "stated_connections"]
