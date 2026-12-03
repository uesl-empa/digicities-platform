"""A contract string is read by ``backend.service_requirements.contract`` only.

Code that tests a string for the link namespace itself would be a second
reading of a contract that can drift from the first.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / "backend" / "service_requirements" / "contract.py"
HAND_READ = re.compile(r"""startswith\(\s*f?["']CL\.|\.split\(["']\.["']\)\[2\]""")


def test_no_module_tests_a_string_for_the_link_namespace():
    found = []
    for folder in ("backend", "apps"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            if path == READER:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if HAND_READ.search(line):
                    found.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert not found, "read the contract through the reader:\n" + "\n".join(found)
