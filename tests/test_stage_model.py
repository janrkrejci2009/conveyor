"""The model hooks against a real SQLite board, reached through the stand-in Kanban layer in `tests/hermes_stub`."""

import contextlib
import importlib
import json
import sqlite3
import sys
import threading
import time

import pytest

from conveyor import stage_model
from conveyor.stage_model import Action, Decision, Override, Settings, State

OK = json.dumps({"ok": True, "task_id": "t_1", "status": "review"})
FAILED = json.dumps({"error": "could not request review for t_1"})
SONNET = ("sonnet", "anthropic")
REVIEW = ("gpt-x", "openai-codex")
OTHER = ("other-model", "other-provider")
NONE = (None, None)
STATE = {"implementer": {"model": "sonnet", "provider": "anthropic"},
         "review": {"model": "gpt-x", "provider": "openai-codex"}}
SWITCH_FAILED = "conveyor could not switch the card to the review model."
RESTORE_FAILED = "conveyor could not restore the implementer's model."


class FakeContext:
    """A worker's plugin context. Its `terminal` tool is the fenced one, and no hook may call it."""

    def __init__(self, settings=None, source="kanban", profile_name="impl"):
        self.settings = {"review_model": "gpt-x", "review_provider": "openai-codex"} if settings is None else settings
        self.source, self.profile_name = source, profile_name
        self.hooks, self.cli, self.dispatched, self.terminal_calls = {}, {}, [], []
        self.comment_fails = False
        self.delegated = False

    def in_delegated_child(self):
        return self.delegated

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        if name == "terminal":
            self.terminal_calls.append(args)
            return json.dumps({"output": "kanban: delegate_task child contexts cannot mutate Kanban tasks or boards",
                               "exit_code": 1, "error": None})
        if self.comment_fails:
            raise RuntimeError("no comment")
        self.dispatched.append((name, args))
        return "{}"


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "42")


@pytest.fixture
def ctx(plugin, board, worker, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])
    board.add_task("t_1", model="sonnet", provider="anthropic")
    context = FakeContext()
    plugin.register(context)
    yield context
    assert context.terminal_calls == []


def state_file():
    return stage_model.state_dir() / "shop--t_1.json"


def write_state(data=STATE):
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(data))


def pre(ctx, tool="kanban_request_review", args=None):
    return ctx.hooks["pre_tool_call"](tool_name=tool, args={} if args is None else args)


def post(ctx, result, tool="kanban_request_review", args=None):
    return ctx.hooks["post_tool_call"](tool_name=tool, args={} if args is None else args, result=result)


def comments(ctx):
    return [args["body"] for name, args in ctx.dispatched if name == "kanban_comment"]


def notified():
    return sys.modules["hermes_cli.kanban_db"].NOTIFIED


def writes(board):
    return [kind for kind, _ in board.events() if kind == "model_override_set"]


def test_first_review_switches_the_card_inside_pre_tool_call_and_stores_the_implementers_override(ctx, board):
    assert pre(ctx) is None
    assert board.override() == REVIEW
    assert json.loads(state_file().read_text()) == STATE
    assert comments(ctx) == []


def test_the_switch_adds_the_event_and_tells_hermes_once(ctx, board):
    pre(ctx)
    assert board.events() == [("model_override_set", {"model": "gpt-x", "provider": "openai-codex"})]
    assert notified() == [("t_1", ("model_override", "provider_override"))]


def test_first_review_of_a_card_without_override_stores_an_empty_implementer(ctx, board):
    board.set_override("t_1", None, None)
    pre(ctx)
    assert json.loads(state_file().read_text())["implementer"] == {"model": "", "provider": ""}
    assert board.override() == REVIEW


def test_second_review_switches_to_the_stored_review_override(ctx, board):
    write_state({**STATE, "review": {"model": "stored-model", "provider": ""}})
    pre(ctx)
    assert board.override() == ("stored-model", None)
    assert json.loads(state_file().read_text())["review"]["model"] == "stored-model"


def test_review_that_names_a_reviewer_still_switches_and_passes_unchanged(ctx, board):
    assert pre(ctx, args={"reviewer": "qa", "task_id": "t_1", "metadata": {"head_sha": "abc"}}) == \
        {"action": "modify", "args": {"reviewer": "qa", "metadata": {
            "head_sha": "abc", "conveyor_required": {"chain": ["qa"], "head_sha": "abc"}}}}
    assert board.override() == REVIEW


def test_review_chain_directive_is_returned_after_the_switch(ctx, board):
    ctx.settings["review_chain"] = ["rev"]
    assert pre(ctx, args={"summary": "s", "metadata": {"head_sha": "abc"}}) == {"action": "modify", "args": {
        "reviewer": "rev", "metadata": {"head_sha": "abc", "conveyor_required": {"chain": ["rev"], "head_sha": "abc"}}}}
    assert board.override() == REVIEW


def test_blocked_self_review_touches_neither_the_board_nor_the_state(ctx, board):
    ctx.settings["review_chain"] = ["rev"]
    assert pre(ctx, args={"reviewer": "impl"})["action"] == "block"
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists()


def test_blocked_self_review_with_state_from_an_earlier_round_touches_nothing_in_either_hook(ctx, board):
    ctx.settings["review_chain"] = ["rev"]
    write_state()
    assert pre(ctx, args={"reviewer": "impl"})["action"] == "block"
    post(ctx, json.dumps({"error": "blocked"}))
    assert board.override() == SONNET and board.events() == []
    assert json.loads(state_file().read_text()) == STATE


def test_failed_review_after_a_switch_puts_the_implementers_override_back_once(ctx, board):
    write_state()
    pre(ctx)
    assert board.override() == REVIEW
    post(ctx, FAILED)
    assert board.override() == SONNET
    post(ctx, FAILED)
    assert board.override() == SONNET
    assert writes(board) == ["model_override_set", "model_override_set"]
    assert comments(ctx) == []


def test_failed_changes_after_a_restore_switches_back_to_the_review_override(ctx, board):
    ctx.settings = {}
    board.set_override("t_1", *REVIEW)
    write_state()
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == SONNET
    post(ctx, FAILED, tool="kanban_request_changes")
    assert board.override() == REVIEW


def test_changes_in_a_reviewer_session_without_review_model_restores_the_implementer(ctx, board):
    ctx.settings = {}
    board.set_override("t_1", *REVIEW)
    write_state()
    assert pre(ctx, tool="kanban_request_changes", args={"reason": "fix"}) is None
    assert board.override() == SONNET
    assert state_file().exists()


def test_changes_of_a_card_that_had_no_override_clears_it(ctx, board):
    ctx.settings = {}
    board.set_override("t_1", *REVIEW)
    write_state({**STATE, "implementer": {"model": "", "provider": ""}})
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == NONE
    assert board.events() == [("model_override_set", {"model": None, "provider": None})]


def test_changes_with_no_state_does_nothing(ctx, board):
    board.set_override("t_1", *REVIEW)
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == REVIEW and board.events() == []


def test_state_in_the_old_shape_counts_as_missing(ctx, board):
    write_state({"model": "sonnet", "provider": "anthropic"})
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == SONNET and board.events() == []
    board.set_override("t_1", None, None)
    pre(ctx)
    assert board.override() == REVIEW
    assert json.loads(state_file().read_text()) == {
        "implementer": {"model": "", "provider": ""}, "review": {"model": "gpt-x", "provider": "openai-codex"}}


@pytest.mark.parametrize("tool", ["kanban_request_review", "kanban_request_changes"])
def test_successful_call_changes_nothing_after_the_fact(ctx, board, tool):
    write_state()
    assert post(ctx, OK, tool=tool) is None
    assert board.override() == SONNET and board.events() == []


def test_result_that_is_not_json_counts_as_failed(ctx, board):
    write_state()
    pre(ctx)
    post(ctx, "Error: nope")
    assert board.override() == SONNET


def test_a_run_that_is_not_the_active_one_changes_nothing(ctx, board, monkeypatch):
    for run_id in ("41", "99", "", "42x", "-42"):
        monkeypatch.setenv("HERMES_KANBAN_RUN_ID", run_id)
        assert pre(ctx) is None
        assert post(ctx, FAILED) is None
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists() and comments(ctx) == [] and notified() == []


@pytest.mark.parametrize("tool, state", [("kanban_request_review", True), ("kanban_request_review", False),
                                          ("kanban_request_changes", True)])
def test_a_card_whose_run_ended_changes_nothing_and_leaves_no_file(ctx, board, tool, state):
    board.end_run()
    ctx.settings = {} if tool == "kanban_request_changes" else ctx.settings
    if state:
        write_state()
        board.set_override("t_1", *REVIEW)
    assert pre(ctx, tool=tool) is None
    assert post(ctx, FAILED, tool=tool) is None
    assert board.override() == (REVIEW if state else SONNET)
    assert board.events() == [] and comments(ctx) == []
    assert (json.loads(state_file().read_text()) == STATE) if state else not state_file().exists()


def racing(board, monkeypatch):
    """The run ends after the hook decided to act and before its transaction begins."""
    kanban_db = importlib.import_module("hermes_cli.kanban_db")
    original = kanban_db.write_txn

    def ends_the_run_first(conn, **kwargs):
        board.end_run()
        return original(conn, **kwargs)
    monkeypatch.setattr(kanban_db, "write_txn", ends_the_run_first)


def test_a_run_that_ends_before_the_write_changes_nothing_and_leaves_no_file(ctx, board, monkeypatch):
    racing(board, monkeypatch)
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists() and comments(ctx) == [] and notified() == []


def test_a_run_that_ends_before_the_return_writes_nothing(ctx, board, monkeypatch):
    ctx.settings = {}
    board.set_override("t_1", *REVIEW)
    write_state()
    racing(board, monkeypatch)
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == REVIEW and board.events() == []


def test_a_run_that_ends_before_the_undo_does_not_undo(ctx, board, monkeypatch):
    write_state()
    pre(ctx)
    racing(board, monkeypatch)
    post(ctx, FAILED)
    assert board.override() == REVIEW
    assert writes(board) == ["model_override_set"] and comments(ctx) == []


def test_a_refused_switch_arms_no_undo_and_leaves_the_override_alone(ctx, board):
    write_state({**STATE, "review": {"model": "", "provider": "openai-codex"}})
    board.set_override("t_1", *OTHER)
    assert pre(ctx) is None
    assert len(comments(ctx)) == 1
    post(ctx, FAILED)
    assert board.override() == OTHER and board.events() == []
    assert len(comments(ctx)) == 1


def test_a_switch_that_was_not_needed_arms_no_undo(ctx, board):
    write_state()
    board.set_override("t_1", *REVIEW)
    pre(ctx)
    post(ctx, FAILED)
    assert board.override() == REVIEW and board.events() == []


def test_a_handoff_twice_in_the_same_run_gives_the_same_result(ctx, board):
    pre(ctx)
    first = state_file().read_bytes()
    pre(ctx)
    assert board.override() == REVIEW
    assert state_file().read_bytes() == first
    assert writes(board) == ["model_override_set"]


def test_a_write_that_fails_halfway_rolls_back_and_posts_one_comment(ctx, board, monkeypatch):
    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(importlib.import_module("hermes_cli.kanban_db"), "_append_event", broken)
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists()
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert notified() == []


def test_a_state_file_that_cannot_be_written_rolls_the_write_back(ctx, board):
    cards = stage_model.state_dir()
    cards.parent.mkdir(parents=True)
    cards.write_text("in the way")
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert [body[:55] for body in comments(ctx)] == [
        "conveyor could not save the implementer's model, so it "]


def test_a_failing_comment_tool_stays_silent(ctx, board):
    ctx.comment_fails = True
    board.set_status("t_1", "archived")
    assert pre(ctx) is None
    assert board.override() == SONNET


def test_a_hook_that_cannot_load_the_kanban_layer_changes_nothing_and_posts_one_comment(ctx, board, monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "hermes_cli", None)
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: the Kanban layer could not be loaded"]


def test_a_kanban_layer_without_the_function_the_hook_needs_changes_nothing_and_posts_one_comment(ctx, board, monkeypatch):
    monkeypatch.delattr(importlib.import_module("hermes_cli.kanban_db"), "_validate_model_override")
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert len(comments(ctx)) == 1


def test_a_board_that_cannot_be_opened_posts_one_comment(ctx, board, caplog):
    board.path.unlink()
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: the board could not be opened"]
    assert not state_file().exists()


@pytest.mark.parametrize("name", ["ghost", "a.b"])
def test_a_board_that_does_not_exist_or_has_an_invalid_slug_posts_one_comment(ctx, board, monkeypatch, name):
    monkeypatch.delenv("HERMES_KANBAN_DB")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", name)
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]


def test_a_return_to_a_board_that_cannot_be_opened_posts_one_comment_about_the_restore(ctx, board):
    ctx.settings = {}
    write_state()
    board.path.unlink()
    assert pre(ctx, tool="kanban_request_changes") is None
    assert [body[:len(RESTORE_FAILED)] for body in comments(ctx)] == [RESTORE_FAILED]


def test_an_undo_on_a_board_that_cannot_be_opened_posts_one_comment(ctx, board):
    write_state()
    pre(ctx)
    board.path.unlink()
    assert post(ctx, FAILED) is None
    assert [body[:len(RESTORE_FAILED)] for body in comments(ctx)] == [RESTORE_FAILED]


def test_a_card_that_is_not_on_the_board_posts_one_comment(ctx, board, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_9")
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert len(comments(ctx)) == 1


@pytest.mark.parametrize("how", ["status_only", "as_hermes_archives_a_running_card"])
def test_an_archived_card_is_not_written_and_posts_one_comment(ctx, board, caplog, how):
    if how == "status_only":
        board.set_status("t_1", "archived")
    else:
        board.archive()
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists()
    assert len(comments(ctx)) == 1
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: the card is archived"]


def test_a_card_archived_by_hermes_while_the_tool_runs_is_not_undone_and_posts_one_comment(ctx, board):
    write_state()
    pre(ctx)
    board.archive()
    post(ctx, FAILED)
    assert board.override() == REVIEW
    assert [body[:len(RESTORE_FAILED)] for body in comments(ctx)] == [RESTORE_FAILED]


def test_a_card_whose_run_ended_without_an_archive_stays_silent(ctx, board):
    board.end_run()
    assert pre(ctx) is None
    assert comments(ctx) == []


def test_a_model_the_kanban_layer_rejects_is_not_written_and_posts_one_comment(ctx, board, caplog):
    write_state({**STATE, "review": {"model": "", "provider": "openai-codex"}})
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: a provider without a model is not an override"]
    assert len(comments(ctx)) == 1


def test_a_fence_marker_in_the_hooks_own_process_stops_the_write_and_says_so(ctx, board, monkeypatch, caplog):
    monkeypatch.setenv("HERMES_DELEGATED_CHILD_CONTEXT", "1")
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists()
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: the board refuses writes from this process"]


def test_a_locked_board_is_given_up_on_at_the_busy_timeout(ctx, board, monkeypatch):
    monkeypatch.setattr(stage_model, "BUSY_TIMEOUT_MS", 150)
    holder = sqlite3.connect(board.path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        started = time.monotonic()
        assert pre(ctx) is None
        assert time.monotonic() - started < 5
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert board.override() == SONNET and board.events() == []
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]


def locked_at_open(board, seconds):
    """Hold the whole database, so that the stand-in `connect` waits at its read of the journal mode."""
    holder = sqlite3.connect(board.path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN EXCLUSIVE")

    def release():
        time.sleep(seconds)
        holder.execute("ROLLBACK")
        holder.close()
    thread = threading.Thread(target=release)
    thread.start()
    return thread


def test_a_board_that_is_locked_when_it_is_opened_is_given_up_on_at_the_time_limit_and_written_nothing_later(
        ctx, board, monkeypatch, caplog):
    monkeypatch.setenv("HERMES_KANBAN_BUSY_TIMEOUT_MS", "20000")
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.3)
    release = locked_at_open(board, 1.0)
    try:
        started = time.monotonic()
        with caplog.at_level("WARNING", logger="conveyor"):
            assert pre(ctx) is None
        assert time.monotonic() - started < 0.9
    finally:
        release.join()
    deadline = time.monotonic() + 10
    while any(t.name == "conveyor-board" and t.is_alive() for t in threading.enumerate()) \
            and time.monotonic() < deadline:
        time.sleep(0.02)
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists() and list(stage_model.state_dir().glob("*")) == []
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: the board did not answer in time"]
    assert notified() == []


def test_an_undo_on_a_board_that_is_locked_when_it_is_opened_gives_up_and_posts_one_comment(ctx, board, monkeypatch):
    write_state()
    pre(ctx)
    monkeypatch.setenv("HERMES_KANBAN_BUSY_TIMEOUT_MS", "20000")
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.3)
    release = locked_at_open(board, 1.0)
    try:
        assert post(ctx, FAILED) is None
    finally:
        release.join()
    assert [body[:len(RESTORE_FAILED)] for body in comments(ctx)] == [RESTORE_FAILED]


def slow_event(monkeypatch, seconds):
    kanban_db = importlib.import_module("hermes_cli.kanban_db")
    original = kanban_db._append_event

    def slow(*args, **kwargs):
        time.sleep(seconds)
        return original(*args, **kwargs)
    monkeypatch.setattr(kanban_db, "_append_event", slow)


def settle():
    deadline = time.monotonic() + 10
    while any(t.name in ("conveyor-board", "conveyor-comment") and t.is_alive() for t in threading.enumerate()) \
            and time.monotonic() < deadline:
        time.sleep(0.02)


def slow_commit(monkeypatch, seconds):
    """`write_txn` that takes `seconds` between the end of the work in the transaction and its COMMIT."""
    kanban_db = importlib.import_module("hermes_cli.kanban_db")
    original = kanban_db.write_txn

    @contextlib.contextmanager
    def txn(conn, **kwargs):
        with original(conn, **kwargs):
            yield conn
            time.sleep(seconds)
    monkeypatch.setattr(kanban_db, "write_txn", txn)
    return lambda: monkeypatch.setattr(kanban_db, "write_txn", original)


@pytest.mark.parametrize("tool, setup", [("kanban_request_review", "review"), ("kanban_request_changes", "return")])
def test_a_write_that_has_not_reached_its_commit_when_the_time_is_up_writes_nothing_after_the_tool_call_failed(
        ctx, board, monkeypatch, tool, setup):
    if setup == "return":
        write_state()
        board.set_override("t_1", *REVIEW)
    before = board.override()
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.2)
    slow_event(monkeypatch, 0.8)  # the UPDATE ran, the event is not written yet: the thread holds the write lock
    state_before = state_file().read_bytes() if state_file().exists() else None
    assert pre(ctx, tool) is None
    assert post(ctx, FAILED, tool) is None  # the tool failed while the write was still in its transaction
    settle()  # the database answers: the late write meets its gate and is rolled back
    assert board.override() == before and board.events() == []
    assert (state_file().read_bytes() if state_file().exists() else None) == state_before
    assert [p.name for p in stage_model.state_dir().glob("*")] == ([state_file().name] if state_before else [])
    assert notified() == []
    want = SWITCH_FAILED if setup == "review" else RESTORE_FAILED
    assert [body[:len(want)] for body in comments(ctx)] == [want]


def test_a_write_that_is_already_committing_when_the_time_is_up_is_waited_for_and_stays_whole(ctx, board, monkeypatch):
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.2)
    slow_commit(monkeypatch, 0.6)
    assert pre(ctx) is None
    assert board.override() == REVIEW and len(board.events()) == 1
    assert json.loads(state_file().read_text()) == STATE
    assert comments(ctx) == []


def test_a_commit_that_outlasts_the_grace_posts_one_comment_and_the_failed_tool_call_puts_the_override_back(
        ctx, board, monkeypatch):
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.1)
    monkeypatch.setattr(stage_model, "BOARD_GRACE_SECONDS", 0.1)
    fast_again = slow_commit(monkeypatch, 0.8)
    assert pre(ctx) is None
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    settle()  # the commit went through after the hook gave up: the card carries the review model
    fast_again()
    assert board.override() == REVIEW and json.loads(state_file().read_text()) == STATE
    assert post(ctx, FAILED) is None  # the undo is armed with what the card carried before
    assert board.override() == SONNET
    assert [kind for kind, _ in board.events()] == ["model_override_set", "model_override_set"]
    assert len(comments(ctx)) == 1


def test_a_commit_that_outlasts_the_grace_and_a_tool_call_that_succeeded_leave_the_card_on_the_review_model(
        ctx, board, monkeypatch):
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.1)
    monkeypatch.setattr(stage_model, "BOARD_GRACE_SECONDS", 0.1)
    slow_commit(monkeypatch, 0.5)
    pre(ctx)
    settle()
    assert post(ctx, OK) is None
    assert board.override() == REVIEW and len(board.events()) == 1


def locking_comment(ctx, board):
    """A `kanban_comment` that needs the board's write lock, as the real one does."""
    def dispatch(name, args):
        assert name == "kanban_comment"
        conn = sqlite3.connect(board.path, isolation_level=None, timeout=30)
        try:
            conn.execute("INSERT INTO task_events (task_id, kind, created_at) VALUES (?, 'commented', 0)",
                         (args["task_id"],))
        finally:
            conn.close()
        ctx.dispatched.append((name, args))
        return "{}"
    ctx.dispatch_tool = dispatch


def posted(board):
    return [kind for kind, _ in board.events() if kind == "commented"]


def test_a_comment_that_waits_for_a_locked_board_does_not_hold_the_hook_and_still_lands_once(
        ctx, board, monkeypatch, caplog):
    locking_comment(ctx, board)
    monkeypatch.setenv("HERMES_KANBAN_BUSY_TIMEOUT_MS", "20000")
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.2)
    monkeypatch.setattr(stage_model, "COMMENT_SECONDS", 0.2)
    release = locked_at_open(board, 2.0)
    try:
        started = time.monotonic()
        with caplog.at_level("WARNING", logger="conveyor"):
            assert pre(ctx) is None
        assert time.monotonic() - started < 0.9  # BOARD_SECONDS + COMMENT_SECONDS, not the 2 s of the lock
        assert comments(ctx) == []
    finally:
        release.join()
    settle()
    assert board.override() == SONNET and not state_file().exists()
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert posted(board) == ["commented"]
    messages = [r.getMessage() for r in caplog.records]
    assert "conveyor: the comment about the failure is still waiting for the board" in messages


def test_a_comment_that_fits_in_the_time_is_posted_before_the_hook_returns(ctx, board):
    board.set_status("t_1", "archived")
    pre(ctx)
    assert len(comments(ctx)) == 1


def test_a_comment_that_raises_is_logged_without_its_text_and_does_not_escape(ctx, board, caplog):
    ctx.comment_fails = True
    board.set_status("t_1", "archived")
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert "conveyor: the comment about the failure could not be posted" in [r.getMessage() for r in caplog.records]
    assert "no comment" not in " ".join(r.getMessage() for r in caplog.records)


def test_a_kanban_object_that_raises_does_not_escape(ctx, board, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("x")
    monkeypatch.setattr(stage_model.HermesKanban, "switch", broken)
    assert pre(ctx) is None
    assert post(ctx, FAILED) is None
    assert len(comments(ctx)) == 1


def test_a_failed_change_is_logged_with_its_category_and_no_id_or_model(ctx, board, caplog):
    board.set_status("t_1", "archived")
    with caplog.at_level("WARNING", logger="conveyor"):
        pre(ctx)
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "t_1" not in text and "gpt-x" not in text and "sonnet" not in text


@pytest.mark.parametrize("tool", ["kanban_request_review", "kanban_request_changes", "kanban_complete"])
def test_a_delegate_task_child_takes_no_part(ctx, board, tool):
    ctx.delegated = True
    write_state()
    ctx.settings = {} if tool == "kanban_request_changes" else ctx.settings
    assert pre(ctx, tool=tool, args={"summary": "s"}) is None
    assert post(ctx, FAILED, tool=tool) is None
    assert board.override() == SONNET and board.events() == []
    assert ctx.dispatched == []
    assert json.loads(state_file().read_text()) == STATE


def test_a_context_that_cannot_say_whether_it_is_a_delegate_child_counts_as_one(ctx, board):
    def broken():
        raise RuntimeError("no session")
    ctx.in_delegated_child = broken
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []


def test_a_context_without_in_delegated_child_still_switches(ctx, board):
    ctx.in_delegated_child = None
    pre(ctx)
    assert board.override() == REVIEW


@pytest.mark.parametrize("setup", ["outside_worker", "other_card", "unrelated_tool"])
def test_no_model_change(ctx, board, setup):
    tool, args = "kanban_request_review", {}
    if setup == "outside_worker":
        ctx.source = "cli"
    elif setup == "other_card":
        args = {"task_id": "t_2"}
    else:
        tool = "kanban_complete"
    pre(ctx, tool=tool, args=args)
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists()


def test_review_call_naming_the_own_card_is_handled(ctx, board):
    pre(ctx, args={"task_id": "t_1"})
    assert board.override() == REVIEW


@pytest.mark.parametrize("name", ["../x", "", "a b"])
def test_an_unusable_board_name_changes_nothing_and_posts_one_comment(ctx, board, monkeypatch, name):
    monkeypatch.setenv("HERMES_KANBAN_BOARD", name)
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    assert list(stage_model.state_dir().glob("*")) == []


def test_a_return_with_an_unusable_board_name_posts_nothing(ctx, board, monkeypatch):
    ctx.settings = {}
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "../x")
    assert pre(ctx, tool="kanban_request_changes") is None
    assert post(ctx, FAILED, tool="kanban_request_changes") is None
    assert board.events() == [] and ctx.dispatched == []


def test_unsafe_card_id_never_reaches_a_path(ctx, board, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "../x")
    pre(ctx)
    assert board.events() == []
    assert list(stage_model.state_dir().glob("*")) == []


def test_completion_deletes_the_state_and_leaves_the_board_alone(ctx, board):
    write_state()
    assert ctx.hooks["kanban_task_completed"](task_id="t_1", board="shop", summary="ok") is None
    assert not state_file().exists()
    assert board.override() == SONNET and board.events() == []


def test_completion_without_state_is_quiet(ctx):
    assert ctx.hooks["kanban_task_completed"](task_id="t_1", board="shop") is None


def test_empty_review_model_clears_model_and_provider_and_records_the_pinned_override(ctx, board):
    ctx.settings = {"review_model": "", "review_provider": "openai-codex"}
    assert pre(ctx) is None
    assert board.override() == NONE
    assert json.loads(state_file().read_text()) == {
        "implementer": {"model": "sonnet", "provider": "anthropic"}, "review": {"model": "", "provider": ""}}


def test_return_after_a_cleared_review_restores_the_pinned_override(ctx, board):
    ctx.settings = {}
    board.set_override("t_1", None, None)
    write_state({**STATE, "review": {"model": "", "provider": ""}})
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == SONNET


def test_second_review_with_empty_review_model_clears_again_without_storing_the_override(ctx, board):
    ctx.settings = {}
    write_state({**STATE, "review": {"model": "", "provider": ""}})
    pre(ctx)
    assert board.override() == NONE
    assert json.loads(state_file().read_text())["implementer"]["model"] == "sonnet"


def test_empty_review_model_and_unpinned_card_writes_nothing_and_stores_no_state(ctx, board):
    ctx.settings = {}
    board.set_override("t_1", None, None)
    assert pre(ctx) is None
    assert board.override() == NONE and board.events() == []
    assert not state_file().exists() and comments(ctx) == [] and notified() == []


def test_failed_review_after_a_cleared_override_puts_the_pinned_one_back(ctx, board):
    ctx.settings = {}
    pre(ctx)
    assert board.override() == NONE
    post(ctx, FAILED)
    assert board.override() == SONNET


def test_review_model_set_still_moves_a_pinned_card_to_it(ctx, board):
    pre(ctx)
    assert board.override() == REVIEW


def test_decide_before_names_the_actions():
    on = Settings("gpt-x", "openai-codex")
    state = State(Override("a", "b"), Override("c", ""))
    call = lambda **kw: stage_model.decide_before(**{
        "tool_name": "kanban_request_review", "args": {}, "settings": on, "own_task": "t_1",
        "session_source": "kanban", "state": None, **kw})
    assert call() == Decision(Action.SWITCH, Override("gpt-x", "openai-codex"), record=True)
    assert call(state=state) == Decision(Action.SWITCH, Override("c", ""))
    assert call(tool_name="kanban_request_changes", state=state, settings=Settings()) == Decision(
        Action.RESTORE, Override("a", "b"))
    assert call(settings=Settings()) == Decision(Action.SWITCH, Override(), record=True)


def test_decide_after_undoes_only_a_failure():
    state = State(Override("a", "b"), Override("c", ""))
    call = lambda **kw: stage_model.decide_after(**{
        "tool_name": "kanban_request_review", "args": {}, "result": FAILED, "settings": Settings("c"),
        "own_task": "t_1", "session_source": "kanban", "state": state, **kw})
    assert call() == Decision(Action.RESTORE, Override("a", "b"))
    assert call(tool_name="kanban_request_changes", settings=Settings()) == Decision(Action.SWITCH, Override("c", ""))
    assert call(settings=Settings()) == Decision(Action.RESTORE, Override("a", "b"))
    assert call(result=OK) == Decision(Action.NOTHING)


def test_state_dir_sits_under_the_hermes_home(tmp_path):
    assert stage_model.state_dir(tmp_path) == tmp_path / "plugin-data" / "conveyor" / "cards"


def test_the_kanban_layer_reads_a_card_with_its_runs_and_whether_the_run_is_the_active_one(board):
    board.add_task("t_7", model="m", provider="p", runs=[
        {"id": 5, "profile": "impl", "outcome": "review_requested", "ended_at": 1, "summary": "s",
         "metadata": {"head_sha": "abc"}}, {"id": 6, "profile": "qa", "ended_at": None}], current_run=6)
    kanban = stage_model.HermesKanban()
    card = kanban.read("shop", "t_7", "6")
    assert (card.live, card.override) == (True, Override("m", "p"))
    assert [(run.id, run.profile, run.outcome, run.summary, dict(run.metadata)) for run in card.runs] == [
        (5, "impl", "review_requested", "s", {"head_sha": "abc"}), (6, "qa", "", "", {})]
    assert kanban.read("shop", "t_7", "5").live is False
    assert kanban.read("shop", "t_7", "").live is False


def test_the_kanban_layer_refuses_to_read_a_card_that_is_not_there(board):
    with pytest.raises(stage_model.BoardError, match="the card was not found"):
        stage_model.HermesKanban().read("shop", "t_9", "1")


def broken_commit(monkeypatch, *, committed):
    """`write_txn` whose COMMIT fails: rolled back, or (`committed`) raised only after it went through."""
    kanban_db = importlib.import_module("hermes_cli.kanban_db")

    @contextlib.contextmanager
    def txn(conn, **kwargs):
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except Exception:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT" if committed else "ROLLBACK")
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(kanban_db, "write_txn", txn)
    return kanban_db.write_txn


def test_a_commit_that_fails_leaves_the_card_and_no_file_and_a_later_handoff_stores_the_right_override(
        ctx, board, monkeypatch):
    before = importlib.import_module("hermes_cli.kanban_db").write_txn
    broken_commit(monkeypatch, committed=False)
    assert pre(ctx) is None
    assert board.override() == SONNET and board.events() == []
    assert list(stage_model.state_dir().glob("*")) == [] and notified() == []
    assert [body[:len(SWITCH_FAILED)] for body in comments(ctx)] == [SWITCH_FAILED]
    monkeypatch.setattr(importlib.import_module("hermes_cli.kanban_db"), "write_txn", before)
    board.set_override("t_1", *OTHER)
    pre(ctx)
    assert board.override() == REVIEW
    assert json.loads(state_file().read_text())["implementer"] == {"model": "other-model", "provider": "other-provider"}


def test_a_commit_that_fails_leaves_an_earlier_state_file_as_it_was(ctx, board, monkeypatch):
    write_state()
    first = state_file().read_bytes()
    board.set_override("t_1", *OTHER)
    broken_commit(monkeypatch, committed=False)
    pre(ctx)
    assert board.override() == OTHER and state_file().read_bytes() == first
    assert list(stage_model.state_dir().glob("*")) == [state_file()]


def test_a_failure_after_the_commit_went_through_keeps_the_card_and_publishes_its_file(ctx, board, monkeypatch):
    broken_commit(monkeypatch, committed=True)
    assert pre(ctx) is None
    assert board.override() == REVIEW and len(board.events()) == 1
    assert json.loads(state_file().read_text()) == STATE
    assert list(stage_model.state_dir().glob("*")) == [state_file()]
    assert comments(ctx) == [] and notified() == [("t_1", ("model_override", "provider_override"))]


def test_a_state_file_that_cannot_be_put_in_place_puts_the_card_back_and_posts_one_comment(ctx, board, monkeypatch):
    def refuse(source, destination):
        raise PermissionError("no")
    monkeypatch.setattr(stage_model.os, "replace", refuse)
    assert pre(ctx) is None
    assert board.override() == SONNET
    assert [kind for kind, _ in board.events()] == ["model_override_set", "model_override_set"]
    assert list(stage_model.state_dir().glob("*")) == []
    assert [body[:55] for body in comments(ctx)] == ["conveyor could not save the implementer's model, so it "]


def test_a_state_file_that_cannot_be_put_in_place_and_a_card_that_cannot_be_put_back_say_so(ctx, board, monkeypatch):
    def refuse(source, destination):
        raise PermissionError("no")
    monkeypatch.setattr(stage_model.os, "replace", refuse)
    original = stage_model.HermesKanban._write
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) > 1:
            raise sqlite3.OperationalError("disk I/O error")
        return original(*args, **kwargs)
    monkeypatch.setattr(stage_model.HermesKanban, "_write", staticmethod(second_fails))
    assert pre(ctx) is None
    assert len(comments(ctx)) == 1 and comments(ctx)[0].startswith(SWITCH_FAILED[:-1])
    assert list(stage_model.state_dir().glob("*")) == []


def test_the_undo_puts_back_what_the_card_carried_right_before_not_what_the_file_remembers(ctx, board):
    write_state()
    board.set_override("t_1", *OTHER)
    pre(ctx)
    assert board.override() == REVIEW
    post(ctx, FAILED)
    assert board.override() == OTHER
    assert json.loads(state_file().read_text()) == STATE


def test_the_undo_of_a_return_puts_back_what_the_card_carried_right_before(ctx, board):
    ctx.settings = {}
    write_state()
    board.set_override("t_1", *OTHER)
    pre(ctx, tool="kanban_request_changes")
    assert board.override() == SONNET
    post(ctx, FAILED, tool="kanban_request_changes")
    assert board.override() == OTHER


def test_the_undo_of_a_return_whose_tool_call_succeeded_changes_nothing(ctx, board):
    ctx.settings = {}
    write_state()
    board.set_override("t_1", *OTHER)
    pre(ctx, tool="kanban_request_changes")
    assert post(ctx, OK, tool="kanban_request_changes") is None
    assert board.override() == SONNET


def test_the_undo_is_armed_by_the_change_that_was_written_and_by_no_other(ctx, board):
    write_state()
    board.set_override("t_1", *OTHER)
    pre(ctx)
    post(ctx, FAILED)
    assert board.override() == OTHER
    events = len(board.events())
    post(ctx, FAILED)
    assert board.override() == OTHER and len(board.events()) == events


def test_a_handoff_twice_in_the_same_run_leaves_no_temporary_file(ctx, board):
    pre(ctx)
    pre(ctx)
    assert list(stage_model.state_dir().glob("*")) == [state_file()]
