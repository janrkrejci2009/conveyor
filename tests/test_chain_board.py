"""The completion check of the review chain, reading the card from a real SQLite board through the stand-in Kanban layer."""

import json
import sqlite3
import threading
import time

import pytest

from conveyor import chain, stage_model

SHA = "a" * 40
URL = "https://github.com/acme/shop/pull/7"
OK = '{"ok": true, "task_id": "t_1", "status": "ready"}'
APPROVED = {"review_outcome": "approved", "approved_head_sha": SHA}
FRESH = {"implementer": "impl", "chain": ["qa", "sec"], "head_sha": SHA, "approvals": [], "pr": URL}
HANDOFF = {"id": 41, "profile": "impl", "outcome": "review_requested", "ended_at": 1700000000,
           "metadata": {"pr": URL, "head_sha": SHA, "conveyor_required": {"chain": ["qa", "sec"], "head_sha": SHA}}}
BLOCKED_READ = {
    "action": "block",
    "message": "conveyor could not read the card to check that this run still owns it, so it did not complete "
               "the card. Call kanban_complete again with the same metadata.",
}


class FakeContext:
    def __init__(self, profile_name):
        self.profile_name, self.hooks, self.dispatched = profile_name, {}, []

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def get_config(self, key, default=None):
        return {"review_chain": ["qa", "sec"]}.get(key, default)

    def session_source(self):
        return "kanban"

    def dispatch_tool(self, name, args):
        assert name != "terminal", "a hook must not use the terminal tool"
        self.dispatched.append((name, args))
        return OK


@pytest.fixture
def qa(plugin, board, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "42")
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])
    for name in ("qa", "sec"):
        home.add(name, auto_load=["conveyor:worker-contract", "conveyor:review"])
    board.add_task("t_1", runs=[HANDOFF, {"id": 42, "profile": "qa", "ended_at": None}])
    path = chain.chain_path(chain.chains_dir(), "shop", "t_1")
    chain.write_chain(path, chain.parse(FRESH))
    ctx = FakeContext("qa")
    plugin.register(ctx)
    return ctx


def complete(ctx):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_complete", args={"summary": "s", "metadata": APPROVED})


def test_an_approval_by_the_first_reviewer_returns_the_card_after_reading_it_from_the_board(qa):
    result = complete(qa)
    assert result["action"] == "block" and "returned the card to the implementer" in result["message"]
    assert [name for name, _ in qa.dispatched] == ["kanban_request_changes"]
    stored = json.loads(chain.chain_path(chain.chains_dir(), "shop", "t_1").read_text())
    assert stored["approvals"] == ["qa"]


def test_a_run_that_has_ended_passes_through_and_changes_nothing(qa, board):
    board.end_run()
    assert complete(qa) is None
    assert qa.dispatched == []
    assert json.loads(chain.chain_path(chain.chains_dir(), "shop", "t_1").read_text()) == FRESH


def test_a_run_that_is_not_the_cards_active_run_passes_through(qa, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "41")
    assert complete(qa) is None
    assert qa.dispatched == []


@pytest.mark.parametrize("task", ["t_9", "t_1"])
def test_a_card_or_board_that_cannot_be_read_blocks_the_completion_and_changes_nothing(qa, board, monkeypatch, task):
    if task == "t_9":
        monkeypatch.setenv("HERMES_KANBAN_TASK", task)
        chain.write_chain(chain.chain_path(chain.chains_dir(), "shop", task), chain.parse(FRESH))
    else:
        board.path.unlink()
    assert complete(qa) == BLOCKED_READ
    assert qa.dispatched == []


def test_a_kanban_layer_that_cannot_be_loaded_blocks_the_completion(qa, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "hermes_cli", None)
    assert complete(qa) == BLOCKED_READ
    assert qa.dispatched == []


def test_a_board_that_is_locked_when_it_is_opened_blocks_the_completion_at_the_time_limit(qa, board, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_BUSY_TIMEOUT_MS", "20000")
    monkeypatch.setattr(stage_model, "BOARD_SECONDS", 0.3)
    holder = sqlite3.connect(board.path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN EXCLUSIVE")

    def release():
        time.sleep(1.0)
        holder.execute("ROLLBACK")
        holder.close()
    thread = threading.Thread(target=release)
    thread.start()
    try:
        started = time.monotonic()
        assert complete(qa) == BLOCKED_READ
        assert time.monotonic() - started < 0.9
    finally:
        thread.join()
    assert qa.dispatched == []
