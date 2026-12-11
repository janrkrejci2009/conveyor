# Acceptance tests frozen by the Architect for card t_eeb2a868 (TESTS recommitted with the test_chain fix).
"""Acceptance tests for "Implementer sem complete 1/1": the texts a worker reads say one final call.

The implementer ends every card with `kanban_request_review` (or `kanban_block`), never `kanban_complete`,
whether or not the card has a child card for review, QA, or release. The rule sits in the implement skill
(step 6.4 and the prompt core), in the worker-contract body, and in the docs.
"""

import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
RULE = "never call `kanban_complete`; end with `kanban_request_review`; `kanban_block` if you cannot"
BLOCK = re.compile(r"<!-- prompt-core:start -->\n(.*?)\n<!-- prompt-core:end -->", re.DOTALL)


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def squash(text):
    return " ".join(text.split())


def test_the_implement_skill_no_longer_tells_the_implementer_to_complete_when_there_is_a_child_card():
    text = read("skills", "implement", "SKILL.md")
    assert "child card" not in text
    assert "the way the Kanban guidance says" not in text


def test_the_implement_skill_says_the_one_rule_in_step_6_and_in_the_prompt_core():
    text = read("skills", "implement", "SKILL.md")
    assert text.count(RULE) == 2
    core = BLOCK.findall(text)
    assert len(core) == 1 and RULE in core[0]


def test_the_implement_prompt_core_does_not_quote_the_kanban_guidance():
    core = BLOCK.findall(read("skills", "implement", "SKILL.md"))[0]
    assert "Kanban guidance" not in core
    assert "child" not in core


def test_the_worker_contract_body_says_the_rule_wins_over_the_kanban_guidance():
    text = read("skills", "worker-contract", "SKILL.md")
    body = squash(BLOCK.sub("", text))
    assert "The implementer never calls `kanban_complete`" in body
    assert "wins over the Kanban guidance" in body
    assert "child card" in body
    assert "last reviewer" in body


def test_the_worker_contract_prompt_core_stays_as_it_was_and_fits_with_the_implement_core():
    core = BLOCK.findall(read("skills", "worker-contract", "SKILL.md"))[0]
    assert "wins over the Kanban guidance" not in core
    implement = BLOCK.findall(read("skills", "implement", "SKILL.md"))[0]
    assert len(core.strip()) + len(implement.strip()) <= 1500


def test_the_manifest_and_the_catalog_disclose_the_new_block():
    manifest = YAML(typ="safe").load(read("plugin.yaml"))
    entry = YAML(typ="safe").load(read("docs", "catalog-entry.yaml"))
    text = squash(manifest["description"])
    assert "the implementer never completes a card" in text
    assert "a profile with the implement role and without the review role" in text
    assert entry["description"] == manifest["description"]


def test_the_review_chain_doc_states_the_rule_and_the_card_with_no_repository():
    text = read("docs", "review-chain.md")
    lines = [line for line in text.splitlines() if "`kanban_complete`" in line and "implement" in line
             and "never completes" in line]
    assert lines, "docs/review-chain.md has no line that says the implementer never completes a card"
    assert "no repository" in text
    assert "kanban_block" in text


def test_the_changelog_records_the_rule():
    text = read("CHANGELOG.md")
    assert any("never completes" in line and "implementer" in line and "kanban_complete" in line
               for line in text.splitlines())


def test_the_reference_doc_is_left_as_it_was():
    assert "and every `kanban_complete`, to get its brief" in read("docs", "reference.md")
