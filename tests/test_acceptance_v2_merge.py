"""Acceptance tests for Guardas v31 4/11 (merge side): the queue compares the live ACCEPTANCE count with the proof.

Written by the Architect before the code. The implementer must not change this file. The piece is
`handoff_acceptance_v2` of the `v31` setting, read from `MergeSettings.v31`. The check runs inside `process()`,
after `decide` says merge and before the first `gh pr view`; it reads the card body that the queue already has
(`hermes kanban show`) and the proof count of `metadata.acceptance` of the implementer's handoff run.
Codes: `acceptance-diverge`, `acceptance-ilegivel` (a refusal when on) and, in shadow only, `leitura-falhou` (empty
body) and `contagem-v1-v2` (the v1 count of `gates.criteria` differs from the v2 count).
A `hermes kanban show` that fails keeps today's retry (`show-failed`) in every mode.
"""

import json
import re
import sys
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_merge_ci as ci  # noqa: E402
from test_merge_ci import NOW, SHA, SHOW, URL, world  # noqa: E402,F401

PIECE = "handoff_acceptance_v2"
DIVERGE = "O ACCEPTANCE do card tem outra contagem de critérios do que o handoff provou."
ILEGIVEL = "O ACCEPTANCE do card não pôde ser lido com segurança."


def brief(lines):
    return "GOAL: g\nSCOPE: s\nACCEPTANCE:\n" + "\n".join(lines) + "\nFAKES: None\nVERIFY: v\n"


def items(count):
    return [f"- criterion {i} (proof: cmd {i})" for i in range(count)]


TWO_HEADERS = "GOAL: g\nACCEPTANCE:\n- a\nACCEPTANCE:\n- b\nFAKES: None\nVERIFY: v\n"
CSV3 = ["- first (proof: a)", "- CSV: x", "- third (proof: c)"]   # v1 counts 1, v2 counts 3


def card_with(body, proofs):
    handoff = {"pr": URL, "head_sha": SHA, "conveyor_required": {"chain": ["rev"], "head_sha": SHA},
               "acceptance": [{"criterion": f"c{i}", "command": "x", "exit_code": 0, "output": "ok"}
                              for i in range(proofs)]}
    approval = {"review_outcome": "approved", "approved_head_sha": SHA,
                "conveyor_chain": {"chain": ["rev"], "head_sha": SHA, "approvals": ["rev"]}}
    return json.dumps({"task": {"id": "t_1", "status": "done", "body": body},
                       "events": ci.worker_events(ci.REVIEW_RUN), "runs": [
        {"id": 7, "profile": "impl", "outcome": "review_requested", "metadata": handoff},
        {"id": ci.REVIEW_RUN, "profile": "rev", "outcome": "completed", "metadata": approval}]})


class Fake(ci.Fake):
    def __init__(self, body, proofs, **kwargs):
        super().__init__(**kwargs)
        self.card = card_with(body, proofs)

    def __call__(self, argv, stdin=None):
        if argv[0] == "hermes" and argv[4] == "show":
            self.calls.append(list(argv))
            return merge.CommandResult(0, self.card, "")
        return super().__call__(argv, stdin)


def settings(mode=None):
    base = ci.ci_settings()
    if mode is None:
        return base
    return merge.MergeSettings(enabled=True, repos=base.repos, required_checks=base.required_checks,
                               v31={PIECE: mode})


def run(world, body, proofs, mode=None):
    ci.queue(world.root)
    fake = Fake(body, proofs)
    return ci.tick(world, fake, settings(mode)), fake


def notice(code, text):
    return ["hermes", "kanban", "--board", "main", "comment", "t_1", f"merge queue stopped: {code} \u2014 {text}"]


def shadow_lines(root):
    path = Path(root) / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def refused(world, outcome, fake, code, text):
    assert (outcome.decision, outcome.action) == ("reject", "rejected")
    failed = ci.saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == (code, text)
    assert fake.calls == [SHOW, notice(code, text)]      # nothing of GitHub is asked, nothing merges
    assert ci.no_merge(fake)


# 2. no merge: 5 items against 4 proofs = acceptance-diverge; equal passes --------------------------------------

def test_on_five_criteria_against_four_proofs_is_acceptance_diverge(world):
    outcome, fake = run(world, brief(items(5)), 4, "on")
    refused(world, outcome, fake, "acceptance-diverge", DIVERGE)


def test_on_four_criteria_against_five_proofs_is_acceptance_diverge_too(world):
    outcome, fake = run(world, brief(items(4)), 5, "on")
    refused(world, outcome, fake, "acceptance-diverge", DIVERGE)


def test_on_equal_counts_merge_as_today(world):
    outcome, fake = run(world, brief(items(5)), 5, "on")
    assert (outcome.decision, outcome.action) == ("merge", "merged")
    assert fake.calls[0] == SHOW and ci.GH_MERGE in fake.calls


def test_on_counts_the_csv_line_by_the_v2_section(world):
    outcome, fake = run(world, brief(CSV3), 3, "on")
    assert outcome.action == "merged"


def test_on_the_v1_count_of_the_csv_card_is_a_divergence(world):
    outcome, fake = run(world, brief(CSV3), 1, "on")
    refused(world, outcome, fake, "acceptance-diverge", DIVERGE)


# 3. empty, unreadable or with two headers = acceptance-ilegivel, never green ---------------------------------------

@pytest.mark.parametrize("body", ["", TWO_HEADERS, "GOAL: g\nTESTS: abc1234\nVERIFY: v\n"],
                         ids=["empty", "two-headers", "no-section"])
def test_on_an_unreadable_body_is_acceptance_ilegivel(world, body):
    outcome, fake = run(world, body, 2, "on")
    refused(world, outcome, fake, "acceptance-ilegivel", ILEGIVEL)


def test_on_an_acceptance_header_with_no_item_is_not_green(world):
    outcome, fake = run(world, "GOAL: g\nACCEPTANCE:\nFAKES: None\nVERIFY: v\n", 0, "on")
    assert outcome.action == "rejected" and ci.no_merge(fake)


def test_on_writes_nothing_to_the_shadow(world):
    run(world, brief(items(5)), 4, "on")
    assert shadow_lines(world.root) == []


# 4. the fixed texts of REASONS -------------------------------------------------------------------------------------

def test_the_two_new_texts_are_fixed_and_hold_no_path_sha_or_repository():
    assert merge.REASONS["acceptance-diverge"] == DIVERGE
    assert merge.REASONS["acceptance-ilegivel"] == ILEGIVEL
    for code in ("acceptance-diverge", "acceptance-ilegivel"):
        text = merge.REASONS[code]
        assert "/" not in text and not re.search(r"[0-9a-fA-F]{7,}", text)
        assert "github" not in text.lower() and "acme" not in text.lower()


# 5. off = today; shadow = lines without refusing -------------------------------------------------------------------

@pytest.mark.parametrize("mode", [None, "off"])
def test_off_or_no_setting_reads_nothing_and_merges_even_with_a_diverging_count(world, mode):
    outcome, fake = run(world, brief(items(5)), 4, mode)
    assert outcome.action == "merged"
    assert fake.calls == [SHOW, ci.GH_VIEW, ci.BRANCH, ci.RULES, ci.CHECKS, ci.STATUS, ci.GH_DIFF, ci.GITLEAKS,
                          ci.GH_MERGE, ci.GH_VIEW, ci.GH_DELETE, ci.COMMENT]
    assert shadow_lines(world.root) == []


def merged_with_one_line(world, body, proofs, code):
    outcome, fake = run(world, body, proofs, "shadow")
    assert (outcome.decision, outcome.action) == ("merge", "merged")
    assert ci.GH_MERGE in fake.calls and not any(c[:1] == ["hermes"] and c[4] == "comment" and "acceptance" in c[-1]
                                                 for c in fake.calls)
    assert ci.files(world.root, "pending") == [] and ci.files(world.root, "failed") == []
    assert shadow_lines(world.root) == [{"peca": PIECE, "card": "t_1", "codigo": code, "sha": SHA}]


def test_shadow_writes_acceptance_diverge_and_still_merges(world):
    merged_with_one_line(world, brief(items(5)), 4, "acceptance-diverge")


def test_shadow_writes_a_line_when_v1_and_v2_count_differently(world):
    body = brief(CSV3)
    assert len(gates.criteria(body)) == 1       # the premise: v1 stops at the CSV line
    merged_with_one_line(world, body, 3, "contagem-v1-v2")


def test_shadow_writes_acceptance_ilegivel_for_two_headers_and_still_merges(world):
    merged_with_one_line(world, TWO_HEADERS, 2, "acceptance-ilegivel")


def test_shadow_with_an_empty_body_writes_leitura_falhou_without_retry_or_refusal(world):
    merged_with_one_line(world, "", 2, "leitura-falhou")


def test_shadow_writes_nothing_when_the_counts_agree(world):
    outcome, _ = run(world, brief(items(5)), 5, "shadow")
    assert outcome.action == "merged" and shadow_lines(world.root) == []


def test_a_shadow_that_cannot_be_written_does_not_stop_the_merge(world):
    ci.queue(world.root)
    (world.root / "plugin-data" / "conveyor" / "v31").write_text("a file where the folder should be", encoding="utf-8")
    outcome = ci.tick(world, Fake(brief(items(5)), 4), settings("shadow"))
    assert outcome.action == "merged"


def test_a_dry_run_does_not_read_the_body_or_write_the_shadow(world):
    ci.queue(world.root)
    fake = Fake(brief(items(5)), 4)
    outcome = ci.tick(world, fake, settings("on"), dry_run=True)
    assert outcome.action == "dry-run" and shadow_lines(world.root) == []


# a failed `hermes kanban show` keeps the retry of today in every mode ---------------------------------------------

@pytest.mark.parametrize("mode", [None, "shadow", "on"])
def test_a_failed_card_read_is_still_the_show_failed_retry(world, mode):
    ci.queue(world.root)

    def broken(argv, stdin=None):
        assert argv[:5] == ["hermes", "kanban", "--board", "main", "show"]
        return merge.CommandResult(1, "", "boom")
    (outcome,) = merge.run_queue(world.root, settings(mode), runner=broken, clock=lambda: NOW)
    assert (outcome.action, outcome.detail) == ("retry", "show-failed")
    assert ci.files(world.root, "pending") == ["main--t_1--9.json"]
