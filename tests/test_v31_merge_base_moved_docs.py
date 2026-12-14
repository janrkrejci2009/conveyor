"""Acceptance tests for Guardas v31 10/11, the docs part: the README table piece -> test (v31 §13), docs/merge.md, CHANGELOG.

Written by the Architect before the code. The implementer must not change this file.

The README keeps its sections exactly as `tests/test_readme_layout.py` fixes them, so the table goes under an existing
heading (the card chooses which, outside Concepts and the drawing of How it works). The table has the header cells `Piece`
and `Test`, one row for each of the six pieces of the `v31` setting, with the piece in backticks in the first cell.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
MERGE = (ROOT / "docs" / "merge.md").read_text(encoding="utf-8")
CHANGELOG = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

PIECES = ("handoff_acceptance_v2", "handoff_surface", "criterio_lock", "merge_guard", "merge_check_run",
          "merge_base_moved")
TESTS_OF = {"handoff_acceptance_v2": ("T15",), "merge_check_run": ("T18",), "merge_base_moved": ("T22",),
            "handoff_surface": ("T26", "T28")}
NO_T = ("merge_guard", "criterio_lock")
WARNING = re.compile(r"measure in shadow how many cards `base-moved` would refuse before turning it on", re.I)


def cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def table():
    """The rows of the table piece -> test: {piece: row text}. The header is `Piece` and `Test`."""
    lines = README.splitlines()
    for number, line in enumerate(lines):
        if line.startswith("|") and [cell.lower() for cell in cells(line)] == ["piece", "test"]:
            assert re.fullmatch(r"\|\s*:?-+:?\s*\|\s*:?-+:?\s*\|", lines[number + 1].strip()), "no separator row"
            rows = {}
            for row in lines[number + 2:]:
                if not row.startswith("|"):
                    break
                parts = cells(row)
                assert len(parts) == 2, row
                found = re.fullmatch(r"`([a-z0-9_]+)`", parts[0])
                assert found, f"the first cell holds the piece in backticks: {row!r}"
                assert found.group(1) not in rows, f"two rows for {found.group(1)}"
                rows[found.group(1)] = parts[1]
            return rows
    raise AssertionError("README.md has no table with the header cells `Piece` and `Test`")


def test_readme_has_one_row_for_each_of_the_six_pieces_in_the_order_of_the_setting():
    assert list(table()) == list(PIECES)


def test_readme_rows_name_the_tests_of_the_spec():
    rows = table()
    for piece, names in TESTS_OF.items():
        for name in names:
            assert re.search(rf"\b{name}\b", rows[piece]), f"{piece} row does not name {name}: {rows[piece]!r}"
        others = set(re.findall(r"\bT\d+\b", rows[piece])) - set(names)
        assert not others, f"{piece} row names tests that are not its own: {others}"


def test_readme_rows_of_the_pieces_with_no_test_say_so():
    rows = table()
    for piece in NO_T:
        assert "no T in §13" in rows[piece] and "turn on after the shadow" in rows[piece], rows[piece]
        assert not re.search(r"\bT\d+\b", rows[piece])


def test_readme_warns_to_measure_in_shadow_before_turning_base_moved_on():
    assert len(WARNING.findall(README)) == 1


def test_readme_keeps_its_length_and_names_no_real_data():
    assert len(README.splitlines()) <= 180
    assert not re.search(r"[0-9a-f]{40}", README)


def piece_paragraphs():
    return [line for line in MERGE.splitlines() if line.startswith("The piece `merge_base_moved` of `v31`")]


def test_merge_md_has_one_paragraph_about_the_piece():
    (text,) = piece_paragraphs()
    low = text.lower()
    for needle in ("`base-moved`", "`git merge-base --is-ancestor", "`merge_unprotected_repos`", "shadow",
                   "one merge per repository per pass", "`main-read-failed`", "`mirror-failed`", "`leitura-falhou`",
                   "git merge"):
        assert needle in low, needle
    assert "off by default" in low
    assert not re.search(r"[0-9a-f]{40}", text)


def test_merge_md_paragraph_comes_after_the_one_of_merge_check_run():
    lines = MERGE.splitlines()
    first = next(n for n, line in enumerate(lines) if line.startswith("The piece `merge_check_run` of `v31`"))
    second = next(n for n, line in enumerate(lines) if line.startswith("The piece `merge_base_moved` of `v31`"))
    assert first < second


def test_changelog_has_one_line_for_this_card_after_the_one_of_9_11():
    lines = CHANGELOG.splitlines()
    own = [n for n, line in enumerate(lines) if line.startswith("- Guardas v31 10/11:")]
    previous = [n for n, line in enumerate(lines) if line.startswith("- Guardas v31 9/11:")]
    assert len(own) == 1 and len(previous) == 1 and own[0] > previous[0]
    text = lines[own[0]]
    assert "`merge_base_moved`" in text and "`base-moved`" in text
