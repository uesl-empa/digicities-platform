# SPDX-License-Identifier: Apache-2.0

"""Test support: a workspace's named graphs held in memory, queried like the
platform's graph client.

The readers under ``backend.graphdb.queries`` take a client and call
``sparql_api_query``. ``MemoryStore`` answers that call from an rdflib Dataset,
so a test states its graphs as Turtle and runs the real queries with no
triple store.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import rdflib


class MemoryStore:
    """Named graphs in memory. ``graphs`` maps a graph IRI to what it holds:
    Turtle text, an rdflib Graph, a Path to a Turtle file, or a list of these.
    An empty list gives a graph that exists and holds nothing."""

    def __init__(self, graphs: dict):
        self.ds = rdflib.Dataset()
        for iri, parts in graphs.items():
            graph = self.ds.graph(rdflib.URIRef(iri))
            for part in parts if isinstance(parts, (list, tuple)) else [parts]:
                if isinstance(part, rdflib.Graph):
                    graph += part
                elif isinstance(part, Path):
                    graph.parse(source=str(part), format="turtle")
                else:
                    graph.parse(data=part, format="turtle")

    def run(self, query: str) -> pd.DataFrame:
        """The rows of a SELECT, every value as text, an unbound value as None."""
        res = self.ds.query(query)
        return pd.DataFrame(
            [[None if v is None else str(v) for v in row] for row in res],
            columns=[str(v) for v in res.vars])

    def sparql_api_query(self, query: str, out_format: str = "df", **_kwargs):
        res = self.ds.query(query)
        if res.type == "ASK":
            return {"boolean": bool(res.askAnswer)}
        return pd.DataFrame(
            [[None if v is None else str(v) for v in row] for row in res],
            columns=[str(v) for v in res.vars])
