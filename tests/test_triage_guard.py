"""Acceptance tests: a conveyor role never sends its own card to triage with kanban_block (card "Triage nunca 1/1").

Hermes v1.0.0 routes a card to `triage` when it blocks twice in a row with the same kind
(kanban_db._route_block, BLOCK_RECURRENCE_LIMIT). Nobody in the factory takes a card out of
triage. `triage_guard.guard` runs in the worker's pre_tool_call of `kanban_block`:

* a repeated block on a card WITHOUT goal_mode is changed with `{"action": "modify"}` to the first
  of (needs_input, capability) that differs from the stored kind, and the reason gets PREFIX;
* a repeated block on a card WITH goal_mode (the tool only lets it block with dependency or
  needs_input) is written by conveyor itself through `block` with kind capability and this
  worker's run id, and the tool call is vetoed with `{"action": "block", "message": ...}`;
* anything else, and any error, leaves the tool alone (`None`).

Only synthetic data.
"""

import logging

import pytest

from conveyor import triage_guard
from conveyor.doctor import Role

BOARD, TASK, RUN = "factory", "t_self", "41"
REASON = "need the SECRET token for the synthetic api"


def redact(text):
    return text.replace("SECRET", "[redacted]")


class Fake:
    """The card as `read` sees it, the writes `block` got, and what `read` returns after a write."""

    def __init__(self, card=None, after=None, block_result=True, block_error=None, read_error=None):
        self.card, self.after = card, after
        self.block_result, self.block_error, self.read_error = block_result, block_error, read_error
        self.reads, self.blocks = [], []

    def read(self, board, task):
        self.reads.append((board, task))
        if self.read_error is not None:
            raise self.read_error
        if self.blocks and self.after is not None:
            return self.after
        return self.card

    def block(self, board, task, *, reason, kind, run_id):
        self.blocks.append({"board": board, "task": task, "reason": reason, "kind": kind, "run_id": run_id})
        if self.block_error is not None:
            raise self.block_error
        return self.block_result


def card(kind="needs_input", recurrences=1, goal=False, status="running", open_parent=False):
    return triage_guard.Card(status=status, block_kind=kind, block_recurrences=recurrences, goal_mode=goal,
                             open_parent=open_parent)


def implementer(profile):
    return [Role.IMPLEMENT]


def run(fake, args, *, tool="kanban_block", source="kanban", profile="developer", roles=implementer,
        own=TASK, board=BOARD, run_id=RUN, limit=2, redactor=redact):
    return triage_guard.guard(tool, args, session_source=source, profile=profile, roles=roles, own_task=own,
                              board=board, run_id=run_id, read=fake.read, block=fake.block, redact=redactor,
                              limit=limit)


def modified(kind, reason=REASON):
    return {"action": "modify", "args": {"kind": kind, "reason": triage_guard.PREFIX + reason}}


def assert_vetoed(directive, fake, kind="capability"):
    assert directive["action"] == "block"
    assert isinstance(directive["message"], str) and directive["message"].startswith("conveyor:")
    assert kind in directive["message"]
    assert fake.blocks == [{"board": BOARD, "task": TASK, "reason": redact(triage_guard.PREFIX + REASON),
                            "kind": kind, "run_id": int(RUN)}]


# --- the first block and blocks that are not a repetition are left alone ---


def test_the_first_block_of_a_card_is_left_alone():
    fake = Fake(card(kind=None, recurrences=0))
    assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None
    assert fake.blocks == []


def test_a_block_with_a_different_kind_is_left_alone():
    fake = Fake(card(kind="capability"))
    assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None
    assert fake.blocks == []


def test_a_dependency_with_an_open_parent_is_left_alone():
    fake = Fake(card(kind="needs_input", open_parent=True))
    assert run(fake, {"reason": REASON, "kind": "dependency"}) is None
    fake = Fake(card(kind="dependency", open_parent=True))
    assert run(fake, {"reason": REASON, "kind": "dependency"}) is None
    assert fake.blocks == []


def test_the_limit_comes_from_the_caller_not_from_a_constant():
    assert run(Fake(card(recurrences=1)), {"reason": REASON, "kind": "needs_input"}, limit=3) is None
    assert run(Fake(card(recurrences=2)), {"reason": REASON, "kind": "needs_input"}, limit=3) == \
        modified("capability")


# --- a repetition on a card without goal_mode changes the kind ---


@pytest.mark.parametrize("stored, wanted", [
    ("needs_input", "capability"), ("capability", "needs_input"), ("transient", "needs_input"),
])
def test_a_repeated_block_without_goal_mode_gets_another_kind_and_the_prefix(stored, wanted):
    fake = Fake(card(kind=stored))
    assert run(fake, {"reason": REASON, "kind": stored}) == modified(wanted)
    assert fake.blocks == []


def test_a_kind_omitted_twice_counts_as_a_repetition():
    fake = Fake(card(kind=None))
    assert run(fake, {"reason": REASON}) == modified("needs_input")


def test_a_dependency_with_no_open_parent_counts_as_needs_input():
    fake = Fake(card(kind="needs_input", open_parent=False))
    assert run(fake, {"reason": REASON, "kind": "dependency"}) == modified("capability")


def test_the_modify_never_picks_dependency_or_transient():
    for stored in ("needs_input", "capability", "transient", None):
        args = {"reason": REASON, "kind": stored} if stored else {"reason": REASON}
        directive = run(Fake(card(kind=stored)), args)
        assert directive["args"]["kind"] in ("needs_input", "capability")


# --- a repetition on a card with goal_mode is written by conveyor, then vetoed ---


def test_a_repeated_block_with_goal_mode_is_written_with_capability_and_vetoed():
    fake = Fake(card(kind="needs_input", goal=True))
    assert_vetoed(run(fake, {"reason": REASON, "kind": "needs_input"}), fake)


def test_a_goal_mode_dependency_with_no_open_parent_is_written_with_capability():
    fake = Fake(card(kind="needs_input", goal=True))
    assert_vetoed(run(fake, {"reason": REASON, "kind": "dependency"}), fake)


@pytest.mark.parametrize("run_id", ["", "x", None])
def test_without_an_integer_run_id_nothing_is_written(run_id):
    fake = Fake(card(kind="needs_input", goal=True))
    assert run(fake, {"reason": REASON, "kind": "needs_input"}, run_id=run_id) is None
    assert fake.blocks == []


def test_a_redaction_error_writes_nothing():
    def broken(text):
        raise RuntimeError("no redaction")

    fake = Fake(card(kind="needs_input", goal=True))
    assert run(fake, {"reason": REASON, "kind": "needs_input"}, redactor=broken) is None
    assert fake.blocks == []


def test_a_second_block_in_the_same_turn_after_the_veto_is_left_to_the_tool():
    fake = Fake(card(kind="capability", recurrences=1, goal=True, status="blocked"))
    assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None
    fake = Fake(card(kind="needs_input", recurrences=1, goal=True, status="blocked"))
    assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None
    assert fake.blocks == []


def test_a_write_that_raises_but_landed_is_still_vetoed(caplog):
    landed = card(kind="capability", recurrences=1, goal=True, status="blocked")
    fake = Fake(card(kind="needs_input", goal=True), after=landed, block_error=RuntimeError("hook timeout"))
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert_vetoed(run(fake, {"reason": REASON, "kind": "needs_input"}), fake)


def test_a_write_that_raises_and_did_not_land_leaves_the_tool_alone(caplog):
    fake = Fake(card(kind="needs_input", goal=True), after=card(kind="needs_input", goal=True),
                block_error=RuntimeError("locked"))
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None
    assert any("conveyor" in record.getMessage() for record in caplog.records)


def test_a_write_that_returns_false_leaves_the_tool_alone():
    fake = Fake(card(kind="needs_input", goal=True), block_result=False)
    assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None


# --- errors and anything out of scope leave the tool alone ---


def test_a_read_error_leaves_the_tool_alone_with_a_warning(caplog):
    fake = Fake(read_error=OSError("database is locked"))
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert run(fake, {"reason": REASON, "kind": "needs_input"}) is None
    assert any("conveyor" in record.getMessage() for record in caplog.records)
    assert fake.blocks == []


def test_a_card_that_cannot_be_read_is_left_alone():
    assert run(Fake(None), {"reason": REASON, "kind": "needs_input"}) is None


def test_a_card_that_is_not_running_is_left_alone():
    for status in ("ready", "todo", "blocked", "review"):
        assert run(Fake(card(status=status)), {"reason": REASON, "kind": "needs_input"}) is None


@pytest.mark.parametrize("change", [
    {"tool": "kanban_complete"},
    {"source": "cli"},
    {"own": ""},
])
def test_out_of_scope_calls_are_not_read(change):
    fake = Fake(card())
    assert run(fake, {"reason": REASON, "kind": "needs_input"}, **change) is None
    assert fake.reads == [] and fake.blocks == []


def test_another_card_is_left_alone():
    fake = Fake(card())
    assert run(fake, {"task_id": "t_other", "reason": REASON, "kind": "needs_input"}) is None
    assert fake.reads == []


def test_the_own_card_named_in_the_args_is_in_scope():
    fake = Fake(card())
    assert run(fake, {"task_id": TASK, "reason": REASON, "kind": "needs_input"}) == modified("capability")


def test_another_board_is_left_alone():
    fake = Fake(card())
    assert run(fake, {"board": "other", "reason": REASON, "kind": "needs_input"}) is None
    assert fake.reads == []


def test_a_profile_without_a_conveyor_role_is_left_alone():
    fake = Fake(card())
    assert run(fake, {"reason": REASON, "kind": "needs_input"}, roles=lambda profile: []) is None
    assert fake.reads == []


def test_a_reviewer_is_covered_too():
    fake = Fake(card())
    directive = run(fake, {"reason": REASON, "kind": "needs_input"}, roles=lambda profile: [Role.REVIEW])
    assert directive == modified("capability")


def test_a_roles_error_leaves_the_tool_alone():
    def broken(profile):
        raise FileNotFoundError("the profile has no config.yaml")

    assert run(Fake(card()), {"reason": REASON, "kind": "needs_input"}, roles=broken) is None


def test_args_that_are_not_a_dict_are_left_alone():
    assert run(Fake(card()), None) is None
    assert run(Fake(card()), "needs_input") is None


# --- the plugin wires the guard into pre_tool_call of kanban_block ---


def test_the_plugin_asks_the_guard_on_kanban_block_only(monkeypatch):
    import sys
    from pathlib import Path

    import conveyor

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_plugin import FakeContext

    calls = []
    sentinel = {"action": "modify", "args": {"kind": "capability"}}

    def on_block(tool_name, args, **kwargs):
        calls.append((tool_name, args, kwargs))
        return sentinel

    monkeypatch.setattr(conveyor.triage_guard, "on_block", on_block)
    ctx = FakeContext(profile_name="developer", source="kanban")
    conveyor.register(ctx)
    args = {"reason": REASON, "kind": "needs_input"}
    assert ctx.hooks["pre_tool_call"](tool_name="kanban_block", args=args) == sentinel
    (tool, seen, kwargs), = calls
    assert (tool, seen) == ("kanban_block", args)
    assert kwargs["session_source"] == "kanban" and kwargs["profile"] == "developer"
    assert callable(kwargs["roles"])
    calls.clear()
    ctx.hooks["pre_tool_call"](tool_name="kanban_comment", args={"body": "x"})
    assert calls == []
