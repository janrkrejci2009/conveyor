import json
import subprocess

import pytest

from conftest import terminal_result
from conveyor import escalation, merge

pytestmark = pytest.mark.usefixtures("terminal_reads")

RELAY = merge.relay_reason("qa", "a" * 40, "sec")


def run(outcome, profile="qa", summary="", id=None):
    return {"id": id or 1, "profile": profile, "outcome": outcome, "summary": summary, "metadata": {}}


def returned(profile="qa", reason="the test for the empty name is missing"):
    return run("changes_requested", profile, reason)


def handed(profile="developer"):
    return run("review_requested", profile)


def card(*runs):
    return merge.parse_card(json.dumps({"task": {"id": "t_1", "status": "running"}, "runs": list(runs)}))


def test_only_real_returns_are_counted_and_the_relay_between_two_reviewers_is_not():
    shown = card(handed(), returned("qa", RELAY), handed(), returned("sec"), handed(), returned("qa"))
    assert escalation.real_returns(shown) == 2


def test_a_block_is_the_architects_decision_and_the_count_starts_again_after_it():
    shown = card(handed(), returned(), handed(), returned(), run("blocked", "sec", "needs the Architect"), handed(),
                 returned("sec"))
    assert escalation.real_returns(shown) == 1


def test_other_outcomes_are_not_returns():
    assert escalation.real_returns(card(handed(), run("completed"), run("crashed"), run("timed_out"))) == 0


def test_the_third_return_is_refused_and_the_reviewer_is_told_to_block_for_the_architect():
    shown = card(handed(), returned(), handed(), returned("sec"), handed())
    message = escalation.refusal(shown, "the output is wrong")
    assert message.startswith("conveyor: ")
    for word in ("3rd", "kanban_comment", "kanban_block", "needs_input", "Architect", "DoR", "model"):
        assert word in message
    assert "kanban_request_changes" in message
    assert "opus" not in message.lower() and "reassign" not in message.lower()


def test_the_second_return_is_allowed():
    assert escalation.refusal(card(handed(), returned(), handed()), "wrong") == ""


def test_the_relay_of_an_approval_is_never_refused():
    shown = card(handed(), returned(), handed(), returned(), handed(), returned(), handed())
    assert escalation.refusal(shown, RELAY) == ""
    assert escalation.refusal(shown, RELAY.upper()) == ""


def test_the_count_after_a_decision_starts_at_zero_so_the_next_return_is_allowed():
    shown = card(handed(), returned(), handed(), returned(), run("blocked", "qa"), handed())
    assert escalation.refusal(shown, "wrong") == ""


class Context:
    def __init__(self, shown, profile="qa", source="kanban", code=0):
        self.shown, self.profile_name, self.source, self.code = shown, profile, source, code
        self.hooks, self.terminal = {}, []

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, **kwargs):
        pass

    def get_config(self, key, default=None):
        return default

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        self.terminal.append(args)
        return terminal_result(lambda argv, timeout: subprocess.CompletedProcess(argv, self.code, self.shown, "boom"), args)


@pytest.fixture
def reviewer(plugin, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    home.add("qa", auto_load=["conveyor:worker-contract", "conveyor:review"])

    def build(*runs, **kwargs):
        ctx = Context(json.dumps({"task": {"id": "t_1"}, "runs": list(runs)}), **kwargs)
        plugin.register(ctx)
        return ctx
    return build


def changes(ctx, reason="wrong", **extra):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_request_changes", args={"reason": reason, **extra})


def test_the_hook_blocks_the_third_return_and_lets_the_second_through(reviewer):
    third = reviewer(handed(), returned(), handed(), returned("sec"), handed())
    directive = changes(third)
    assert directive["action"] == "block" and "needs_input" in directive["message"]
    assert changes(reviewer(handed(), returned(), handed())) is None


def test_the_hook_lets_the_relay_through_whatever_the_count(reviewer):
    ctx = reviewer(handed(), returned(), handed(), returned(), handed())
    assert changes(ctx, RELAY) is None
    assert ctx.terminal == []


def test_the_hook_blocks_when_the_card_cannot_be_read(reviewer):
    ctx = reviewer(handed(), code=1)
    directive = changes(ctx)
    assert directive["action"] == "block" and "could not read the card" in directive["message"]


def test_the_hook_ignores_another_card_and_a_session_that_is_not_a_worker(reviewer):
    shown = (handed(), returned(), handed(), returned(), handed())
    assert changes(reviewer(*shown), task_id="t_2") is None
    assert changes(reviewer(*shown, source="cli")) is None


class FakeCards:
    """A board in memory: `cards[(board, task)]` is a View; every override write is recorded."""

    def __init__(self, **cards):
        self.cards = {("shop", name): view for name, view in cards.items()}
        self.writes = []

    def view(self, board, task):
        return self.cards.get((board, task))

    def set_override(self, board, task, model, provider):
        self.writes.append((task, model, provider))
        old = self.cards[(board, task)]
        self.cards[(board, task)] = escalation.View(old.status, old.assignee, model, provider)
        return True


def view(status="blocked", model="", provider="", assignee="dev"):
    return escalation.View(status, assignee, model, provider)


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "escalations"


def test_a_model_set_on_a_card_that_is_not_running_becomes_its_escalation_model(folder):
    cards = FakeCards(t_1=view(model="big", provider="acme"))
    assert escalation.record(cards, folder, "shop", "t_1") == "recorded"
    assert escalation.read_escalation(folder, "shop", "t_1") == ("big", "acme")


@pytest.mark.parametrize("card", [view(model=""), view("running", "big", "acme"), None])
def test_a_clear_a_running_card_or_no_card_records_nothing(folder, card):
    cards = FakeCards(t_1=card) if card else FakeCards()
    assert escalation.record(cards, folder, "shop", "t_1") == "ignored"
    assert escalation.read_escalation(folder, "shop", "t_1") is None


def test_a_second_model_does_not_replace_the_first(folder, caplog):
    cards = FakeCards(t_1=view(model="big", provider="acme"))
    escalation.record(cards, folder, "shop", "t_1")
    cards.cards[("shop", "t_1")] = view(model="huge", provider="acme")
    with caplog.at_level("WARNING", logger="conveyor"):
        assert escalation.record(cards, folder, "shop", "t_1") == "again"
    assert escalation.read_escalation(folder, "shop", "t_1") == ("big", "acme")
    assert "already has an escalation model" in caplog.text


def test_the_claim_puts_the_escalation_model_back_on_the_card(folder):
    cards = FakeCards(t_1=view(model="big", provider="acme"))
    escalation.record(cards, folder, "shop", "t_1")
    cards.cards[("shop", "t_1")] = view("running", "huge", "other")
    assert escalation.apply(cards, folder, "shop", "t_1") == "set"
    assert cards.writes == [("t_1", "big", "acme")]
    assert escalation.apply(cards, folder, "shop", "t_1") == "kept"
    assert cards.writes == [("t_1", "big", "acme")]


def test_a_model_the_update_hook_missed_is_recorded_at_the_implementer_claim(folder):
    cards = FakeCards(t_1=view("running", "big", "acme"))
    assert escalation.apply(cards, folder, "shop", "t_1") == "recorded"
    assert escalation.read_escalation(folder, "shop", "t_1") == ("big", "acme")
    assert cards.writes == []
    cards.cards[("shop", "t_1")] = view("review", "big", "acme", "qa")
    assert escalation.clear(cards, folder, "shop", "t_1") == "cleared"


def test_a_card_with_no_escalation_is_never_written(folder):
    cards = FakeCards(t_1=view("running"), t_2=view("running", "pinned", "acme"))
    assert escalation.apply(cards, folder, "shop", "t_1") == "none"
    assert escalation.clear(cards, folder, "shop", "t_2") == "none"
    assert cards.writes == []


def test_leaving_the_implementer_clears_the_override_only_of_an_escalated_card(folder):
    cards = FakeCards(t_1=view(model="big", provider="acme"))
    escalation.record(cards, folder, "shop", "t_1")
    cards.cards[("shop", "t_1")] = view("review", "big", "acme", "qa")
    assert escalation.clear(cards, folder, "shop", "t_1") == "cleared"
    assert cards.writes == [("t_1", "", "")]
    assert escalation.clear(cards, folder, "shop", "t_1") == "kept"
    assert escalation.read_escalation(folder, "shop", "t_1") == ("big", "acme")


def test_a_failed_write_is_reported_not_raised(folder):
    cards = FakeCards(t_1=view(model="big", provider="acme"))
    escalation.record(cards, folder, "shop", "t_1")
    cards.set_override = lambda *a: False
    cards.cards[("shop", "t_1")] = view("running")
    assert escalation.apply(cards, folder, "shop", "t_1") == "failed"


def test_a_reviewer_spawned_with_an_override_is_logged(caplog):
    cards = FakeCards(t_1=view("running", "big", "acme", "qa"), t_2=view("running", assignee="qa"))
    with caplog.at_level("WARNING", logger="conveyor"):
        assert escalation.warn_if_overridden(cards, "shop", "t_1") is True
        assert escalation.warn_if_overridden(cards, "shop", "t_2") is False
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: card t_1 was handed to reviewer qa with the model override big; it should run on the reviewer's own model"]


def test_forgetting_a_card_removes_its_escalation(folder):
    cards = FakeCards(t_1=view(model="big"))
    escalation.record(cards, folder, "shop", "t_1")
    escalation.forget_escalation(folder, "shop", "t_1")
    assert escalation.read_escalation(folder, "shop", "t_1") is None
