# SPDX-License-Identifier: Apache-2.0
"""Check every workspace of a running stack the way Submit would, writing nothing.

    docker exec -w /app -e PYTHONPATH=/app digicities-api \
        python scripts/check_workspaces.py [--json out.json] [--strict] [workspace_id ...]

For each workspace:
  - every service contract is read and any class it lists in full in two
    places is reported (the service would get one class as two lists);
  - every scenario built for a registration is converted and checked against
    it, the same steps as POST /submission/convert (minus the collection
    write); the errors are grouped by cause: an empty list (`link`), a value
    missing (`value`), or the conversion failing (`crash`).

Exit code 1 when a class is listed twice or a conversion fails; with
--strict, also when any payload has an error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(os.getenv("USECASES_DIR", "/app/data/usecases"))
_LINK = re.compile(r"no components found for link '([^']+)'")


def full_blocks(doc: dict) -> dict[str, list[str]]:
    """``{class: [path of each block that lists its fields]}``; a block that
    names its records by link (uri alone) is not counted."""
    found: dict[str, list[str]] = defaultdict(list)

    def walk(node, path):
        for k, v in (node or {}).items():
            if not isinstance(v, dict):
                continue
            if k == "template":
                walk(v, path)
                continue
            tpl = v.get("template") if isinstance(v.get("template"), dict) else (
                v if "link" not in v and "template" not in v else {})
            refs = [x for x in tpl.values()
                    if isinstance(x, str) and "." in x and not x.startswith("CL.")]
            if len(refs) > 1:
                found[refs[0].split(".")[0]].append(path + k)
            walk(v, path + k + ".")
    walk(doc.get("scenario_data"), "")
    return found


def registrations(ws: Path) -> dict[str, list[tuple[Path, dict]]]:
    regs: dict[str, list[tuple[Path, dict]]] = {}
    for p in sorted((ws / "services").glob("*.y*ml")):
        try:
            t = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        if isinstance(t, dict) and t.get("scenario_data"):
            regs.setdefault(t.get("service_name"), []).append((p, t))
    return regs


def check(wid: str) -> dict:
    from apps.api.deps import graph_client
    from apps.api.registry_cache import by_id
    from backend.api_submission.materialize import materialize_against_workspace, workspace_schema
    from backend.api_submission.ttl_converter import convert_scenario
    from backend.api_submission.validation import validate_payload

    ws, out = ROOT / wid, {"twice": [], "payloads": []}
    regs = registrations(ws)
    for _name, docs in regs.items():
        for p, t in docs:
            for cls, paths in full_blocks(t).items():
                if len(paths) > 1:
                    out["twice"].append(f"{p.name}: {cls} at {', '.join(paths)}")
    ctx = by_id(wid)
    storage = getattr(ctx, "storage", None)
    for s in sorted((ws / "scenarios").glob("*.ttl")):
        text = s.read_text(encoding="utf-8")
        m = re.search(r'builtForService\s+"((?:[^"\\]|\\.)*)"', text)
        for p, t in regs.get(m.group(1) if m else None, []):
            row = {"registration": p.name, "scenario": s.name, "errors": []}
            try:
                schema = workspace_schema(storage, skipped=[])
                ttl = materialize_against_workspace(storage, text, graph_client(ctx), skipped=[],
                                                    ontology_graph=schema, template=t)
                raw = convert_scenario(t, ttl, clean=False, ontology_graph=schema)
                row["errors"] = list(validate_payload(raw, t).errors)
            except Exception as exc:  # reported, never hidden
                row["crash"] = f"{type(exc).__name__}: {exc}"
            out["payloads"].append(row)
    return out


def cause(err: str) -> tuple[str, str]:
    m = _LINK.search(err)
    if m:
        return "link", m.group(1)
    return "value", re.sub(r"\[\d+\]", "[]", err.split(" did not resolve")[0])[:120]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--json")
    ap.add_argument("--strict", action="store_true")
    a = ap.parse_args()
    ids = a.ids or sorted(p.name for p in ROOT.glob("workspace_*") if p.is_dir())
    result, twice, crashes, payloads, clean = {}, 0, 0, 0, 0
    by_cause, where = Counter(), defaultdict(set)
    for wid in ids:
        r = result[wid] = check(wid)
        twice += len(r["twice"])
        for line in r["twice"]:
            print(f"TWICE  {wid}: {line}")
        for row in r["payloads"]:
            payloads += 1
            if row.get("crash"):
                crashes += 1
                print(f"CRASH  {wid}: {row['registration']} / {row['scenario']}: {row['crash']}")
            clean += not row["errors"] and not row.get("crash")
            for e in row["errors"]:
                k = cause(e)
                by_cause[k] += 1
                where[k].add(wid)
    print(f"\n{len(ids)} workspaces, {payloads} payloads, {clean} with no error, "
          f"{twice} class(es) listed twice, {crashes} conversion(s) failed")
    for kind in ("link", "value"):
        rows = [(n, k) for k, n in by_cause.items() if k[0] == kind]
        if rows:
            print(f"\n{'empty lists' if kind == 'link' else 'values missing'}: "
                  f"{sum(n for n, _ in rows)}")
            for n, k in sorted(rows, reverse=True)[:25]:
                print(f"  {n:5d} in {len(where[k]):2d} workspace(s)  {k[1]}")
    if a.json:
        Path(a.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
    failed = twice or crashes or (a.strict and payloads != clean)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
