# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The foundation view of a workspace.

A workspace built from a folder has a registration of its own that asks for
every record. While that registration has no address it is the workspace's
foundation view, not a service: it can be converted, and there is nowhere to
send it. Services read part of the same records through registrations of
their own.
"""
from __future__ import annotations

import json
from pathlib import Path

IDENTITY_FILE = "workspace_meta/service_identity.json"


def has_address(template: dict | None) -> bool:
    """Can anything be sent to it: a URL, or a Redis stream to write to."""
    conn = (template or {}).get("connection") or {}
    if str(conn.get("transport") or "http").lower() == "redis":
        return bool(conn.get("request_stream") or conn.get("result_stream"))
    return bool(str(conn.get("url") or "").strip())


def own_registration(ws_folder) -> Path | None:
    """The registration the build wrote for the folder itself, named by the
    workspace's identity file; None when the workspace has none."""
    root = Path(ws_folder)
    try:
        ident = json.loads((root / IDENTITY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    service_id = str((ident or {}).get("service_id") or "").strip() if isinstance(ident, dict) else ""
    if not service_id:
        return None
    p = root / "services" / f"{service_id}.yaml"
    return p if p.exists() else None


def is_foundation(ws_folder, template_path, template: dict | None) -> bool:
    """Is this registration the workspace's own, with no address."""
    own = own_registration(ws_folder)
    return bool(own and template_path
                and Path(template_path).resolve() == own.resolve()
                and not has_address(template))
