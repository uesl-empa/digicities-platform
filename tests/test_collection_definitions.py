# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""What a collection is made from is kept on file, so it can be worked out again.

The reload itself (make a collection, change the data, reload, it is still
there) is tested through the API in tests/e2e. Here: the file.
"""
from __future__ import annotations

import pytest

from backend.collections import definitions
from backend.collections.registry import CollectionError
from backend.workspace import WorkspaceStorage

A = "https://digicities.info/ontology#FloorArea"
B = "https://digicities.info/ontology#BuildingAge"
GROUP = "https://digicities.info/ontology#District"


@pytest.fixture()
def storage(tmp_path):
    return WorkspaceStorage.local(str(tmp_path))


def test_definitions_come_back_as_they_were_saved(storage):
    saved = definitions.save(storage, [{"attribute": B, "group_by": GROUP},
                                       {"attribute": A, "dataset": None}])
    assert definitions.load(storage) == saved
    assert {d["attribute"] for d in saved} == {A, B}


def test_the_same_definition_is_kept_once_and_one_without_an_attribute_not_at_all(storage):
    saved = definitions.save(storage, [{"attribute": A}, {"attribute": A, "group_by": ""},
                                       {"attribute": None, "group_by": GROUP}, {}])
    assert saved == [{"attribute": A, "group_by": None, "dataset": None}]


@pytest.mark.parametrize("content", [None, "", "not json", "[]", '{"collections": "x"}'])
def test_a_missing_or_broken_file_means_no_definitions(storage, content):
    if content is not None:
        storage.write_text(definitions.FILE, content)
    assert definitions.load(storage) == []


def test_one_collection_that_cannot_be_worked_out_does_not_stop_the_others(monkeypatch):
    from backend.collections import materializer

    def fake_set(client, workspace_id, attribute, dataset=None):
        if attribute == A:
            raise CollectionError("no values")
        return f"set-of-{attribute}"

    monkeypatch.setattr(materializer, "materialize_set", fake_set)
    result = definitions.recompute(object(), "ws", [{"attribute": A}, {"attribute": B}])

    assert result["done"] == [f"set-of-{B}"]
    assert [(f["attribute"], f["error"]) for f in result["failed"]] == [(A, "no values")]
