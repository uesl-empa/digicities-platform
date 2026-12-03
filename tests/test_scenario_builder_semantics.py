# SPDX-License-Identifier: Apache-2.0

"""The scenario builder reads meaning from the ontology, never from spelling.

Each test feeds a name that the old string heuristics misread ("TimeSeries"
inside a key, "has...Attribute" around a predicate, a kind named by a subclass)
and checks the hierarchy of the real vendored core decides instead.
"""
from __future__ import annotations

import pandas as pd
import pytest
from rdflib import URIRef

from backend.ontology_kinds import DICI, AttributeKind
from backend.scenario_builder.semantics import (
    as_attribute_kind,
    has_time_series_data,
    is_time_series_key,
    is_time_series_reference_key,
    kind_of,
    names_scenario_class,
)


def test_attribute_kind_tags_old_and_new():
    assert as_attribute_kind("Dynamic") is AttributeKind.DYNAMIC
    assert as_attribute_kind("DynamicAttribute") is AttributeKind.DYNAMIC
    # A class under DynamicAttribute in the core: the old string compare saw
    # neither "DynamicAttribute" nor any other kind here.
    assert as_attribute_kind("ElectricityDemandProfile") is AttributeKind.DYNAMIC
    assert as_attribute_kind(AttributeKind.EVENT) is AttributeKind.EVENT
    for not_a_kind in ("system", "unknown", "annotation", "Some Label", None, 3):
        assert as_attribute_kind(not_a_kind) is None
    assert kind_of({"attribute_type": "CategoricalAttribute"}) is AttributeKind.CATEGORICAL
    assert kind_of("not a dict") is None


def test_temporal_precision_by_individual():
    """Precisions are the core's TemporalPrecision individuals. A name that is
    none of them ("DayPrecision") is no precision: it gets no datatype of its
    own and is not written as dici_onto:hasTemporalPrecision; the old code
    wrote any string other than "Unknown"."""
    from backend.scenario_builder.emitter import (
        generate_enhanced_attribute_declaration,
        get_xsd_datatype_for_temporal_precision as xsd,
    )

    assert xsd("YearMonth", "2020-01") == "xsd:gYearMonth"
    assert xsd("Year", "nonsense") == "xsd:gYear"
    assert xsd("DayPrecision", "2019-06-01") == "xsd:date"   # from the value
    assert xsd("Unknown", "free text") == "xsd:string"

    def lines(precision):
        out = []
        generate_enhanced_attribute_declaration(
            out, "https://x.org/b/Built", "Built",
            {"attribute_type": "Event", "temporal_value": "2019-06-01",
             "temporal_precision": precision},
            "2019-06-01", "temporal", "https://x.org/S", "test")
        return "\n".join(out)

    assert "dici_onto:hasTemporalPrecision dici_onto:Date ;" in lines("Date")
    assert "hasTemporalPrecision" not in lines("DayPrecision")
    assert "hasTemporalPrecision" not in lines("Unknown")
