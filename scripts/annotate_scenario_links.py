#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker
"""Make saved scenarios say which of their links the replica holds.

A scenario link that restates a connection of the replica names it
(``mirrorsLink``); one that does not is assumed for the scenario. Scenarios
saved before the platform recorded this say nothing. This goes through the
scenarios of a running installation and reports, per scenario, how many links
are real, how many would be recorded, and which are assumed.

    python scripts/annotate_scenario_links.py http://localhost            # report only
    python scripts/annotate_scenario_links.py http://localhost ws_a ws_b  # only these
    python scripts/annotate_scenario_links.py http://localhost --write    # record it
    python scripts/annotate_scenario_links.py http://localhost --write --drop-self-links

Without ``--write`` nothing is changed. With it, the missing lines are added to
each scenario file and nothing else in the file changes. ``--drop-self-links``
also removes the links that run from a thing to itself (they connect nothing);
a file that had one is written out again as a whole. It only uses the API
the website uses; with login on, give the account in SMOKE_EMAIL and
SMOKE_PASSWORD. Exit code 0 unless a scenario could not be read or written.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_check import Api  # noqa: E402  the same client the smoke check uses


def annotate_workspace(api: Api, ws: str, *, write: bool, drop_self: bool = False) -> dict:
    """``{"scenarios", "real", "recorded", "dropped", "assumed", "problems", "fail"}`` for
    one workspace. ``recorded`` counts the links that now say (or, without
    ``write``, would say) what they mirror; ``assumed`` lists the links the
    replica does not hold; ``problems`` what else disagrees."""
    base = f"/workspaces/{quote(ws, safe='')}/scenario"
    res = {"scenarios": 0, "real": 0, "recorded": 0, "dropped": 0, "assumed": [],
           "problems": [], "fail": []}
    code, r, _ = api.call("GET", f"{base}/list")
    if code != 200:
        res["fail"].append(f"cannot list the scenarios: {code}")
        return res
    for name in r.json():
        code, r, _ = api.call("POST", f"{base}/links/annotate",
                              json={"name": name, "save": write, "drop_self_links": drop_self})
        if code != 200:
            res["fail"].append(f"{name}: annotate answered {code} {getattr(r, 'text', r)}")
            continue
        res["recorded"] += len(r.json()["added"])
        res["dropped"] += len(r.json()["dropped"])
        code, r, _ = api.call("GET", f"{base}/links?name={quote(name, safe='')}")
        if code != 200:
            res["fail"].append(f"{name}: links answered {code} {getattr(r, 'text', r)}")
            continue
        res["scenarios"] += 1
        for link in r.json()["links"]:
            if link["kind"] == "real":
                res["real"] += 1
            elif link["kind"] == "assumed" and not link["in_replica"]:
                res["assumed"].append(f"{name}: {link['source']} -> {link['target']}"
                                      + (f" ({link['problem']})" if link["problem"] else ""))
            elif link["problem"] and write:
                res["problems"].append(f"{name}: {link['source']} -> {link['target']}: "
                                       f"{link['problem']}")
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("base_url", help="where the installation answers, e.g. http://localhost")
    parser.add_argument("workspaces", nargs="*", help="workspace ids (default: all)")
    parser.add_argument("--write", action="store_true",
                        help="add the missing lines to the scenario files (default: report only)")
    parser.add_argument("--drop-self-links", action="store_true",
                        help="also remove the links that run from a thing to itself")
    args = parser.parse_args()

    api = Api(args.base_url)
    if os.getenv("SMOKE_EMAIL"):
        api.login(os.environ["SMOKE_EMAIL"], os.getenv("SMOKE_PASSWORD", ""))

    failed = 0
    done = "recorded" if args.write else "to record"
    for ws in args.workspaces or api.workspaces():
        res = annotate_workspace(api, ws, write=args.write, drop_self=args.drop_self_links)
        failed += bool(res["fail"])
        print(f"{'FAIL' if res['fail'] else 'OK  '} {ws}: scenarios={res['scenarios']} "
              f"real={res['real']} {done}={res['recorded']} self-links={res['dropped']} "
              f"assumed={len(res['assumed'])}"
              + "".join(f"\n      x {f}" for f in res["fail"])
              + "".join(f"\n      ! {p}" for p in res["problems"])
              + "".join(f"\n      . assumed {a}" for a in res["assumed"][:10])
              + (f"\n      . and {len(res['assumed']) - 10} more" if len(res["assumed"]) > 10 else ""),
              flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
