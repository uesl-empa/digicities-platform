# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""A workspace's own registration with no address is its foundation view."""
import json

import yaml

from backend.service_requirements.foundation import has_address, is_foundation, own_registration


def _workspace(tmp_path, own="water_tanks", url=""):
    (tmp_path / "workspace_meta").mkdir()
    (tmp_path / "services").mkdir()
    if own:
        (tmp_path / "workspace_meta" / "service_identity.json").write_text(
            json.dumps({"service_id": own}), encoding="utf-8")
    docs = {
        "water_tanks": {"service_name": "water_tanks",
                        "connection": {"transport": "http", "url": url}},
        "tank_refill": {"service_name": "tank_refill",
                        "connection": {"transport": "http", "url": ""}},
    }
    for name, doc in docs.items():
        (tmp_path / "services" / f"{name}.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return docs


def test_own_registration_with_no_address_is_the_foundation(tmp_path):
    docs = _workspace(tmp_path)
    assert own_registration(tmp_path) == tmp_path / "services" / "water_tanks.yaml"
    assert is_foundation(tmp_path, tmp_path / "services" / "water_tanks.yaml", docs["water_tanks"])


def test_another_registration_with_no_address_is_a_service(tmp_path):
    docs = _workspace(tmp_path)
    assert not is_foundation(tmp_path, tmp_path / "services" / "tank_refill.yaml", docs["tank_refill"])


def test_own_registration_with_an_address_is_a_service(tmp_path):
    docs = _workspace(tmp_path, url="http://tanks.example/run")
    assert not is_foundation(tmp_path, tmp_path / "services" / "water_tanks.yaml", docs["water_tanks"])


def test_a_workspace_with_no_identity_has_no_foundation(tmp_path):
    docs = _workspace(tmp_path, own="")
    assert own_registration(tmp_path) is None
    assert not is_foundation(tmp_path, tmp_path / "services" / "water_tanks.yaml", docs["water_tanks"])


def test_a_redis_stream_is_an_address():
    assert has_address({"connection": {"transport": "redis", "request_stream": "tanks:in"}})
    assert not has_address({"connection": {"transport": "redis"}})
    assert not has_address({})
