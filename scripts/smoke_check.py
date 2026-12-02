#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Do what a user does in every workspace of a running installation.

Run it before a demo and after any change to live workspaces:

    python scripts/smoke_check.py http://localhost            # every workspace
    python scripts/smoke_check.py http://localhost ws_a ws_b  # only these
    python scripts/smoke_check.py http://localhost --no-submit

It only uses the API the website uses. With login on, give the account in
SMOKE_EMAIL and SMOKE_PASSWORD. Per workspace it:

1. opens it: every call the workspace page makes, then one component page;
2. downloads the first scenario file;
3. opens the newest saved chat, which must not open at the mapping step;
4. asks the agent, in a new chat, which scenarios and which files there are,
   and deletes that chat again;
5. converts every scenario for the service it was built for (no errors allowed);
6. submits one scenario to each service that answers (not saved as a result).

Exit code 0 when no workspace has a failure. ``--report FILE`` writes the
details as JSON.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from urllib.parse import quote

import requests

PAGE_CALLS = ["", "/info", "/components?all_levels=false", "/collections",
              "/ontology/extensions", "/ontology/meta", "/scenario/list",
              "/submission/templates", "/submission/scenarios", "/submission/results",
              "/configurations", "/agent/models", "/agent/settings", "/agent/chats"]
SLOW_SECONDS = 20


class Api:
    def __init__(self, base_url: str, request=requests.request):
        self.root = base_url.rstrip("/") + "/api"
        self.headers: dict[str, str] = {}
        self._request = request         # the HTTP call; a test passes its own client's

    def login(self, email: str, password: str) -> None:
        r = self._request("POST", f"{self.root}/auth/login", timeout=30,
                          json={"email": email, "password": password})
        r.raise_for_status()
        self.headers = {"Authorization": "Bearer " + r.json()["token"]}

    def call(self, method: str, path: str, timeout: float = 300, **kw):
        """(status, response or the exception, seconds). Status 0: no answer."""
        started = time.time()
        try:
            r = self._request(method, self.root + path, headers=self.headers,
                              timeout=timeout, **kw)
            return r.status_code, r, round(time.time() - started, 1)
        except (requests.RequestException, OSError) as exc:
            return 0, exc, round(time.time() - started, 1)

    def workspaces(self) -> list[str]:
        code, r, _ = self.call("GET", "/workspaces")
        if code != 200:
            raise SystemExit(f"cannot list workspaces: {code} {getattr(r, 'text', r)}")
        listed = r.json()
        items = listed.get("items", []) if isinstance(listed, dict) else listed
        return sorted(w["id"] for w in items)


def _short(r) -> str:
    return str(getattr(r, "text", r))[:150]


def check_workspace(api: Api, ws: str, submit: bool) -> dict:
    base = f"/workspaces/{quote(ws)}"
    res: dict = {"fail": [], "notes": []}
    bad, note = res["fail"].append, res["notes"].append

    # 1. open it
    for path in PAGE_CALLS:
        code, r, seconds = api.call("GET", base + path)
        if code != 200:
            bad(f"open {path or '/'}: {code} {_short(r)}")
        elif seconds > SLOW_SECONDS:
            note(f"slow {path}: {seconds}s")
    code, r, _ = api.call("GET", base + "/components?all_levels=false")
    types = r.json() if code == 200 else []
    res["component_types"] = len(types)
    if types:
        name = types[0].get("name") or types[0].get("type")
        code, r, _ = api.call("GET", f"{base}/components/{quote(str(name), safe='')}?all_levels=false")
        if code != 200:
            bad(f"component page {name}: {code}")
    else:
        bad("no component types shown")

    # 2. download a file
    code, r, _ = api.call("GET", base + "/submission/scenarios")
    scenarios = r.json() if code == 200 else []
    if scenarios:
        path = quote("scenarios/" + scenarios[0]["file"])
        code, r, _ = api.call("GET", f"{base}/files/download?path={path}")
        if code != 200 or not r.content:
            bad(f"download scenarios/{scenarios[0]['file']}: {code}")
    code, r, _ = api.call("GET", base + "/submission/templates")
    templates = r.json() if code == 200 else []

    # 3. the newest saved chat
    code, r, _ = api.call("GET", base + "/agent/chats")
    chats = r.json() if code == 200 else []
    if chats:
        code, r, _ = api.call("POST", base + "/agent/session", json={"chat_id": chats[0]["id"]})
        stage = r.json().get("stage") if code == 200 else None
        res["saved_chat_step"] = stage
        if code != 200:
            bad(f"open saved chat: {code}")
        elif stage in ("gates", "confirm"):
            bad(f"the newest saved chat opens at the mapping step ({stage})")

    # 4. two questions in a new chat, which is deleted afterwards
    code, r, _ = api.call("POST", base + "/agent/session", json={})
    if code != 200:
        bad(f"new chat: {code} {_short(r)}")
    else:
        session_id, chat_id = r.json()["session_id"], None
        questions = [
            ("what scenarios are present", [s["file"].rsplit(".", 1)[0] for s in scenarios]),
            ("what are the files available in this workspace", [t["file"] for t in templates]),
        ]
        for text, expected in questions:
            code, r, _ = api.call("POST", base + "/agent/message",
                                  json={"session_id": session_id, "text": text})
            if code != 200:
                bad(f"agent '{text}': {code} {_short(r)}")
                continue
            turn = r.json()
            chat_id = turn.get("chat_id") or chat_id
            reply = "\n".join(m["content"] for m in turn.get("new", [])
                              if m["role"] == "assistant")
            missing = [name for name in expected if name not in reply]
            if turn.get("error") or not reply.strip() or missing:
                bad(f"agent '{text}': the reply lacks {missing or 'an answer'}: {reply[:150]!r}")
        if chat_id:
            code, r, _ = api.call("DELETE", f"{base}/agent/chats/{quote(chat_id, safe='')}")
            if code != 200:
                note(f"the check's own chat {chat_id} was not deleted: {code}")

    # 5 and 6. convert every scenario for its service; submit one per service
    res["services"], res["converted"], res["submitted"] = len(templates), 0, 0
    by_service: dict = {}
    for t in templates:
        by_service.setdefault(t["service_name"], []).append(t)
    pairs = [(s["file"], t["file"]) for s in scenarios for t in by_service.get(s.get("service"), [])]
    res["pairs"] = len(pairs)
    unpaired = [s["file"] for s in scenarios if s.get("service") not in by_service]
    if unpaired:
        note(f"scenarios with no matching service: {unpaired}")
    reachable = {}
    for t in templates:
        code, r, _ = api.call("POST", base + "/submission/test", timeout=60,
                              json={"template_file": t["file"]})
        answer = r.json() if code == 200 else {}
        reachable[t["file"]] = bool(answer.get("ok") or answer.get("success")
                                    or answer.get("reachable"))
        if not reachable[t["file"]]:
            note(f"service not reachable: {t['file']} -> {t.get('endpoint')}")
    submitted_to = set()
    for scenario_file, template_file in pairs:
        code, r, _ = api.call("POST", base + "/submission/convert",
                              json={"template_file": template_file, "scenario_file": scenario_file})
        if code != 200:
            bad(f"convert {scenario_file} for {template_file}: {code} {_short(r)}")
            continue
        converted = r.json()
        errors = converted["validation"].get("errors") or []
        if errors:
            bad(f"convert {scenario_file} for {template_file}: {len(errors)} error(s): "
                f"{errors[0][:120]}")
            continue
        res["converted"] += 1
        if submit and reachable.get(template_file) and template_file not in submitted_to:
            submitted_to.add(template_file)
            code, r, _ = api.call("POST", base + "/submission/submit", timeout=900,
                                  json={"template_file": template_file,
                                        "payload": converted["payload"],
                                        "scenario_file": scenario_file, "persist": False})
            if code != 200 or not r.json().get("ok"):
                why = r.json().get("error") if code == 200 else _short(r)
                bad(f"submit {scenario_file} to {template_file}: {code} {str(why)[:150]}")
            else:
                res["submitted"] += 1
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("base_url", help="where the installation answers, e.g. http://localhost")
    parser.add_argument("workspaces", nargs="*", help="workspace ids (default: all)")
    parser.add_argument("--no-submit", action="store_true", help="convert only, send nothing")
    parser.add_argument("--report", help="write the details to this JSON file")
    args = parser.parse_args()

    api = Api(args.base_url)
    if os.getenv("SMOKE_EMAIL"):
        api.login(os.environ["SMOKE_EMAIL"], os.getenv("SMOKE_PASSWORD", ""))

    report = {}
    for ws in args.workspaces or api.workspaces():
        res = report[ws] = check_workspace(api, ws, submit=not args.no_submit)
        print(f"{'FAIL' if res['fail'] else 'OK  '} {ws}: types={res['component_types']} "
              f"chat={res.get('saved_chat_step', '-')} services={res['services']} "
              f"converted={res['converted']}/{res['pairs']} submitted={res['submitted']}"
              + "".join(f"\n      x {f}" for f in res["fail"])
              + "".join(f"\n      . {n}" for n in res["notes"]), flush=True)
    failed = sum(1 for r in report.values() if r["fail"])
    print(f"{len(report)} workspaces, {failed} with failures")
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
