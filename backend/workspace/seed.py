# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""Put the files of a folder into a workspace's storage.

For scripts that load a workspace built elsewhere into a running platform:
every file goes through the workspace's storage, so it lands wherever this
installation keeps workspace files.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .context import WorkspaceContext

log = logging.getLogger(__name__)

# Folder names of an older layout and the name each has now.
LEGACY_TO_CANONICAL = {
    "ontology_extensions": "ontology/extensions",
    "data_products": "private_data_products",
}


def _remap_relative(rel: Path) -> Path:
    """The path a file of the older layout has in the current one."""
    parts = list(rel.parts)
    if parts and parts[0] in LEGACY_TO_CANONICAL:
        parts[0:1] = LEGACY_TO_CANONICAL[parts[0]].split("/")
    return Path(*parts)


def upload_dir_to_workspace(
    ctx: WorkspaceContext,
    src_dir: Path,
    *,
    remap: bool = True,
    skip_filenames: tuple[str, ...] = ("README.md",),
) -> dict:
    """Write every file under ``src_dir`` into the workspace's storage, at the
    same relative path (``remap=True`` renames the top folders of the older
    layout). A file is written byte for byte.

    Returns ``{"uploaded": [...], "skipped": [...], "total": n}``. ``skipped``
    holds the files named in ``skip_filenames`` and any file that could not be
    written: a caller that needs every file checks it.
    """
    src_dir = Path(src_dir)
    if not src_dir.exists():
        raise FileNotFoundError(src_dir)

    uploaded: list[str] = []
    skipped: list[str] = []
    for path in sorted(p for p in src_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(src_dir)
        if path.name in skip_filenames:
            skipped.append(rel.as_posix())
            continue
        dest = (_remap_relative(rel) if remap else rel).as_posix()
        try:
            ctx.storage.write_bytes(dest, path.read_bytes())
            uploaded.append(dest)
        except OSError as exc:      # the store refused this file: say so, go on
            log.warning("not written: %s -> %s: %s", path, dest, exc)
            skipped.append(dest)
    return {"uploaded": uploaded, "skipped": skipped, "total": len(uploaded)}
