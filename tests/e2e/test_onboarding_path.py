# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Onboarding a folder into an empty workspace, through the API the website
calls: upload, the agent's mapping, build, and what the pages then show.

The folder is invented. The language model's one reply (the mapping) is
scripted; everything the agent and the platform do with it is real.
"""
from __future__ import annotations

import io
import zipfile

import pytest

from e2e_support import B, WS_ID

pytestmark = pytest.mark.e2e

STATIONS_CSV = (
    "station_id,rated_power_kw,commissioned\n"
    "north,120,2019\n"
    "harbour,75.5,2021\n"
    "ridge,300,2024\n"
)

GUIDE = """\
description: Estimates the yearly energy use of pump stations from their rated power.
inputs:
  PumpStation (rated power, commissioned)
outputs:
  PumpStation (yearly energy)
key-internal-resources:
  stations.csv
"""

MAPPING = {
    "id": WS_ID,
    "name": "Pump stations",
    "description": "Three invented pump stations.",
    "components": [{
        "class_name": "PumpStation",
        "parent": "Component",
        "comment": "A station that pumps water.",
        "columns": [
            {"name": "RatedPower", "type": "Physical", "unit": "KiloW"},
            {"name": "Commissioned", "type": "SimpleValue"},
        ],
        "extraction": [{
            "file": "stations.csv",
            "collection": "[*]",
            "id_from": "station_id",
            "fields": [
                {"attribute": "RatedPower", "path": "rated_power_kw"},
                {"attribute": "Commissioned", "path": "commissioned"},
            ],
        }],
    }],
}


def _folder_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("stations/stations.csv", STATIONS_CSV)
        z.writestr("stations/onboarding_guide.md", GUIDE)
    return buf.getvalue()


def _say(client, session_id: str, text: str) -> dict:
    r = client.post(f"{B}/agent/message", json={"session_id": session_id, "text": text})
    assert r.status_code == 200, r.text
    turn = r.json()
    assert not turn.get("error"), turn["error"]
    return turn


@pytest.fixture(scope="module")
def onboarded(fresh):
    """The workspace after the user uploaded the folder and said build."""
    client = fresh.client
    session_id = client.post(f"{B}/agent/session", json={}).json()["session_id"]
    assert client.post(f"{B}/agent/mode",
                       json={"session_id": session_id, "mode": "auto"}).status_code == 200

    fresh.model.queue(MAPPING)
    r = client.post(f"{B}/agent/upload", data={"session_id": session_id},
                    files={"file": ("stations.zip", _folder_zip(), "application/zip")})
    assert r.status_code == 200, r.text
    assert not r.json().get("error"), r.json()["error"]
    assert r.json()["stage"] == "confirm", r.json()["new"][-1]["content"]

    built = _say(client, session_id, "build")
    assert built["stage"] == "built", built["new"][-1]["content"]
    return fresh


def test_the_pages_show_what_was_in_the_folder(onboarded):
    client = onboarded.client
    types = client.get(f"{B}/components?all_levels=false").json()
    assert [(t["type"].rsplit("#", 1)[-1], t["count"]) for t in types] == [("PumpStation", 3)]
    assert len(client.get(f"{B}/submission/scenarios").json()) == 1
    assert len(client.get(f"{B}/submission/templates").json()) == 1


def test_every_value_of_the_folder_reaches_the_payload(onboarded):
    client = onboarded.client
    scenario = client.get(f"{B}/submission/scenarios").json()[0]["file"]
    template = client.get(f"{B}/submission/templates").json()[0]["file"]
    r = client.post(f"{B}/submission/convert",
                    json={"template_file": template, "scenario_file": scenario})
    assert r.status_code == 200, r.text
    assert not r.json()["validation"].get("errors"), r.json()["validation"]["errors"]
    payload = r.json()["payload"]
    stations = {s["name"]: (s["RatedPower"], s["Commissioned"])
                for s in payload["scenario_data"]["pumpStation"]}
    assert stations == {"north": (120, 2019), "harbour": (75.5, 2021), "ridge": (300, 2024)}
    units = payload["units"]["scenario_data"]["pumpStation"]
    assert [u["RatedPower"] for u in units] == ["KiloW"] * 3


def test_a_new_chat_on_the_built_workspace_does_not_start_at_the_mapping(onboarded):
    """What went wrong in a live demo: the workspace is built, the user opens the
    chat that built it, and must not be walked through the mapping again."""
    client = onboarded.client
    chats = client.get(f"{B}/agent/chats").json()
    assert chats, "the chat that built the workspace is not listed"
    r = client.post(f"{B}/agent/session", json={"chat_id": chats[0]["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["stage"] == "built", r.json()["stage"]

    session_id = client.post(f"{B}/agent/session", json={}).json()["session_id"]
    turn = _say(client, session_id, "what scenarios are present")
    reply = " ".join(m["content"] for m in turn["new"] if m["role"] == "assistant")
    scenario = client.get(f"{B}/submission/scenarios").json()[0]["file"]
    assert scenario.removesuffix(".ttl") in reply, reply


def test_a_service_nobody_named_has_no_address_and_cannot_be_submitted_to(onboarded):
    """The folder and its guide name no service address. The registration
    carries none, and Submit says so instead of sending the payload somewhere."""
    client = onboarded.client
    template = client.get(f"{B}/submission/templates").json()[0]
    assert not template["url"], template["url"]

    scenario = client.get(f"{B}/submission/scenarios").json()[0]["file"]
    payload = client.post(f"{B}/submission/convert", json={
        "template_file": template["file"], "scenario_file": scenario}).json()["payload"]
    r = client.post(f"{B}/submission/submit", json={
        "template_file": template["file"], "payload": payload, "scenario_file": scenario})
    assert r.status_code == 400, r.text
    assert "No service address is set" in r.json()["detail"]
    assert onboarded.service.received == []


# ── the tracked rebuild command ──────────────────────────────────────────────
def _script(repo_root, name):
    import importlib.util
    import sys

    sys.path.insert(0, str(repo_root / "scripts"))
    spec = importlib.util.spec_from_file_location(name, repo_root / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_rebuild_command_builds_keeps_and_replaces_a_workspace(fresh, tmp_path, repo_root):
    rebuild = _script(repo_root, "rebuild_test_workspaces")
    smoke = _script(repo_root, "smoke_check")
    folder = tmp_path / "07-pump-stations"
    folder.mkdir()
    (folder / "stations.csv").write_text(STATIONS_CSV, encoding="utf-8")
    (folder / "onboarding_guide.md").write_text(GUIDE, encoding="utf-8")
    ws_id = rebuild.workspace_id(folder.name)
    assert ws_id == "workspace_uc07_pump_stations"
    api = smoke.Api("http://testserver", request=fresh.client.request)
    base = f"/api/workspaces/{ws_id}"

    fresh.model.queue(MAPPING)
    assert rebuild.rebuild(api, folder, ws_id) == {"workspace": ws_id, "status": "built",
                                                    "detail": ""}
    types = fresh.client.get(f"{base}/components?all_levels=false").json()
    assert [(t["type"].rsplit("#", 1)[-1], t["count"]) for t in types] == [("PumpStation", 3)]
    # the chat that built it is the one left, at the step a user would be at
    chats = fresh.client.get(f"{base}/agent/chats").json()
    assert len(chats) == 1
    opened = fresh.client.post(f"{base}/agent/session", json={"chat_id": chats[0]["id"]}).json()
    assert opened["stage"] == "built"

    assert rebuild.rebuild(api, folder, ws_id)["status"] == "kept"     # no model call queued

    fresh.model.queue(MAPPING)
    assert rebuild.rebuild(api, folder, ws_id, replace=True)["status"] == "built"
    assert len(fresh.client.get(f"{base}/agent/chats").json()) == 1
    assert smoke.check_workspace(api, ws_id, submit=False)["fail"] == []
