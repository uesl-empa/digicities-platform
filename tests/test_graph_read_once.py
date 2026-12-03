# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A piece of work asks the graph each question once."""
from __future__ import annotations

import pandas as pd

from backend.graphdb.read_once import ReadOnce


class _Client:
    repository = "a-repository"

    def __init__(self):
        self.queries: list = []
        self.updates: list = []

    def sparql_api_query(self, query, out_format="df", **kwargs):
        self.queries.append(query)
        return pd.DataFrame({"n": [len(self.queries)]})

    def execute_query(self, query, infer=True):
        self.queries.append(query)
        return [{"n": len(self.queries)}]

    def sparql_update(self, statement):
        self.updates.append(statement)


def test_a_different_query_or_different_options_is_a_different_question():
    client = _Client()
    reader = ReadOnce(client)

    reader.sparql_api_query("SELECT 1")
    reader.sparql_api_query("SELECT 2")
    reader.sparql_api_query("SELECT 1", out_format="dict")
    reader.execute_query("SELECT 1")

    assert len(client.queries) == 4


def test_everything_that_is_not_a_read_is_the_clients_own():
    client = _Client()
    reader = ReadOnce(client)

    reader.sparql_update("CLEAR DEFAULT")
    reader.sparql_update("CLEAR DEFAULT")

    assert client.updates == ["CLEAR DEFAULT", "CLEAR DEFAULT"]     # writes are never merged
    assert reader.repository == "a-repository"


