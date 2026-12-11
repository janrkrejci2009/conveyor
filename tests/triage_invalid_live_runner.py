"""Runs INSIDE a Hermes runtime (tests/hermes_runtime.py): invalid and not-owned `kanban_block` calls.

Usage: python triage_invalid_live_runner.py <board>
For a goal_mode card and a plain card, each already blocked once with needs_input and running again,
it asks `triage_guard.on_block` about calls the tool refuses (no reason, blank reason, a numeric kind)
and, as a delegated child that inherited the worker's variables, about a valid repetition. It then runs the
real tool handler for the refused calls. Prints JSON. Only synthetic data. Never run against a real Hermes home.
"""

import json
import os
import sys

import hermes_cli.kanban_db as kb
from hermes_cli import kanban_db_boards as kbb
from hermes_cli import kanban_db_connect as kbc

from conveyor import triage_guard
from conveyor.doctor import Role

board = sys.argv[1]
kbb.create_board(board)
conn = kbc.connect(board=board)
cards = {
    "goal": kb.create_task(conn, title="synthetic goal card", body="GOAL: synthetic", assignee="developer",
                           goal_mode=True, goal_max_turns=3, board=board),
    "plain": kb.create_task(conn, title="synthetic plain card", body="GOAL: synthetic", assignee="developer",
                            board=board),
}
roles = lambda profile: [Role.IMPLEMENT]  # noqa: E731
calls = {
    "no_reason": {"kind": "needs_input"},
    "blank_reason": {"reason": "   ", "kind": "needs_input"},
    "numeric_kind": {"reason": "synthetic wait", "kind": 7},
}
out = {"default_tasks": None}
for name, tid in cards.items():
    kb.claim_task(conn, tid, claimer="host:1")
    run = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (tid,)).fetchone()[0]
    os.environ.update({"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_BOARD": board, "HERMES_KANBAN_RUN_ID": str(run)})
    kb.block_task(conn, tid, reason="synthetic first wait", kind="needs_input", expected_run_id=run)
    kb.unblock_task(conn, tid)
    kb.claim_task(conn, tid, claimer="host:2")
    run = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (tid,)).fetchone()[0]
    os.environ["HERMES_KANBAN_RUN_ID"] = str(run)
    result = {"refused": {}}
    from tools import kanban_tools

    for label, args in calls.items():
        directive = triage_guard.on_block("kanban_block", dict(args), session_source="kanban", profile="developer",
                                          roles=roles)
        tool = kanban_tools._handle_block(dict(args))
        task = kb.get_task(conn, tid)
        result["refused"][label] = {"directive": directive, "tool": json.loads(tool).get("error") is not None,
                                    "status": task.status, "recurrences": task.block_recurrences}
    os.environ["HERMES_DELEGATED_CHILD_CONTEXT"] = "1"
    valid = {"reason": "synthetic wait again", "kind": "needs_input"}
    directive = triage_guard.on_block("kanban_block", dict(valid), session_source="kanban", profile="developer",
                                      roles=roles)
    del os.environ["HERMES_DELEGATED_CHILD_CONTEXT"]
    task = kb.get_task(conn, tid)
    result["child"] = {"directive": directive, "status": task.status, "recurrences": task.block_recurrences}
    out[name] = result
conn.close()
print(json.dumps(out))
