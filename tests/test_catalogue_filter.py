# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The catalogue/reference-instance filter seam.

Every instance stays in the replica (catalogue entries included — the
2026-08-26 ruling); hiding them is a VIEW-time filter. These tests pin the two
halves the React explorer depends on: the semantic definition of "catalogue
instance" in the SPARQL layer, and the ``catalogue``/``has_catalogue`` fields
of ``GET /components/{name}``.
"""
from __future__ import annotations

import pandas as pd
import pytest

fastapi = pytest.importorskip("fastapi")

pytestmark = pytest.mark.api


# ── the SPARQL layer's definition of a catalogue instance ─────────────────────


def test_catalogue_uris_degrade_to_empty_on_failure(monkeypatch):
    """The filter is a convenience — a store that errors must not break the
    explorer table."""
    from backend.explorer import instances as inst
    monkeypatch.setattr(inst.gdb_queries, "get_catalogue_instances",
                        lambda c, l: (_ for _ in ()).throw(RuntimeError("down")))
    assert inst.get_catalogue_instance_uris(object(), "Wind Turbine") == set()


# ── the HTTP contract of GET /components/{name} ───────────────────────────────

@pytest.fixture()
def ws(open_workspace):
    return open_workspace("testws")


def test_component_table_empty_carries_catalogue_fields(api_client, ws, monkeypatch):
    import backend.explorer as bx
    import apps.api.explorer as route_mod

    monkeypatch.setattr(route_mod, "graph_client", lambda ctx: object())
    monkeypatch.setattr(bx, "get_component_data_unified", lambda c, n, **_: ([], []))
    body = api_client.get("/api/workspaces/testws/components/Nothing").json()
    assert body["catalogue"] == []
    assert body["has_catalogue"] is False
