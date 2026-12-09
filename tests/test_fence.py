"""The model hooks of a worker whose terminal tool is fenced.

Hermes runs the commands of a worker's terminal tool with `HERMES_DELEGATED_CHILD_CONTEXT` in their environment
and refuses every Kanban write they make, `hermes kanban set-model` included. The `terminal` tool of the context
below refuses such a command the same way and serves a read, `show --json`, from the board with the card as it is,
its active run included, so a hook that did go through the terminal would get as far as its write and be refused
there. The hooks run in the worker's own process, which has no marker, so they reach the board through the Kanban
layer, and these tests read the board's database to see what they wrote.
"""

import json
import re

import pytest

from conveyor import stage_model

REFUSAL = "kanban: delegate_task child contexts cannot mutate Kanban tasks or boards"
OK = json.dumps({"ok": True, "task_id": "t_1", "status": "review"})
FAILED = json.dumps({"error": "could not request review for t_1"})
SONNET = ("sonnet", "anthropic")
REVIEW = ("gpt-x", "openai-codex")
NONE = (None, None)
STATE = {"implementer": {"model": "sonnet", "provider": "anthropic"},
         "review": {"model": "gpt-x", "provider": "openai-codex"}}
KANBAN_WRITE = re.compile(r"\bhermes\s+kanban\b.*\b(set-model|comment|complete|block|create|assign|link|archive)\b")


class FakeContext:
    """A worker's plugin context. Its `terminal` tool is the fenced one, and every call to it is recorded."""

    def __init__(self, board, settings=None):
        self.board = board
        self.settings = {"review_model": "gpt-x", "review_provider": "openai-codex"} if settings is None else settings
        self.profile_name = "impl"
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
            refused = bool(KANBAN_WRITE.search(args["command"]))
            shown = json.dumps(self.board.show()) if not refused and " show " in args["command"] else ""
            return json.dumps({"output": REFUSAL if refused else shown, "exit_code": 1 if refused else 0,
                               "error": None})
        self.dispatched.append((name, args))
        return "{}"


@pytest.fixture
def ctx(plugin, board, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "42")
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])
    board.add_task("t_1", model="sonnet", provider="anthropic")
    context = FakeContext(board)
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


def test_the_fenced_terminal_refuses_a_kanban_write_and_serves_a_read(ctx, board):
    refused = json.loads(ctx.dispatch_tool("terminal", {"command": "hermes kanban --board shop set-model t_1 gpt-x"}))
    assert (refused["exit_code"], refused["output"]) == (1, REFUSAL)
    assert board.override() == SONNET
    served = json.loads(ctx.dispatch_tool("terminal", {"command": "hermes kanban --board shop show t_1 --json"}))
    assert served["exit_code"] == 0
    shown = json.loads(served["output"])
    assert shown["task"]["model_override"] == "sonnet" and [run["id"] for run in shown["runs"]] == [41, 42]


def test_with_the_terminal_fenced_the_handoff_switches_the_model_and_a_return_restores_it(ctx, board):
    assert pre(ctx) is None
    assert board.override() == REVIEW
    assert json.loads(state_file().read_text()) == STATE
    post(ctx, OK)
    ctx.settings = {}
    assert pre(ctx, "kanban_request_changes") is None
    assert board.override() == SONNET
    assert comments(ctx) == []
    assert ctx.terminal_calls == []


def test_with_the_terminal_fenced_an_empty_review_model_clears_model_and_provider(ctx, board):
    ctx.settings = {"review_model": ""}
    pre(ctx)
    assert board.override() == NONE
    assert comments(ctx) == []
    ctx.settings = {}
    pre(ctx, "kanban_request_changes")
    assert board.override() == SONNET
    assert ctx.terminal_calls == []


def test_with_the_terminal_fenced_a_failed_handoff_puts_the_override_back(ctx, board):
    pre(ctx)
    assert board.override() == REVIEW
    post(ctx, FAILED)
    assert board.override() == SONNET
    assert comments(ctx) == [] and ctx.terminal_calls == []


def test_with_the_terminal_fenced_a_failed_return_puts_the_review_override_back(ctx, board):
    ctx.settings = {}
    board.set_override("t_1", *REVIEW)
    state_file().parent.mkdir(parents=True)
    state_file().write_text(json.dumps(STATE))
    pre(ctx, "kanban_request_changes")
    assert board.override() == SONNET
    post(ctx, FAILED, "kanban_request_changes")
    assert board.override() == REVIEW
    assert comments(ctx) == [] and ctx.terminal_calls == []


@pytest.mark.parametrize("run_id", ["41", "99", ""])
def test_with_the_terminal_fenced_a_stale_run_changes_nothing(ctx, board, monkeypatch, run_id):
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", run_id)
    pre(ctx)
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists() and comments(ctx) == [] and ctx.terminal_calls == []


def test_with_the_terminal_fenced_a_card_without_an_active_run_changes_nothing(ctx, board):
    board.end_run()
    pre(ctx)
    assert board.override() == SONNET and board.events() == []
    assert not state_file().exists() and comments(ctx) == []


def test_with_the_terminal_fenced_a_failure_still_lets_the_call_through_and_posts_one_comment(ctx, board):
    board.set_status("t_1", "archived")
    assert pre(ctx) is None
    assert board.override() == SONNET
    assert [body[:40] for body in comments(ctx)] == ["conveyor could not switch the card to th"]
    assert ctx.terminal_calls == []
