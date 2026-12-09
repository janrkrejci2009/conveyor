"""A stand-in for the `hermes kanban` commands the hooks run, over a real SQLite file.

`Board` fills and reads the database. Run as a script (`python fake_hermes.py kanban --board b show t_1 --json`),
the file answers `show --json` and `set-model` the way Hermes does, including its fence: when the environment
carries `HERMES_DELEGATED_CHILD_CONTEXT`, as the children of a worker's terminal tool do, every write is refused
with Hermes's own message. `FAKE_HERMES_DB` names the database and `FAKE_HERMES_LOG` the file that gets one line per
call. `FAKE_HERMES_FAIL=show|set-model` makes that command exit 1, and `FAKE_HERMES_NOOP=1` makes `set-model`
report success without writing.
"""

import json
import os
import sqlite3
import sys
from pathlib import Path

MARKER = "HERMES_DELEGATED_CHILD_CONTEXT"
REFUSAL = "kanban: delegate_task child contexts cannot mutate Kanban tasks or boards"
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, status TEXT NOT NULL, current_run_id INTEGER,
                    model_override TEXT, provider_override TEXT);
CREATE TABLE IF NOT EXISTS task_runs (id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, profile TEXT, ended_at INTEGER,
                        outcome TEXT, summary TEXT, metadata TEXT);
"""


class Board:
    """One card database. `add_task` fills it, `override` reads what the commands wrote."""

    def __init__(self, path: Path):
        self.path = path
        conn = self._connect()
        conn.executescript(SCHEMA)
        conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def add_task(self, task="t_1", *, status="running", model=None, provider=None, current_run=42, runs=None):
        """A card with the closed run 41 and the open run 42, unless `runs` (show-shaped dicts) says otherwise."""
        runs = runs if runs is not None else [{"id": 41, "profile": "impl", "ended_at": 1700000000},
                                              {"id": 42, "profile": "impl", "ended_at": None}]
        conn = self._connect()
        conn.execute("INSERT INTO tasks VALUES (?, ?, ?, ?, ?)", (task, status, current_run, model, provider))
        for run in runs:
            conn.execute("INSERT INTO task_runs VALUES (?, ?, ?, ?, ?, ?, ?)", (
                run["id"], task, run.get("profile"), run.get("ended_at"), run.get("outcome"), run.get("summary"),
                json.dumps(run["metadata"]) if run.get("metadata") is not None else None))
        conn.close()

    def load(self, shown: str):
        """Replace the board's content with the card in `hermes kanban show --json` text. The open run is the active one."""
        data = json.loads(shown)
        conn = self._connect()
        conn.executescript("DELETE FROM tasks; DELETE FROM task_runs;")
        conn.close()
        open_runs = [run["id"] for run in data["runs"] if run.get("ended_at") is None]
        task = data["task"]
        self.add_task(task["id"], status=task.get("status", "running"), model=task.get("model_override"),
                      provider=task.get("provider_override"), current_run=open_runs[-1] if open_runs else None,
                      runs=data["runs"])

    def override(self, task="t_1") -> tuple:
        conn = self._connect()
        row = conn.execute("SELECT model_override, provider_override FROM tasks WHERE id = ?", (task,)).fetchone()
        conn.close()
        return (row["model_override"], row["provider_override"]) if row else (None, None)

    def set_override(self, task, model, provider):
        conn = self._connect()
        conn.execute("UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ?", (model, provider, task))
        conn.close()

    def set_status(self, task, status):
        conn = self._connect()
        conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task))
        conn.close()

    def end_run(self, task="t_1"):
        conn = self._connect()
        conn.execute("UPDATE tasks SET current_run_id = NULL WHERE id = ?", (task,))
        conn.execute("UPDATE task_runs SET ended_at = 1700000100 WHERE task_id = ? AND ended_at IS NULL", (task,))
        conn.close()

    def show_json(self, task) -> str:
        conn = self._connect()
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
        runs = conn.execute("SELECT * FROM task_runs WHERE task_id = ? ORDER BY id", (task,)).fetchall()
        conn.close()
        if row is None:
            raise LookupError(task)
        return json.dumps({
            "task": {"id": row["id"], "status": row["status"], "model_override": row["model_override"],
                     "provider_override": row["provider_override"]},
            "runs": [{"id": run["id"], "profile": run["profile"], "outcome": run["outcome"],
                      "summary": run["summary"], "ended_at": run["ended_at"],
                      "metadata": json.loads(run["metadata"]) if run["metadata"] else None} for run in runs]})


def main(argv: list[str]) -> int:
    with open(os.environ["FAKE_HERMES_LOG"], "a", encoding="utf-8") as log:
        log.write(" ".join(argv) + "\n")
    board = Board(Path(os.environ["FAKE_HERMES_DB"]))
    args = argv[argv.index("--board") + 2:] if "--board" in argv else argv[1:]
    verb = args[0]
    if os.environ.get("FAKE_HERMES_FAIL") == verb:
        print("boom", file=sys.stderr)
        return 1
    if verb == "show":
        try:
            print(board.show_json(args[1]))
        except LookupError:
            print("no such card", file=sys.stderr)
            return 1
        return 0
    if verb == "set-model":
        if os.environ.get(MARKER):
            print(REFUSAL, file=sys.stderr)
            return 1
        task, model = args[1], args[2]
        provider = args[args.index("--provider") + 1] if "--provider" in args else None
        model = None if model == "none" else model
        if provider and not model:
            print("provider_override requires a model_override", file=sys.stderr)
            return 2
        conn = board._connect()
        row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task,)).fetchone()
        conn.close()
        if row is None or row["status"] == "archived":
            print("cannot set model override", file=sys.stderr)
            return 1
        if os.environ.get("FAKE_HERMES_NOOP") != "1":
            board.set_override(task, model, provider)
        return 0
    print(f"unknown command {verb}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
