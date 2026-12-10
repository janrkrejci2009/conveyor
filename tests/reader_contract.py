"""The contract of reader.read_card (card "Leitura em processo 1/2"). Owned by the Architect.

`read_card` returns exactly `project(<hermes kanban show --json of the same card>)`: the keys
below, in the order Hermes uses (parents by parent id, runs by (started_at, id), events by
(created_at, id)). Nothing else: no comments, no children, no current_run_id, no event id.
"""

import sqlite3
from pathlib import Path

TASK_KEYS = ("id", "title", "body", "status", "assignee", "workspace_path", "branch_name",
             "model_override", "provider_override")
RUN_KEYS = ("id", "profile", "status", "outcome", "summary", "error", "metadata", "worker_pid",
            "started_at", "ended_at")
EVENT_KEYS = ("kind", "payload", "created_at", "run_id")
TOP_KEYS = ("task", "parents", "runs", "events")


def project(show: dict) -> dict:
    """The part of `hermes kanban show --json` that read_card must return, equal key by key."""
    return {
        "task": {key: show["task"][key] for key in TASK_KEYS},
        "parents": list(show["parents"]),
        "runs": [{key: run[key] for key in RUN_KEYS} for run in show["runs"]],
        "events": [{key: event[key] for key in EVENT_KEYS} for event in show["events"]],
    }


# The columns read_card may read. A synthetic board has only these, so a reader that reads
# anything else fails here; the live test proves the same columns exist in the real schema.
SCHEMA = {
    "tasks": ("id TEXT PRIMARY KEY", "title TEXT", "body TEXT", "status TEXT", "assignee TEXT",
              "workspace_path TEXT", "branch_name TEXT", "model_override TEXT", "provider_override TEXT"),
    "task_links": ("parent_id TEXT", "child_id TEXT"),
    "task_runs": ("id INTEGER PRIMARY KEY", "task_id TEXT", "profile TEXT", "status TEXT", "outcome TEXT",
                  "summary TEXT", "error TEXT", "metadata TEXT", "worker_pid INTEGER", "started_at INTEGER",
                  "ended_at INTEGER"),
    "task_events": ("id INTEGER PRIMARY KEY", "task_id TEXT", "run_id INTEGER", "kind TEXT", "payload TEXT",
                    "created_at INTEGER"),
}


def create_board(path: Path, *, skip_table: str = "", skip_column: str = "") -> None:
    """A synthetic board file with SCHEMA, minus one table or one column (`table.column`) when asked."""
    with sqlite3.connect(path) as conn:
        for table, columns in SCHEMA.items():
            if table == skip_table:
                continue
            kept = [c for c in columns if f"{table}.{c.split()[0]}" != skip_column]
            conn.execute(f"CREATE TABLE {table} ({', '.join(kept)})")
    conn.close()
