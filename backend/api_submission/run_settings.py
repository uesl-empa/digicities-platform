# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The run settings a payload carries: every service configuration profile.

A run setting (``ConfigurationAttribute``) is a boundary condition of the model
run (a start time, a number of steps, a discount rate, a solver), kept in a
``ServiceConfiguration`` profile in the workspace's ``services/*.ttl``. A
service needs them to run the data, and the scenario holds none of them, so
the payload carries them beside ``scenario_data`` in a top-level
``configuration`` list, one entry per profile:

    {"profile": "run", "service": "...", "applies_to": [uri, ...],
     "settings": {"Start": "2030-01-01T00:00", "TimeSteps": 4, ...}}

A setting is named by the key its source gives it (its label), what the
tool reads. Each is a plain number or string, like every payload value; its unit,
where the data states one, is in the ``units`` block under ``configuration``,
in the same shape. A registration with ``configuration_in_payload: false`` is
sent none.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from rdflib import RDF, RDFS, Graph, Literal, Namespace

from backend.service_requirements.contract import CONFIGURATION_IN_PAYLOAD_KEY

D = Namespace("https://digicities.info/ontology#")
QUDT = Namespace("http://qudt.org/schema/qudt/")

CONFIGURATION_KEY = "configuration"


def _local(iri: Any) -> str:
    return str(iri).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def _value(lit: Any) -> Any:
    if isinstance(lit, Literal):
        v = lit.toPython()
        if isinstance(v, Decimal):
            return int(v) if v == v.to_integral_value() and "." not in str(lit) else float(v)
        return v if isinstance(v, (bool, int, float, str)) else str(lit)
    return _local(lit)


def _name(g: Graph, schema: Optional[Graph], param) -> str:
    """The setting's name: its label, the key its source gives it and the one
    the tool reads (``Year``, even where the class is ``YearSetting``); else its
    type under ConfigurationAttribute; else the last part of its URI."""
    label = next(g.objects(param, RDFS.label), None)
    if label is not None:
        return str(label)
    both = g + schema if schema is not None else g
    for t in g.objects(param, RDF.type):
        if t != D.ConfigurationAttribute and D.ConfigurationAttribute in set(
                both.transitive_objects(t, RDFS.subClassOf)):
            return _local(t)
    return _local(param)


def read_run_settings(g: Graph, schema: Optional[Graph] = None) -> Tuple[List[Dict], List[Dict]]:
    """Every profile in ``g`` as payload values and, in the same shape, units."""
    values, units = [], []
    for profile in sorted(set(g.subjects(RDF.type, D.ServiceConfiguration)), key=str):
        settings, setting_units = {}, {}
        for param in sorted(g.objects(profile, D.hasConfigurationParameter), key=str):
            name = _name(g, schema, param)
            lit = next((o for p in (QUDT.value, D.hasAttributeValue, D.hasCategoricalValue)
                        for o in g.objects(param, p)), None)
            if lit is None:
                continue
            settings[name] = _value(lit)
            unit = next(g.objects(param, QUDT.unit), None)
            currency = next(g.objects(param, D.currency), None)
            if currency is not None:
                setting_units[name] = {"per": _local(unit) if unit is not None else None,
                                       "currency": _local(currency)}
            elif unit is not None:
                setting_units[name] = _local(unit)
        services = [next(g.objects(s, RDFS.label), None) or _local(s)
                    for s in g.subjects(D.hasConfiguration, profile)]
        services += [next(g.objects(s, RDFS.label), None) or _local(s)
                     for s in g.objects(profile, D.configures)]
        values.append({
            "profile": str(next(g.objects(profile, RDFS.label), None) or _local(profile)),
            "service": str(services[0]) if services else None,
            "applies_to": sorted(str(t) for t in g.objects(profile, D.appliesTo)),
            "settings": settings,
        })
        units.append({"settings": setting_units} if setting_units else None)
    return values, units


def workspace_run_settings(storage, schema: Optional[Graph] = None,
                           skipped: Optional[list] = None) -> Tuple[List[Dict], List[Dict]]:
    """The run settings of a workspace, read from its ``services/*.ttl`` through
    its storage. A file that does not parse is printed and, when a list is
    passed as ``skipped``, appended to it, so the caller can say so."""
    g = Graph()
    if storage is None:
        return [], []
    for rel in sorted(storage.glob("services/*.ttl")):
        try:
            g.parse(data=storage.read_text(rel), format="turtle")
        except (OSError, SyntaxError, ValueError) as exc:
            print(f"[run_settings] {rel} skipped: {exc}")
            if skipped is not None:
                skipped.append({"file": str(rel), "error": f"{type(exc).__name__}: {exc}"})
    return read_run_settings(g, schema)


def wanted(template: Any) -> bool:
    return not (isinstance(template, dict) and template.get(CONFIGURATION_IN_PAYLOAD_KEY) is False)

