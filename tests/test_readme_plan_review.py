"""Acceptance tests: the docs document plan review (card README: Revisão de plano).

Moved from the README to its docs by "README do conveyor reescrito 2/2": docs/plan-review.md,
docs/limits.md and docs/reference.md. The fictional-id sweep covers README.md and every docs/*.md.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PLAN = (DOCS / "plan-review.md").read_text(encoding="utf-8")
LIMITS = (DOCS / "limits.md").read_text(encoding="utf-8")
REFERENCE = (DOCS / "reference.md").read_text(encoding="utf-8")

FIELDS = ("PLAN SERIES", "PLAN ROUND", "AUTHOR RESPONSE", "BRIEFS", "PLAN REVIEW")
FICTIONAL_IDS = {"t_00000001", "t_00000002", "t_00000003"}


def _section(text, title):
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no '## {title}' section"
    return match.group(1)


def _bullet(section, start):
    found = [line for line in section.splitlines() if line.startswith(start)]
    assert len(found) == 1, f"expected exactly one bullet starting {start!r}, found {len(found)}"
    return found[0]


def test_plan_review_section_names_the_fields_and_the_receipts():
    section = _section(PLAN, "Plan review")
    missing = [field for field in FIELDS if f"`{field}`" not in section]
    assert missing == [], f"Plan review section does not name: {missing}"
    assert "`<hermes root>/plugin-data/conveyor/plan-reviews/`" in section
    assert "receipt" in section


def test_plan_review_section_sets_the_key_and_says_when_to_turn_it_on():
    section = _section(PLAN, "Plan review")
    assert re.search(
        r"^\s*hermes config set plugins\.entries\.conveyor\.settings\.plan_review "
        r"'\{.*\"reviewer\".*\"author_family\".*\}'\s*$",
        section,
        re.M,
    ), "the section must set plan_review with reviewer and author_family through hermes config set"
    for family in ("anthropic", "openai", "google"):
        assert f"`{family}`" in section, f"the section must name the family {family}"
    assert "cards already in flight" in section, "the section must say to turn it on only after the cards in flight finish"


def test_plan_review_section_states_the_promise():
    section = _section(PLAN, "Plan review")
    for words in ("no model turn", "no tool", "claim", "`kanban_request_review`", "`plan-review`"):
        assert words in section, f"the promise must mention {words!r}"


def test_plan_review_section_gives_the_architect_routine():
    section = _section(PLAN, "Plan review")
    assert "Create round 2 blocked" in section
    assert "only task ids" in section
    assert "Do not edit" in section


def test_limits_list_what_plan_review_does_not_cover():
    bullet = _bullet(_section(LIMITS, "Limits of version 0.1"), "- Plan review")
    for words in ("`hermes kanban`", "GitHub", "not loaded", "`plugins.hook_callback_timeout`", "`kanban.db`",
                  "`plugin-data`", "`config.yaml`"):
        assert words in bullet, f"the plan review limit must mention {words!r}"


def test_machine_section_lists_the_plan_review_files():
    section = _section(REFERENCE, "What conveyor does on your machine")
    bullet = _bullet(section, "- conveyor keeps state under")
    assert "`plan-reviews/`" in bullet
    assert "never deleted" in bullet


def test_examples_use_only_fictional_task_ids():
    for path in [ROOT / "README.md", *sorted(DOCS.glob("*.md"))]:
        ids = set(re.findall(r"t_[0-9a-f]{8}", path.read_text(encoding="utf-8")))
        assert ids <= FICTIONAL_IDS, f"{path.name} names task ids that are not fictional: {sorted(ids - FICTIONAL_IDS)}"
