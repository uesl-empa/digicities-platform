# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""What each collection of a workspace is made from, kept as a file.

A collection is worked out from the workspace's data and lives only in the
triplestore. Its DEFINITION (which attribute, grouped by what, from which data
source) is the part a user chose, so it is written to
``workspace_meta/collections.json``. When the data changes, or the triplestore
is rebuilt from the files, the collections are worked out again from their
definitions instead of being lost.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

FILE = "workspace_meta/collections.json"
_KEYS = ("attribute", "group_by", "dataset")


def _clean(value) -> Optional[str]:
    text = "" if value is None else str(value).strip()
    return text if text and text.lower() != "nan" else None


def _normalise(definitions) -> List[Dict[str, Optional[str]]]:
    """Each definition once, in a stable order; anything without an attribute dropped."""
    seen = {}
    for d in definitions or []:
        item = {k: _clean((d or {}).get(k)) for k in _KEYS}
        if item["attribute"]:
            seen[tuple(item[k] or "" for k in _KEYS)] = item
    return [seen[k] for k in sorted(seen)]


def from_graph(client) -> List[Dict[str, Optional[str]]]:
    """The definitions of the collections the triplestore holds now."""
    from .queries import list_collections

    df = list_collections(client)
    if df is None or df.empty:
        return []
    return _normalise({"attribute": row.get("attrType"), "group_by": row.get("groupedBy"),
                       "dataset": row.get("dataset")} for _, row in df.iterrows())


def load(storage) -> List[Dict[str, Optional[str]]]:
    """The definitions on file; none when the file is absent or unreadable."""
    try:
        if not storage.exists(FILE):
            return []
        return _normalise(json.loads(storage.read_text(FILE)).get("collections"))
    except (OSError, ValueError, AttributeError) as exc:
        print(f"[collections] {FILE} could not be read: {type(exc).__name__}: {exc}")
        return []


def save(storage, definitions) -> List[Dict[str, Optional[str]]]:
    kept = _normalise(definitions)
    storage.write_text(FILE, json.dumps({"collections": kept}, indent=2) + "\n")
    return kept


def record(storage, client) -> List[Dict[str, Optional[str]]]:
    """Write the definitions of the collections the triplestore holds now.
    Call after a collection is made or deleted."""
    return save(storage, from_graph(client))


def recompute(client, workspace_id: str, definitions) -> Dict[str, List[Any]]:
    """Work every collection out again from its definition. One that can no
    longer be worked out (its attribute is gone from the data) is reported,
    not raised: the others must still come back."""
    from .materializer import materialize_grouped_set, materialize_set
    from .queries import QueryFailed
    from .registry import CollectionError

    done: List[str] = []
    failed: List[Dict[str, Any]] = []
    for d in _normalise(definitions):
        try:
            if d["group_by"]:
                done.append(materialize_grouped_set(client, workspace_id, d["attribute"],
                                                    d["group_by"], d["dataset"]))
            else:
                done.append(materialize_set(client, workspace_id, d["attribute"], d["dataset"]))
        except (CollectionError, QueryFailed) as exc:
            failed.append({**d, "error": str(exc)})
    return {"done": done, "failed": failed}
