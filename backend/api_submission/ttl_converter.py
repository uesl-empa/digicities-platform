# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Pure TTL -> service-payload converter (no Streamlit).

Extracted from the API submission Convert tab so the same conversion can run
outside the UI: in notebooks, tests, and from the command line. The Streamlit
tab (components/api_submission_module/ttl_convert.py) imports from here, so this
module is the single source of truth for the conversion logic.

It walks a scenario's ComponentLink graph and applies a service template's
attribute -> ontology-term mapping, producing the JSON/YAML payload a service
receives.

CLI:
    python -m backend.api_submission.ttl_converter <template.yaml> <scenario.ttl>
"""
import json
import math
import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional

import yaml

from backend.service_requirements.contract import (
    NON_PAYLOAD_KEYS, UNITS_IN_PAYLOAD_KEY, UNITS_KEY, ValueSpec, leaf_reference,
    parse_link, parse_reference, parse_value_spec, refusal_reason, refused,
)
from backend.unit_conversion import UnitRefused, convert, convert_cost, same_unit
from backend.units import unit_local_name

try:
    import rdflib
    from rdflib import Graph, URIRef, Literal, Namespace
    from rdflib.graph import ReadOnlyGraphAggregate
    from rdflib.namespace import RDF, RDFS, XSD
    RDFLIB_AVAILABLE = True

    from backend.ontology_kinds import (
        AttributeKind, category_code, core_graph, in_dici_namespace, is_attribute_class,
        is_attribute_node, is_attribute_predicate, is_component_link_class,
        is_scenario_class, is_subproperty_of, is_time_series_reference_predicate,
        kind_of_node, superclasses,
    )
except ImportError:
    RDFLIB_AVAILABLE = False

yaml.add_representer(
    OrderedDict,
    lambda dumper, data: dumper.represent_mapping("tag:yaml.org,2002:map", data.items()),
)


# A value read from the data carries the unit it is in until the payload is
# finished (``finish_payload``), which moves every unit into the ``units`` block.
# The value is still a number or a string, so validation, cleaning and JSON see
# it as one.
class _FloatWithUnit(float):
    unit: Any = None


class _IntWithUnit(int):
    unit: Any = None


class _StrWithUnit(str):
    unit: Any = None


_WITH_UNIT = (_FloatWithUnit, _IntWithUnit, _StrWithUnit)
_PLAIN = {_FloatWithUnit: float, _IntWithUnit: int, _StrWithUnit: str}

for _cls, _plain in _PLAIN.items():
    for _dumper in (yaml.Dumper, yaml.SafeDumper):
        yaml.add_representer(_cls, lambda d, v, p=_plain: d.represent_data(p(v)), Dumper=_dumper)


def _with_unit(value: Any, unit: Any) -> Any:
    """``value`` carrying ``unit`` (a QUDT code, or for a cost
    ``{"per": ..., "currency": ...}``). A value with no unit, a flag or a list
    is returned as it is."""
    if not unit or isinstance(value, bool):
        return value
    for base, cls in ((float, _FloatWithUnit), (int, _IntWithUnit), (str, _StrWithUnit)):
        if isinstance(value, base):
            out = cls(_PLAIN.get(type(value), base)(value))
            out.unit = unit
            return out
    return value


def _code(iri: Any) -> str:
    """The code of a QUDT unit or currency IRI (``KiloW``, ``CHF``), '' for none.
    A legacy ``iso4217:CHF`` currency gives ``CHF`` too."""
    return unit_local_name(str(iri)).rsplit(":", 1)[-1] if iri is not None else ""


def preprocess_ttl_content(ttl_content: str) -> str:
    """Preprocess TTL content to fix common syntax issues."""
    lines = ttl_content.split('\n')
    processed_lines = []
    in_multiline_string = False
    current_string_lines = []
    string_delimiter = None

    i = 0
    while i < len(lines):
        line = lines[i]

        if not in_multiline_string:
            if 'qudt:value' in line and ('"[' in line or "\"[" in line):
                quote_count = line.count('"')
                if quote_count % 2 == 1:
                    in_multiline_string = True
                    current_string_lines = [line]
                    string_delimiter = '"'
                else:
                    processed_lines.append(line)
            else:
                processed_lines.append(line)
        else:
            current_string_lines.append(line)
            if string_delimiter in line:
                quote_count = line.count(string_delimiter)
                if quote_count % 2 == 1:
                    fixed_string_line = fix_multiline_string_value(current_string_lines)
                    processed_lines.append(fixed_string_line)
                    in_multiline_string = False
                    current_string_lines = []
                    string_delimiter = None
        i += 1

    if in_multiline_string and current_string_lines:
        fixed_string_line = fix_multiline_string_value(current_string_lines)
        processed_lines.append(fixed_string_line)

    return '\n'.join(processed_lines)


def fix_multiline_string_value(lines: List[str]) -> str:
    """Fix multiline string values."""
    if not lines:
        return ""

    first_line = lines[0]
    if 'qudt:value' not in first_line:
        return first_line

    parts = first_line.split('qudt:value', 1)
    prefix = parts[0] + 'qudt:value'

    string_content = ""
    if len(parts) > 1:
        value_part = parts[1].strip()
        if value_part.startswith('"'):
            string_content = value_part[1:]

        for line in lines[1:]:
            string_content += '\n' + line

        if '"' in string_content:
            quote_pos = string_content.rfind('"')
            trailing_part = string_content[quote_pos + 1:]
            string_content = string_content[:quote_pos]
        else:
            trailing_part = " ;"

    string_content = string_content.replace('\r\n', '\n').replace('\r', '\n')

    if '[' in string_content and ']' in string_content:
        cleaned = re.sub(r'\s+', ' ', string_content.strip())
        cleaned = cleaned.replace('[ ', '[').replace(' ]', ']')
        cleaned = cleaned.replace('"', '\\"')
        return f'{prefix} "{cleaned}"{trailing_part}'
    else:
        escaped = string_content.replace('\n', '\\n').replace('"', '\\"')
        return f'{prefix} "{escaped}"{trailing_part}'


class RobustTTL2YAMLProcessor:
    """
    Fixed processor that handles unlimited levels of CL links while preserving
    all existing functionality for implicit component references and TTL processing.
    Now properly handles nested link specifications within link templates.
    Modified to always return arrays for all link results.
    """

    def __init__(self, ontology_graph: Optional["Graph"] = None):
        if not RDFLIB_AVAILABLE:
            raise ImportError("rdflib is required for TTL processing")

        self.g = Graph()
        # What a node or class IS is read from the ontology hierarchy: the
        # scenario data, the workspace schema when the caller has it, and the
        # vendored core (always). Built once the TTL is parsed.
        self.ontology_graph = ontology_graph
        self.view = None
        self.DICI = Namespace("https://digicities.info/ontology#")
        self.QUDT = Namespace("http://qudt.org/schema/qudt/")
        self.current_scenario = None
        self.debug = False

        # Indexes and caches
        self.typed_nodes = []       # every typed node except scenarios and links
        self.component_links = []
        self._classes_cache = {}    # node -> every class it is an instance of
        self._instances_cache = {}  # template class name -> its instances

    def process(self, template_content: Dict, ttl_source: str, is_ttl_file: bool = True, debug: bool = False) -> OrderedDict:
        """Main processing method."""
        self.debug = debug

        # Parse TTL
        try:
            if is_ttl_file:
                with open(ttl_source, 'r', encoding='utf-8') as f:
                    ttl_content = f.read()
                fixed_content = preprocess_ttl_content(ttl_content)
                self.g.parse(data=fixed_content, format="turtle")
            else:
                fixed_content = preprocess_ttl_content(ttl_source)
                self.g.parse(data=fixed_content, format="turtle")
        except Exception as e:
            if self.debug:
                print(f"Error parsing TTL: {e}")
            raise e

        self.view = ReadOnlyGraphAggregate(
            [g for g in (self.g, self.ontology_graph) if g is not None] + [core_graph()])

        # Find scenario
        scenarios = list(self.g.subjects(RDF.type, self.DICI.Scenario))
        if not scenarios:
            raise ValueError("No scenario found in TTL")
        self.current_scenario = scenarios[0]

        if self.debug:
            print(f"Found scenario: {self.current_scenario}")

        # Build indexes
        self._build_indexes()

        # 'connection' (where the service listens) and the control lists
        # (optional/derived/required_attributes) describe the contract; they are
        # not part of the payload the service receives - drop them first.
        if isinstance(template_content, dict):
            template_content = {k: v for k, v in template_content.items()
                                if k not in NON_PAYLOAD_KEYS}

        # Process template
        return self._process_value(template_content, context_component=None)

    def _build_indexes(self):
        """Build indexes of components and links for efficient lookup."""
        # Every typed node except the scenario and its ComponentLinks (by the
        # hierarchy), ordered by IRI: graph order depends on how the scenario
        # was materialized, and the payload must not change from run to run.
        # Which template class a node answers to is asked per class
        # (``_is_a``), never read off a name.
        self.typed_nodes = []
        self._classes_cache = {}
        self._instances_cache = {}
        for s in sorted(set(self.g.subjects(RDF.type, None)), key=str):
            if any(is_scenario_class(self.view, t) or is_component_link_class(self.view, t)
                   for t in self.g.objects(s, RDF.type)):
                continue
            self.typed_nodes.append(s)

        # Index component links, ordered by their ends for the same reason.
        self.component_links = []
        for link in self.g.subjects(RDF.type, self.DICI.ComponentLink):
            sources = sorted(self.g.objects(link, self.DICI.hasInputEntity), key=str)
            targets = sorted(self.g.objects(link, self.DICI.linksInputyEntityTo), key=str)
            if sources and targets:
                self.component_links.append({
                    'source': sources[0],
                    'target': targets[0]
                })
        self.component_links.sort(key=lambda link: (str(link['source']), str(link['target'])))

        if self.debug:
            print(f"Indexed {len(self.typed_nodes)} typed nodes")
            print(f"Indexed {len(self.component_links)} links")

    # A template names classes and properties by their dici_onto: local name
    # (``WindTurbine.HubHeight``). The token becomes that IRI; a token that
    # cannot be a local name names nothing.
    _LOCAL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")

    def _term(self, name: str) -> Optional[URIRef]:
        """The dici_onto: IRI a template token names, or None."""
        if not isinstance(name, str) or not self._LOCAL_NAME.fullmatch(name):
            return None
        return self.DICI[name]

    def _classes_of(self, node) -> set:
        """Every class ``node`` is an instance of: its rdf:types and their
        superclasses in the data, the workspace schema and the core."""
        cached = self._classes_cache.get(node)
        if cached is None:
            cached = set()
            for t in self.g.objects(node, RDF.type):
                cached |= superclasses(self.view, t)
            self._classes_cache[node] = cached
        return cached

    def _is_a(self, node, type_name: str) -> bool:
        """``node`` is an instance of the class the template names."""
        cls = self._term(type_name)
        return cls is not None and cls in self._classes_of(node)

    def _instances_of(self, type_name: str) -> List[URIRef]:
        """Every indexed node that is an instance of the named class."""
        if type_name not in self._instances_cache:
            self._instances_cache[type_name] = [
                n for n in self.typed_nodes if self._is_a(n, type_name)]
        return self._instances_cache[type_name]

    def _type_label(self, node) -> str:
        """The node's asserted classes, for debug output only."""
        return ", ".join(sorted(self._extract_name(str(t)) for t in self.g.objects(node, RDF.type)))

    def _process_value(self, value: Any, context_component: Optional[URIRef]) -> Any:
        """Process any value based on its type and context."""

        if self.debug:
            print(f"\n_process_value called with context: {self._extract_name(str(context_component)) if context_component else 'None'}")
            print(f"Value type: {type(value)}")
            if isinstance(value, dict):
                print(f"Dict keys: {list(value.keys())}")

        if isinstance(value, dict):
            # A field that names its unit: the value, in that unit.
            spec = parse_value_spec(value)
            if spec is not None:
                return self._value_in_unit(spec, context_component)

            # FIRST: Check for link specifications - this is a complete link structure
            if 'link' in value and 'template' in value:
                if self.debug:
                    print(f">>> FOUND LINK SPEC: {value.get('link')}")

                # Extract any additional fields that aren't 'link' or 'template'
                additional_fields = {}
                for k, v in value.items():
                    if k not in ['link', 'template']:
                        additional_fields[k] = v

                if self.debug and additional_fields:
                    print(f">>> LINK HAS ADDITIONAL FIELDS: {list(additional_fields.keys())}")

                return self._process_link(
                    value['link'],
                    value['template'],
                    context_component,
                    additional_fields if additional_fields else None
                )

            # SECOND: Check if this dict contains implicit component references
            component_type = self._detect_implicit_component_type(value)
            if component_type:
                if self.debug:
                    print(f">>> FOUND IMPLICIT COMPONENT: {component_type}")

                # If we already have a context of this type, use it
                if context_component and self._is_a(context_component, component_type):
                    if self.debug:
                        print(f"Using existing context for {component_type}")
                    result = OrderedDict()
                    for k, v in value.items():
                        processed = self._process_value(v, context_component)
                        if processed is not None:
                            result[k] = processed
                    return result

                # Otherwise find components of this type
                components = self._find_components_for_context(component_type, None)

                if components:
                    # MODIFIED: Always return as array for implicit components too
                    results = []
                    for comp in components:
                        result = self._process_value(value, comp)
                        if result:
                            results.append(result)
                    return results if results else []

            # THIRD: Regular dict - process each key-value pair
            if self.debug:
                print(f">>> PROCESSING REGULAR DICT with {len(value)} keys")
            result = OrderedDict()
            for k, v in value.items():
                if self.debug:
                    print(f"Processing dict key: {k}")
                    if isinstance(v, dict) and 'link' in v:
                        print(f"  >>> KEY {k} CONTAINS NESTED LINK: {v.get('link')}")
                processed = self._process_value(v, context_component)
                if processed is not None:
                    result[k] = processed
                elif self.debug:
                    print(f"  Key {k} returned None")
            return result

        elif isinstance(value, str):
            return self._resolve_string_value(value, context_component)
        else:
            return value

    def _detect_implicit_component_type(self, template_dict: Dict) -> Optional[str]:
        """Detect if a dict contains implicit references to a component type."""
        # Skip detection if this is a link specification
        if 'link' in template_dict and 'template' in template_dict:
            return None

        for key, value in template_dict.items():
            ref = leaf_reference(value)
            if ref is not None and self._instances_of(ref.owner):
                return ref.owner
        return None

    def _find_components_for_context(self, component_type: str, context: Optional[URIRef]) -> List[URIRef]:
        """Find components of given type, considering context."""
        if context:
            # Find components linked to context
            return self._find_linked_components(context, component_type)
        else:
            # Find components linked to scenario
            return self._find_linked_components(self.current_scenario, component_type)

    def _find_linked_components(self, source: URIRef, target_type: str) -> List[URIRef]:
        """Find all components of target_type linked to source."""
        results = []

        for link in self.component_links:
            # Check forward links (source -> target)
            if link['source'] == source:
                target = link['target']
                if self._is_a(target, target_type):
                    results.append(target)

            # Check reverse links (target -> source)
            if link['target'] == source:
                target = link['source']
                if self._is_a(target, target_type):
                    results.append(target)

        return results

    def _process_link(self, link_spec: str, template: Any, context: Optional[URIRef], additional_fields: Optional[Dict] = None) -> Any:
        """
        Process CL.X.Y link specifications with support for unlimited hierarchical levels.
        Now also processes additional fields that may contain nested links.
        Modified to always return arrays.
        """
        if self.debug:
            context_info = f"context: {self._extract_name(str(context))} ({self._type_label(context)})" if context else "no context"
            print(f"\n*** PROCESSING LINK: {link_spec} with {context_info} ***")

        link = parse_link(link_spec)
        if link is None:
            return None
        source_type, target_type = link

        # Determine sources based on link specification and context
        sources = []

        # The template names classes; the ontology says which one is a Scenario.
        source_cls = self._term(source_type)
        if source_cls is not None and is_scenario_class(self.view, source_cls):
            sources = [self.current_scenario]
        elif context and self._is_a(context, source_type):
            # Use the current context as source
            sources = [context]
            if self.debug:
                print(f"Using context as source: {self._extract_name(str(context))}")
        else:
            # Look up components of source_type
            sources = self._instances_of(source_type)

        if self.debug:
            print(f"Sources ({source_type}): {len(sources)}")

        # Find all targets linked from sources
        all_targets = []
        for source in sources:
            targets = self._find_linked_components(source, target_type)
            if self.debug and targets:
                print(f"Found {len(targets)} {target_type}(s) from {self._extract_name(str(source))}")
            all_targets.extend(targets)

        # Remove duplicates while preserving order
        unique_targets = []
        seen = set()
        for target in all_targets:
            if target not in seen:
                unique_targets.append(target)
                seen.add(target)

        if self.debug:
            print(f"Total unique {target_type}(s): {len(unique_targets)}")

        if not unique_targets:
            return []

        # Process template for each target with the target as new context
        results = []
        for target in unique_targets:
            if self.debug:
                print(f"\n*** PROCESSING TEMPLATE FOR {self._extract_name(str(target))} ***")
                print(f"Template structure: {template}")

            # Process the template with this target as the new context
            result = self._process_value(template, target)

            if self.debug:
                print(f"Template result for {self._extract_name(str(target))}: {result}")

            # Now process any additional fields (like nested EnergyCarrier links)
            if additional_fields:
                if self.debug:
                    print(f"Processing additional fields: {list(additional_fields.keys())}")

                for field_name, field_value in additional_fields.items():
                    if isinstance(field_value, dict) and 'link' in field_value and 'template' in field_value:
                        if self.debug:
                            print(f"Found nested link in field '{field_name}': {field_value['link']}")

                        # Extract nested additional fields if any
                        nested_additional = {}
                        for k, v in field_value.items():
                            if k not in ['link', 'template']:
                                nested_additional[k] = v

                        # Process this nested link with the current target as context
                        nested_result = self._process_link(
                            field_value['link'],
                            field_value['template'],
                            target,
                            nested_additional if nested_additional else None
                        )

                        if nested_result is not None:
                            if result is None:
                                result = OrderedDict()
                            elif not isinstance(result, OrderedDict):
                                result = OrderedDict(result) if isinstance(result, dict) else OrderedDict()
                            result[field_name] = nested_result

            if result is not None:
                results.append(result)

        if self.debug:
            print(f"*** LINK {link_spec} COMPLETE: {len(results)} results ***")

        # MODIFIED: Always return as array
        return results if results else []

    def _resolve_string_value(self, value: str, context: Optional[URIRef]) -> Any:
        """Resolve string values that may contain references."""

        ref = parse_reference(value)
        if ref is None:
            return value

        # An identity field of a Scenario class (the ontology decides) is the
        # scenario's own IRI / label.
        owner_cls = self._term(ref.owner)
        if ref.identity and owner_cls is not None and is_scenario_class(self.view, owner_cls):
            if ref.identity == 'uri':
                return str(self.current_scenario)
            labels = list(self.g.objects(self.current_scenario, RDFS.label))
            return str(labels[0]) if labels else self._extract_name(str(self.current_scenario))

        # Component references resolve against a context of the right type.
        if context and self._is_a(context, ref.owner):
            if ref.identity == 'uri':
                return str(context)
            if ref.identity == 'label':
                labels = list(self.g.objects(context, RDFS.label))
                return str(labels[0]) if labels else self._extract_name(str(context))
            if len(ref.members) == 1:
                ends = self._flow_end(context, ref.members[0])
                if ends is not None:
                    return ends
                return self._get_attribute_value(context, ref.owner, ref.members[0])
            return self._get_nested_attribute(context, ref.owner, list(ref.members))

        return value

    def _flow_end(self, context: URIRef, member: str) -> Optional[List[str]]:
        """``<Flow>.hasSource`` / ``<Flow>.hasDestination``: the components at
        that end of the flow, by URI, or None when ``member`` names neither.

        A flow leaves one component and enters another; which is which is in
        the data (the core's hasSource / hasDestination, or a property under
        them). A component link only says the two are joined, so the service
        is given both ends and decides what in and out mean for it."""
        prop = self._term(member)
        if prop not in (self.DICI.hasSource, self.DICI.hasDestination):
            return None
        return sorted(str(o) for p, o in self.g.predicate_objects(context)
                      if isinstance(o, URIRef) and is_subproperty_of(self.view, p, prop))

    def _value_in_unit(self, spec: ValueSpec, context: Optional[URIRef]) -> Any:
        """The value ``spec.ref`` reads, in the unit (and currency) the field
        names. A value the platform cannot give in it is refused (``refused``),
        never sent as a wrong number; an unresolved reference comes back as the
        reference, like a plain field."""
        ref = spec.ref
        value = self._resolve_string_value(ref.text, context)
        if value is None or value == ref.text or ref.identity or ref.flow_end:
            return value
        attr = self._find_attribute(context, ref.owner, ref.members[0])
        if attr is None:
            return value
        try:
            if len(ref.members) > 1:
                self._check_series_unit(attr, spec)
                return _with_unit(value, self._unit_sent(spec, value))
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise UnitRefused("the value is not a number")
            if isinstance(value, str):
                if value in ("inf", "-inf"):
                    self._converted(attr, spec, 1.0)   # no limit stays no limit, if the unit fits
                    return _with_unit(value, self._unit_sent(spec, value))
                raise UnitRefused("the value is not a number")
            # The value as held: a whole number asked for in its own unit stays whole.
            return _with_unit(self._converted(attr, spec, value), self._unit_sent(spec, value))
        except UnitRefused as exc:
            return refused(f"{ref.text} of {self._extract_name(str(context))}: {exc}")

    @staticmethod
    def _unit_sent(spec: ValueSpec, value: Any) -> Any:
        """The unit a value is sent in when its field names one: the field's
        unit and currency, the rest as the data states it."""
        held = getattr(value, "unit", None)
        if isinstance(held, dict) or spec.currency:
            out = dict(held) if isinstance(held, dict) else {}
            if spec.unit:
                out["per"] = unit_local_name(spec.unit)
            if spec.currency:
                out["currency"] = spec.currency
            return out
        return unit_local_name(spec.unit) if spec.unit else held

    def _stated_unit(self, nodes: List[URIRef], cost: bool) -> Any:
        """The unit the data states for a value held on ``nodes`` (an attribute
        node, and a series' own nodes): a QUDT code (``KiloW``); for a cost, or
        anything with a currency, ``{"per": KiloW-HR, "currency": CHF}``. None
        when the data states none, or more than one."""
        units = {_code(u) for n in nodes for u in self.g.objects(n, self.QUDT.unit)} - {""}
        if not units and nodes and (ratio := self._ratio_unit(nodes[0])):
            units = {ratio}
        currencies = {c for n in nodes if (c := _code(self._currency(n)))}
        unit = next(iter(units)) if len(units) == 1 else None
        if cost or currencies:
            out = {}
            if unit:
                out["per"] = unit
            if len(currencies) == 1:
                out["currency"] = next(iter(currencies))
            return out or None
        return unit

    def _ratio_unit(self, node: URIRef) -> Optional[str]:
        """A ratio's unit, its numerator per its denominator (``KiloGM-PER-KiloW-HR``),
        from the ``hasRatioUnits`` its class states; None for any other value."""
        direct = list(self.g.objects(node, RDF.type))
        for cls in direct + sorted(self._classes_of(node) - set(direct), key=str):
            for ratio in self.view.objects(cls, self.DICI.hasRatioUnits):
                num = next(self.view.objects(ratio, self.DICI.numeratorUnit), None)
                den = next(self.view.objects(ratio, self.DICI.denominatorUnit), None)
                if num is not None and den is not None:
                    return f"{_code(num)}-PER-{_code(den)}"
        return None

    def _series_nodes(self, attr: URIRef) -> List[URIRef]:
        """The attribute node and the series nodes it holds its series on."""
        return [attr] + [o for o in self.g.objects(attr, None)
                         if isinstance(o, URIRef) and self._is_a(o, "TimeSeries")]

    def _converted(self, attr: URIRef, spec: ValueSpec, value: float) -> float:
        """``value`` of the attribute node ``attr`` in the field's unit."""
        unit = self.g.value(attr, self.QUDT.unit) or self._ratio_unit(attr)
        kind = kind_of_node(self.view, attr)
        if kind in (AttributeKind.UNIT_BASED_COST, AttributeKind.SIMPLE_COST):
            out = convert_cost(value, str(unit) if unit is not None else None,
                               self._currency(attr), spec.unit, spec.currency)
        else:
            if spec.currency:
                raise UnitRefused(f"it is not a cost, so it has no currency to give in {spec.currency}")
            out = convert(value, str(unit) if unit is not None else None, spec.unit)
        return value if out == value else float(f"{out:.15g}")

    def _currency(self, node: URIRef) -> Optional[str]:
        cur = self.g.value(node, self.DICI.currency)
        return str(cur) if cur is not None else None

    def _check_series_unit(self, attr: URIRef, spec: ValueSpec) -> None:
        """A series is sent as its file, which the platform does not rewrite:
        it must already be in the field's unit."""
        nodes = self._series_nodes(attr)
        units = {str(u) for n in nodes for u in self.g.objects(n, self.QUDT.unit)}
        if not units and (ratio := self._ratio_unit(attr)):
            units = {ratio}
        if len(units) > 1:
            raise UnitRefused(f"the series states more than one unit ({', '.join(sorted(units))})")
        unit = next(iter(units), None)
        if spec.unit and not same_unit(unit, spec.unit):
            convert(1.0, unit, spec.unit)        # refuses a different kind of quantity first
            raise UnitRefused(f"the series file is in {unit.rsplit('/', 1)[-1] if unit else 'no stated unit'}; "
                              f"the platform does not rewrite files, so store it in {spec.unit}")
        if spec.currency:
            currencies = {c for n in nodes if (c := self._currency(n))}
            convert_cost(1.0, None, next(iter(currencies), None), None, spec.currency)

    def _find_attribute(self, component: URIRef, comp_type: str, attr_name: str) -> Optional[URIRef]:
        """The component's attribute node for ``attr_name``, or None.

        ``attr_name`` names an attribute class. The node is the one the
        component links through an attribute edge (a predicate under
        ``dici_onto:hasAttribute``, or any edge to an attribute node) that IS an
        instance of that class. Only that node may be used: taking the first
        attribute linked handed a missing attribute some other attribute's
        value. An untyped node is no attribute of any class.
        """
        want = self._term(attr_name)
        if want is None:
            return None
        found = []
        for pred, node in self.g.predicate_objects(component):
            if not isinstance(node, URIRef) or want not in self._classes_of(node):
                continue
            if is_attribute_predicate(self.view, pred) or is_attribute_node(self.view, node):
                # A node typed with the class itself wins over one that is an
                # instance only through a subclass: a category class under two
                # attribute classes (ElectricallyHeated under both DHWSupply and
                # HeatingSupply) makes the DHWSupply node a HeatingSupply too.
                if (node, RDF.type, want) in self.g:
                    return node
                found.append(node)
        return found[0] if found else None

    def _get_attribute_value(self, component: URIRef, comp_type: str, attr_name: str) -> Any:
        """Get attribute value from component."""
        attr = self._find_attribute(component, comp_type, attr_name)
        if attr is None:
            return None
        value = self._extract_attribute_value(attr, attr_name)
        # A category, a date or a curve (its axis units are in it) has no unit of its own.
        kind = kind_of_node(self.view, attr)
        if kind in (AttributeKind.CATEGORICAL, AttributeKind.EVENT, AttributeKind.CURVE):
            return value
        return _with_unit(value, self._stated_unit(
            [attr], kind in (AttributeKind.UNIT_BASED_COST, AttributeKind.SIMPLE_COST)))

    def _get_nested_attribute(self, component: URIRef, comp_type: str, attr_path: List[str]) -> Any:
        """Get nested attribute value."""
        if len(attr_path) < 2:
            return None

        # Find intermediate attribute
        attr_uri = self._find_attribute(component, comp_type, attr_path[0])
        if not attr_uri:
            return None

        # The nested name is a property. A time series reference is read
        # through that property or any of its subproperties, so a request for
        # hasTimeSeriesReference is met by hasLiveTimeSeriesReference.
        prop = self._term(attr_path[1])
        if prop is None or not is_time_series_reference_predicate(self.view, prop):
            return None
        for pred, ref in self.g.predicate_objects(attr_uri):
            if is_subproperty_of(self.view, pred, prop):
                # The series' unit: on its series node, or on the attribute.
                kind = kind_of_node(self.view, attr_uri)
                return _with_unit(str(ref), self._stated_unit(
                    self._series_nodes(attr_uri),
                    kind in (AttributeKind.UNIT_BASED_COST, AttributeKind.SIMPLE_COST)))
        return None

    def _category_value(self, attr_uri: URIRef, attr_name: Optional[str]) -> Optional[str]:
        """The category a categorical attribute holds: its
        ``dici_onto:hasCategoricalValue``, else the DigiCities type that is
        neither an attribute class (by the hierarchy) nor the attribute class
        the template asked for (``attr_name``; needed when the caller passed no
        workspace schema, so the extension's attribute classes are unknown)."""
        # A declared value sends the code it has in the data (its skos:notation)
        # or its label, which is what the model reads; a value written before
        # values were declared sends its name. An attribute that holds several
        # values (a CHP's two output carriers) sends the list of their codes.
        codes = sorted({category_code(self.view, value) or self._extract_name(str(value))
                        for value in self.g.objects(attr_uri, self.DICI.hasCategoricalValue)})
        if codes:
            return codes[0] if len(codes) == 1 else codes
        want = self._term(attr_name) if attr_name else None
        types = [t for t in self.g.objects(attr_uri, RDF.type)
                 if t != want and in_dici_namespace(t)]
        # A category declared as a subclass of the attribute class (GasHeated
        # rdfs:subClassOf HeatingSupply): the node's type below the class asked for.
        if want is not None:
            for t in types:
                if want in superclasses(self.view, t):
                    return self._extract_name(str(t))
        for t in types:
            if not is_attribute_class(self.view, t):
                return self._extract_name(str(t))
        return None

    def _extract_attribute_value(self, attr_uri: URIRef,
                                 attr_name: Optional[str] = None) -> Any:
        """Extract value from attribute URI. ``attr_name`` is the template's
        name for the attribute."""
        kind = kind_of_node(self.view, attr_uri)

        if kind is AttributeKind.CATEGORICAL:
            category = self._category_value(attr_uri, attr_name)
            if category is not None:
                return category

        # A moment is sent as the graph holds it, in its precision: a year
        # (`1990`), a month (`2026-10`), a day (`2026-10-05`), a time stamp with
        # its offset. It was cut to `01-01-<year>`: every date the 1st of January.
        if kind is AttributeKind.EVENT:
            for val in self.g.objects(attr_uri, self.DICI.hasTemporalValue):
                return str(val)

        # CurveAttribute stores its points in dici_onto:hasDataPoints (a JSON
        # [[x, y], ...] literal) with axis units alongside — return a
        # structured value (previously curves converted to null).
        if kind is AttributeKind.CURVE:
            for val in self.g.objects(attr_uri, self.DICI.hasDataPoints):
                raw = str(val)
                try:
                    points = json.loads(raw)
                except Exception:
                    # Replicas built before the writer emitted JSON hold one
                    # "[x, y]" row per line with no commas between rows. Read
                    # those too; anything else (e.g. a file reference) passes
                    # through as the raw string.
                    points = _legacy_curve_points(raw)
                    if points is None:
                        return raw
                curve: Dict[str, Any] = {'points': points}
                for pred, key in ((self.DICI.xUnitLabel, 'x_unit'),
                                  (self.DICI.yUnitLabel, 'y_unit')):
                    for u in self.g.objects(attr_uri, pred):
                        curve[key] = str(u)
                return curve

        # Handle resource (file/path) references and simple no-unit values.
        # A DataPathAttribute stores its value in dici_onto:hasDataPath (e.g. a
        # weather .epw file reference); SimpleValueAttribute in
        # dici_onto:hasAttributeValue. Neither carries a qudt:value.
        for val in self.g.objects(attr_uri, self.DICI.hasDataPath):
            return self._convert_literal(val)
        for val in self.g.objects(attr_uri, self.DICI.hasAttributeValue):
            return self._convert_literal(val)
        # An identifier is text, kept as written (``007`` stays ``007``).
        for val in self.g.objects(attr_uri, self.DICI.identifierValue):
            return str(val)

        # Handle regular values
        for val in self.g.objects(attr_uri, self.QUDT.value):
            return self._convert_literal(val)

        return None

    def _convert_literal(self, literal) -> Any:
        """Convert RDF literal to Python type."""
        if hasattr(literal, 'datatype'):
            datatype = str(literal.datatype) if literal.datatype else None
            if datatype and any(t in datatype for t in ['decimal', 'float', 'double']):
                try:
                    number = float(str(literal))
                except:
                    pass
                else:
                    # Infinity ("INF"^^xsd:double, a tool's "no limit") has no
                    # number form in strict JSON (the API's responses, a service
                    # submission refuse it), so a payload says it as text:
                    # "inf" / "-inf", as the tools themselves write it (decided
                    # 2026-10-26). Leaving it out told a service the limit
                    # before it held: ehubX read "1 GW, then no limit" as 1 GW.
                    if math.isinf(number):
                        return "inf" if number > 0 else "-inf"
                    return number if math.isfinite(number) else None
            elif datatype and 'int' in datatype:
                try:
                    return int(str(literal))
                except:
                    pass
        return str(literal)

    def _extract_name(self, uri: str) -> str:
        """Extract name from URI."""
        return uri.split('/')[-1].split('#')[-1]


def _legacy_curve_points(raw: str) -> Optional[List[List[float]]]:
    """Points from a non-JSON curve literal, or None when it holds none."""
    from backend.replica_builder.utils.ttl_attribute_helpers import parse_curve_points

    points, dropped = parse_curve_points(raw)
    if not points:
        return None
    if dropped:
        print(f"[ttl_converter] curve literal: {dropped} unreadable point(s) "
              f"skipped, {len(points)} kept")
    return points


# Sentinel for the template walk in clean_placeholder_values: the template has
# nothing at this spot.
_NO_COUNTERPART = object()


def _is_link_spec(t: Any) -> bool:
    return isinstance(t, dict) and 'link' in t and 'template' in t


def _element_template(t: Any) -> Any:
    """The template each element of a converter-expanded list follows: a link
    spec's ``template`` (plus its extra fields), an implicit component block
    itself, the matching item of a literal list."""
    if t is _NO_COUNTERPART:
        return t
    if _is_link_spec(t):
        inner = t['template']
        if isinstance(inner, dict):
            merged = dict(inner)
            merged.update({k: v for k, v in t.items() if k not in ('link', 'template')})
            return merged
        return inner
    if isinstance(t, dict):
        return t
    return _NO_COUNTERPART


def _is_unresolved_placeholder(value: str, t: Any) -> bool:
    """True when ``value`` is the template's reference at the same position,
    handed back unresolved (a resolved value never equals its reference).
    ``t`` is a plain reference or a value spec (``{ref: T.A, unit: ...}``)."""
    ref = leaf_reference(t)
    return isinstance(value, str) and ref is not None and value == ref.text


def clean_placeholder_values(data: Any, template: Any) -> Any:
    """Remove unresolved references from a converted payload.

    A string is removed only when it equals the ``template``'s reference at the
    same position, i.e. the converter handed the reference back because the
    component has no such value. Any other string is data and is kept, whatever
    it contains (free text with ``.URI`` in it, a dotted product name, ...).
    The template is required: without it nothing tells a reference from data.
    A value the converter refused for its unit is removed too (validation has
    reported it by then).
    """
    if refusal_reason(data) is not None:
        return None
    if isinstance(data, dict):
        cleaned = {}
        for key, value in data.items():
            if isinstance(template, dict) and not _is_link_spec(template):
                sub = template.get(key, _NO_COUNTERPART)
            else:
                sub = _NO_COUNTERPART
            cleaned_value = clean_placeholder_values(value, sub)
            if cleaned_value is not None:
                cleaned[key] = cleaned_value
        return cleaned if cleaned else None
    elif isinstance(data, list):
        cleaned = []
        for i, item in enumerate(data):
            if isinstance(template, list):
                sub = template[i] if i < len(template) else _NO_COUNTERPART
            else:
                sub = _element_template(template)
            cleaned_item = clean_placeholder_values(item, sub)
            if cleaned_item is not None:
                cleaned.append(cleaned_item)
        return cleaned if cleaned else []
    elif isinstance(data, str):
        if _is_unresolved_placeholder(data, template):
            return None
        return data
    else:
        return data


def split_units(data: Any) -> tuple:
    """``(values, units)``: the payload with plain values, and a tree of the
    same shape holding the unit of every value that has one. A dict keeps only
    the keys that have a unit below them; a list keeps every position, ``None``
    where an element has none. ``units`` is None when nothing has a unit."""
    if isinstance(data, dict):
        values, units = type(data)(), OrderedDict()
        for key, value in data.items():
            values[key], unit = split_units(value)
            if unit is not None:
                units[key] = unit
        return values, (units or None)
    if isinstance(data, list):
        pairs = [split_units(item) for item in data]
        units = [unit for _, unit in pairs]
        return [value for value, _ in pairs], (units if any(u is not None for u in units) else None)
    if isinstance(data, _WITH_UNIT):
        return _PLAIN[type(data)](data), data.unit
    return data, None


def finish_payload(raw: Any, template: Any, configuration: Optional[tuple] = None) -> Dict:
    """The payload a service is sent, from the converter's raw output.

    Unresolved references and values refused for their unit are removed
    (``clean_placeholder_values``). Every value keeps the tool's own shape and is
    a plain number or string; the unit the data states for it is given beside
    it, in a top-level ``units`` block of the same shape (spec section 4.7).
    What the service does with the units is up to the service. A registration
    with ``units_in_payload: false`` is sent no ``units`` block; nor is one whose
    own payload has a top-level ``units`` key, which is the tool's.

    ``configuration`` is the workspace's run settings as
    ``backend.api_submission.run_settings`` reads them (values, units): they are
    sent in a top-level ``configuration`` list, their units under
    ``units.configuration``, unless the registration says
    ``configuration_in_payload: false``."""
    from backend.api_submission import run_settings
    values, units = split_units(clean_placeholder_values(raw, template) or {})
    if not isinstance(values, dict):
        return values
    settings, setting_units = configuration or ([], [])
    if settings and run_settings.wanted(template):
        if run_settings.CONFIGURATION_KEY in values:
            print(f"[ttl_converter] no '{run_settings.CONFIGURATION_KEY}' list: the payload has a "
                  f"'{run_settings.CONFIGURATION_KEY}' key of its own")
        else:
            values[run_settings.CONFIGURATION_KEY] = settings
            if any(setting_units):
                units = dict(units or {})
                units[run_settings.CONFIGURATION_KEY] = setting_units
    wanted = not (isinstance(template, dict) and template.get(UNITS_IN_PAYLOAD_KEY) is False)
    if units and wanted:
        if UNITS_KEY in values:
            print(f"[ttl_converter] no '{UNITS_KEY}' block: the payload has a '{UNITS_KEY}' key of its own")
        else:
            values[UNITS_KEY] = units
    return values


# --------------------------------------------------------------------------- #
# Convenience API + CLI
# --------------------------------------------------------------------------- #

def convert_scenario(template: Dict, ttl_text: str, *, clean: bool = True,
                     debug: bool = False, ontology_graph=None) -> Dict:
    """Convert a scenario TTL string to a service payload dict.

    ``template`` is the full service template (service_name / description /
    scenario_data), the same dict the Convert tab feeds the processor. With
    ``clean`` (the default) the result is the payload a service is sent
    (``finish_payload``: references dropped, the ``units`` block added). Set
    ``clean=False`` for the raw output, unresolved placeholders kept, which is
    what validation reads; pass it to ``finish_payload`` afterwards.
    ``ontology_graph`` is the workspace schema (core + extension), when the
    caller has it; the vendored core is always used.
    """
    processor = RobustTTL2YAMLProcessor(ontology_graph=ontology_graph)
    payload = processor.process(template, ttl_text, is_ttl_file=False, debug=debug)
    if clean:
        # Cleaning drops a value refused for its unit; say so, it is not sent.
        for reason in unit_refusals(payload):
            print(f"[ttl_converter] not sent, unit: {reason}")
        payload = finish_payload(payload, template)
    return payload


def unit_refusals(data: Any) -> List[str]:
    """Why each value in a raw payload was refused for its unit."""
    reason = refusal_reason(data)
    if reason is not None:
        return [reason]
    items = data.values() if isinstance(data, dict) else data if isinstance(data, list) else ()
    return [r for item in items for r in unit_refusals(item)]


def _main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        description="Convert a Digicities scenario TTL to a service payload "
                    "(JSON/YAML) using a service template - the same conversion "
                    "the API submission Convert tab performs, from the CLI.")
    parser.add_argument("template", help="Service template file (.yaml/.yml/.json)")
    parser.add_argument("scenario", help="Scenario file (.ttl)")
    parser.add_argument("--yaml", action="store_true", help="Emit YAML instead of JSON")
    parser.add_argument("--raw", action="store_true",
                        help="Keep unresolved placeholders (no cleaning)")
    parser.add_argument("--debug", action="store_true", help="Print processing trace")
    parser.add_argument("-o", "--output", help="Write to this file instead of stdout")
    args = parser.parse_args(argv)

    with open(args.template, "r", encoding="utf-8") as f:
        template = yaml.safe_load(f)
    with open(args.scenario, "r", encoding="utf-8") as f:
        ttl_text = f.read()

    payload = convert_scenario(template, ttl_text, clean=not args.raw, debug=args.debug)
    plain = json.loads(json.dumps(payload))  # drop OrderedDict for clean dumping

    if args.yaml:
        out = yaml.safe_dump(plain, sort_keys=False, allow_unicode=True)
    else:
        out = json.dumps(plain, indent=2, ensure_ascii=False)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(out + "\n")
    else:
        print(out)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(_main())
