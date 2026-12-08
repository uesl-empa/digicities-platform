# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A scenario based on another, with some attribute values overridden.

A variant is a thin scenario: it names the scenario it is based on
(``basedOn``), states the same structure (the parent's components and
ComponentLinks, since a scenario's structure is its own), and carries one
override node per changed attribute::

    <attr_Variant> a <the attribute's classes> ;
        qudt:value 3.0 ; qudt:unit unit:MegaW ;
        dici_onto:supersedesAttribute <attr> ;
        dici_onto:usedInScenario <variant> .

Everything it does not override it inherits: the replica's values and the
overrides of the scenarios it is based on
(``backend.graphdb.queries.scenarios.materialize_scenario_graphs``).

The rules are about the shape of the attribute, never about a class or a
workspace:

* an override keeps the attribute's classes, unit and currency and replaces
  its one value, written with the predicate the attribute already uses;
* a number replaces a number; a category must be a declared value of the
  attribute's class;
* an override always supersedes the replica attribute, also when a parent
  scenario already overrides it, so removing the parent's override later
  leaves this one valid;
* an attribute may be overridden once per scenario;
* an attribute that holds no single value (a curve, a series, a date) is
  refused: nothing is written rather than something lossy.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.graph import ReadOnlyGraphAggregate
from rdflib.namespace import DCTERMS, RDF, RDFS, XSD

from backend.graphdb.queries.scenarios import (
    _DICI as DICI, materialize_scenario_graphs, scenario_structure,
)
from backend.ontology_kinds import (
    AttributeKind, categorical_individuals, category_code, category_items, core_graph,
    dici_local_name, in_dici_namespace, is_attribute_class, is_attribute_node, is_attribute_predicate,
    is_subproperty_of, kind_for_class, kind_of_node, resolve_category, superclasses,
)

from . import scenario_uri_for

QUDT_VALUE = URIRef("http://qudt.org/schema/qudt/value")
QUDT_UNIT = URIRef("http://qudt.org/schema/qudt/unit")
_INTEGER_TYPES = {XSD.integer, XSD.int, XSD.long, XSD.short, XSD.nonNegativeInteger,
                  XSD.positiveInteger}
_FLOAT_TYPES = {XSD.double, XSD.float}


class VariantError(ValueError):
    """The variant cannot be written as asked; the message says why."""


def _iri_like(text: str) -> bool:
    return text.startswith(("http://", "https://", "urn:"))


def _name(term) -> str:
    return dici_local_name(term) or str(term)


def _root(scn: Graph, node: URIRef) -> URIRef:
    """The replica attribute ``node`` finally stands for: ``supersedesAttribute``
    followed to its end."""
    seen = {node}
    while True:
        nxt = next((o for o in scn.objects(node, DICI.supersedesAttribute)
                    if isinstance(o, URIRef)), None)
        if nxt is None or nxt in seen:
            return node
        seen.add(nxt)
        node = nxt


def _attributes_in_force(parent: Graph, view) -> dict:
    """``{component: {attribute node}}`` of a materialised scenario."""
    out: dict = {}
    pred_is_attr: dict = {}
    for s, p, o in parent:
        if not isinstance(o, URIRef) or not isinstance(s, URIRef):
            continue
        if p not in pred_is_attr:
            pred_is_attr[p] = is_attribute_predicate(view, p)
        if pred_is_attr[p] or (p != DICI.supersedesAttribute and is_attribute_node(view, o)
                               and not is_attribute_node(view, s)):
            out.setdefault(s, set()).add(o)
    return out


def _named(view, by_component: dict, component: URIRef, name: str) -> URIRef:
    """The one attribute of ``component`` typed with the class ``name`` names
    (its IRI, or its ``dici_onto:`` name)."""
    cls = URIRef(name) if _iri_like(name) else DICI["".join(name.split())]
    nodes = by_component.get(component)
    if nodes is None:
        raise VariantError(f"{component} is not a component of the scenario this is based on.")
    hits = sorted(n for n in nodes if (n, RDF.type, cls) in view)
    if len(hits) != 1:
        raise VariantError(
            f"{component} has {len(hits)} attributes of class {cls}; name the attribute by "
            "its IRI." if hits else f"{component} has no attribute of class {cls}.")
    return hits[0]


def _number(old: Literal, value: Any, attribute: URIRef) -> Literal:
    if isinstance(value, bool):
        raise VariantError(f"{attribute} holds a number; {value!r} is not one.")
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise VariantError(f"{attribute} holds a number; {value!r} is not one.") from exc
    if not d.is_finite():
        raise VariantError(f"{attribute} holds a number; {value!r} is not a finite one.")
    if old.datatype in _FLOAT_TYPES:
        return Literal(float(d), datatype=old.datatype)
    if old.datatype in _INTEGER_TYPES and d == d.to_integral_value():
        return Literal(int(d), datatype=old.datatype)
    return Literal(d, datatype=XSD.decimal)


def _literal(old, value: Any, attribute: URIRef) -> Literal:
    """``value`` as a literal of the kind ``old`` is: a number for a number,
    text for text."""
    if _is_number(old):
        return _number(old, value, attribute)
    if isinstance(value, (dict, list)):
        raise VariantError(f"{attribute} holds one value; {value!r} is not one.")
    return Literal(str(value))


def _categories(view, classes: list, value: Any, attribute: URIRef) -> list:
    """The declared values ``value`` names (one, or a list of them)."""
    declared = set()
    for cls in classes:
        declared |= categorical_individuals(view, cls)
    out = []
    for item in category_items(value):
        hit = next((r for r in (resolve_category(view, cls, item) for cls in classes) if r), None)
        if hit is None and not declared:
            # Data written before values were declared: the value is a term the
            # workspace's ontology states, named by its IRI or its name.
            text = str(item).strip()
            term = URIRef(text) if _iri_like(text) else DICI["".join(text.split())]
            if next(view.predicate_objects(term), None) is not None:
                hit = term
        if hit is None:
            allowed = sorted(category_code(view, i) or str(i) for i in declared)
            raise VariantError(
                f"{item!r} is not a declared value of {attribute}"
                + (f"; its values are: {', '.join(allowed)}." if allowed else "."))
        out.append(hit)
    if not out:
        raise VariantError(f"{attribute} needs a value.")
    return out


def _is_number(lit) -> bool:
    return (isinstance(lit, Literal) and not isinstance(lit.toPython(), bool)
            and isinstance(lit.toPython(), (int, float, Decimal)))


def _reading(view, parent: Graph, node: URIRef) -> Optional[dict]:
    """How ``node`` (the attribute in force in a materialised scenario) states
    its value. The writer and the listing both go by this, so what is listed
    is what can be written.

    ``kind`` is ``category``, ``number`` or ``text``; ``types`` are the classes
    an override of it keeps; ``was`` is the value as shown to a person. A
    category also has its attribute ``classes`` and ``as_type`` (the value is
    stated as a type of the node); a value has the predicate ``holding`` it
    and the literal ``old``. None when the attribute holds no single value (a
    curve, a series, a date or several values)."""
    types = [t for t in parent.objects(node, RDF.type)
             if isinstance(t, URIRef) and (not in_dici_namespace(t) or is_attribute_class(view, t))]
    if kind_of_node(view, node) is AttributeKind.CATEGORICAL:
        named = [t for t in types if in_dici_namespace(t) and kind_for_class(t) is None]
        # Data written before values were declared states the category as a
        # type of the node: a term that is no attribute class, or a class
        # below the attribute's own.
        as_type = [t for t in parent.objects(node, RDF.type)
                   if isinstance(t, URIRef) and in_dici_namespace(t)
                   and (t not in types or any(o != t and o in superclasses(view, t)
                                              for o in named))]
        stated = sorted(parent.objects(node, DICI.hasCategoricalValue))
        return {"kind": "category", "types": [t for t in types if t not in as_type],
                "classes": [t for t in named if t not in as_type],
                "as_type": bool(as_type) and not stated,
                "was": ([category_code(view, o) or _name(o) for o in stated]
                        or [_name(t) for t in as_type])}
    holding = [p for p in (QUDT_VALUE, DICI.hasAttributeValue)
               if next(parent.objects(node, p), None) is not None]
    if len(holding) != 1 or len(list(parent.objects(node, holding[0]))) != 1:
        return None
    old = next(parent.objects(node, holding[0]))
    return {"kind": "number" if _is_number(old) else "text", "types": types,
            "holding": holding[0], "old": old, "was": [str(old)]}


def _choices(view, reading: dict) -> list:
    """The values a category may take, as a person names them: the declared
    values' codes, or for a value stated as a type the classes below the
    attribute's own."""
    declared = set()
    for cls in reading["classes"]:
        declared |= categorical_individuals(view, cls)
    if declared:
        return sorted(category_code(view, i) or _name(i) for i in declared)
    if not reading["as_type"]:
        return []
    below = {s for cls in reading["classes"]
             for s in view.transitive_subjects(RDFS.subClassOf, cls)
             if isinstance(s, URIRef) and s != cls}
    return sorted(_name(s) for s in below)


def _override(view, parent: Graph, node: URIRef, root: URIRef, new_uri: URIRef,
              value: Any, scenario: URIRef) -> tuple:
    """``(triples, summary)`` of the override of ``node`` (the attribute in
    force in the parent scenario) holding ``value``."""
    reading = _reading(view, parent, node)
    if reading is None:
        raise VariantError(
            f"{root} holds no single value (a curve, a series, a date or several values); "
            "only a single value or a category can be overridden.")
    types, was = reading["types"], reading["was"]
    replaced = {RDF.type, DICI.usedInScenario, DICI.supersedesAttribute}

    if reading["kind"] == "category":
        new = _categories(view, reading["classes"], value, root)
        triples = [(new_uri, RDF.type, t) for t in types]
        # Written the way the attribute states it, so every reader gives the
        # same value for the override as for the original.
        if not reading["as_type"]:
            triples += [(new_uri, DICI.hasCategoricalValue, c) for c in new]
            shown: Any = [category_code(view, c) or _name(c) for c in new]
        else:
            triples += [(new_uri, RDF.type, c) for c in new]
            shown = [_name(c) for c in new]
        replaced.add(DICI.hasCategoricalValue)
        shown = shown[0] if len(shown) == 1 else shown
    else:
        lit = _literal(reading["old"], value, root)
        triples = [(new_uri, RDF.type, t) for t in types] + [(new_uri, reading["holding"], lit)]
        replaced.add(reading["holding"])
        shown = str(lit)

    for p, o in parent.predicate_objects(node):
        # Where the replaced value came from is not where this one comes from.
        if p in replaced or is_subproperty_of(view, p, DICI.hasReference) or isinstance(o, BNode):
            continue
        triples.append((new_uri, p, o))
    triples += [(new_uri, DICI.supersedesAttribute, root), (new_uri, DICI.usedInScenario, scenario)]
    unit = next(iter(parent.objects(node, QUDT_UNIT)), None)
    return triples, {"attribute": str(root), "override": str(new_uri),
                     "was": was[0] if len(was) == 1 else was, "value": shown,
                     "unit": str(unit) if unit is not None else None}


def build_variant_ttl(scenario_graph: Graph, replica_graph: Graph, based_on: str,
                      scenario_name: str, workspace_id: str, overrides: list,
                      *, ontology_graph: Optional[Graph] = None,
                      description: Optional[str] = None,
                      assumption: Optional[str] = None) -> tuple:
    """``(ttl, changes)``: the Turtle of a scenario named ``scenario_name``
    based on ``based_on``, and one summary per override.

    ``scenario_graph`` holds the workspace's scenarios (the parent and the
    scenarios it is based on), ``replica_graph`` its components. Each override
    is ``{"attribute": <IRI>, "value": ...}``, or names the attribute by its
    class with ``{"component": <IRI>, "attribute": <class name>, "value": ...}``.
    A value is given in the attribute's own unit. ``assumption`` says in words
    why the values differ; it is recorded on the scenario
    (``assumptionApplied``). Raises :class:`VariantError` when the variant
    cannot be written as asked.
    """
    scn, rep = scenario_graph, replica_graph
    parent_uri = URIRef(str(based_on).strip().strip("<>"))
    if not scenario_name.strip():
        raise VariantError("Give the scenario a name.")
    if next(scn.predicate_objects(parent_uri), None) is None:
        raise VariantError(f"The scenario {parent_uri} was not found.")
    new_uri = URIRef(scenario_uri_for(workspace_id, scenario_name.strip()))
    if next(scn.predicate_objects(new_uri), None) is not None:
        raise VariantError(f"A scenario {new_uri} already exists; choose another name.")
    if not overrides:
        raise VariantError("A variant overrides at least one attribute.")

    view = ReadOnlyGraphAggregate(
        [g for g in (scn, rep, ontology_graph) if g is not None] + [core_graph()])
    text = materialize_scenario_graphs(scn, rep, parent_uri, ontology_graph=ontology_graph)
    parent = Graph().parse(data=text, format="turtle") if text else Graph()
    by_component = _attributes_in_force(parent, view)
    in_force = {_root(scn, n): n for nodes in by_component.values() for n in nodes}

    out = Graph()
    for prefix, ns in list(rep.namespaces()) + list(scn.namespaces()):
        out.bind(prefix, ns, replace=True)
    out.add((new_uri, RDF.type, DICI.Scenario))
    out.add((new_uri, RDFS.label, Literal(scenario_name.strip())))
    parent_label = next(iter(scn.objects(parent_uri, RDFS.label)), parent_uri)
    out.add((new_uri, DCTERMS.description,
             Literal(description if description else f"Based on {parent_label}")))
    out.add((new_uri, DICI.basedOn, parent_uri))
    out.add((new_uri, DICI.createdInWorkspace, Literal(workspace_id)))
    if assumption and assumption.strip():
        out.add((new_uri, DICI.assumptionApplied, Literal(assumption.strip())))
    for service in scn.objects(parent_uri, DICI.builtForService):
        out.add((new_uri, DICI.builtForService, service))

    # The structure is the parent's, stated again for this scenario.
    reached, links = scenario_structure(scn, parent_uri)
    for node in sorted(reached - links - {parent_uri}):
        if next(scn.objects(node, DICI.supersedesAttribute), None) is None:
            out.add((node, DICI.usedInScenario, new_uri))
    for i, link in enumerate(sorted(links), start=1):
        new_link = URIRef(f"{new_uri}/ComponentLink_{i}")
        for p, o in scn.predicate_objects(link):
            if p == DICI.usedInScenario:
                continue
            out.add((new_link, p, new_uri if o == parent_uri else o))
        out.add((new_link, DICI.usedInScenario, new_uri))

    tail = str(new_uri).rsplit("/", 1)[-1]
    changes, done = [], set()
    for item in overrides:
        attribute, component = str(item.get("attribute") or "").strip(), item.get("component")
        if not attribute:
            raise VariantError("An override names the attribute it changes.")
        if component:
            node = _named(view, by_component, URIRef(str(component).strip()), attribute)
        else:
            node = in_force.get(_root(scn, URIRef(attribute)))
            if node is None:
                raise VariantError(
                    f"{attribute} is not an attribute of a component of {parent_uri}.")
        root = _root(scn, node)
        if root in done:
            raise VariantError(f"{root} is overridden twice; keep one override.")
        done.add(root)
        if item.get("value") is None:
            raise VariantError(f"The override of {root} states no value.")
        triples, summary = _override(view, parent, node, root, URIRef(f"{root}_{tail}"),
                                     item.get("value"), new_uri)
        for t in triples:
            out.add(t)
        changes.append(summary)
    return out.serialize(format="turtle"), changes


def scenario_filename(scenario_name: str) -> str:
    """The file a scenario of this name is saved as, under ``scenarios/``."""
    return (re.sub(r"[^A-Za-z0-9_.-]", "_", scenario_name.strip()) or "scenario") + ".ttl"


def write_variant(storage, based_on_file: str, scenario_name: str, workspace_id: str,
                  overrides: list, *, filename: str, description: Optional[str] = None,
                  assumption: Optional[str] = None, save: bool = True) -> dict:
    """Write a variant of the saved scenario ``scenarios/<based_on_file>`` into
    the workspace behind ``storage``.

    Returns ``{"ttl", "saved", "scenario_uri", "based_on", "changes",
    "skipped_files"}``; ``saved`` is the file's name, or None when ``save`` is
    off. ``skipped_files`` lists the workspace files that did not parse (their
    data was not available to the variant). Raises :class:`VariantError`."""
    from backend.api_submission.materialize import workspace_schema

    skipped: list = []
    parent, scn, rep = _workspace_graphs(storage, based_on_file, skipped)
    rel = f"scenarios/{filename}"
    if storage.exists(rel):
        raise VariantError(f"A scenario file {filename} already exists; choose another name.")
    ttl, changes = build_variant_ttl(
        scn, rep, parent, scenario_name, workspace_id, overrides,
        ontology_graph=workspace_schema(storage, skipped=skipped), description=description,
        assumption=assumption)
    if save:
        storage.write_text(rel, ttl)
    return {"ttl": ttl, "saved": filename if save else None,
            "scenario_uri": scenario_uri_for(workspace_id, scenario_name.strip()),
            "based_on": str(parent), "changes": changes, "skipped_files": skipped}


def load_turtle(storage, pattern: str, skipped: list) -> Graph:
    """The workspace files matching ``pattern`` as one graph. A file that does
    not parse is left out and added to ``skipped`` with the reason."""
    g = Graph()
    for path in storage.glob(pattern):
        try:
            g.parse(data=storage.read_text(path), format="turtle")
        except (OSError, SyntaxError, ValueError) as exc:
            skipped.append({"file": path, "error": f"{type(exc).__name__}: {exc}"})
    return g


def _workspace_graphs(storage, scenario_file: str, skipped: list) -> tuple:
    """``(scenario, scenarios graph, replica graph)`` for the saved scenario
    ``scenarios/<scenario_file>`` of the workspace behind ``storage``. Files
    that do not parse are added to ``skipped``."""
    rel = f"scenarios/{scenario_file}"
    if "/" in scenario_file or "\\" in scenario_file or not storage.exists(rel):
        raise VariantError(f"The scenario file {scenario_file} was not found.")
    own = Graph().parse(data=storage.read_text(rel), format="turtle")
    declared = sorted(own.subjects(RDF.type, DICI.Scenario))
    if not declared:
        raise VariantError(f"{scenario_file} declares no scenario.")

    scn = load_turtle(storage, "scenarios/*.ttl", skipped) if storage.exists("scenarios") else Graph()
    rep = (load_turtle(storage, "ingestion/output/*.ttl", skipped)
           if storage.exists("ingestion/output") else Graph())
    return declared[0], scn, rep


def overridable_attributes(scenario_graph: Graph, replica_graph: Graph, scenario: str,
                           *, ontology_graph: Optional[Graph] = None) -> list:
    """What a variant of ``scenario`` may override: one entry per component
    with the attributes that hold a single value or a category.

    Each attribute is ``{"attribute", "name", "kind", "value", "unit",
    "choices", "overridden"}``: ``attribute`` is the IRI an override names,
    ``value`` the value in force in the scenario (its own overrides and those
    it inherits applied), ``choices`` the values a category may take, and
    ``overridden`` says the value in force is itself an override. Attributes
    the writer would refuse (a curve, a series, a date) are left out."""
    scn, rep = scenario_graph, replica_graph
    uri = URIRef(str(scenario).strip().strip("<>"))
    if next(scn.predicate_objects(uri), None) is None:
        raise VariantError(f"The scenario {uri} was not found.")
    view = ReadOnlyGraphAggregate(
        [g for g in (scn, rep, ontology_graph) if g is not None] + [core_graph()])
    text = materialize_scenario_graphs(scn, rep, uri, ontology_graph=ontology_graph)
    parent = Graph().parse(data=text, format="turtle") if text else Graph()

    out = []
    for component, nodes in sorted(_attributes_in_force(parent, view).items()):
        rows = []
        for node in sorted(nodes):
            root = _root(scn, node)
            reading = _reading(view, parent, node)
            if reading is None:
                continue
            own = [t for t in reading.get("classes") or reading["types"]
                   if in_dici_namespace(t) and kind_for_class(t) is None]
            unit = next(iter(parent.objects(node, QUDT_UNIT)), None)
            was = reading["was"]
            rows.append({
                "attribute": str(root),
                "name": _name(sorted(own)[0]) if own else str(root).rsplit("/", 1)[-1],
                "kind": reading["kind"],
                "value": was[0] if len(was) == 1 else (was or None),
                "unit": str(unit) if unit is not None else None,
                "choices": _choices(view, reading) if reading["kind"] == "category" else [],
                "overridden": node != root,
            })
        if not rows:
            continue
        kinds = sorted(_name(t) for t in parent.objects(component, RDF.type)
                       if isinstance(t, URIRef) and in_dici_namespace(t))
        label = next(iter(parent.objects(component, RDFS.label)), None)
        out.append({"uri": str(component),
                    "label": str(label) if label is not None else str(component).rsplit("/", 1)[-1],
                    "type": kinds[0] if kinds else None,
                    "attributes": sorted(rows, key=lambda r: r["name"])})
    return out


def list_overridable(storage, scenario_file: str) -> dict:
    """:func:`overridable_attributes` for the saved scenario
    ``scenarios/<scenario_file>`` of the workspace behind ``storage``:
    ``{"scenario_uri", "components", "skipped_files"}``."""
    from backend.api_submission.materialize import workspace_schema

    skipped: list = []
    scenario, scn, rep = _workspace_graphs(storage, scenario_file, skipped)
    components = overridable_attributes(
        scn, rep, scenario, ontology_graph=workspace_schema(storage, skipped=skipped))
    return {"scenario_uri": str(scenario), "components": components, "skipped_files": skipped}


__all__ = ["VariantError", "build_variant_ttl", "list_overridable", "load_turtle",
           "overridable_attributes", "scenario_filename", "write_variant"]
