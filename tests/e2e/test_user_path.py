# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""What a user does with a workspace, through the API the website calls.

Each test runs twice: with the workspace's files under ``USECASES_DIR`` and
with them in a folder the registry names. See ``conftest.py`` for what is real
and what is a stand-in.
"""
from __future__ import annotations

import json

import pytest

from e2e_support import B, WS_ID

pytestmark = pytest.mark.e2e

SCENARIOS = ["energy_sim_baseline.ttl", "energy_sim_old_building.ttl",
             "energy_sim_retrofit.ttl", "energy_sim_townblock.ttl"]
TEMPLATE = "demo_energy_simulator.yaml"

# Every call the workspace page makes when it opens.
PAGE_CALLS = ["", "/info", "/components?all_levels=false", "/collections",
              "/ontology/extensions", "/ontology/meta", "/scenario/list",
              "/submission/templates", "/submission/scenarios", "/submission/results",
              "/configurations", "/agent/models", "/agent/settings", "/agent/chats"]


def _new_chat(client) -> str:
    r = client.post(f"{B}/agent/session", json={})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def _ask(client, session_id: str, text: str) -> dict:
    r = client.post(f"{B}/agent/message", json={"session_id": session_id, "text": text})
    assert r.status_code == 200, r.text
    turn = r.json()
    assert not turn.get("error"), turn["error"]
    turn["reply"] = "\n".join(m["content"] for m in turn["new"] if m["role"] == "assistant")
    return turn


# ── E1: open the workspace ───────────────────────────────────────────────────
def test_the_workspace_opens_with_all_its_pages(client):
    for path in PAGE_CALLS:
        r = client.get(B + path)
        assert r.status_code == 200, f"{path or '/'}: {r.status_code} {r.text[:200]}"

    assert [s["file"] for s in client.get(f"{B}/submission/scenarios").json()] == SCENARIOS
    assert [t["file"] for t in client.get(f"{B}/submission/templates").json()] == [TEMPLATE]
    types = client.get(f"{B}/components?all_levels=false").json()
    assert types, "the workspace shows no component types"


# ── E2: a new chat answers from the workspace ────────────────────────────────
def test_a_new_chat_lists_the_scenarios_and_the_files(client):
    session_id = _new_chat(client)

    scenarios = _ask(client, session_id, "what scenarios are present")
    for name in SCENARIOS:
        assert name.removesuffix(".ttl") in scenarios["reply"], scenarios["reply"]

    files = _ask(client, session_id, "what are the files available in this workspace")
    assert TEMPLATE in files["reply"], files["reply"]


# ── E3: a saved chat follows the workspace ───────────────────────────────────
def test_a_chat_saved_before_the_build_does_not_reopen_at_the_mapping_step(client, stack):
    """A chat left waiting for the user to confirm a mapping, on a workspace that
    has been built since, must not open at that step again."""
    session_id = _new_chat(client)
    chat_id = _ask(client, session_id, "what scenarios are present")["chat_id"]
    listed = client.get(f"{B}/agent/chats").json()
    assert chat_id in [c["id"] for c in listed], "the chat was not saved where chats are listed"

    saved = stack.root / "workspace_meta" / "onboarding_chats" / f"{chat_id}.json"
    assert saved.is_file(), "the chat was not saved in the workspace's own folder"
    record = json.loads(saved.read_text(encoding="utf-8"))
    # The chat as it would be had it stopped at its mapping, before any build:
    # it has a plan, and it saw no built data in the workspace.
    record["state"]["oa_stage"] = "confirm"
    record["state"]["oa_spec"] = {"name": "an older mapping", "components": []}
    record["state"]["oa_replica_seen"] = None
    saved.write_text(json.dumps(record), encoding="utf-8")

    r = client.post(f"{B}/agent/session", json={"chat_id": chat_id})
    assert r.status_code == 200, r.text
    assert r.json()["stage"] not in ("gates", "confirm"), r.json()["stage"]


def test_a_deleted_chat_is_gone_and_stays_gone(client):
    session_id = _new_chat(client)
    chat_id = _ask(client, session_id, "what scenarios are present")["chat_id"]

    assert client.delete(f"{B}/agent/chats/{chat_id}").status_code == 200

    assert chat_id not in [c["id"] for c in client.get(f"{B}/agent/chats").json()]
    # its session is closed with it, so a late turn cannot save the chat back
    late = client.post(f"{B}/agent/message", json={"session_id": session_id, "text": "files"})
    assert late.status_code == 404
    assert client.delete(f"{B}/agent/chats/{chat_id}").status_code == 404
    assert client.delete(f"{B}/agent/chats/..%2F..%2Fmetadata").status_code == 404


# ── E5: convert and submit ───────────────────────────────────────────────────
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_scenario_converts_without_errors(client, scenario):
    r = client.post(f"{B}/submission/convert",
                    json={"template_file": TEMPLATE, "scenario_file": scenario})
    assert r.status_code == 200, r.text
    assert not r.json()["validation"].get("errors"), r.json()["validation"]["errors"]


def test_a_converted_scenario_reaches_the_service_and_its_result_is_kept(client, stack):
    converted = client.post(f"{B}/submission/convert",
                            json={"template_file": TEMPLATE, "scenario_file": SCENARIOS[0]}).json()
    payload = converted["payload"]

    r = client.post(f"{B}/submission/submit",
                    json={"template_file": TEMPLATE, "payload": payload,
                          "scenario_file": SCENARIOS[0], "persist": True})
    assert r.status_code == 200, r.text
    assert r.json()["ok"], r.json()
    assert r.json()["response"]["total_cost"] == 1234.5

    assert len(stack.service.received) == 1
    assert stack.service.received[0]["scenario_data"] == payload["scenario_data"]

    results = client.get(f"{B}/submission/results").json()
    assert results, "the result of the run is not listed"


def test_a_built_scenario_says_which_of_its_links_are_real(client):
    """The replica says the buildings stand in the town centre and nothing
    about one building feeding another. A scenario built with both links
    states which one it mirrors; the other is an assumption of the scenario.
    What a link is does not change what the model receives."""
    p = "https://digicities.info/proj/energy-simulation"
    town, mfh, sfh = f"{p}/Location/TownCentre", f"{p}/Building/MFH_1", f"{p}/Building/SFH_1"
    spec = {"scenario_name": "E2E links", "service_name": "demo_energy_simulator",
            "components": [{"uri": town, "type": "Location"}, {"uri": mfh, "type": "Building"},
                           {"uri": sfh, "type": "Building"}],
            "links": [{"source": "scenario", "target": town, "link_type": "scenario_automatic"},
                      {"source": town, "target": mfh}, {"source": town, "target": sfh},
                      {"source": mfh, "target": sfh}]}
    r = client.post(f"{B}/scenario/build", json=spec)
    assert r.status_code == 200, r.text
    saved = r.json()["saved"]
    try:
        assert r.json()["mirrored"] == 2
        answer = client.get(f"{B}/scenario/links", params={"name": saved}).json()
        listed = answer["links"]
        located = "https://digicities.info/ontology#locatedIn"
        assert sorted((e["source"], e["target"], e["kind"], e["mirrors"]) for e in listed) == sorted([
            (answer["scenario_uri"], town, "membership", None),
            (town, mfh, "real", located), (town, sfh, "real", located),
            (mfh, sfh, "assumed", None)])
        assert [e["problem"] for e in listed] == [None] * 4
        # Already said: nothing is added a second time.
        again = client.post(f"{B}/scenario/links/annotate", json={"name": saved})
        assert again.status_code == 200 and again.json()["added"] == [] and not again.json()["saved"]
        # The model gets both buildings under the location, as from any scenario.
        r = client.post(f"{B}/submission/convert",
                        json={"template_file": TEMPLATE, "scenario_file": saved})
        assert r.status_code == 200, r.text
        assert not r.json()["validation"].get("errors"), r.json()["validation"]["errors"]
        assert len(r.json()["payload"]["scenario_data"]["location"][0]["buildings"]) == 2
    finally:
        assert client.delete(f"{B}/scenario", params={"name": saved}).status_code == 200
    assert client.get(f"{B}/scenario/links", params={"name": saved}).status_code == 404


def test_the_bundled_scenarios_say_which_links_are_real(client):
    """Every link between two components of the demo names what it mirrors."""
    for scenario in SCENARIOS:
        listed = client.get(f"{B}/scenario/links", params={"name": scenario}).json()["links"]
        assert listed and not [e for e in listed if e["problem"]], (scenario, listed)
        assert {e["kind"] for e in listed} == {"membership", "real"}


def test_a_variant_overrides_values_and_the_payload_carries_them(client, stack):
    """A scenario based on a saved one: its overrides reach the payload, what
    it does not override is inherited, and the scenario it is based on is
    left as it was. Deleting it leaves the graph as it was before, the other
    scenarios' marks on the components they share included."""
    graph_before = stack.triplestore.graph_sizes(WS_ID)
    building = "https://digicities.info/proj/energy-simulation/Building/MFH_1"

    def payload(scenario: str) -> str:
        r = client.post(f"{B}/submission/convert",
                        json={"template_file": TEMPLATE, "scenario_file": scenario})
        assert r.status_code == 200, r.text
        assert not r.json()["validation"].get("errors"), r.json()["validation"]["errors"]
        return r.json()["payload"]["scenario_data"]["location"][0]["buildings"][0]

    before = payload(SCENARIOS[0])
    assert (before["GroundFloorArea"], before["HeatingSupply"]) == (284.0, "GasHeated")
    # What may be overridden is listed with the value in force.
    r = client.get(f"{B}/scenario/overridable", params={"name": SCENARIOS[0]})
    assert r.status_code == 200, r.text
    offered = {a["name"]: a for c in r.json()["components"] if c["uri"] == building
               for a in c["attributes"]}
    assert offered["GroundFloorArea"]["value"] == "284.0"
    assert offered["HeatingSupply"]["value"] == "GasHeated"
    assert "AirHeated" in offered["HeatingSupply"]["choices"]
    spec = {"scenario_name": "E2E variant", "based_on": SCENARIOS[0],
            "overrides": [
                {"component": building, "attribute": "GroundFloorArea", "value": 987.5},
                {"component": building, "attribute": "HeatingSupply", "value": "AirHeated"}]}
    r = client.post(f"{B}/scenario/variant", json=spec)
    assert r.status_code == 200, r.text
    made = r.json()
    try:
        assert made["pushed"], made.get("push_error")
        assert made["saved"] == "E2E_variant.ttl"
        assert [c["value"] for c in made["changes"]] == ["987.5", "AirHeated"]
        assert made["changes"][1]["was"] == "GasHeated"
        assert made["saved"] in client.get(f"{B}/scenario/list").json()

        # The two overrides, and everything else as in the scenario it is based on.
        assert payload(made["saved"]) == dict(before, GroundFloorArea=987.5,
                                              HeatingSupply="AirHeated")
        assert payload(SCENARIOS[0]) == before

        # The same name again, and a value the attribute cannot hold, write nothing.
        assert client.post(f"{B}/scenario/variant", json=spec).status_code == 400
        bad = dict(spec, scenario_name="E2E bad", overrides=[
            {"component": building, "attribute": "GroundFloorArea", "value": "large"}])
        r = client.post(f"{B}/scenario/variant", json=bad)
        assert r.status_code == 400 and "holds a number" in r.json()["detail"]
        assert "E2E_bad.ttl" not in client.get(f"{B}/scenario/list").json()
    finally:
        assert client.delete(f"{B}/scenario", params={"name": made["saved"]}).status_code == 200
    assert stack.triplestore.graph_sizes(WS_ID) == graph_before


# ── E6: reloading the graph loses nothing ────────────────────────────────────
def test_reloading_the_graph_keeps_chats_scenarios_and_collections(client, stack):
    session_id = _new_chat(client)
    chat_id = _ask(client, session_id, "what scenarios are present")["chat_id"]
    options = client.get(f"{B}/collections/options").json()
    assert options["attribute_types"], "the workspace offers nothing to build a collection from"
    attribute = next(iter(options["attribute_types"][0].values()))
    made = client.post(f"{B}/collections", json={"attribute": attribute})
    assert made.status_code == 201, made.text
    collections = [c["name"] for c in client.get(f"{B}/collections").json()]
    assert collections, "the collection that was just made is not listed"
    before = stack.triplestore.graph_sizes(WS_ID)

    assert client.post(f"{B}/provision").status_code == 200

    assert stack.triplestore.graph_sizes(WS_ID) == before
    assert [c["name"] for c in client.get(f"{B}/collections").json()] == collections
    assert chat_id in [c["id"] for c in client.get(f"{B}/agent/chats").json()]
    assert [s["file"] for s in client.get(f"{B}/submission/scenarios").json()] == SCENARIOS


# ── the pre-demo check itself ────────────────────────────────────────────────
def test_the_smoke_check_passes_on_a_healthy_workspace_and_leaves_no_chat(client, stack, repo_root):
    import importlib.util

    spec = importlib.util.spec_from_file_location("smoke_check", repo_root / "scripts" / "smoke_check.py")
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    chats_before = client.get(f"{B}/agent/chats").json()

    result = smoke.check_workspace(smoke.Api("http://testserver", request=client.request),
                                   WS_ID, submit=True)

    assert result["fail"] == [], result
    assert (result["converted"], result["pairs"], result["submitted"]) == (4, 4, 1), result
    # the service saw the connection test and exactly one scenario
    assert len([p for p in stack.service.received if p.get("scenario_data")]) == 1
    assert client.get(f"{B}/agent/chats").json() == chats_before


def test_an_older_scenario_is_brought_up_to_date_by_the_tracked_command(client, stack, repo_root):
    """A scenario saved before links said what they mirror: the command reports
    it without changing it, and with ``write`` records what the replica holds."""
    import importlib.util
    import sys

    sys.path.insert(0, str(repo_root / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "annotate_scenario_links", repo_root / "scripts" / "annotate_scenario_links.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    api = tool.Api("http://testserver", request=client.request)

    current = (stack.root / "scenarios" / SCENARIOS[0]).read_text(encoding="utf-8")
    older = current.split("# What these links mirror", 1)[0].replace(
        "EnergySimBaseline", "EnergySimOlder")
    assert "mirrorsLink" not in older
    path = stack.root / "scenarios" / "older.ttl"
    path.write_text(older, encoding="utf-8")
    try:
        report = tool.annotate_workspace(api, WS_ID, write=False)
        assert report["fail"] == [] and report["recorded"] == 1 and report["assumed"] == []
        assert path.read_text(encoding="utf-8") == older           # report only

        report = tool.annotate_workspace(api, WS_ID, write=True)
        assert report["fail"] == [] and report["recorded"] == 1 and report["problems"] == []
        after = path.read_text(encoding="utf-8")
        assert after.startswith(older.rstrip()) and "mirrorsLink" in after
        kinds = [e["kind"] for e in
                 client.get(f"{B}/scenario/links", params={"name": "older.ttl"}).json()["links"]]
        assert sorted(kinds) == ["membership", "real"]
        # Nothing left to record, here or in the bundled scenarios.
        assert tool.annotate_workspace(api, WS_ID, write=True)["recorded"] == 0
    finally:
        assert client.delete(f"{B}/scenario", params={"name": "older.ttl"}).status_code == 200


def test_collections_are_worked_out_again_when_the_data_changes(client, stack):
    """A collection is derived from the data. When the data is rebuilt, it must
    come back from its definition, not disappear."""
    for existing in client.get(f"{B}/collections").json():
        assert client.delete(f"{B}/collections/{existing['name']}").status_code == 200
    options = client.get(f"{B}/collections/options").json()
    attribute = next(iter(options["attribute_types"][0].values()))
    assert client.post(f"{B}/collections", json={"attribute": attribute}).status_code == 201
    made = [c["name"] for c in client.get(f"{B}/collections").json()]
    assert len(made) == 1

    # the data changes, as a rebuild of the workspace would change it
    replica = next((stack.root / "ingestion" / "output").glob("*.ttl"))
    replica.write_text(replica.read_text(encoding="utf-8") + "\n# rebuilt\n", encoding="utf-8")
    assert client.post(f"{B}/provision").status_code == 200

    assert [c["name"] for c in client.get(f"{B}/collections").json()] == made

    # and a deleted collection stays deleted across the next change
    assert client.delete(f"{B}/collections/{made[0]}").status_code == 200
    replica.write_text(replica.read_text(encoding="utf-8") + "# rebuilt again\n", encoding="utf-8")
    assert client.post(f"{B}/provision").status_code == 200
    assert client.get(f"{B}/collections").json() == []
