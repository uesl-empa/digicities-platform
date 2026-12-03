# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""backend.api_submission.connection — expansion, normalization, auth mapping
(these pin the behaviour)."""
from __future__ import annotations

from backend.api_submission.connection import (
    auth_headers,
    describe_endpoint,
    expand_env,
    resolve_connection,
)


def test_expand_env_default_and_override(monkeypatch):
    monkeypatch.delenv("SVC_URL", raising=False)
    assert expand_env("${SVC_URL:-http://fallback:1}") == "http://fallback:1"
    monkeypatch.setenv("SVC_URL", "http://real:2")
    assert expand_env("${SVC_URL:-http://fallback:1}") == "http://real:2"
    # Unset var without default expands to empty; non-strings pass through.
    monkeypatch.delenv("NOPE_VAR", raising=False)
    assert expand_env("x-${NOPE_VAR}-y") == "x--y"
    assert expand_env(42) == 42


def test_auth_headers_mapping():
    h, a = auth_headers({"auth_type": "bearer", "auth_credentials": {"token": "t1"},
                         "headers": {"X-Extra": "1"}})
    assert h == {"X-Extra": "1", "Authorization": "Bearer t1"} and a is None

    h, a = auth_headers({"auth_type": "api_key",
                         "auth_credentials": {"header_name": "X-API-Key", "api_key": "k"}})
    assert h == {"X-API-Key": "k"} and a is None

    h, a = auth_headers({"auth_type": "basic",
                         "auth_credentials": {"username": "u", "password": "p"}})
    assert h == {} and a == ("u", "p")

    h, a = auth_headers({"auth_type": "none", "auth_credentials": {"token": "ignored"}})
    assert h == {} and a is None
