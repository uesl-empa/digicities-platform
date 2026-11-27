# SPDX-License-Identifier: Apache-2.0

"""What a node, class or predicate IS, read from the ontology hierarchy.

Never from its name. ``GroundFloorArea`` is an attribute class although its
name has no "Attribute" in it; ``hasTurbineAttribute`` is an attribute link
because it is ``rdfs:subPropertyOf* dici_onto:hasAttribute``, not because of
how it is spelt. Every question here is answered with ``rdfs:subClassOf*`` /
``rdfs:subPropertyOf*`` over the graph you pass in.

The graph you pass usually holds instance data only. ``with_core(g)`` returns a
read-only view of ``g`` plus the vendored core ontology and its modules, so
the hierarchy is there; pass a graph that also holds the workspace extension when extension
classes matter.

``AttributeKind`` is the closed set of value shapes the editors and emitters
know how to read and write. A node's kind comes from ``attribute_kind`` (or
``kind_for_class`` for a kind class IRI a SPARQL query already returned);
code then dispatches on the enum member, never on a class name.
"""
from __future__ import annotations

import os
import re
from enum import Enum
from pathlib import Path
from typing import Dict, Iterable, Optional, Set

from rdflib import OWL, RDF, RDFS, Graph, Namespace, URIRef
from rdflib.graph import ReadOnlyGraphAggregate

DICI = Namespace("https://digicities.info/ontology#")


class AttributeKind(str, Enum):
    """The value shape of an attribute. The value is the editor's kind tag."""
    PHYSICAL = "Physical"
    DYNAMIC = "Dynamic"
    CATEGORICAL = "Categorical"
    EVENT = "Event"
    CURVE = "Curve"
    SIMPLE_COST = "SimpleCost"
    UNIT_BASED_COST = "UnitBasedCost"
    RESOURCE = "Resource"
    SIMPLE_VALUE = "SimpleValue"
    CUSTOM_PHYSICAL_RATIO = "CustomPhysicalRatio"
    GEOSPATIAL = "Geospatial"
    ANNOTATION = "Annotation"
    # Typed IdentifierAttribute, or the object of a
    # ``rdfs:subPropertyOf* dici_onto:hasIdentifier`` link.
    IDENTIFIER = "Identifier"

    @property
    def class_uri(self) -> Optional[URIRef]:
        return KIND_CLASS.get(self)

    # A member written into Turtle, a message or a file is its tag, never
    # "AttributeKind.CURVE".
    def __str__(self) -> str:
        return self.value

    def __format__(self, spec: str) -> str:
        return format(self.value, spec)


# Core class of each kind, in precedence order: when a node is typed under
# more than one kind class, the first one listed wins. The specific value
# shapes come before the generic Physical quantity and the Resource branch of
# the ComponentAttribute tree.
KIND_CLASS = {
    AttributeKind.CATEGORICAL: DICI.CategoricalAttribute,
    AttributeKind.EVENT: DICI.EventAttribute,
    AttributeKind.CURVE: DICI.CurveAttribute,
    AttributeKind.DYNAMIC: DICI.DynamicAttribute,
    AttributeKind.UNIT_BASED_COST: DICI.UnitBasedCostAttribute,
    AttributeKind.SIMPLE_COST: DICI.SimpleCostAttribute,
    AttributeKind.CUSTOM_PHYSICAL_RATIO: DICI.CustomPhysicalRatioAttribute,
    AttributeKind.GEOSPATIAL: DICI.GeospatialAttribute,
    AttributeKind.IDENTIFIER: DICI.IdentifierAttribute,
    AttributeKind.ANNOTATION: DICI.AnnotationAttribute,
    AttributeKind.SIMPLE_VALUE: DICI.SimpleValueAttribute,
    AttributeKind.PHYSICAL: DICI.PhysicalAttribute,
    AttributeKind.RESOURCE: DICI.DataPathAttribute,
}
_KIND_BY_CLASS = {uri: kind for kind, uri in KIND_CLASS.items()}


def _ontology_dir() -> Path:
    env_dir = os.environ.get("ONTOLOGY_DIR")
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parents[1] / "data" / "ontology"


def core_graph() -> Graph:
    """The vendored core ontology and the modules in force (parsed once per set).

    The modules are those a session set (``ontology_modules.use_modules``), else
    every vendored one: a module only adds terms, so a superset never changes
    what a term of the core is."""
    from backend import ontology_modules
    return ontology_modules.graph(_ontology_dir())


def with_core(g: Graph) -> Graph:
    """A read-only view of ``g`` plus the core ontology."""
    return ReadOnlyGraphAggregate([g, core_graph()])


def superclasses(g: Graph, cls: URIRef) -> Set[URIRef]:
    """``cls`` and every class it is ``rdfs:subClassOf+``."""
    return set(g.transitive_objects(URIRef(cls), RDFS.subClassOf))


def superclass_distances(g: Graph, cls: URIRef) -> Dict[URIRef, int]:
    """``cls`` and every class above it, each with the length of the shortest
    ``rdfs:subClassOf`` path to it (``cls`` itself is 0, a direct parent 1)."""
    start = URIRef(cls)
    dist = {start: 0}
    frontier = [start]
    while frontier:
        nxt = []
        for c in frontier:
            for sup in g.objects(c, RDFS.subClassOf):
                if isinstance(sup, URIRef) and sup not in dist:
                    dist[sup] = dist[c] + 1
                    nxt.append(sup)
        frontier = nxt
    return dist


def superproperties(g: Graph, prop: URIRef) -> Set[URIRef]:
    """``prop`` and every property it is ``rdfs:subPropertyOf+``."""
    return set(g.transitive_objects(URIRef(prop), RDFS.subPropertyOf))


def is_subclass_of(g: Graph, cls: URIRef, sup: URIRef) -> bool:
    """``cls rdfs:subClassOf* sup``."""
    return URIRef(sup) in superclasses(g, cls)


def is_subproperty_of(g: Graph, prop: URIRef, sup: URIRef) -> bool:
    """``prop rdfs:subPropertyOf* sup``."""
    return URIRef(sup) in superproperties(g, prop)


def is_attribute_class(g: Graph, cls: URIRef) -> bool:
    return is_subclass_of(g, cls, DICI.Attribute)


def is_component_class(g: Graph, cls: URIRef) -> bool:
    return is_subclass_of(g, cls, DICI.Component)


def is_attribute_predicate(g: Graph, prop: URIRef) -> bool:
    """Links a thing to one of its attributes (identifiers included)."""
    return is_subproperty_of(g, prop, DICI.hasAttribute)


def is_identifier_predicate(g: Graph, prop: URIRef) -> bool:
    return is_subproperty_of(g, prop, DICI.hasIdentifier)


def is_link_predicate(g: Graph, prop: URIRef) -> bool:
    """Links one component to another."""
    return is_subproperty_of(g, prop, DICI.linksComponent)


def is_attribute_node(g: Graph, node: URIRef) -> bool:
    return any(is_attribute_class(g, t) for t in g.objects(URIRef(node), RDF.type))


def kind_for_class(cls: URIRef) -> Optional[AttributeKind]:
    """The kind whose kind class IS ``cls`` (exact IRI), else None. For kind
    class IRIs a ``rdfs:subClassOf*`` query has already returned."""
    return _KIND_BY_CLASS.get(URIRef(cls))


def attribute_kind(g: Graph, types: Iterable[URIRef],
                   predicate: Optional[URIRef] = None) -> Optional[AttributeKind]:
    """The kind of an attribute typed ``types`` (and reached via ``predicate``,
    if given): the first kind in precedence order whose class one of the types
    is ``rdfs:subClassOf*``. An identifier link makes it IDENTIFIER."""
    if predicate is not None and is_identifier_predicate(g, predicate):
        return AttributeKind.IDENTIFIER
    reached: Set[URIRef] = set()
    for t in types:
        reached |= superclasses(g, t)
    for kind, cls in KIND_CLASS.items():
        if cls in reached:
            return kind
    return None


def kind_of_node(g: Graph, node: URIRef,
                 predicate: Optional[URIRef] = None) -> Optional[AttributeKind]:
    """``attribute_kind`` of an attribute node from its ``rdf:type``s in ``g``."""
    return attribute_kind(g, g.objects(URIRef(node), RDF.type), predicate)


def is_instance_of(g: Graph, node: URIRef, cls: URIRef) -> bool:
    """``node rdf:type/rdfs:subClassOf* cls``."""
    return any(is_subclass_of(g, t, cls) for t in g.objects(URIRef(node), RDF.type))


def is_scenario_class(g: Graph, cls: URIRef) -> bool:
    return is_subclass_of(g, cls, DICI.Scenario)


def is_component_link_class(g: Graph, cls: URIRef) -> bool:
    return is_subclass_of(g, cls, DICI.ComponentLink)


def is_time_series_predicate(g: Graph, prop: URIRef) -> bool:
    """Links an attribute to a TimeSeries node (historic / live / future)."""
    return is_subproperty_of(g, prop, DICI.hasTimeSeries)


def is_time_series_reference_predicate(g: Graph, prop: URIRef) -> bool:
    """Holds a time series reference (a path or URL literal)."""
    return is_subproperty_of(g, prop, DICI.hasTimeSeriesReference)


def is_attribute_value_predicate(g: Graph, prop: URIRef) -> bool:
    """Holds an attribute's own value (categorical, temporal, annotation, ...)."""
    return is_subproperty_of(g, prop, DICI.hasAttributeValue)


def namespace_of(iri) -> Optional[str]:
    """The namespace an IRI's local name hangs off: everything up to and
    including its last ``#`` or ``/``. None when there is no local name."""
    s = str(iri)
    cut = max(s.rfind("#"), s.rfind("/"))
    return s[:cut + 1] if 0 <= cut < len(s) - 1 else None


def in_namespace(iri, ns) -> bool:
    """The IRI's namespace IS ``ns`` (exact equality, never a prefix test, so
    ``dici_onto:`` does not swallow ``https://digicities.info/ontology#x/y``)."""
    return namespace_of(iri) == str(ns)


def in_dici_namespace(iri) -> bool:
    """A term of the DigiCities vocabulary namespace. What the term IS comes
    from the hierarchy; this only says whose vocabulary it belongs to."""
    return in_namespace(iri, DICI)


def dici_local_name(iri) -> Optional[str]:
    """The local name of a ``dici_onto:`` term, else None."""
    return str(iri)[len(str(DICI)):] if in_dici_namespace(iri) else None


SKOS = Namespace("http://www.w3.org/2004/02/skos/core#")


def categorical_individuals(g: Graph, attr_class: URIRef) -> Set[URIRef]:
    """The declared values of a categorical attribute class: the named
    individuals typed with it or with a subclass of it."""
    attr_class = URIRef(attr_class)
    return {s for s in g.subjects(RDF.type, OWL.NamedIndividual)
            if isinstance(s, URIRef)
            and any(is_subclass_of(g, t, attr_class) for t in g.objects(s, RDF.type)
                    if isinstance(t, URIRef))}


def resolve_category(g: Graph, attr_class: URIRef, value) -> Optional[URIRef]:
    """The declared value of ``attr_class`` that a data value names: the one
    individual whose ``skos:notation`` (the code it has in the data) equals the
    value exactly, else the one whose ``rdfs:label`` does. None when no declared
    value, or more than one, carries it. Record values are data, so exact
    equality on a stated notation or label is the match; the IRI is never read
    for it. A cell may also hold the value itself, its whole IRI (a replica
    loaded from a graph and written back to a workbook carries its values so).
    A whole number read as a decimal names the same code: a code column with
    empty cells is read as decimals, so the code ``4`` arrives as ``4.0``."""
    text = str(value).strip()
    candidates = categorical_individuals(g, attr_class)
    # Only text shaped like an IRI is tried as one: rdflib warns that a value with
    # a space (`Bahnhof Wiedikon`) "will break" when it is merely tested.
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:\S+", text) and URIRef(text) in candidates:
        return URIRef(text)
    whole = re.fullmatch(r"(-?\d+)\.0+", text)
    for written in (text, whole.group(1)) if whole else (text,):
        for prop in (SKOS.notation, RDFS.label):
            hits = {i for i in candidates if any(str(o) == written for o in g.objects(i, prop))}
            if len(hits) == 1:
                return hits.pop()
            if hits:
                return None
    return None


def category_code(g: Graph, individual: URIRef) -> Optional[str]:
    """What a payload sends for a declared value: its one ``skos:notation`` (the
    code the source data and the model use), else its one ``rdfs:label``. None
    when the graph states neither (data written before values were declared)."""
    for prop in (SKOS.notation, RDFS.label):
        values = {str(o) for o in g.objects(URIRef(individual), prop)}
        if len(values) == 1:
            return values.pop()
    return None


def category_items(value) -> list:
    """The values one categorical cell states. A categorical attribute may hold
    several declared values (Calliope's CHP: `carrier_out: [electricity, heat]`);
    the graph then links the attribute node to each value node with its own
    ``hasCategoricalValue``. A workbook cell carries such a list as its JSON text
    (``["electricity", "heat"]``), only as transport between files. One plain
    value is a list of one; an empty cell or list is no value."""
    import json as _json
    if isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, str) and value.strip().startswith("["):
        try:
            parsed = _json.loads(value)
        except ValueError:
            parsed = None
        items = parsed if isinstance(parsed, list) else [value]
    elif value is None:
        items = []
    else:
        items = [value]
    return [i for i in items if i is not None and str(i).strip() != ""]


def value_iri(attr_class, name: str) -> URIRef:
    """The IRI a NEW declared value of ``attr_class`` gets: a path under the
    attribute's own IRI (``…#SubType/DACSorbentBased``). Each attribute has its
    own values, so a value never collides with a class or with another
    attribute's value, and its name needs no attribute prefix. Values declared
    before (``dici_onto:CCGT``) keep their IRIs: every reader finds a value by
    its type, notation and label, never by how its IRI is spelt."""
    return URIRef(f"{attr_class}/{name}")


def category_label(g: Graph, individual) -> str:
    """What a person reads for a declared value: its ``rdfs:label``, else its
    ``skos:notation``, else the last segment of its IRI (data written before
    values carried labels)."""
    for prop in (RDFS.label, SKOS.notation):
        for o in g.objects(URIRef(individual), prop):
            return str(o)
    s = str(individual)
    ns = namespace_of(s)
    return s[len(ns):] if ns else s


def _register_yaml() -> None:
    """yaml.safe_dump writes a member as its tag (contracts and specs are YAML)."""
    try:
        import yaml
    except ImportError:  # yaml is optional for the platform core
        return
    yaml.SafeDumper.add_representer(
        AttributeKind, lambda dumper, kind: dumper.represent_str(kind.value))


_register_yaml()
