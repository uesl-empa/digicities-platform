# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""The documents that state a version state the one the code ships."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _core_version() -> str:
    core = (ROOT / "data" / "ontology" / "dici_onto_core.ttl").read_text(encoding="utf-8")
    return re.search(r'owl:versionInfo\s+"([^"]+)"', core).group(1)


def test_known_limitations_applies_to_the_vendored_core():
    """The page says which core ontology it applies to; that is the vendored one."""
    text = (ROOT / "docs" / "KNOWN_LIMITATIONS.md").read_text(encoding="utf-8")
    head = text.split("\n## ", 1)[0]
    stated = re.search(r"\*\*core ontology ([0-9.]+)\*\*", head)
    assert stated, "KNOWN_LIMITATIONS.md no longer says which core ontology it applies to"
    assert stated.group(1) == _core_version(), (
        f"docs/KNOWN_LIMITATIONS.md applies to core ontology {stated.group(1)} but the "
        f"vendored core is {_core_version()}: review the page and update its first lines.")


def test_the_platform_version_is_the_same_wherever_it_is_stated():
    """setup.py holds the version. The API, the citation file, the README's citation, the
    newest changelog section and the limitations page name the same one."""
    def read(name: str) -> str:
        return (ROOT / name).read_text(encoding="utf-8")

    version = re.search(r'version="([^"]+)"', read("setup.py")).group(1)
    stated = {
        "CITATION.cff": re.search(r"^version: (\S+)", read("CITATION.cff"), re.M).group(1),
        "apps/api/main.py": re.search(r'^    version="([^"]+)"', read("apps/api/main.py"), re.M).group(1),
        "README.md": re.search(r"version = \{([^}]+)\}", read("README.md")).group(1),
        "CHANGELOG.md": re.search(r"^## \[(\d[^\]]*)\]", read("CHANGELOG.md"), re.M).group(1),
        "docs/KNOWN_LIMITATIONS.md": re.search(
            r"\*\*platform ([0-9]+\.[0-9]+\.[0-9]+)", read("docs/KNOWN_LIMITATIONS.md")).group(1),
    }
    wrong = {name: v for name, v in stated.items() if v != version}
    assert not wrong, f"setup.py says {version}; these say otherwise: {wrong}"
