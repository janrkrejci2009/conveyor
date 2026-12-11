"""Extra checks of the in-process card reads of the worker hooks (card "Leitura em processo 2/2").

Reuses the synthetic board, the fake Hermes resolver and the worker context of test_inprocess_hooks.py.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_inprocess_hooks import (BOARD, CARD, SECOND, THIRD, boards, esc_card, kanban, reviewer_home,  # noqa: E402,F401
                                  tool, worker)

DEADLINE = 20.0


def test_each_hook_invocation_gets_a_new_runner_with_one_twenty_second_deadline(plugin, monkeypatch, boards,
                                                                                reviewer_home):
    boards.put([esc_card(*SECOND)])
    made = []
    real = plugin.reader.db_runner

    def spy(board, deadline, **options):
        made.append((board, deadline, time.monotonic()))
        return real(board, deadline, **options)
    monkeypatch.setattr(plugin.reader, "db_runner", spy)
    ctx = worker(plugin, monkeypatch, "qa")
    assert made == []  # register() builds no runner for the hooks
    for _ in range(2):
        assert tool(ctx, kanban.CHANGES_TOOL, {"reason": "wrong"}) is None
    assert len(made) == 2
    for board, deadline, now in made:
        assert board == BOARD and DEADLINE - 1 <= deadline - now <= DEADLINE


def test_a_malformed_board_blocks_with_the_board_reason_and_reads_nothing(plugin, monkeypatch, boards, reviewer_home):
    boards.put([esc_card(*SECOND)])
    ctx = worker(plugin, monkeypatch, "qa")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "../x")
    assert tool(ctx, kanban.CHANGES_TOOL, {"reason": "wrong"}) == {
        "action": "block", "message": "conveyor: could not read the card (board)"}
    assert ctx.terminal == [] and boards.asked == []


def test_a_missing_card_is_not_a_read_failure_and_keeps_its_own_message(plugin, monkeypatch, boards, reviewer_home):
    boards.put([esc_card(*THIRD)])
    ctx = worker(plugin, monkeypatch, "qa", task="t_e0000002")  # not on the board
    directive = tool(ctx, kanban.CHANGES_TOOL, {"reason": "wrong"})
    assert directive["action"] == "block"
    assert directive["message"].startswith("conveyor: could not read the card to count its returns")
    assert ctx.terminal == []
