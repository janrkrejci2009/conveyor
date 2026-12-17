"""Acceptance tests for Guardas v31 11/11, the docs part: one line in the README and one in the CHANGELOG.

Written by the Architect before the code. The implementer must not change this file.

The README keeps its sections exactly as `tests/test_readme_layout.py` fixes them, and the row of `criterio_lock` in the
table piece -> test stays as it is (`tests/test_v31_merge_base_moved_docs.py` fixes it). The new README line is outside any
table, names the piece in backticks and says it is for new cards only (a card in flight has no lock). The CHANGELOG gets
one bullet that starts with `- Guardas v31 11/11`.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
CHANGELOG = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_the_readme_has_one_line_outside_the_tables_that_says_the_piece_is_for_new_cards_only():
    lines = [line for line in README.splitlines() if "`criterio_lock`" in line and not line.lstrip().startswith("|")]
    assert len(lines) == 1, lines
    assert re.search(r"new cards", lines[0], re.I) and re.search(r"lock", lines[0], re.I)


def test_the_readme_table_row_of_the_piece_is_unchanged():
    assert "| `criterio_lock` | no T in §13; turn on after the shadow |" in README


def test_the_changelog_has_one_bullet_for_the_card():
    bullets = [line for line in CHANGELOG.splitlines() if line.startswith("- Guardas v31 11/11")]
    assert len(bullets) == 1, bullets
    text = bullets[0]
    for word in ("`criterio_lock`", "criterio-alterado", "tests-reapontado", "lock-ausente", "lock-ilegivel",
                 "lock-de-outro-card"):
        assert word in text, word
    assert re.search(r"new cards", text, re.I)
    assert CHANGELOG.index(text) > CHANGELOG.index("- Guardas v31 8/11")
