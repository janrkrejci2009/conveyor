"""Runs INSIDE a Hermes runtime (tests/hermes_runtime.py): seeds a board through the real Kanban API.

Usage: python reader_seed.py <board> [<title prefix>]
Prints JSON: the ids of the two cards and the board's database path as the runtime resolves it.
Only synthetic data. Never run against a real Hermes home.
"""

import json
import sys

import hermes_cli.kanban_db as kb
from hermes_cli import kanban_db_boards as kbb
from hermes_cli import kanban_db_connect as kbc

board = sys.argv[1]
prefix = sys.argv[2] if len(sys.argv) > 2 else "card"
kbb.create_board(board)
conn = kbc.connect(board=board)

# A round card: one finished run with metadata and a summary.
first = kb.create_task(conn, title=f"{prefix} round", body="PLAN SERIES: synthetic\nfirst body",
                       assignee="qa-reviewer", board=board)
kb.claim_task(conn, first, claimer="host:101")
kb.complete_task(conn, first, summary="synthetic verdict",
                 metadata={"review_outcome": "approved", "nested": {"list": [1, 2, 3]}, "text": "ação"}, force=True)

# A developer card: a parent, a blocked run, then an active run with more than 50 events.
second = kb.create_task(conn, title=f"{prefix} dev", body="GOAL: synthetic goal\nTESTS: 0000000\nlinha com acento: ç",
                        assignee="developer", parents=[first], workspace_kind="worktree", workspace_path="/tmp/synthetic-worktree",
                        branch_name="synthetic/t-branch", model_override="claude-sonnet-5-5",
                        provider_override="synthetic-provider", board=board)
kb.claim_task(conn, second, claimer="host:102")
kb.block_task(conn, second, reason="synthetic wait")
kb.unblock_task(conn, second)
kb.claim_task(conn, second, claimer="host:103")
run = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (second,)).fetchone()[0]
with kb.write_txn(conn):
    for number in range(55):
        kb._append_event(conn, second, "heartbeat", {"n": number}, run_id=run)
    kb._append_event(conn, second, "relay", {"to": "qa-reviewer", "nested": {"a": [None, True]}}, run_id=run)
    kb._append_event(conn, second, "task_scoped", None)
conn.close()
print(json.dumps({"first": first, "second": second, "db": str(kb.kanban_db_path(board=board))}))
