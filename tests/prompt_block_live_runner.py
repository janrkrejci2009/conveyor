"""Runs INSIDE a Hermes runtime (tests/hermes_runtime.py): what happens when a worker obeys the fail-closed text.

Usage: python prompt_block_live_runner.py <board>
Reads the `kind` that conveyor's fail-closed text tells the worker to block with, then calls the real
tool handler `tools.kanban_tools._handle_block` of the runtime for a card without goal_mode and a card
with goal_mode, and for the `capability` control. Prints JSON. Only synthetic data. Never run against
a real Hermes home.
"""

import json
import os
import re
import sys

import hermes_cli.kanban_db as kb
from hermes_cli import kanban_db_boards as kbb
from hermes_cli import kanban_db_connect as kbc

from conveyor import prompt_section

board = sys.argv[1]
told = re.search(r"call `kanban_block` with `kind` `(\w+)`", prompt_section.FAIL_CLOSED).group(1)
kbb.create_board(board)
conn = kbc.connect(board=board)


def attempt(goal: bool, kind: str) -> dict:
    options = {"goal_mode": True, "goal_max_turns": 3} if goal else {}
    tid = kb.create_task(conn, title="synthetic card", body="GOAL: synthetic", assignee="developer",
                         board=board, **options)
    kb.claim_task(conn, tid, claimer="host:10")
    run = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (tid,)).fetchone()[0]
    os.environ.update({"HERMES_KANBAN_TASK": tid, "HERMES_KANBAN_BOARD": board, "HERMES_KANBAN_RUN_ID": str(run)})
    from tools import kanban_tools

    result = kanban_tools._handle_block({"reason": "synthetic: the role contract is missing", "kind": kind})
    task = kb.get_task(conn, tid)
    return {"status": task.status, "kind": task.block_kind, "result": result if isinstance(result, str) else repr(result)}


out = {"told": told, "plain": attempt(False, told), "goal": attempt(True, told),
       "control_goal_capability": attempt(True, "capability")}
conn.close()
print(json.dumps(out))
