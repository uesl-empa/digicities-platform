# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Direct tests for backend.service_requirements — the headless half of the
Service Requirements Builder.

These drive
the backend package directly, including the paths the REST API took over from
its hand-written f-strings: the rdflib-built requirements TTL (hostile labels
must be escaped by the serializer, never break the document) and the
type-tree → template pipeline.
"""
from __future__ import annotations

import pytest

rdflib = pytest.importorskip("rdflib")
import yaml  # noqa: E402

from backend.service_requirements import (  # noqa: E402
    build_service_template,
    entries_from_type_tree,
    parse_yaml_to_components,
    requirements_ttl,
    service_file_id,
)

BASE = "https://digicities.info/proj/ws1/services/"
DICI = "https://digicities.info/ontology#"


# ── type tree → template ──────────────────────────────────────────────────────
def _tree():
    return [
        ("Building", None, ["floorArea"]),
        ("HeatPump", "Building", ["cop"]),
        ("Sensor", "HeatPump", ["reading"]),      # grandchild
        ("Ghost", "NotThere", ["x"]),             # orphan parent: dropped
    ]


def test_entries_from_type_tree_levels_and_links():
    entries = entries_from_type_tree(_tree())
    by_type = {e.component_type: e for e in entries}
    assert by_type["Building"].level == 1
    assert by_type["HeatPump"].level == 2
    assert by_type["Sensor"].level == 3
    assert by_type["HeatPump"].link_pattern == "CL.Building.HeatPump"
    assert by_type["Sensor"].link_pattern == "CL.HeatPump.Sensor"


