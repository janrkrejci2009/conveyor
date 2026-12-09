"""`hermes_cli/kanban_db.py` of Hermes v0.23.6+2657, reduced to what the conveyor hooks and checks call.

`_validate_model_override`, `_append_event` and the write fence have the installed bodies. The queries read only
the columns the hooks read, `notify_task_updated` only records its call in `NOTIFIED`, and `create_board`,
`create_task`, `claim_task` and `block_task` do what the installed ones do to those columns. What proves this
stand-in faithful is `acceptance/check_model_hook.py`, which runs the same hook calls against the installed Hermes.
"""

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from hermes_cli._schema import SCHEMA

NOTIFIED: list = []


@dataclass
class Task:
    id: str
    status: str
    model_override: Optional[str]
    provider_override: Optional[str]
    current_run_id: Optional[int]


@dataclass
class Run:
    id: int
    task_id: str
    profile: Optional[str]
    outcome: Optional[str]
    summary: Optional[str]
    metadata: Optional[dict]
    started_at: int
    ended_at: Optional[int]


@dataclass
class Event:
    kind: str
    payload: Optional[dict]
    run_id: Optional[int]


def kanban_db_path(board: Optional[str] = None) -> Path:
    from hermes_cli.kanban_db_connect import board_path

    return board_path(board)


def create_board(slug: str) -> dict:
    path = kanban_db_path(board=slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.executescript(SCHEMA)
    conn.close()
    return {"slug": slug}


def create_task(conn: sqlite3.Connection, *, title: str, assignee: Optional[str] = None,
                model_override: Optional[str] = None, provider_override: Optional[str] = None) -> str:
    model_override, provider_override = _validate_model_override(model_override, provider_override)
    task_id = f"t_{int(time.time() * 1000) % 0xFFFFFFFF:08x}"
    conn.execute("INSERT INTO tasks (id, status, model_override, provider_override) VALUES (?, 'ready', ?, ?)",
                 (task_id, model_override, provider_override))
    return task_id


def claim_task(conn: sqlite3.Connection, task_id: str, **kwargs) -> Optional[Task]:
    with write_txn(conn):
        changed = conn.execute("UPDATE tasks SET status = 'running' WHERE id = ? AND status = 'ready'", (task_id,))
        if changed.rowcount != 1:
            return None
        run = conn.execute("INSERT INTO task_runs (task_id, profile, started_at) VALUES (?, 'impl', ?)",
                           (task_id, int(time.time())))
        conn.execute("UPDATE tasks SET current_run_id = ? WHERE id = ?", (run.lastrowid, task_id))
        _append_event(conn, task_id, "claimed", {"run_id": run.lastrowid}, run_id=run.lastrowid)
    return get_task(conn, task_id)


def block_task(conn: sqlite3.Connection, task_id: str, *, reason: Optional[str] = None, **kwargs) -> bool:
    with write_txn(conn):
        row = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return False
        conn.execute("UPDATE task_runs SET ended_at = ?, outcome = 'blocked' WHERE id = ?",
                     (int(time.time()), row["current_run_id"]))
        conn.execute("UPDATE tasks SET status = 'blocked', current_run_id = NULL WHERE id = ?", (task_id,))
    return True


def archive_task(conn: sqlite3.Connection, task_id: str, *, signal_fn=None) -> bool:
    """The installed one closes the active run in the same transaction that archives the card."""
    with write_txn(conn):
        row = conn.execute("SELECT current_run_id FROM tasks WHERE id = ? AND status != 'archived'",
                           (task_id,)).fetchone()
        if row is None:
            return False
        conn.execute("UPDATE task_runs SET ended_at = ?, outcome = 'reclaimed' WHERE id = ?",
                     (int(time.time()), row["current_run_id"]))
        conn.execute("UPDATE tasks SET status = 'archived', current_run_id = NULL WHERE id = ?", (task_id,))
        _append_event(conn, task_id, "archived", None, run_id=row["current_run_id"])
    return True


def _assert_not_delegated_child_mutation(path=None) -> None:
    from agent.delegation_context import kanban_path_is_fenced

    if kanban_path_is_fenced(Path(path) if path else Path(os.environ.get("HERMES_KANBAN_HOME", "."))):
        raise PermissionError("delegate_task child contexts cannot mutate Kanban tasks or boards")


def get_task(conn: sqlite3.Connection, task_id: str) -> Optional[Task]:
    row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if row is None:
        return None
    return Task(row["id"], row["status"], row["model_override"] or None, row["provider_override"] or None,
                row["current_run_id"])


def list_runs(conn: sqlite3.Connection, task_id: str) -> list:
    rows = conn.execute("SELECT * FROM task_runs WHERE task_id = ? ORDER BY started_at ASC, id ASC",
                        (task_id,)).fetchall()
    return [Run(int(row["id"]), row["task_id"], row["profile"], row["outcome"], row["summary"],
                json.loads(row["metadata"]) if row["metadata"] else None, row["started_at"], row["ended_at"])
            for row in rows]


def list_events(conn: sqlite3.Connection, task_id: str) -> list:
    rows = conn.execute("SELECT * FROM task_events WHERE task_id = ? ORDER BY id", (task_id,)).fetchall()
    return [Event(row["kind"], json.loads(row["payload"]) if row["payload"] else None, row["run_id"]) for row in rows]


def _validate_model_override(model: Optional[str], provider: Optional[str]) -> tuple:
    model = (model or "").strip() or None
    provider = (provider or "").strip() or None
    if provider and not model:
        raise ValueError("provider_override requires a model_override")
    return model, provider


def _json_or_null(obj: Any) -> Optional[str]:
    return json.dumps(obj, ensure_ascii=False) if obj else None


def _append_event(conn: sqlite3.Connection, task_id: str, kind: str, payload: Optional[dict] = None, *,
                  run_id: Optional[int] = None) -> None:
    conn.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                 (task_id, run_id, kind, _json_or_null(payload), int(time.time())))


def notify_task_updated(conn: sqlite3.Connection, task_id: str, changed_fields, *, board=None) -> None:
    NOTIFIED.append((task_id, tuple(changed_fields)))


from hermes_cli.kanban_db_connect import write_txn  # noqa: E402,F401  (re-exported, as in Hermes)
