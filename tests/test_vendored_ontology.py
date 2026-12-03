# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The vendored ontology is one release: core, modules and the version pin agree.

There is one vendored copy (``data/ontology``). Provisioning loads it into
every workspace's graph, and the agent and the Ontology Manager read the same
files, so they cannot disagree about what a class is.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "ontology"


def _version(path: Path) -> str:
    found = re.search(r'owl:versionInfo\s+"([^"]+)"', path.read_text(encoding="utf-8"))
    assert found, f"{path.name} states no version"
    return found.group(1)


def test_the_version_pin_names_the_vendored_core():
    pin = (DATA / "VERSION").read_text(encoding="utf-8").strip()
    assert pin == f"v{_version(DATA / 'dici_onto_core.ttl')}"


def test_every_module_is_at_the_cores_version():
    modules = sorted((DATA / "modules").glob("*/dici_onto_*.ttl"))
    assert modules, "no domain module vendored"
    core = _version(DATA / "dici_onto_core.ttl")
    assert {m.name: _version(m) for m in modules} == {m.name: core for m in modules}


def test_provisioning_loads_the_copy_everything_else_reads(monkeypatch):
    from backend import ontology_modules
    from backend.workspace import graphdb_provisioning

    monkeypatch.delenv("ONTOLOGY_DIR", raising=False)
    assert graphdb_provisioning._ontology_dir() == ontology_modules.default_dir() == DATA


def test_there_is_one_vendored_copy():
    copies = [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("dici_onto_core.ttl")
              if not {"node_modules", ".git"} & set(p.parts)]
    assert copies == ["data/ontology/dici_onto_core.ttl"]
