"""Runs INSIDE a Hermes runtime (tests/hermes_runtime.py): blocks two cards three times each, as a worker would.

Usage: python triage_live_runner.py <board>
For each card (one with goal_mode, one without) and each attempt: claim the card, set the worker's
HERMES_KANBAN_* variables, ask `triage_guard.on_block` (the real readers and writer of this
runtime), then do what Hermes does with the directive: a block directive stops the call; otherwise
the real tool handler `tools.kanban_tools._handle_block` runs with the (modified) args. Then unblock.
Prints JSON. Only synthetic data. Never run against a real Hermes home.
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
SECRET = "ghp_" + "Synthetic0Token0Value0" + "1234"
kbb.create_board(board)
conn = kbc.connect(board=board)
cards = {
    "goal": kb.create_task(conn, title="synthetic goal card", body="GOAL: synthetic", assignee="developer",
                           goal_mode=True, goal_max_turns=3, board=board),
    "plain": kb.create_task(conn, title="synthetic plain card", body="GOAL: synthetic", assignee="developer",
                            board=board),
}


def tool_block(args):
    from tools import kanban_tools

    return kanban_tools._handle_block(dict(args))


out = {"db": str(kb.kanban_db_path(board=board)), "default_db": str(kb.kanban_db_path()), "secret": SECRET}
for name, tid in cards.items():
    attempts = []
    for number in range(3):
        kb.claim_task(conn, tid, claimer=f"host:{number + 10}")
        run = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (tid,)).fetchone()[0]
        os.environ.update({"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_BOARD": board, "HERMES_KANBAN_RUN_ID": str(run)})
        args = {"reason": f"synthetic wait {number} {SECRET}", "kind": "needs_input"}
        directive = triage_guard.on_block("kanban_block", args, session_source="kanban", profile="developer",
                                          roles=lambda profile: [Role.IMPLEMENT])
        result = None
        if isinstance(directive, dict) and directive.get("action") == "block":
            result = directive.get("message")
        else:
            if isinstance(directive, dict) and directive.get("action") == "modify":
                args = {**args, **directive["args"]}
            result = tool_block(args)
        task = kb.get_task(conn, tid)
        attempts.append({"directive": (directive or {}).get("action"), "status": task.status,
                         "kind": task.block_kind, "result": result if isinstance(result, str) else repr(result)})
        if task.status in ("blocked", "triage"):
            kb.unblock_task(conn, tid)
    events = conn.execute("SELECT kind, payload FROM task_events WHERE task_id = ? ORDER BY id", (tid,)).fetchall()
    out[name] = {"attempts": attempts, "events": [[row[0], row[1]] for row in events]}
conn.close()
current = kbc.connect(board="default")
out["default_tasks"] = current.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
current.close()
print(json.dumps(out))
