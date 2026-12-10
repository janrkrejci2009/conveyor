"""Acceptance tests: the README documents the required-CI merge gate (card README: Merge com CI verde)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")

NEW_CODES = (
    "ci-not-configured",
    "ci-not-enforced",
    "ci-failed",
    "ci-timeout",
    "ci-query-failed",
    "wrong-base",
    "pr-closed",
)


def _section(title):
    match = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## |\Z)", README, re.M | re.S)
    assert match, f"README has no '## {title}' section"
    return match.group(1)


def _merge_setup_step():
    match = re.search(r"^11\. Optional: merge approved pull requests\.(.*?)(?=^## )", README, re.M | re.S)
    assert match, "README has no step 11 about merging approved pull requests"
    return match.group(1)


def test_merge_setup_step_sets_the_required_checks_and_names_the_wait():
    step = _merge_setup_step()
    assert re.search(
        r"^\s*hermes config set plugins\.entries\.conveyor\.settings\.merge_required_checks '\{.*\"acme/shop\".*\}'\s*$",
        step,
        re.M,
    ), "step 11 must set merge_required_checks for acme/shop with hermes config set"
    assert "`merge_ci_wait_minutes`" in step


def test_merge_setup_step_states_the_main_protection_prerequisite():
    step = _merge_setup_step()
    assert "protection" in step and "`main`" in step, "step 11 must say the protection of main is a prerequisite"
    assert "`ci-not-enforced`" in step
    assert "docs/merge.md#required-checks-ci" in step


def test_merge_queue_section_explains_the_ci_gate_and_lists_every_new_code():
    section = _section("Merge queue")
    assert "`merge_required_checks`" in section
    assert "`merge_ci_wait_minutes`" in section
    assert "approved commit" in section
    missing = [code for code in NEW_CODES if f"`{code}`" not in section]
    assert missing == [], f"Merge queue section does not name: {missing}"
    assert "docs/merge.md#required-checks-ci" in section


def test_machine_section_lists_the_new_github_reads():
    section = _section("What conveyor does on your machine")
    bullet = next((line for line in section.splitlines() if line.startswith("- Each merge pass runs")), "")
    assert bullet, "the merge pass bullet is gone"
    for read in ("branches/main", "rules/branches/main", "check-runs", "/status"):
        assert read in bullet, f"merge pass bullet does not list the read {read!r}"
    assert "`gh pr merge`" in bullet


def test_merge_examples_use_only_the_fictional_repository():
    for text in (_merge_setup_step(), _section("Merge queue")):
        assert "janrkrejci2009" not in text
        assert "acme/shop" in text or "owner/repo" in text or "<owner>/<repo>" in text
