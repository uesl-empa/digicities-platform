#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Build test workspaces from their folders, the way a user does it.

Each folder is onboarded through the API the website uses: the workspace is
created (or, with ``--replace``, cleared), the folder is uploaded to the agent
in a new chat, the agent maps it with its defaults (auto mode), and the chat
says ``build``. The chat that built the workspace is the one left in it, at
the step a user would have reached. Nothing writes workspace files or the
triplestore behind the API's back.

    python scripts/rebuild_test_workspaces.py http://localhost CASES_DIR
    python scripts/rebuild_test_workspaces.py http://localhost CASES_DIR 05-energy-technology-database
    python scripts/rebuild_test_workspaces.py http://localhost CASES_DIR --replace --check

``CASES_DIR`` holds one folder per case (the agent repository's
``test-usecases``). A folder ``05-some-name`` becomes the workspace
``workspace_uc05_some_name`` (``--prefix`` changes ``workspace_uc``). An
existing workspace is left alone unless ``--replace`` is given. ``--check``
runs the smoke check (``scripts/smoke_check.py``) on each built workspace.

The mapping is made by the language model the installation is set up with, so
a run costs model calls and takes minutes per folder. With login on, give the
account in SMOKE_EMAIL and SMOKE_PASSWORD.
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
import zipfile
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import smoke_check  # noqa: E402

BUILD_TIMEOUT = 3600


def workspace_id(folder_name: str, prefix: str = "workspace_uc") -> str:
    """``05-some-name`` -> ``workspace_uc05_some_name``."""
    slug = re.sub(r"[^a-z0-9]+", "_", folder_name.lower()).strip("_")
    return f"{prefix}{slug}" if slug[:1].isdigit() else f"{prefix}_{slug}"


def zip_folder(folder: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(folder.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                z.write(path, (Path(folder.name) / path.relative_to(folder)).as_posix())
    return buf.getvalue()


def _last_reply(turn: dict) -> str:
    said = [m["content"] for m in turn.get("new") or turn.get("messages") or []
            if m["role"] == "assistant"]
    return (said[-1] if said else "")[:300]


def rebuild(api: "smoke_check.Api", folder: Path, ws_id: str, replace: bool = False) -> dict:
    """Onboard ``folder`` into ``ws_id``. Returns ``{"workspace", "status", "detail"}``;
    status is ``built``, ``kept`` (it existed and ``replace`` was not given) or ``failed``."""
    out = {"workspace": ws_id, "status": "failed", "detail": ""}
    base = f"/workspaces/{quote(ws_id)}"

    code, r, _ = api.call("GET", base)
    if code == 200:
        if not replace:
            return {**out, "status": "kept", "detail": "exists; give --replace to rebuild it"}
        code, r, _ = api.call("POST", base + "/clear", json={"confirm": ws_id}, timeout=600)
        if code != 200:
            return {**out, "detail": f"clear: {code} {smoke_check._short(r)}"}
    else:
        code, r, _ = api.call("POST", "/workspaces", timeout=600,
                              json={"name": folder.name, "workspace_id": ws_id})
        if code != 200:
            return {**out, "detail": f"create: {code} {smoke_check._short(r)}"}

    code, r, _ = api.call("POST", base + "/agent/session", json={})
    if code != 200:
        return {**out, "detail": f"new chat: {code} {smoke_check._short(r)}"}
    session_id = r.json()["session_id"]
    code, r, _ = api.call("POST", base + "/agent/mode",
                          json={"session_id": session_id, "mode": "auto"})
    if code != 200:
        return {**out, "detail": f"auto mode: {code} {smoke_check._short(r)}"}

    code, r, _ = api.call("POST", base + "/agent/upload", timeout=BUILD_TIMEOUT,
                          data={"session_id": session_id},
                          files={"file": (folder.name + ".zip", zip_folder(folder),
                                          "application/zip")})
    if code != 200:
        return {**out, "detail": f"upload: {code} {smoke_check._short(r)}"}
    turn = r.json()
    # A folder a converter tool recognises is asked about before any mapping:
    # use the converter, and leave unstated what the tool's files do not state.
    for answer in ("yes", "go"):
        if turn.get("error") or turn.get("stage") == "confirm":
            break
        code, r, _ = api.call("POST", base + "/agent/message", timeout=BUILD_TIMEOUT,
                              json={"session_id": session_id, "text": answer})
        if code != 200:
            return {**out, "detail": f"answer {answer}: {code} {smoke_check._short(r)}"}
        turn = r.json()
    if turn.get("error") or turn.get("stage") != "confirm":
        return {**out, "detail": f"no mapping to confirm (step {turn.get('stage')}): "
                                 f"{turn.get('error') or _last_reply(turn)}"}

    code, r, _ = api.call("POST", base + "/agent/message", timeout=BUILD_TIMEOUT,
                          json={"session_id": session_id, "text": "build"})
    if code != 200:
        return {**out, "detail": f"build: {code} {smoke_check._short(r)}"}
    turn = r.json()
    if turn.get("error") or turn.get("stage") != "built":
        return {**out, "detail": f"not built (step {turn.get('stage')}): "
                                 f"{turn.get('error') or _last_reply(turn)}"}
    return {**out, "status": "built"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("base_url", help="where the installation answers, e.g. http://localhost")
    parser.add_argument("cases_dir", type=Path, help="the folder holding one folder per case")
    parser.add_argument("cases", nargs="*", help="case folder names (default: all)")
    parser.add_argument("--prefix", default="workspace_uc", help="workspace id prefix")
    parser.add_argument("--replace", action="store_true",
                        help="clear and rebuild a workspace that already exists")
    parser.add_argument("--check", action="store_true",
                        help="run the smoke check on each built workspace")
    args = parser.parse_args()

    folders = sorted(p for p in args.cases_dir.iterdir()
                     if p.is_dir() and (not args.cases or p.name in args.cases))
    missing = set(args.cases) - {p.name for p in folders}
    if missing:
        raise SystemExit(f"no such case folder(s) in {args.cases_dir}: {sorted(missing)}")

    api = smoke_check.Api(args.base_url)
    if os.getenv("SMOKE_EMAIL"):
        api.login(os.environ["SMOKE_EMAIL"], os.getenv("SMOKE_PASSWORD", ""))

    failed = 0
    for folder in folders:
        result = rebuild(api, folder, workspace_id(folder.name, args.prefix), args.replace)
        line = f"{result['status'].upper():6} {result['workspace']}"
        if result["detail"]:
            line += f": {result['detail']}"
        if result["status"] == "built" and args.check:
            checked = smoke_check.check_workspace(api, result["workspace"], submit=False)
            line += "".join(f"\n      x {f}" for f in checked["fail"]) or "  (check passed)"
            failed += bool(checked["fail"])
        failed += result["status"] == "failed"
        print(line, flush=True)
    print(f"{len(folders)} folders, {failed} with failures")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
