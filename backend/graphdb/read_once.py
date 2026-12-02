# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Ask the graph each question once, for the length of one piece of work.

Some work asks the same question many times: checking every scenario of a
workspace against every service reads the same component types and the same
attribute values for each scenario. ``ReadOnce`` wraps a graph client for ONE
such piece of work and answers a repeated query from the first answer.

It is made for one piece of work and thrown away with it, so an answer is never
older than that work: nothing is remembered between requests.
"""
from __future__ import annotations

from typing import Any


class ReadOnce:
    def __init__(self, client):
        self._client = client
        self._answers: dict = {}
        self.asked = 0          # queries received
        self.sent = 0           # queries that went to the graph

    def _once(self, method: str, query: str, args: tuple, kwargs: dict) -> Any:
        self.asked += 1
        key = (method, query, args, tuple(sorted(kwargs.items())))
        if key not in self._answers:
            self.sent += 1
            self._answers[key] = getattr(self._client, method)(query, *args, **kwargs)
        answer = self._answers[key]
        # A table is handed out as a copy: a caller that edits its answer must
        # not change what the next caller is given.
        return answer.copy() if hasattr(answer, "copy") and hasattr(answer, "columns") else answer

    def sparql_api_query(self, query, *args, **kwargs):
        return self._once("sparql_api_query", query, args, kwargs)

    def execute_query(self, query, *args, **kwargs):
        return self._once("execute_query", query, args, kwargs)

    def __getattr__(self, name: str):
        # Everything else (updates, uploads, the repository name) is the client's own.
        return getattr(self._client, name)
