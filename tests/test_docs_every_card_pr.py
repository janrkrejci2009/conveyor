"""Acceptance tests for "Entrega sem PR, doc 1/1" (owned by the Architect; do not change).

The docs say that every code card goes through a pull request, and the old wording is gone.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = re.compile(r"says so|says that the repository works through pull requests")


def text(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_old_wording_is_gone():
    names = ["README.md", "plugin.yaml", *(str(p.relative_to(ROOT)) for p in (ROOT / "docs").glob("*"))]
    left = [name for name in names if (ROOT / name).is_file() and OLD.search(text(name))]
    assert left == []


def test_the_reference_states_the_rule():
    assert 1 <= text("docs/reference.md").count("Every code card goes through a pull request") <= 2
