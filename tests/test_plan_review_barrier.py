"""Extra tests for "Revisão de plano 2/2": the cases that the Architect's file does not reach.

They reuse the fictitious world of `test_plan_review_gate.py` (the Architect's file, untouched).
"""

import importlib.util
import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor import doctor, merge

_spec = importlib.util.spec_from_file_location("plan_gate_world", Path(__file__).with_name("test_plan_review_gate.py"))
world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(world)

R1, R2, DEV, BOARD = world.R1, world.R2, world.DEV, world.BOARD


@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=world.IMPLEMENT)
    home.add("rev", auto_load=world.REVIEW)
    world.set_plan_review(home, "impl", dict(world.SETTINGS))
    return home


@pytest.fixture
def receipts_dir(plugin, profiles):
    return plugin.plan_review.receipts_dir(profiles.root)


def refusal(plugin, directory, receipts=None, cards=None, **changes):
    world.write_receipts(directory, world.good_receipts() if receipts is None else receipts)
    return world.rule(plugin, directory, cards=cards, **changes)[0]


# --- family -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("provider, model", [("anthropic", "gpt-claude-mix"), ("google", "claude-gemini"), ("x", 5), (7, None)])
def test_a_text_that_names_two_families_or_is_not_text_has_no_family(plugin, provider, model):
    assert plugin.plan_review.family(provider, model) == ""


# --- the rule: shapes that a receipt or a card can take ----------------------------------------------

@pytest.mark.parametrize("name, change", [
    ("attempts-not-a-list", lambda r, c: r[world.R2].update(attempts="openai")),
    ("attempt-too-short", lambda r, c: r[world.R2].update(attempts=[["openai"]])),
    ("attempt-not-a-pair", lambda r, c: r[world.R2].update(attempts=["gpt-5.5"])),
    ("round-is-a-bool", lambda r, c: r[world.R1].update(round=True)),
    ("round-is-a-string", lambda r, c: r[world.R2].update(round="2")),
    ("series-missing", lambda r, c: r[world.R1].pop("series")),
    ("briefs-not-a-dict", lambda r, c: r[world.R2].update(briefs=[DEV])),
    ("run-id-missing", lambda r, c: r[world.R2].pop("run_id")),
    ("run-id-is-a-string", lambda r, c: r[world.R2].update(run_id=str(world.RUN2))),
    ("reviewer-run-of-another-profile", lambda r, c: c.update(
        {R2: c[R2].replace('"profile": "rev"', '"profile": "other"')})),
    ("round-card-body-not-text", lambda r, c: c.update({R1: json.dumps({"task": {"id": R1, "status": "done", "body": 5}})})),
    ("round-card-is-not-json", lambda r, c: c.update({R1: "no card here"})),
    ("round-card-of-another-id", lambda r, c: c.update({R1: c[R2]})),
])
def test_a_malformed_receipt_or_round_card_is_refused(plugin, receipts_dir, name, change):
    receipts, cards = world.good_receipts(), world.good_cards()
    change(receipts, cards)
    answer = refusal(plugin, receipts_dir, receipts, cards)
    assert answer.startswith("conveyor: plan review:"), name
    assert world.MARKER not in answer


def test_the_rule_passes_a_second_gpt_attempt_and_refuses_a_google_author_without_families(plugin, receipts_dir):
    receipts = world.good_receipts()
    receipts[R2]["attempts"] = [["openai", "gpt-5.5"], ["openai-codex", "gpt-5.5"]]
    assert refusal(plugin, receipts_dir, receipts) == ""
    assert refusal(plugin, receipts_dir, receipts, settings={"reviewer": "rev", "author_family": "google"}) != ""


def test_the_rule_never_runs_a_command_for_a_missing_receipt(plugin, receipts_dir):
    answer, show = world.rule(plugin, receipts_dir)
    assert answer and show.calls == []


def test_a_card_missing_from_the_briefs_is_refused_for_that_reason(plugin, receipts_dir):
    receipts = world.good_receipts()
    receipts[R2]["briefs"] = {}
    answer = refusal(plugin, receipts_dir, receipts)
    assert "briefs of round" in answer and DEV in answer and "changed after" not in answer


def test_the_rule_names_ids_and_never_card_text_in_its_answer(plugin, receipts_dir):
    receipts, cards = world.broken("round-body-changed")
    world.write_receipts(receipts_dir, receipts)
    answer, _ = world.rule(plugin, receipts_dir, cards=cards, body=world.DEV_BODY)
    assert R2 in answer and world.MARKER not in answer


# --- the card as the worker's own: unsafe ids and an unreadable show ------------------------------------

def test_a_card_with_an_unsafe_board_or_id_is_refused_without_a_command(plugin, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    calls = []
    for board, task in [("--help", DEV), ("b c", DEV), ("", DEV), (BOARD, ""), (BOARD, "../x"), (BOARD, "t_D0000001")]:
        answer = plugin.plan_review.card_refusal(task_id=task, board=board, show=lambda t: calls.append(t),
                                                 directory=receipts_dir, settings=dict(world.SETTINGS))
        assert answer.startswith("conveyor: plan review:"), (board, task)
    assert calls == []


def test_the_worker_with_an_invalid_board_in_its_environment_is_blocked(plugin, monkeypatch, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    ctx = world.implementer(plugin, monkeypatch)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "--help")
    assert world.vetoed(world.turn(ctx))
    assert world.vetoed(world.tool(ctx, "kanban_request_review", {"summary": "pronto"}))
    monkeypatch.delenv("HERMES_KANBAN_TASK")
    assert world.vetoed(world.turn(ctx))


def test_a_worker_whose_card_cannot_be_read_is_blocked_with_the_reason(plugin, monkeypatch, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    monkeypatch.setenv("HERMES_KANBAN_TASK", DEV)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", BOARD)
    ctx = world.FakeContext(world.good_cards())
    plugin.register(ctx)

    def unresolved(board, deadline, **options):
        def runner(argv, timeout=0):
            runner.failure = "unresolved"
            return merge.CommandResult(1, "", "conveyor reader: unresolved")
        runner.failure = ""
        return runner

    monkeypatch.setattr(plugin.reader, "db_runner", unresolved)
    block = {"action": "block", "message": "conveyor: could not read the card (unresolved)"}
    assert world.turn(ctx) == block
    assert world.tool(ctx, "terminal") == block


@pytest.mark.parametrize("value", [None, "", [], "rev", 7, {}, {"reviewer": "rev"}, {"reviewer": "rev", "author_family": "x"}])
def test_every_malformed_setting_blocks_the_implementer_and_the_claim(plugin, monkeypatch, profiles, receipts_dir, value):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", value)
    ctx = world.implementer(plugin, monkeypatch)
    assert world.vetoed(world.turn(ctx))
    assert world.vetoed(world.tool(ctx, "terminal"))
    assert len(world.claim(plugin, monkeypatch).blocked) == 1


def test_a_profile_that_is_not_an_implementer_is_free_even_with_the_setting(plugin, monkeypatch, profiles):
    world.set_plan_review(profiles, "rev", dict(world.SETTINGS))
    ctx = world.implementer(plugin, monkeypatch, profile="rev")
    assert world.turn(ctx) is None and world.tool(ctx, "terminal") is None
    assert world.claim(plugin, monkeypatch, assignee="rev").blocked == []


def test_a_profile_without_a_config_is_not_gated(plugin, monkeypatch, profiles):
    ctx = world.implementer(plugin, monkeypatch, profile="ghost")
    assert world.turn(ctx) is None and world.tool(ctx, "terminal") is None


# --- the claim ------------------------------------------------------------------------------------------

class Failing(world.FakeCards):
    def __init__(self, mode):
        super().__init__()
        self.mode = mode

    def block(self, board, task, reason):
        if self.mode == "raise":
            raise RuntimeError("database is locked")
        return False


@pytest.mark.parametrize("mode", ["raise", "false"])
def test_a_claim_that_cannot_block_logs_and_leaves_the_gate_to_hold(plugin, monkeypatch, profiles, caplog, mode):
    cards = Failing(mode)
    monkeypatch.setattr(plugin, "_cards", lambda: cards)
    ctx = world.FakeContext(world.good_cards(), profile_name="dispatcher", source="")
    plugin.register(ctx)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        ctx.hooks["kanban_task_claimed"](task_id=DEV, board=BOARD, assignee="impl")
    assert "plan review" in caplog.text and world.MARKER not in caplog.text
    # The worker gate does not depend on the claim.
    assert world.vetoed(world.turn(world.implementer(plugin, monkeypatch)))


def test_the_claim_asks_hermes_itself_when_the_terminal_tool_does_not_run_in_the_dispatcher(
        plugin, monkeypatch, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    cards = world.FakeCards()
    monkeypatch.setattr(plugin, "_cards", lambda: cards)
    asked = []

    def hermes(argv, timeout):
        asked.append(argv)
        found = world.good_cards().get(argv[5])
        return merge.CommandResult(0 if found else 1, found or "", "")

    monkeypatch.setattr(plugin.plan_review, "process_runner", hermes)
    ctx = world.FakeContext(world.good_cards(), profile_name="dispatcher", source="")
    ctx.dispatch_tool = lambda name, args: (_ for _ in ()).throw(RuntimeError("no session"))
    plugin.register(ctx)
    ctx.hooks["kanban_task_claimed"](task_id=DEV, board=BOARD, assignee="impl")
    assert cards.blocked == [] and {call[5] for call in asked} == {DEV, R1, R2}


def test_the_claim_blocks_when_neither_the_terminal_tool_nor_hermes_can_read_the_card(plugin, monkeypatch, profiles,
                                                                                        receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    cards = world.FakeCards()
    monkeypatch.setattr(plugin, "_cards", lambda: cards)
    monkeypatch.setattr(plugin.plan_review, "process_runner", lambda argv, timeout: merge.CommandResult(1, "", "x"))
    ctx = world.FakeContext(world.good_cards(), profile_name="dispatcher", source="")
    ctx.dispatch_tool = lambda name, args: (_ for _ in ()).throw(RuntimeError("no session"))
    plugin.register(ctx)
    ctx.hooks["kanban_task_claimed"](task_id=DEV, board=BOARD, assignee="impl")
    assert len(cards.blocked) == 1 and cards.blocked[0][2].startswith("conveyor: plan review:")


def test_the_claim_runs_the_same_rule_twice_without_blocking_a_card_with_receipts(plugin, monkeypatch, profiles,
                                                                                    receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    assert world.claim(plugin, monkeypatch).blocked == []
    assert world.claim(plugin, monkeypatch).blocked == []


# --- the command runners -----------------------------------------------------------------------------------

def test_process_runner_reports_a_missing_command_and_a_timeout_as_failures(plugin):
    run = plugin.plan_review.process_runner
    assert run(["definitely-not-a-command-xyz"], 5).returncode == 127
    assert run([sys.executable, "-c", "import time; time.sleep(5)"], 1).returncode == 124
    done = run([sys.executable, "-c", "print('hi')"], 5)
    assert (done.returncode, done.stdout.strip()) == (0, "hi")


def test_with_fallback_asks_the_second_runner_only_after_a_failure(plugin):
    calls = []

    def first(argv, timeout):
        calls.append("first")
        return merge.CommandResult(1, "", "")

    def second(argv, timeout):
        calls.append("second")
        return merge.CommandResult(0, "ok", "")

    assert plugin.plan_review.with_fallback(first, second)(["x"], 1).stdout == "ok"
    assert plugin.plan_review.with_fallback(second, first)(["x"], 1).stdout == "ok"
    assert calls == ["first", "second", "second"]


# --- the setting, read from the profile -----------------------------------------------------------------------

@pytest.mark.parametrize("written, set_, value", [
    (None, False, None),
    ({"reviewer": "rev", "author_family": "openai"}, True, {"reviewer": "rev", "author_family": "openai"}),
    ("rev", True, "rev"),
    ({}, True, {}),
])
def test_doctor_reads_the_plan_review_setting_of_a_profile(profiles, written, set_, value):
    if written is None:
        path = profiles.root / "profiles" / "impl" / "config.yaml"
        yaml = YAML(typ="safe")
        data = yaml.load(path.read_text(encoding="utf-8"))
        del data["plugins"]["entries"]["conveyor"]["settings"]["plan_review"]
        with path.open("w", encoding="utf-8") as stream:
            yaml.dump(data, stream)
    else:
        world.set_plan_review(profiles, "impl", written)
    facts = doctor.read_profile(profiles.root, "impl")
    assert (facts.plan_review_set, facts.plan_review) == (set_, value)


def test_a_key_set_to_nothing_counts_as_set(profiles):
    path = profiles.root / "profiles" / "impl" / "config.yaml"
    path.write_text(path.read_text(encoding="utf-8").replace("plan_review:", "plan_review: null\n        x:"), encoding="utf-8")
    facts = doctor.read_profile(profiles.root, "impl")
    assert facts.plan_review_set is True and facts.plan_review is None


# --- the merge queue ----------------------------------------------------------------------------------------------

def test_decide_rejects_when_the_check_itself_raises():
    card = merge.parse_card(world.approved_card(world.DEV_BODY))

    def explode(found):
        raise RuntimeError("boom")

    decision = merge.decide(card, world.MERGE_SETTINGS, world.roles, task_id=DEV, run_id=world.REVIEW_RUN,
                            plan_review=explode)
    assert (decision.outcome, decision.code) == ("reject", "plan-review")
    assert world.MARKER not in decision.reason


def test_the_check_of_the_merge_gets_the_body_of_the_card_and_nothing_else_changes():
    card = merge.parse_card(world.approved_card(world.DEV_BODY))
    seen = []
    decision = merge.decide(card, world.MERGE_SETTINGS, world.roles, task_id=DEV, run_id=world.REVIEW_RUN,
                            plan_review=lambda found: seen.append(found.body) or "")
    assert seen == [world.DEV_BODY.strip()] and decision.outcome == "merge"


def test_a_rejection_for_another_reason_comes_before_the_plan_review_check():
    card = merge.parse_card(world.approved_card(world.DEV_BODY))
    called = []
    decision = merge.decide(card, merge.MergeSettings(enabled=True, repos=("acme/other",)), world.roles, task_id=DEV,
                            run_id=world.REVIEW_RUN, plan_review=lambda found: called.append(1) or "x")
    assert decision.code == "repo-not-allowed" and called == []


def test_the_queue_refuses_when_the_config_of_the_implementer_cannot_be_read(profiles):
    path = profiles.root / "profiles" / "impl" / "config.yaml"
    path.write_text("plugins: [unclosed\n", encoding="utf-8")
    outcomes, runner = world.merge_pass(profiles.root, world.DEV_BODY)
    assert world.failed_codes(profiles.root) == ["plan-review"]
    assert not world.merged_by_gh(runner)


def test_the_queue_refuses_a_card_with_a_malformed_setting_on_its_implementer(plugin, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", "rev")
    world.merge_pass(profiles.root, world.DEV_BODY)
    assert world.failed_codes(profiles.root) == ["plan-review"]


def test_the_queue_reads_each_round_card_on_the_board_of_the_entry(plugin, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    _, runner = world.merge_pass(profiles.root, world.DEV_BODY)
    shown = [call for call in runner.calls if call[:2] == ["hermes", "kanban"] and call[4] == "show"]
    assert {call[5] for call in shown} >= {R1, R2} and all(call[:4] == ["hermes", "kanban", "--board", BOARD] for call in shown)


def test_the_queue_does_not_leak_a_failure_reason_with_card_text(plugin, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.merge_pass(profiles.root, world.DEV_BODY + "PLAN REVIEW: t_a0000009 t_a0000008\n")
    folder = merge.queue_dir(profiles.root) / "failed"
    assert [json.loads(p.read_text())["code"] for p in folder.glob("*.json")] == ["plan-review"]
    assert all(world.MARKER not in p.read_text() for p in folder.glob("*.json"))

