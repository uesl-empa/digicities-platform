# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""
Payload validation for API submission.

This is P0 of the semantic-layer roadmap (see docs/SEMANTIC_LAYER.md): before a
converted scenario is submitted to a service, check that it actually satisfies what
the service asked for. We validate the converted payload against the service's
requirements template and report:

  - which referenced attributes did not resolve to a value (missing),
  - which template references came back unresolved (still a literal like
    "Building.PeakSpaceHeatingPower" instead of a number),
  - whether the link structure produced any components at all.

The goal: a green tick should mean "this building genuinely has what the model
needs", not "we sent something and the service filled in the blanks".

This module stays GENERIC. It walks any template/payload pair and knows nothing
about a specific service. Every reference is REQUIRED unless the contract lists
it (or the attribute it reads) under `optional_attributes` or
`derived_attributes`: the same rule as the Scenario Builder's completeness gate,
both read through ``backend.service_requirements.contract``. A required field
that does not resolve is a blocking error; an optional one is a warning.

Headless: this module returns the report as data and renders nothing.
"""

from dataclasses import dataclass, field
from typing import Any, List

from backend.service_requirements.contract import (
    LINK_KEY,
    REQUIRED_KEY,
    TEMPLATE_KEY,
    exempt_references,
    is_link_block,
    is_reference,
    is_required,
    is_template_leaf,
    leaf_reference,
    payload_template,
    refusal_reason,
    required_when,
    unsent_fields,
    when_rule_faults,
    WHEN_ENDS,
)


@dataclass
class ValidationResult:
    """Result of validating a converted payload against a service template."""
    is_valid: bool = True
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    missing_fields: List[str] = field(default_factory=list)
    unresolved_fields: List[str] = field(default_factory=list)
    data_quality: str = "good"  # good | needs_review | poor
    placeholder_count: int = 0


def _is_reference(template_leaf: Any) -> bool:
    """True if a template leaf is a reference the converter resolves."""
    return is_reference(template_leaf)


def _is_unresolved(value: Any, reference: str) -> bool:
    """A reference is unresolved when the converter handed the literal
    reference back unchanged."""
    return isinstance(value, str) and value == reference


def _block_identity(tpl: Any):
    """``(class, field)`` of a block's ``uri`` field (``uri: T.URI``), or None.
    A block that is a bare reference (``template: T.URI``) is ``(T, None)``."""
    if is_template_leaf(tpl):
        ref = leaf_reference(tpl)
        return (ref.owner, None) if ref is not None and ref.identity == "uri" else None
    if isinstance(tpl, dict):
        for k, v in tpl.items():
            ref = leaf_reference(v) if is_template_leaf(v) else None
            if ref is not None and ref.identity == "uri":
                return ref.owner, k
    return None


def _record_classes(template: Any, payload: Any) -> tuple:
    """``({uri: {class of every list it is in}}, {class of every list})``.

    The converter puts in a list of class T every record that IS a T (subclasses
    included, the ontology decides), so the lists of the payload say what each
    record is. No URI is read for a class name."""
    classes: dict = {}
    listed: set = set()

    def note(tpl, item):
        ident = _block_identity(tpl)
        if ident is None:
            return
        listed.add(ident[0])
        uri = item if ident[1] is None else (item.get(ident[1]) if isinstance(item, dict) else None)
        if isinstance(uri, str):
            classes.setdefault(uri, set()).add(ident[0])

    def walk(t, p):
        if is_template_leaf(t) or not isinstance(t, dict):
            return
        if is_link_block(t):
            for item in p if isinstance(p, list) else []:
                note(t[TEMPLATE_KEY], item)
                walk(t[TEMPLATE_KEY], item)
            ident = _block_identity(t[TEMPLATE_KEY])
            if ident is not None:
                listed.add(ident[0])
            return
        if isinstance(p, list):
            for item in p:
                note(t, item)
                walk(t, item)
            return
        for k, sub in t.items():
            if k not in (LINK_KEY, TEMPLATE_KEY):
                walk(sub, p.get(k) if isinstance(p, dict) else None)

    walk(template, payload)
    return classes, listed


def _rule_key(ref, rules: dict, listed: set):
    """The ``required_when`` rule a reference falls under, or None: its own, or
    its attribute's (``T.A`` covers ``T.A.p``) unless the reference itself is
    listed optional (a price given as a number needs no series too)."""
    if ref.text in rules:
        return ref.text
    if ref.text in listed:
        return None
    return ref.attribute_ref if ref.attribute_ref in rules else None


def _given_otherwise(key: str, rec, leaf_t) -> bool:
    """Whether the record gives the value ``key`` (``T.A``) in another field
    that reads it: a rule on ``T.A`` asks for the value, as a number or as a
    series, not for both."""
    tpl, item = rec if rec else (None, None)
    if not isinstance(tpl, dict) or not isinstance(item, dict):
        return False
    for k, v in tpl.items():
        if v is leaf_t or not is_template_leaf(v):
            continue
        ref = leaf_reference(v)
        if ref is not None and ref.attribute_ref == key and item.get(k) is not None                 and refusal_reason(item.get(k)) is None:
            return True
    return False


def _says(cond: dict) -> str:
    return " and ".join(f"whose {end} is a {' or '.join(cls)}" for end, cls in cond.items())


def validate_payload(payload: Any, template: Any) -> ValidationResult:
    """Validate a converted payload against the service contract.

    Validate the RAW (pre-clean) converted payload so unresolved references are
    still visible, since placeholder cleaning strips them.

    Args:
        payload: the converted payload (nested dict/list mirroring the template).
        template: the full service contract (with its control lists).
    """
    result = ValidationResult()
    exempt = exempt_references(template)
    if isinstance(template, dict) and template.get(REQUIRED_KEY):
        result.warnings.append(
            f"'{REQUIRED_KEY}' is deprecated and has no effect: every reference is "
            "required unless listed under optional_attributes or derived_attributes.")
    # Values required only of the records with a given class at one end
    # (``required_when``): the payload's own lists say what each record is.
    rules = required_when(template)
    result.errors.extend(f"Registration: {f}" for f in when_rule_faults(template))
    result.errors.extend(f"Registration: {f}" for f in unsent_fields(template))
    record_classes, listed = _record_classes(payload_template(template), payload) if rules else ({}, set())
    for key, cond in rules.items():
        for cls in sorted({c for cs in cond.values() for c in cs} - listed):
            result.errors.append(
                f"Registration: '{key}' is required of records {_says(cond)}, but the "
                f"registration lists no {cls}, so no record can be told to be one")
    unchecked: set = set()

    def applies(key: str, rec, path: str) -> bool:
        """Whether the rule for ``key`` covers the record ``rec`` = (block, item)."""
        tpl, item = rec if rec else (None, None)
        ends = {}
        for k, v in (tpl.items() if isinstance(tpl, dict) else []):
            ref = leaf_reference(v) if is_template_leaf(v) else None
            if ref is not None and ref.flow_end:
                ends[ref.flow_end] = k
        for end, classes in rules[key].items():
            field_name = ends.get(WHEN_ENDS.get(end, ""))
            if field_name is None:
                if (key, path) not in unchecked:
                    unchecked.add((key, path))
                    result.errors.append(
                        f"Registration: '{key}' is required of records {_says(rules[key])}, "
                        f"but the block at {path or 'scenario'} does not ask for the {end}")
                return False
            uris = item.get(field_name) if isinstance(item, dict) else None
            uris = uris if isinstance(uris, list) else [uris]
            if not any(set(classes) & record_classes.get(u, set()) for u in uris if isinstance(u, str)):
                return False
        return True

    def walk(t: Any, p: Any, path: str, rec=None) -> None:
        # A value spec ({ref: T.A, unit: KiloW}) is one field, like a string.
        if is_template_leaf(t):
            leaf(t, p, path, rec)
            return
        if isinstance(t, dict):
            # A link node: the converter expands it into a list of components.
            if is_link_block(t):
                if not isinstance(p, list) or len(p) == 0:
                    # A registration that serves several scenarios lists the classes
                    # some of them do not have: their list may then be empty.
                    target = str(t[LINK_KEY]).rsplit(".", 1)[-1]
                    if target in exempt:
                        result.warnings.append(
                            f"{path or 'scenario'}: no {target} in this scenario (the "
                            "registration lists the class as optional)")
                    elif str(t[LINK_KEY]) in exempt:
                        # One link listed, not the class: a record linked to
                        # nothing through it (a flow from a technology no hub
                        # builds) is a fact about the data, not a value missing.
                        result.warnings.append(
                            f"{path or 'scenario'}: linked to no {target} (the "
                            f"registration lists '{t[LINK_KEY]}' as optional)")
                    else:
                        result.errors.append(
                            f"{path or 'scenario'}: no components found for link '{t[LINK_KEY]}'"
                        )
                else:
                    for i, item in enumerate(p):
                        walk(t[TEMPLATE_KEY], item, f"{path}[{i + 1}]", (t[TEMPLATE_KEY], item))
                return
            # An implicit root block (component type keyed, no link:) that the
            # converter expanded into a component list — validate each element
            # against the same block.
            if isinstance(p, list):
                if len(p) == 0:
                    result.errors.append(
                        f"{path or 'scenario'}: no components found for '{path or 'root'}'"
                    )
                else:
                    for i, item in enumerate(p):
                        walk(t, item, f"{path}[{i + 1}]", (t, item))
                return
            # A regular mapping: recurse into each field.
            for k, sub in t.items():
                if k in (LINK_KEY, TEMPLATE_KEY):
                    continue
                child = p.get(k) if isinstance(p, dict) else None
                walk(sub, child, f"{path}.{k}" if path else k, rec)
            return

    def leaf(t: Any, p: Any, path: str, rec=None) -> None:
        # A leaf. Only references need resolving; literals are constants.
        ref = leaf_reference(t)
        if ref is not None:
            key = _rule_key(ref, rules, exempt - set(rules))
            required = is_required(ref, exempt) or (
                key is not None and applies(key, rec, path.rsplit("[", 1)[0]))
            why = f" (required of every record {_says(rules[key])})" if key and required else ""
            if key is not None and not required and p is None:
                return              # the rule does not cover this record: nothing asked
            if key is not None and p is None and _given_otherwise(ref.attribute_ref, rec, t):
                return              # the value is given in another of its fields (a series, not a number)
            reason = refusal_reason(p)
            if reason is not None:
                result.missing_fields.append(path)
                (result.errors if required else result.warnings).append(
                    f"{'Required' if required else 'Optional'} value not in the unit asked for: "
                    f"{path}: {reason}")
            elif p is None:
                result.missing_fields.append(path)
                msg = f"{path} ({ref.text}) did not resolve to a value{why}"
                (result.errors if required else result.warnings).append(
                    ("Required attribute missing: " if required else "Optional attribute missing: ") + msg
                )
            elif _is_unresolved(p, ref.text):
                result.unresolved_fields.append(path)
                result.placeholder_count += 1
                msg = f"{path} still holds the unresolved reference '{p}'"
                (result.errors if required else result.warnings).append(
                    ("Required attribute unresolved: " if required else "Optional attribute unresolved: ") + msg
                )

    walk(payload_template(template), payload, "")

    # Nothing meaningful to submit (service_name/description alone don't count).
    if not payload or (isinstance(payload, dict) and not any(
        k not in ('service_name', 'description') for k in payload
    )):
        result.errors.append("Converted payload is empty, nothing to submit.")

    result.is_valid = len(result.errors) == 0
    if result.errors:
        result.data_quality = "poor"
    elif result.missing_fields or result.unresolved_fields:
        result.data_quality = "needs_review"
    else:
        result.data_quality = "good"
    return result
