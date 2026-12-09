"""The model hooks against a worker whose terminal tool is fenced, with a real `hermes` command on PATH.

A worker's terminal tool runs its commands with `HERMES_DELEGATED_CHILD_CONTEXT` in the environment, and Hermes
refuses every Kanban write from them. The stand-in `hermes` (tests/fake_hermes.py) refuses the same way. The hooks run
in the worker's own process, which has no marker, so they must reach the board without the terminal tool.
"""

import json

import pytest

from conftest import fake_hermes
from conveyor import stage_model

OK = json.dumps({"ok": True, "task_id": "t_1", "status": "review"})
FAILED = json.dumps({"error": "could not request review for t_1"})
SONNET = ("sonnet", "anthropic")
REVIEW = ("gpt-x", "openai-codex")
NONE = (None, None)
STATE = {"implementer": {"model": "sonnet", "provider": "anthropic"},
         "review": {"model": "gpt-x", "provider": "openai-codex"}}


class FakeContext:
    """A worker's plugin context. Its `terminal` tool is the fenced one, and every call to it is recorded."""

    def __init__(self, hermes, settings=None):
        self.settings = {"review_model": "gpt-x", "review_provider": "openai-codex"} if settings is None else settings
        self.profile_name, self.hermes = "impl", hermes
        self.hooks, self.dispatched, self.terminal_calls, self.delegated = {}, [], [], False

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return "kanban"

    def in_delegated_child(self):
        return self.delegated

    def dispatch_tool(self, name, args):
        if name == "terminal":
            self.terminal_calls.append(args["command"])
            return self.hermes.fence_terminal(args)
        self.dispatched.append((name, args))
        return "{}"


@pytest.fixture
def ctx(plugin, hermes, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "42")
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])
    hermes.board.add_task("t_1", model="sonnet", provider="anthropic")
    context = FakeContext(hermes)
    plugin.register(context)
    return context


def state_file():
    return stage_model.state_dir() / "shop--t_1.json"


def pre(ctx, tool="kanban_request_review"):
    return ctx.hooks["pre_tool_call"](tool_name=tool, args={})


def post(ctx, result, tool="kanban_request_review"):
    return ctx.hooks["post_tool_call"](tool_name=tool, args={}, result=result)


def comments(ctx):
    return [args["body"] for name, args in ctx.dispatched if name == "kanban_comment"]


def test_the_fenced_terminal_refuses_a_write_and_serves_a_read(ctx, hermes):
    refused = json.loads(hermes.fence_terminal({"command": "hermes kanban --board shop set-model t_1 gpt-x"}))
    assert (refused["exit_code"], refused["output"].strip()) == (1, fake_hermes.REFUSAL)
    assert hermes.board.override() == SONNET
    shown = json.loads(hermes.fence_terminal({"command": "hermes kanban --board shop show t_1 --json"}))
    assert shown["exit_code"] == 0 and json.loads(shown["output"])["task"]["id"] == "t_1"


def test_with_the_terminal_fenced_the_handoff_switches_the_model_and_a_return_restores_it(ctx, hermes):
    assert pre(ctx) is None
    assert hermes.board.override() == REVIEW
    assert json.loads(state_file().read_text()) == STATE
    post(ctx, OK)
    ctx.settings = {}
    assert pre(ctx, "kanban_request_changes") is None
    assert hermes.board.override() == SONNET
    assert comments(ctx) == []
    assert ctx.terminal_calls == []


def test_with_the_terminal_fenced_an_empty_review_model_clears_model_and_provider(ctx, hermes):
    ctx.settings = {"review_model": ""}
    pre(ctx)
    assert hermes.board.override() == NONE
    assert comments(ctx) == []
    ctx.settings = {}
    pre(ctx, "kanban_request_changes")
    assert hermes.board.override() == SONNET


def test_with_the_terminal_fenced_a_failed_handoff_puts_the_override_back(ctx, hermes):
    pre(ctx)
    assert hermes.board.override() == REVIEW
    post(ctx, FAILED)
    assert hermes.board.override() == SONNET
    assert comments(ctx) == []


def test_with_the_terminal_fenced_a_failed_return_puts_the_review_override_back(ctx, hermes):
    ctx.settings = {}
    hermes.board.set_override("t_1", "gpt-x", "openai-codex")
    state_file().parent.mkdir(parents=True)
    state_file().write_text(json.dumps(STATE))
    pre(ctx, "kanban_request_changes")
    assert hermes.board.override() == SONNET
    post(ctx, FAILED, "kanban_request_changes")
    assert hermes.board.override() == REVIEW
    assert comments(ctx) == []


@pytest.mark.parametrize("run_id", ["41", "99", ""])
def test_with_the_terminal_fenced_a_stale_run_changes_nothing(ctx, hermes, monkeypatch, run_id):
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", run_id)
    pre(ctx)
    assert hermes.board.override() == SONNET
    assert not state_file().exists()
    assert comments(ctx) == []
    assert all("set-model" not in call for call in hermes.calls)


def test_a_card_whose_run_ended_changes_nothing(ctx, hermes):
    hermes.board.end_run()
    pre(ctx)
    assert hermes.board.override() == SONNET
    assert comments(ctx) == []


def test_a_handoff_twice_in_the_same_run_gives_the_same_result(ctx, hermes):
    pre(ctx)
    first = state_file().read_bytes()
    pre(ctx)
    assert hermes.board.override() == REVIEW
    assert state_file().read_bytes() == first


def test_a_refused_set_model_lets_the_call_through_and_posts_one_comment(ctx, hermes, monkeypatch):
    monkeypatch.setenv("FAKE_HERMES_FAIL", "set-model")
    assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert [body[:40] for body in comments(ctx)] == ["conveyor could not switch the card to th"]


def test_a_set_model_that_reports_success_without_writing_posts_one_comment(ctx, hermes, monkeypatch):
    monkeypatch.setenv("FAKE_HERMES_NOOP", "1")
    assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert [body[:40] for body in comments(ctx)] == ["conveyor could not switch the card to th"]


def test_an_archived_card_is_not_written_and_posts_one_comment(ctx, hermes):
    hermes.board.set_status("t_1", "archived")
    assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert len(comments(ctx)) == 1


def test_a_provider_without_a_model_is_not_written_and_posts_one_comment(ctx, hermes):
    state_file().parent.mkdir(parents=True)
    state_file().write_text(json.dumps({**STATE, "review": {"model": "", "provider": "openai-codex"}}))
    assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert len(comments(ctx)) == 1


def test_a_card_that_is_not_on_the_board_posts_one_comment(ctx, hermes, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_9")
    assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert len(comments(ctx)) == 1


def test_a_missing_hermes_command_lets_the_call_through_and_posts_one_comment(ctx, hermes, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert len(comments(ctx)) == 1


def test_a_delegate_task_child_never_reaches_the_board(ctx, hermes):
    ctx.delegated = True
    assert pre(ctx) is None
    post(ctx, FAILED)
    assert hermes.calls == []
    assert hermes.board.override() == SONNET


def test_a_fence_marker_in_the_hooks_own_process_stops_the_write_and_says_so(ctx, hermes, monkeypatch, caplog):
    monkeypatch.setenv(fake_hermes.MARKER, "1")
    with caplog.at_level("WARNING", logger="conveyor"):
        assert pre(ctx) is None
    assert hermes.board.override() == SONNET
    assert [body[:40] for body in comments(ctx)] == ["conveyor could not switch the card to th"]
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: could not switch the card to the review model: set-model failed"]
