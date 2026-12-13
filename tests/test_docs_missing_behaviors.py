"""Acceptance tests for "Docs do conveyor 3/3: documentar o que o código faz e as docs não dizem".

Each test is one behavior that is in the code (origin/main 27d31fa) and missing from the docs:
- the TESTS gate accepts the clean three-way merge of a file main changed (gates.py `tests_refusal`, always on);
- docs/reference.md "What conveyor does on your machine" misses `mirrors/`, the implementer's blocked
  `kanban_complete`, the `conveyor-contract` prompt section and the `pre_llm_call` plan-review gate;
- merge.md "Where the files are" misses the `tests_check` field of `done/` (merge.py `record_merge`);
- the merge queue fetches through its mirror with the minimal environment of `safegit`, not `git fetch` in the checkout;
- `hermes conveyor doctor` does not check the `plan_review` setting.
"""
import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
README = (ROOT / "README.md").read_text(encoding="utf-8")
CARDS = (DOCS / "cards.md").read_text(encoding="utf-8")
REFERENCE = (DOCS / "reference.md").read_text(encoding="utf-8")
MERGE = (DOCS / "merge.md").read_text(encoding="utf-8")
PLAN = (DOCS / "plan-review.md").read_text(encoding="utf-8")
DESCRIPTION = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))["description"]


def section(text: str, title: str) -> str:
    assert f"\n## {title}\n" in text, f"no '## {title}' section"
    return text.split(f"\n## {title}\n")[1].split("\n## ")[0]


def paragraphs(text: str) -> list[str]:
    return [block for block in re.split(r"\n\s*\n", text) if block.strip()]


def machine_bullets() -> list[str]:
    return [line for line in section(REFERENCE, "What conveyor does on your machine").splitlines() if line.startswith("- ")]


# item 4: the three-way merge of the TESTS gate ------------------------------------------------------

def test_cards_explains_the_three_way_merge_of_the_tests():
    found = [block for block in paragraphs(CARDS)
             if all(words in block for words in ("`TESTS`", "three-way", "`git merge-file`", "no setting"))]
    assert len(found) == 1, "one paragraph of docs/cards.md explains the three-way merge and that no setting turns it off"


# item 5: the inventory of docs/reference.md ---------------------------------------------------------

def test_reference_state_bullet_names_mirrors():
    state = [line for line in machine_bullets() if "`plan-reviews/`" in line]
    assert len(state) == 1 and "`mirrors/`" in state[0], state


def test_reference_names_the_blocked_implementer_completion():
    found = [line for line in machine_bullets() if "`kanban_complete`" in line and "never completes a card" in line]
    assert len(found) == 1, found
    assert "`kanban_request_review`" in found[0]


def test_reference_names_the_prompt_section():
    found = [line for line in machine_bullets() if "`conveyor-contract`" in line]
    assert len(found) == 1, found
    assert "](cards.md#the-contract-in-the-system-prompt)" in found[0]


def test_reference_names_the_plan_review_gate_on_each_model_turn():
    found = [line for line in machine_bullets() if "`pre_llm_call`" in line]
    assert len(found) == 1, found
    assert "`plan_review`" in found[0] and "](plan-review.md" in found[0]


# item 6: tests_check in done/ -----------------------------------------------------------------------

def test_merge_files_section_names_tests_check():
    files = section(MERGE, "Where the files are")
    for words in ("`tests_check`", "`no-tests-field`", "`proven`"):
        assert words in files, words


# item 7: the fetch goes through the mirror and safegit ----------------------------------------------

def test_readme_status_says_the_fetch_goes_through_the_mirror():
    found = [line for line in section(README, "Status and limits").splitlines() if "mirror" in line and "`safegit`" in line]
    assert len(found) == 1, found
    assert "](docs/merge.md#the-local-checkout)" in found[0]


def test_reference_merge_bullet_says_mirror_not_checkout_fetch():
    merge = [line for line in machine_bullets() if line.startswith("- Each merge pass runs")]
    assert len(merge) == 1, merge
    assert "then `git` in the card's checkout (`fetch`" not in merge[0]
    for words in ("mirror", "`safegit`", "commits/main"):
        assert words in merge[0], words


def test_manifest_discloses_the_mirror():
    assert "`git fetch origin <base>`" not in DESCRIPTION
    assert "plugin-data/conveyor/mirrors/" in DESCRIPTION
    assert "commits/main" in DESCRIPTION


# item 8: doctor does not check plan_review ----------------------------------------------------------

def test_plan_review_says_doctor_does_not_check_the_key():
    found = [line for line in PLAN.splitlines()
             if "`hermes conveyor doctor`" in line and "`plan_review`" in line and " not " in line]
    assert len(found) == 1, found
