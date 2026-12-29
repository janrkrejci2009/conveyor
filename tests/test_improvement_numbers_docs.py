"""Acceptance tests for the docs of "Melhoria no conveyor 3/3" (owned by the Architect; do not change).

The docs say what the improvement card carries (the numbers of the last 7 x 24h), what it never carries, and
the limit of the numbers; the README and the install guide stop saying that the doctor reads configuration
files only (since card 2/3 it also opens the board, read-only, when `improvement` is set).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
README = (ROOT / "README.md").read_text(encoding="utf-8")
INSTALL = (DOCS / "install.md").read_text(encoding="utf-8")
REFERENCE = (DOCS / "reference.md").read_text(encoding="utf-8")
LIMITS = (DOCS / "limits.md").read_text(encoding="utf-8")
CHANGELOG = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
LABELS = ["devoluções", "bloqueios", "espera antes da 1ª rodada", "quedas"]


def section(text, title):
    assert f"\n## {title}\n" in text, f"no '## {title}' section"
    return text.split(f"\n## {title}\n")[1].split("\n## ")[0]


def test_the_reference_lists_the_numbers_of_the_card():
    text = section(REFERENCE, "Improvement card")
    assert "7 x 24" in text or "7 days" in text
    for label in LABELS:
        assert f"`{label}`" in text, label
    for kind in ("dependency", "needs_input", "capability", "transient", "sem tipo"):
        assert f"`{kind}`" in text, kind
    assert "Números dos últimos 7 dias" in text


def test_the_reference_says_what_is_counted_and_what_is_left_out():
    text = section(REFERENCE, "Improvement card")
    lowered = text.lower()
    assert "at most 5" in lowered or "at most five" in lowered
    assert re.search(r"never[^.]*\b(title|body|comment|reason)", lowered), "it must say that no card text is carried"
    assert "changes_requested" in text and "conveyor: approved by" in text
    assert "initial_status" in text and "dependency_wait" in text and "block_loop_detected" in text
    for outcome in ("crashed", "timed_out", "stale", "gave_up", "spawn_failed"):
        assert outcome in text, outcome
    assert "median" in lowered and "ended_at" in text


DROP_LINES = ["quedas crashed", "quedas timed_out (prazo ou limite de iterações)", "quedas stale",
              "quedas spawn_failed (falha ao iniciar)", "quedas gave_up (sem gatilho registrado)"]


def test_the_reference_lists_the_five_drop_lines_in_order_and_says_they_add_up_to_the_total():
    text = section(REFERENCE, "Improvement card")
    for line in DROP_LINES:
        assert f"`{line}`" in text, line
    positions = [text.index(f"`{line}`") for line in DROP_LINES]
    assert positions == sorted(positions), "the five lines must be documented in the order they are shown"
    assert text.index("`quedas`:") < positions[0]
    lowered = text.lower()
    assert "add up to `quedas`" in text, "it must say that the five lines add up to `quedas`"
    assert "not additional events" in lowered or "not additional drops" in lowered
    assert "zero" in lowered or "`0`" in text


def test_the_reference_explains_how_a_gave_up_run_is_classified_and_drops_the_old_equation():
    text = section(REFERENCE, "Improvement card")
    assert "trigger_outcome" in text and "metadata" in text
    assert "spawn_failed + gave_up" not in text, "a `gave_up` is counted under its cause, not added to `spawn_failed`"
    assert "falha ao iniciar, no limite" not in text
    assert "without a readable `trigger_outcome`" in text, "it must say which runs reach `quedas gave_up`"


def test_the_reference_says_what_happens_when_the_numbers_cannot_be_computed():
    text = section(REFERENCE, "Improvement card")
    assert "falha ao calcular" in text
    assert re.search(r"(still|is) created", text)


def test_the_limits_say_which_cards_the_numbers_cover():
    text = section(LIMITS, "Improvement card").lower()
    assert "numbers" in text
    assert "planner" in text and "worker" in text
    assert "median" in text or "whole minute" in text


def test_the_readme_and_the_install_guide_do_not_say_the_doctor_reads_files_only():
    for name, text in (("README.md", README), ("docs/install.md", INSTALL)):
        assert "configuration files only" not in text, name
    step = next(line for line in README.splitlines() if line.startswith("5. Check the setup"))
    assert "improvement" in step and "board" in step


def test_the_changelog_lists_the_numbers_of_the_card():
    text = CHANGELOG.split("\n## ")[1]
    lines = [line for line in text.splitlines() if "improvement card" in line.lower() and "7 days" in line.lower()]
    assert lines, "no bullet about the numbers of the last 7 days in the improvement card"
    assert any("dropped runs by type" in line.lower() for line in lines), "the bullet must say that drops are split by type"
