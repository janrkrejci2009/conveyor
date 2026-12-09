"""The escalation model against a real, disposable Kanban board of the installed Hermes."""

import logging
import sys
from pathlib import Path

import pytest

HERMES = Path.home() / ".hermes" / "hermes-agent"
if HERMES.is_dir() and str(HERMES) not in sys.path:
    sys.path.append(str(HERMES))
kb = pytest.importorskip("hermes_cli.kanban_db", reason="the Hermes source is not installed")
kbc = pytest.importorskip("hermes_cli.kanban_db_connect")

from conveyor import escalation  # noqa: E402

IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]


class Hooks:
    """Stands in for the Hermes plugin manager: each lifecycle event reaches the hooks conveyor registered."""

    def __init__(self, plugin):
        self.registered = {}
        outer = self

        class Context:
            profile_name = "default"

            def register_skill(self, *a):
                pass

            def register_hook(self, name, callback):
                outer.registered[name] = callback

            def register_cli_command(self, **kw):
                pass

            def get_config(self, key, default=None):
                return default

            def session_source(self):
                return "kanban"

            def dispatch_tool(self, name, args):
                return "{}"

        plugin.register(Context())

    def fire(self, event, task_id, **fields):
        callback = self.registered.get(event)
        if callback:
            callback(task_id=task_id, profile_name="default", **fields)


@pytest.fixture
def board(plugin, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    home.add("dev", auto_load=IMPLEMENT)
    home.add("qa", auto_load=REVIEW)
    hooks = Hooks(plugin)
    monkeypatch.setattr(kb, "_kanban_observer_consumed", lambda event: True)
    monkeypatch.setattr(kb, "_fire_kanban_lifecycle_hook",
                        lambda event, task_id, **fields: hooks.fire(event, task_id, **fields))
    kbc.init_db()
    conn = kbc.connect()
    yield type("Board", (), {"conn": conn, "hooks": hooks,
                             "worker": staticmethod(lambda task: monkeypatch.setenv("HERMES_KANBAN_TASK", task))})
    conn.close()


def card(board, title):
    return kb.create_task(board.conn, title=title, assignee="dev", workspace_kind="scratch")


def stored(board, task):
    found = kb.get_task(board.conn, task)
    return found.model_override, found.provider_override


def test_an_escalated_card_runs_the_implementer_on_the_new_model_and_every_reviewer_on_its_own(board, caplog):
    task = card(board, "escalated")
    kb.set_model_override(board.conn, task, "big-model", "acme")
    assert stored(board, task) == ("big-model", "acme")
    assert escalation.read_escalation(escalation.escalations_dir(), "default", task) == ("big-model", "acme")

    # round 1: the implementer's claim, the worker spawn, the review request
    claimed = kb.claim_task(board.conn, task, expect_assignee="dev")
    assert stored(board, task) == ("big-model", "acme")
    kb.request_review(board.conn, task, summary="s", metadata={}, reviewer="qa", expected_run_id=claimed.current_run_id)
    board.worker(task)
    board.hooks.registered["post_tool_call"](tool_name="kanban_request_review", args={"task_id": task},
                                             result='{"ok": true}')
    assert stored(board, task) == (None, None)

    # the reviewer's claim fires no hook; it spawns with no override, and no warning
    review = kb.claim_review_task(board.conn, task, expect_assignee="qa")
    assert stored(board, task) == (None, None)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        kb._fire_worker_spawned_hook(board.conn, review, "/tmp/w", 1, board="default")
    assert caplog.records == []
    kb.request_changes(board.conn, task, reason="the empty name fails", expected_run_id=review.current_run_id)

    # round 2: the implementer claims again, and the escalation model is back, in the database the worker reads
    again = kb.claim_task(board.conn, task, expect_assignee="dev")
    assert again.model_override is None, "the Task object the dispatcher passes on is the one read before the hook"
    assert stored(board, task) == ("big-model", "acme")


def test_a_reviewer_that_spawns_with_an_override_is_reported(board, caplog):
    task = card(board, "pinned by hand")
    claimed = kb.claim_task(board.conn, task, expect_assignee="dev")
    kb.request_review(board.conn, task, summary="s", metadata={}, reviewer="qa", expected_run_id=claimed.current_run_id)
    kb.set_model_override(board.conn, task, "hand-pinned", "acme")
    review = kb.claim_review_task(board.conn, task, expect_assignee="qa")
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        kb._fire_worker_spawned_hook(board.conn, review, "/tmp/w", 1, board="default")
    assert "was handed to reviewer qa with the model override hand-pinned" in caplog.text


def test_two_cards_of_the_same_implementer_claimed_together_only_the_escalated_one_gets_the_model(board):
    plain, escalated = card(board, "plain"), card(board, "escalated")
    kb.set_model_override(board.conn, escalated, "big-model", "acme")
    kb.set_model_override(board.conn, escalated, None, None)  # a clear is not a second escalation
    first = kb.claim_task(board.conn, plain, expect_assignee="dev")
    second = kb.claim_task(board.conn, escalated, expect_assignee="dev")
    assert first.assignee == second.assignee == "dev"
    assert stored(board, plain) == (None, None)
    assert stored(board, escalated) == ("big-model", "acme")


def test_a_card_the_implementer_blocks_loses_the_override_until_the_next_claim(board):
    task = card(board, "blocked")
    kb.set_model_override(board.conn, task, "big-model", "acme")
    claimed = kb.claim_task(board.conn, task, expect_assignee="dev")
    kb.block_task(board.conn, task, reason="needs an answer", kind="needs_input")
    assert stored(board, task) == (None, None)
    kb.unblock_task(board.conn, task)
    kb.claim_task(board.conn, task, expect_assignee="dev")
    assert stored(board, task) == ("big-model", "acme")
    assert claimed.id == task


def test_a_second_model_from_the_architect_is_replaced_by_the_first_at_the_next_claim(board):
    task = card(board, "twice")
    kb.set_model_override(board.conn, task, "big-model", "acme")
    kb.set_model_override(board.conn, task, "huge-model", "acme")
    kb.claim_task(board.conn, task, expect_assignee="dev")
    assert stored(board, task) == ("big-model", "acme")


def test_a_card_that_never_escalated_keeps_a_model_pinned_by_hand_through_review(board):
    task = kb.create_task(board.conn, title="pinned", assignee="dev", workspace_kind="scratch")
    kb.claim_task(board.conn, task, expect_assignee="dev")
    kb.set_model_override(board.conn, task, "pinned-model", "acme")  # running: not an escalation
    assert escalation.read_escalation(escalation.escalations_dir(), "default", task) is None
    board.worker(task)
    board.hooks.registered["post_tool_call"](tool_name="kanban_request_review", args={}, result='{"ok": true}')
    assert stored(board, task) == ("pinned-model", "acme")


def test_a_completed_card_forgets_its_escalation(board):
    task = card(board, "done")
    kb.set_model_override(board.conn, task, "big-model", "acme")
    board.hooks.registered["kanban_task_completed"](task_id=task, board="default", run_id=1)
    assert escalation.read_escalation(escalation.escalations_dir(), "default", task) is None
