# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The record of one submission, kept under ``results/<service>/``.

The website's Submit and the chat's **submit** both write it here, so the Past
Results list shows a run whichever way it was sent.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .result_files import fetch_result_files


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", text)


def save_result(ws_folder, template: dict, scenario: str | None, payload: Any, *,
                success: bool, status_code: int | None = None, endpoint: str = "",
                request_id: str | None = None, response: Any = None,
                error: str | None = None, validation: dict | None = None) -> dict[str, Any]:
    """Write the record of one submission and fetch the files its response
    links to. Returns ``{"saved": <path in the workspace>, "result_files": [...]}``."""
    root = Path(ws_folder)
    service_name = str(template.get("service_name") or "service")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    scen = (scenario or "payload").rsplit(".", 1)[0]
    d = root / "results" / _safe(service_name)
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{_safe(scen)}_{stamp}.json"

    # Files the response links to are fetched now and kept with this run: the
    # service may overwrite them on its next one.
    def save_file(name: str, data: bytes) -> str:
        kept = d / f"{f.stem}_files" / name
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
        return kept.relative_to(root).as_posix()

    files = fetch_result_files(template, response, success, save_file)
    record: dict[str, Any] = {
        "metadata": {"service_name": service_name, "scenario_name": scen,
                     "timestamp": stamp, "success": success, "status_code": status_code},
        "submission": {"endpoint": endpoint, "request_id": request_id or None},
        "submitted_data": payload,
        "response": response,
        "error": error or None,
    }
    if files:
        record["result_files"] = files
    if validation:
        record["validation"] = validation
    f.write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return {"saved": f.relative_to(root).as_posix(), "result_files": files}
