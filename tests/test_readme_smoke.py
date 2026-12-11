"""Acceptance tests for "README: Fumaça descartável" (owned by the Architect; do not change).

acceptance/README.md carries the "## smoke.sh" section approved in commit 7cc3ce3, byte for byte,
between "## Hermes floor probe" and "## Tests".
"""

import hashlib
from pathlib import Path

README = Path(__file__).resolve().parent.parent / "acceptance" / "README.md"
APPROVED_SHA256 = "7eb54106c5271ad9538f2b022bd984fdaf070aee930bf5b017c4a578d5a9dc97"


def section() -> str:
    lines, inside = [], False
    for line in README.read_text(encoding="utf-8").splitlines(keepends=True):
        if line.rstrip("\n") == "## smoke.sh":
            inside = True
        elif line.rstrip("\n") == "## Tests":
            inside = False
        if inside:
            lines.append(line)
    return "".join(lines)


def test_the_smoke_section_is_the_approved_one_byte_for_byte():
    text = section()
    assert text, "acceptance/README.md has no '## smoke.sh' section"
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == APPROVED_SHA256


def test_the_smoke_section_sits_between_the_floor_probe_and_the_tests():
    headings = [line for line in README.read_text(encoding="utf-8").splitlines() if line.startswith("## ")]
    assert "## smoke.sh" in headings
    position = headings.index("## smoke.sh")
    assert headings[position - 1] == "## Hermes floor probe"
    assert headings[position + 1] == "## Tests"
