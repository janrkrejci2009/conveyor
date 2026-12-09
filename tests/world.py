"""A board's SQLite file, filled and read by the tests.

The hooks reach this file through the stand-in Kanban layer in `tests/hermes_stub`, so what a test asserts
is what the hook wrote to the database, not what a fake said it did.
"""

import importlib.util
import json
import sqlite3
from pathlib import Path

MARKER = "HERMES_DELEGATED_CHILD_CONTEXT"


def _schema() -> str:
    spec = importlib.util.spec_from_file_location(
        "stub_schema", Path(__file__).parent / "hermes_stub" / "hermes_cli" / "_schema.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SCHEMA


SCHEMA = _schema()


class Board:
    """One card database. `add_task` fills it, `override` and `events` read what the hooks wrote."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        conn.executescript(SCHEMA)
        conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def add_task(self, task="t_1", *, status="running", model=None, provider=None, current_run=42, runs=None):
        """A card with the closed run 41 and the open run 42, unless `runs` (dicts of run columns) says otherwise."""
        runs = runs if runs is not None else [{"id": 41, "profile": "impl", "ended_at": 1700000000},
                                              {"id": 42, "profile": "impl", "ended_at": None}]
        conn = self._connect()
        conn.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?)", (task, status, current_run, model, provider))
        for run in runs:
            conn.execute("INSERT INTO task_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
                run["id"], task, run.get("profile"), run.get("outcome"), run.get("summary"),
                json.dumps(run["metadata"]) if run.get("metadata") is not None else None, run["id"],
                run.get("ended_at")))
        conn.close()

    def override(self, task="t_1") -> tuple:
        conn = self._connect()
        row = conn.execute("SELECT model_override, provider_override FROM tasks WHERE id = ?", (task,)).fetchone()
        conn.close()
        return (row["model_override"], row["provider_override"]) if row else (None, None)

    def set_override(self, task, model, provider):
        self._run("UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ?", (model, provider, task))

    def set_status(self, task, status):
        self._run("UPDATE tasks SET status = ? WHERE id = ?", (status, task))

    def end_run(self, task="t_1"):
        """What Hermes does when a run ends: the card has no active run and the run row is closed."""
        self._run("UPDATE tasks SET current_run_id = NULL WHERE id = ?", (task,))
        self._run("UPDATE task_runs SET ended_at = 1700000100 WHERE task_id = ? AND ended_at IS NULL", (task,))

    def archive(self, task="t_1"):
        """What `archive_task` of Hermes does to a card that is running: archived, its run closed, no active run."""
        self._run("UPDATE tasks SET status = 'archived', current_run_id = NULL WHERE id = ?", (task,))
        self._run("UPDATE task_runs SET ended_at = 1700000100, outcome = 'reclaimed' "
                  "WHERE task_id = ? AND ended_at IS NULL", (task,))

    def start_run(self, task, run_id):
        self._run("UPDATE tasks SET current_run_id = ? WHERE id = ?", (run_id, task))

    def show(self, task="t_1") -> dict:
        """What `hermes kanban show --json` prints for the card."""
        conn = self._connect()
        row = conn.execute("SELECT id, status, model_override, provider_override FROM tasks WHERE id = ?",
                           (task,)).fetchone()
        runs = conn.execute("SELECT id, profile, outcome, ended_at FROM task_runs WHERE task_id = ? ORDER BY id",
                            (task,)).fetchall()
        conn.close()
        return {"task": dict(row), "runs": [dict(run) for run in runs]}

    def events(self, task="t_1") -> list:
        conn = self._connect()
        rows = conn.execute("SELECT kind, payload FROM task_events WHERE task_id = ? ORDER BY id", (task,)).fetchall()
        conn.close()
        return [(row["kind"], json.loads(row["payload"]) if row["payload"] else None) for row in rows]

    def _run(self, sql, params):
        conn = self._connect()
        conn.execute(sql, params)
        conn.close()
