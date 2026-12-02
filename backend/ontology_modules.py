# SPDX-License-Identifier: Apache-2.0

"""The core ontology and its domain modules: which files make up an ontology.

Since ontology 0.10.0 the core names no domain, and each domain is a module
beside it (energy first). The vendored layout, the same in both copies
(``data/ontology/`` and ``services/graphdb/ontology/``)::

    dici_onto_core.ttl
    modules/<name>/dici_onto_<name>.ttl

A module only adds terms to the core and never changes what the core says
(the ontology repo's build refuses one that does), so loading more modules
than a workspace uses never changes the answer about a term both hold.

A workspace states the modules it uses in its card,
``workspace_meta/metadata.json``, as ``"ontology_modules": ["energy"]``. A card
without the key uses every vendored module: every workspace made before the
split keeps the ontology it was built on. ``[]`` is the core alone.

What follows a workspace's choice: the schema provisioning loads into its graph,
the reference its Ontology Manager checks extensions against, and the vocabulary
the onboarding agent offers in its session (``use_modules``). Readers with no
workspace (the process-wide kind and hierarchy questions) read every vendored
module. A name a module does not name is refused, never skipped.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Iterable, Iterator, Optional, Sequence, Tuple

from rdflib import OWL, RDF, RDFS, Graph

CORE_FILE = "dici_onto_core.ttl"
MODULES_DIR = "modules"
METADATA_PATH = "workspace_meta/metadata.json"
METADATA_KEY = "ontology_modules"

# The modules in force for this context (a session's turn); None = every vendored one.
_ACTIVE: ContextVar[Optional[Tuple[str, ...]]] = ContextVar("ontology_modules", default=None)


def default_dir() -> Path:
    """The vendored ontology directory: ``ONTOLOGY_DIR``, else ``data/ontology``."""
    env = os.environ.get("ONTOLOGY_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1] / "data" / "ontology"


def module_file(name: str, ontology_dir: Optional[Path] = None) -> Path:
    base = Path(ontology_dir) if ontology_dir else default_dir()
    return base / MODULES_DIR / name / f"dici_onto_{name}.ttl"


def available(ontology_dir: Optional[Path] = None) -> list[str]:
    """The modules vendored in ``ontology_dir``, by name."""
    base = (Path(ontology_dir) if ontology_dir else default_dir()) / MODULES_DIR
    if not base.is_dir():
        return []
    return sorted(p.name for p in base.iterdir() if module_file(p.name, base.parent).is_file())


def describe(ontology_dir: Optional[Path] = None) -> list[dict]:
    """Each vendored module as its own ontology header states it: name, label,
    description, version. A module whose header says nothing is shown by its name."""
    out = []
    for name in available(ontology_dir):
        g = Graph().parse(module_file(name, ontology_dir), format="turtle")
        head = next(iter(g.subjects(RDF.type, OWL.Ontology)), None)

        def value(p):
            return str(g.value(head, p) or "") if head is not None else ""
        out.append({"name": name, "label": value(RDFS.label) or name,
                    "description": value(RDFS.comment), "version": value(OWL.versionInfo)})
    return out


def check(names: Iterable[str], ontology_dir: Optional[Path] = None) -> list[str]:
    """``names`` as a sorted list without repeats; a name not vendored raises ValueError."""
    names = sorted(set(names))
    have = available(ontology_dir)
    unknown = [n for n in names if n not in have]
    if unknown:
        raise ValueError(f"unknown ontology module(s) {', '.join(unknown)}; "
                         f"available: {', '.join(have) or 'none'}")
    return names


def active() -> Optional[Tuple[str, ...]]:
    """The modules set for this context by ``use_modules``; None when none was set."""
    return _ACTIVE.get()


@contextlib.contextmanager
def use_modules(names: Optional[Sequence[str]]) -> Iterator[None]:
    """Run a block with ``names`` as the modules in force (None = every vendored one)."""
    token = _ACTIVE.set(None if names is None else tuple(sorted(set(names))))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def files(ontology_dir: Optional[Path] = None,
          modules: Optional[Sequence[str]] = None) -> list[Path]:
    """The core and the modules in force: ``modules``, else the context's, else all."""
    base = Path(ontology_dir) if ontology_dir else default_dir()
    if modules is None:
        modules = active()
    names = available(base) if modules is None else check(modules, base)
    return [base / CORE_FILE] + [module_file(n, base) for n in names]


_CACHE: dict = {}
# (directory, modules asked for) -> (when the files were last looked at, cache key)
_LOOKED: dict = {}
# How long a look at the files holds. Asking the disk which files there are and
# when they changed costs ~20 ms on a mounted folder, and the explorer asks once
# per attribute: listing a large workspace's scenarios took 5 minutes, all of it
# here. An edited ontology file is still picked up, within this many seconds.
RECHECK_SECONDS = 5.0


def graph(ontology_dir: Optional[Path] = None,
          modules: Optional[Sequence[str]] = None) -> Graph:
    """The core and the modules in force, parsed once per set of files.

    Shared between callers: copy it before changing it."""
    base = Path(ontology_dir) if ontology_dir else default_dir()
    wanted = modules if modules is not None else active()
    asked = (str(base), None if wanted is None else tuple(sorted(set(wanted))))
    now = time.monotonic()
    looked = _LOOKED.get(asked)
    if looked and now - looked[0] < RECHECK_SECONDS and looked[1] in _CACHE:
        return _CACHE[looked[1]]
    paths = files(ontology_dir, modules)
    key = tuple((str(p), p.stat().st_mtime if p.exists() else None) for p in paths)
    if key not in _CACHE:
        g = Graph()
        for p in paths:
            if p.exists():
                g.parse(p, format="turtle")
        if len(_CACHE) > 8:
            _CACHE.clear()
        _CACHE[key] = g
    _LOOKED[asked] = (now, key)
    return _CACHE[key]


def from_metadata(metadata: Optional[dict]) -> Optional[list[str]]:
    """The modules a workspace card names; None when it names none (= every vendored one)."""
    if not isinstance(metadata, dict) or METADATA_KEY not in metadata:
        return None
    value = metadata[METADATA_KEY]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{METADATA_KEY} must be a list of module names, not {value!r}")
    return value


def workspace_modules(storage) -> Optional[list[str]]:
    """The modules the workspace on ``storage`` uses; None = every vendored one.

    A card that cannot be read is a workspace without the key: the old default."""
    if storage is None:
        return None
    try:
        if not storage.exists(METADATA_PATH):
            return None
        metadata = json.loads(storage.read_text(METADATA_PATH))
    except (OSError, ValueError) as exc:
        print(f"[ontology_modules] workspace card not readable, every module used: {exc}")
        return None
    return from_metadata(metadata)
