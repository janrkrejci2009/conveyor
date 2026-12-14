"""Failure cases of Guardas v31 4/11 that the Architect's acceptance tests do not reach."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_acceptance_v2_gate as gate  # noqa: E402
import test_acceptance_v2_merge as mg  # noqa: E402
import test_merge_ci as ci  # noqa: E402
from test_acceptance_v2_gate import repo  # noqa: E402,F401
from test_merge_ci import world  # noqa: E402,F401

NESTED3 = ["- first (proof: a)", "    - nested (proof: b)", "- third (proof: c)"]


def test_merge_on_counts_an_indented_item(world):
    outcome, _ = mg.run(world, mg.brief(NESTED3), 3, "on")
    assert outcome.action == "merged"


def test_merge_on_an_indented_item_without_its_proof_is_a_divergence(world):
    outcome, fake = mg.run(world, mg.brief(NESTED3), 2, "on")
    mg.refused(world, outcome, fake, "acceptance-diverge", mg.DIVERGE)


def test_merge_on_a_byte_order_mark_before_the_header_is_unreadable_not_green(world):
    body = "\ufeffACCEPTANCE:\n- a\n- b\nFAKES: None\nVERIFY: v\n"
    outcome, fake = mg.run(world, body, 2, "on")
    mg.refused(world, outcome, fake, "acceptance-ilegivel", mg.ILEGIVEL)


def test_merge_on_a_handoff_whose_acceptance_is_not_a_list_proves_nothing(world):
    ci.queue(world.root)
    fake = mg.Fake(mg.brief(mg.items(2)), 2)
    data = json.loads(fake.card)
    data["runs"][0]["metadata"]["acceptance"] = "two proofs"
    fake.card = json.dumps(data)
    outcome = ci.tick(world, fake, mg.settings("on"))
    mg.refused(world, outcome, fake, "acceptance-diverge", mg.DIVERGE)


def test_merge_shadow_writes_exactly_one_line_and_merges(world):
    outcome, _ = mg.run(world, mg.brief(mg.items(5)), 4, "shadow")
    assert outcome.action == "merged"
    assert len(mg.shadow_lines(world.root)) == 1


@pytest.mark.parametrize("mode", ["off", "shadow", "on"])
def test_merge_with_a_setting_that_is_not_a_mapping_reads_as_off(world, mode):
    ci.queue(world.root)
    base = ci.ci_settings()
    settings = mg.merge.MergeSettings(enabled=True, repos=base.repos, required_checks=base.required_checks,
                                      v31=[mg.PIECE, mode])
    outcome = ci.tick(world, mg.Fake(mg.brief(mg.items(5)), 4), settings)
    assert outcome.action == "merged" and mg.shadow_lines(world.root) == []


def test_handoff_on_a_body_with_no_acceptance_section_is_refused(repo, tmp_path):
    body = "GOAL: g\nSCOPE: s\nFAKES: none\nTESTS: abc1234\nVERIFY: v\n"
    message, _ = gate.call(repo, body, 1, "on", tmp_path)
    assert message.startswith("conveyor:") and "ACCEPTANCE" in message


def test_handoff_on_two_headers_does_not_count_the_criteria(repo, tmp_path):
    message, _ = gate.call(repo, gate.TWO_HEADERS, 2, "on", tmp_path)
    assert "two ACCEPTANCE headers" in message


def test_handoff_shadow_that_cannot_write_does_not_refuse(repo, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    assert gate.call(repo, gate.brief(gate.CSV3), 1, "shadow", blocker)[0] == ""


def test_handoff_shadow_never_refuses_for_a_missing_acceptance_section(repo, tmp_path):
    body = "GOAL: g\nSCOPE: s\nFAKES: none\nTESTS: abc1234\nVERIFY: v\n"
    assert gate.call(repo, body, 1, "shadow", tmp_path)[0] == ""
    assert [line["codigo"] for line in gate.shadow_lines(tmp_path)] == ["acceptance-diverge"]


INDENTED_HEADER = "    ACCEPTANCE:\n- synthetic criterion\nFAKES: None\nVERIFY: v\n"


def test_merge_on_an_indented_header_at_the_start_of_the_body_is_unreadable_not_green(world):
    outcome, fake = mg.run(world, INDENTED_HEADER, 1, "on")
    mg.refused(world, outcome, fake, "acceptance-ilegivel", mg.ILEGIVEL)


def test_merge_shadow_an_indented_header_at_the_start_of_the_body_writes_a_line_and_merges(world):
    outcome, _ = mg.run(world, INDENTED_HEADER, 1, "shadow")
    assert outcome.action == "merged"
    assert [line["codigo"] for line in mg.shadow_lines(world.root)] == ["acceptance-ilegivel"]


def test_handoff_on_an_indented_header_at_the_start_of_the_body_is_refused(repo, tmp_path):
    body = INDENTED_HEADER.replace("VERIFY: v", "TESTS: abc1234\nVERIFY: v")
    message, _ = gate.call(repo, body, 1, "on", tmp_path)
    assert message.startswith("conveyor:") and "ACCEPTANCE" in message


def test_handoff_on_an_empty_proof_list_names_the_criteria_and_the_zero_proofs(repo, tmp_path):
    message, _ = gate.call(repo, gate.brief(gate.PLAIN2), 0, "on", tmp_path)
    assert message.startswith("conveyor:") and "2 ACCEPTANCE criteria" in message and "proves 0" in message


@pytest.mark.parametrize("mode", [None, "off", "shadow"])
def test_handoff_without_the_piece_on_keeps_the_no_proof_refusal_for_an_empty_list(repo, tmp_path, mode):
    message, _ = gate.call(repo, gate.brief(gate.PLAIN2), 0, mode, tmp_path)
    assert message.startswith("conveyor:") and "no proof" in message


def test_handoff_shadow_with_an_empty_proof_list_writes_a_divergence_line_and_keeps_the_legacy_refusal(repo, tmp_path):
    message, _ = gate.call(repo, gate.brief(gate.PLAIN2), 0, "shadow", tmp_path)
    assert "no proof" in message
    assert [line["codigo"] for line in gate.shadow_lines(tmp_path)] == ["acceptance-diverge"]


@pytest.mark.parametrize("mode", [None, "off"])
def test_handoff_off_with_an_empty_proof_list_writes_no_line(repo, tmp_path, mode):
    gate.call(repo, gate.brief(gate.PLAIN2), 0, mode, tmp_path)
    assert gate.shadow_lines(tmp_path) == []
