"""Edge cases of the triage guard that tests/test_triage_guard.py does not reach. Only synthetic data."""

import logging

import pytest

from conveyor import triage_guard
from conveyor.doctor import Role

BOARD, TASK = "factory", "t_self"
REASON = "synthetic wait for the SECRET token"


def card(kind="needs_input", recurrences=1, goal=False, status="running", open_parent=False):
    return triage_guard.Card(status=status, block_kind=kind, block_recurrences=recurrences, goal_mode=goal,
                             open_parent=open_parent)


class Calls:
    def __init__(self, found):
        self.found, self.blocks, self.reads = found, [], 0

    def read(self, board, task):
        self.reads += 1
        return self.found

    def block(self, board, task, *, reason, kind, run_id):
        self.blocks.append((reason, kind, run_id))
        return True


def run(calls, args, *, run_id="41", redact=lambda text: text):
    return triage_guard.guard("kanban_block", args, session_source="kanban", profile="developer",
                              roles=lambda profile: [Role.IMPLEMENT], own_task=TASK, board=BOARD, run_id=run_id,
                              read=calls.read, block=calls.block, redact=redact, limit=2)


@pytest.mark.parametrize("args", [
    {"reason": REASON},
    {"reason": REASON, "kind": "capability"},
    {"reason": REASON, "kind": "transient"},
    {"reason": REASON, "kind": 7},
])
def test_a_goal_card_is_written_only_for_the_kind_that_would_reach_triage(args):
    # The tool refuses these kinds in goal_mode, so they never reach triage: conveyor writes nothing.
    calls = Calls(card(kind=args.get("kind") if isinstance(args.get("kind"), str) else None, goal=True))
    assert run(calls, args) is None
    assert calls.blocks == []


@pytest.mark.parametrize("run_id", [True, -1, 1.5, " ", "4 1", "-3", "٤١", "9" * 30, [41], {}])
def test_a_run_id_that_is_not_a_plain_integer_writes_nothing(run_id):
    calls = Calls(card(goal=True))
    assert run(calls, {"reason": REASON, "kind": "needs_input"}, run_id=run_id) is None
    assert calls.blocks == []


@pytest.mark.parametrize("run_id, expected", [(41, 41), ("41", 41), (" 41 ", 41), (0, 0)])
def test_a_run_id_given_as_an_integer_or_digits_is_written_as_an_integer(run_id, expected):
    calls = Calls(card(goal=True))
    assert run(calls, {"reason": REASON, "kind": "needs_input"}, run_id=run_id)["action"] == "block"
    assert calls.blocks[0][2] == expected and isinstance(calls.blocks[0][2], int)


@pytest.mark.parametrize("redacted", ["", None, 5, b"x"])
def test_a_redaction_that_returns_no_text_writes_nothing(redacted):
    calls = Calls(card(goal=True))
    assert run(calls, {"reason": REASON, "kind": "needs_input"}, redact=lambda text: redacted) is None
    assert calls.blocks == []


@pytest.mark.parametrize("goal", [False, True])
@pytest.mark.parametrize("args", [
    {"kind": "needs_input"},
    {"kind": "needs_input", "reason": None},
    {"kind": "needs_input", "reason": ""},
    {"kind": "needs_input", "reason": "   \n"},
    {"kind": "needs_input", "reason": 0},
    {"kind": "needs_input", "reason": [], },
])
def test_a_reason_the_tool_would_refuse_changes_and_writes_nothing(args, goal):
    calls = Calls(card(goal=goal))
    assert run(calls, args) is None
    assert calls.blocks == []


@pytest.mark.parametrize("goal", [False, True])
@pytest.mark.parametrize("kind", [7, 1.5, True, "", "Needs_Input", "needs input", "unknown", ["needs_input"], {}])
def test_a_kind_the_tool_would_refuse_is_not_taken_for_an_omitted_kind(kind, goal):
    # A stored kind of None plus an invalid kind must not look like "omitted twice".
    calls = Calls(card(kind=None, goal=goal))
    assert run(calls, {"reason": REASON, "kind": kind}) is None
    assert calls.blocks == []


def test_an_omitted_kind_twice_is_still_a_repetition_on_a_plain_card():
    calls = Calls(card(kind=None))
    assert run(calls, {"reason": REASON}) == {"action": "modify", "args": {"kind": "needs_input", "reason": triage_guard.PREFIX + REASON}}


def test_a_reason_that_is_not_text_but_not_empty_is_prefixed_as_the_tool_reads_it():
    calls = Calls(card())
    assert run(calls, {"reason": 12, "kind": "needs_input"})["args"]["reason"] == triage_guard.PREFIX + "12"


def test_a_call_the_tool_would_refuse_does_not_even_read_the_card():
    calls = Calls(card())
    assert run(calls, {"kind": "needs_input"}) is None and run(calls, {"reason": REASON, "kind": 7}) is None
    assert calls.reads == 0


def test_a_dependency_with_an_open_parent_is_left_alone_even_when_the_kind_repeats():
    calls = Calls(card(kind="dependency", recurrences=5, open_parent=True))
    assert run(calls, {"reason": REASON, "kind": "dependency"}) is None


def test_the_same_card_is_not_written_twice_by_a_repeated_call():
    calls = Calls(card(goal=True))
    assert run(calls, {"reason": REASON, "kind": "needs_input"})["action"] == "block"
    calls.found = card(kind="capability", recurrences=1, goal=True, status="blocked")
    assert run(calls, {"reason": REASON, "kind": "needs_input"}) is None
    assert len(calls.blocks) == 1


def test_a_write_that_raises_and_cannot_be_reread_leaves_the_tool_alone(caplog):
    class Broken(Calls):
        def block(self, *args, **kwargs):
            raise RuntimeError(REASON)

        def read(self, board, task):
            self.reads += 1
            if self.reads > 1:
                raise OSError(REASON)
            return self.found

    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert run(Broken(card(goal=True)), {"reason": REASON, "kind": "needs_input"}) is None
    assert caplog.records and all("SECRET" not in record.getMessage() for record in caplog.records)


def test_a_write_that_raises_and_landed_with_another_kind_leaves_the_tool_alone():
    class Raises(Calls):
        def block(self, *args, **kwargs):
            raise RuntimeError("late hook")

    calls = Raises(card(goal=True))
    assert run(calls, {"reason": REASON, "kind": "needs_input"}) is None  # reread: still running


def test_the_warning_of_a_read_error_carries_the_error_type_only(caplog):
    def read(board, task):
        raise OSError(f"cannot open {REASON}")

    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert triage_guard.guard("kanban_block", {"reason": REASON}, session_source="kanban", profile="p",
                                  roles=lambda profile: [Role.REVIEW], own_task=TASK, board=BOARD, run_id="1",
                                  read=read, block=None, redact=None, limit=2) is None
    messages = [record.getMessage() for record in caplog.records]
    assert messages and all("SECRET" not in message and "OSError" in message for message in messages)


# --- on_block: the environment and the failure of the real adapters ---


def test_on_block_reads_the_worker_environment(monkeypatch):
    seen = {}

    def guard(tool_name, args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_env")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "env-board")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "77")
    monkeypatch.setattr(triage_guard, "guard", guard)
    monkeypatch.setattr(triage_guard, "_limit", lambda: 2)
    monkeypatch.setattr(triage_guard, "_owned_task", lambda: "t_env")
    assert triage_guard.on_block("kanban_block", {}, session_source="kanban", profile="p", roles=None) is None
    assert (seen["own_task"], seen["board"], seen["run_id"], seen["limit"]) == ("t_env", "env-board", "77", 2)
    assert seen["read"] is triage_guard._read_card and seen["block"] is triage_guard._block_card


def test_on_block_without_hermes_leaves_the_tool_alone(monkeypatch, caplog):
    import builtins

    real = builtins.__import__

    def refuse(name, *args, **kwargs):
        if name.split(".")[0] in ("hermes_cli", "agent"):
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setenv("HERMES_KANBAN_TASK", TASK)
    monkeypatch.setattr(builtins, "__import__", refuse)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert triage_guard.on_block("kanban_block", {"reason": REASON}, session_source="kanban", profile="p",
                                     roles=lambda profile: [Role.IMPLEMENT]) is None
    assert any("ImportError" in record.getMessage() for record in caplog.records)


# --- on_block: the execution must OWN the card, not only inherit its variables ---


@pytest.mark.parametrize("owned", ["", "t_other"])
def test_an_execution_that_does_not_own_the_card_neither_reads_nor_writes(monkeypatch, owned):
    # A delegated child or a cron run inside the worker reads the worker's variables but owns nothing.
    calls = Calls(card(goal=True))
    monkeypatch.setenv("HERMES_KANBAN_TASK", TASK)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", BOARD)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "41")
    monkeypatch.setattr(triage_guard, "_owned_task", lambda: owned)
    monkeypatch.setattr(triage_guard, "_read_card", calls.read)
    monkeypatch.setattr(triage_guard, "_block_card", calls.block)
    monkeypatch.setattr(triage_guard, "_redact", lambda text: text)
    monkeypatch.setattr(triage_guard, "_limit", lambda: 2)
    out = triage_guard.on_block("kanban_block", {"reason": REASON, "kind": "needs_input"}, session_source="kanban",
                                profile="developer", roles=lambda profile: [Role.IMPLEMENT])
    assert out is None and calls.reads == 0 and calls.blocks == []


def test_the_owner_of_the_card_is_guarded(monkeypatch):
    calls = Calls(card(goal=True))
    monkeypatch.setenv("HERMES_KANBAN_TASK", TASK)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", BOARD)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "41")
    monkeypatch.setattr(triage_guard, "_owned_task", lambda: TASK)
    monkeypatch.setattr(triage_guard, "_read_card", calls.read)
    monkeypatch.setattr(triage_guard, "_block_card", calls.block)
    monkeypatch.setattr(triage_guard, "_redact", lambda text: text)
    monkeypatch.setattr(triage_guard, "_limit", lambda: 2)
    out = triage_guard.on_block("kanban_block", {"reason": REASON, "kind": "needs_input"}, session_source="kanban",
                                profile="developer", roles=lambda profile: [Role.IMPLEMENT])
    assert out["action"] == "block" and calls.blocks == [(triage_guard.PREFIX + REASON, "capability", 41)]


def test_an_ownership_check_that_fails_leaves_the_tool_alone(monkeypatch, caplog):
    def broken():
        raise ImportError("agent.delegation_context")

    monkeypatch.setenv("HERMES_KANBAN_TASK", TASK)
    monkeypatch.setattr(triage_guard, "_owned_task", broken)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert triage_guard.on_block("kanban_block", {"reason": REASON}, session_source="kanban", profile="p",
                                     roles=lambda profile: [Role.IMPLEMENT]) is None
    assert any("ImportError" in record.getMessage() for record in caplog.records)
