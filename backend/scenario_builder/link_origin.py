# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Which links of a scenario exist outside it.

The replica connects components with ``linksComponent`` sub-properties
(``MFH_1 locatedIn TownCentre``): links that exist in the world. A scenario
connects them with ``ComponentLink`` nodes, which may restate such a link or
state one the replica does not hold. A ComponentLink that restates one says
so with ``mirrorsLink <the property>``; one between two components without
it is assumed for the scenario.

One function decides what a link mirrors (:func:`mirrored_link`). Every writer
states it through :func:`annotate_text`, and :func:`classify_links` compares
what a saved scenario states with what the replica holds now.
"""
from __future__ import annotations

from typing import Optional

from rdflib import Graph, Namespace, URIRef
from rdflib.graph import ReadOnlyGraphAggregate
from rdflib.namespace import RDF

from backend.graphdb.queries.scenarios import scenario_structure
from backend.ontology_kinds import core_graph, is_scenario_class, is_subproperty_of

DICI = Namespace("https://digicities.info/ontology#")


def mirrored_link(view, replica: Graph, source: URIRef, target: URIRef) -> Optional[URIRef]:
    """The ``linksComponent`` sub-property the replica states between
    ``source`` and ``target``, in either direction, or None.

    When it states several, a named property wins over ``linksComponent``
    itself, then one that runs from ``source`` to ``target`` over one that
    runs back, then the first by IRI."""
    found = []
    for backwards, (s, o) in enumerate(((source, target), (target, source))):
        for p in replica.predicates(s, o):
            if isinstance(p, URIRef) and is_subproperty_of(view, p, DICI.linksComponent):
                found.append((p == DICI.linksComponent, backwards, str(p), p))
    return min(found)[3] if found else None


def _states(replica: Graph, prop: URIRef, source: URIRef, target: URIRef) -> bool:
    return (source, prop, target) in replica or (target, prop, source) in replica


def classify_links(scenario_graph: Graph, replica: Graph, scenario: URIRef,
                   *, ontology_graph: Optional[Graph] = None) -> list:
    """One entry per ComponentLink of ``scenario``, ordered by IRI:
    ``{"link", "source", "target", "kind", "mirrors", "in_replica", "problem"}``.

    ``kind`` is what the scenario states: ``membership`` (from the scenario to
    a component), ``real`` (the link names what it mirrors) or ``assumed``.
    ``in_replica`` is what the replica holds between the two now. ``problem``
    says where the two disagree: the link names a property the replica does
    not state between them, or the replica states one the link does not name."""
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
                 "in_replica": None, "problem": None}
        if source == scenario or any(is_scenario_class(view, t)
                                     for t in scn.objects(source, RDF.type)):
            entry["kind"] = "membership"
            if stated:
                entry["problem"] = ("a link from a scenario to a component states membership "
                                    "and mirrors nothing")
            out.append(entry)
            continue
        held = mirrored_link(view, replica, source, target)
        entry["in_replica"] = str(held) if held is not None else None
        entry["kind"] = "real" if stated else "assumed"
        wrong = [p for p in stated if not _states(replica, p, source, target)]
        if wrong:
            entry["problem"] = (f"the link says it mirrors {wrong[0]}, which the replica does "
                                "not state between the two")
        elif held is not None and not stated:
            entry["problem"] = (f"the replica states {held} between the two; the link does "
                                "not say so")
        out.append(entry)
    return out


def annotate_text(ttl_text: str, replica: Graph,
                  *, ontology_graph: Optional[Graph] = None) -> tuple:
    """``(ttl, added)``: the scenario Turtle with ``mirrorsLink`` stated on
    every ComponentLink that has none and whose two components the replica
    links. ``added`` lists ``{"link", "mirrors"}``. A link that already names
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


def annotate_scenario_file(storage, scenario_file: str, *, save: bool = True) -> dict:
    """State ``mirrorsLink`` on the links of a saved scenario that lack it
    (:func:`annotate_text`), and write the file when something was added and
    ``save`` is on. Returns ``{"ttl", "added", "saved", "skipped_files"}``."""
    rel = _scenario_file(storage, scenario_file)
    ttl, added, skipped = annotate_for_workspace(storage, storage.read_text(rel))
    if added and save:
        storage.write_text(rel, ttl)
    return {"ttl": ttl, "added": added, "saved": bool(added and save),
            "skipped_files": skipped}


__all__ = ["annotate_for_workspace", "annotate_scenario_file", "annotate_text",
           "classify_links", "mirrored_link", "mirrors_block", "scenario_links"]
