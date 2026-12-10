"""Read one Kanban card in process: the SQLite file opened read-only, with a deadline.

`read_card` returns the part of `hermes kanban show --json` that conveyor's readers use, and
`db_runner` wraps it behind the `Runner` contract (`runner(argv, timeout) -> CommandResult`) so
the callers of `kanban.show_argv` need no child process and no terminal tool.

The file is opened with `mode=ro`: no init, no migration, no file created. A lock is retried with
a short sleep while the deadline has time left; the SQLite busy handler is never used because it
sleeps past its own timeout. Errors carry a short reason and never the path or a column value.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable, Optional

from . import kanban
from .merge import CommandResult

_RETRY_SLEEP = 0.05
_PROGRESS_STEPS = 1000
_BUSY_CODES = (5, 6)  # SQLITE_BUSY, SQLITE_LOCKED
_BOARD = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_TASK = re.compile(r"t_[0-9a-f]{8}")


class ReadError(Exception):
    """The card could not be read. `reason` is a short category: deadline, missing, incompatible, ..."""

    def __init__(self, reason: str):
        super().__init__(f"could not read the card ({reason})")
        self.reason = reason


class NotFound(Exception):
    """The board was read and holds no such card."""


def db_path(board: str) -> Path:
    """The board's database file, resolved by Hermes (it honors the pin of a dispatched worker)."""
    from hermes_cli import kanban_db  # imported late: tests and doctor need no Hermes

    return Path(kanban_db.kanban_db_path(board=board))


def _is_busy(error: sqlite3.Error) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int):
        return code & 0xFF in _BUSY_CODES
    return "locked" in str(error) or "busy" in str(error)


def _classify(error: sqlite3.Error) -> str:
    text = str(error)
    if text.startswith(("no such table", "no such column")):
        return "incompatible"
    if text == "interrupted":
        return "deadline"
    return "unreadable"


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            raise ReadError("invalid-text") from None
    return value


def _json(value: Any) -> Any:
    text = _text(value)
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        raise ReadError("invalid-json") from None


def _number(value: Any) -> Any:
    if isinstance(value, bytes):
        value = _text(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            raise ReadError("invalid-number") from None
    return value


def _query(conn: sqlite3.Connection, task: str) -> dict:
    row = conn.execute(
        "SELECT id, title, body, status, assignee, workspace_path, branch_name, model_override, provider_override "
        "FROM tasks WHERE id = ?", (task,)).fetchone()
    keys = ("id", "title", "body", "status", "assignee", "workspace_path", "branch_name",
            "model_override", "provider_override")
    parents = conn.execute(
        "SELECT parent_id FROM task_links WHERE child_id = ? ORDER BY parent_id", (task,)).fetchall()
    runs = conn.execute(
        "SELECT id, profile, status, outcome, summary, error, metadata, worker_pid, started_at, ended_at "
        "FROM task_runs WHERE task_id = ? ORDER BY started_at ASC, id ASC", (task,)).fetchall()
    events = conn.execute(
        "SELECT kind, payload, created_at, run_id FROM task_events WHERE task_id = ? "
        "ORDER BY created_at ASC, id ASC", (task,)).fetchall()
    if row is None:  # after every table was read, so a board with a missing table is never "not found"
        raise NotFound(task)
    return {
        "task": {key: _text(value) for key, value in zip(keys, row)},
        "parents": [_text(parent[0]) for parent in parents],
        "runs": [{
            "id": int(_number(r[0])), "profile": _text(r[1]), "status": _text(r[2]), "outcome": _text(r[3]),
            "summary": _text(r[4]), "error": _text(r[5]), "metadata": _json(r[6]), "worker_pid": _number(r[7]),
            "started_at": _number(r[8]) or 0, "ended_at": _number(r[9]),
        } for r in runs],
        "events": [{
            "kind": _text(e[0]), "payload": _json(e[1]), "created_at": _number(e[2]) or 0, "run_id": _number(e[3]),
        } for e in events],
    }


def _attempt(uri: str, task: str, deadline: float) -> dict:
    """One read transaction. Raises sqlite3.Error on a lock, so the caller can try again."""
    conn = sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None, check_same_thread=False)
    try:
        conn.text_factory = bytes
        conn.set_progress_handler(lambda: 1 if time.monotonic() >= deadline else 0, _PROGRESS_STEPS)
        conn.execute("BEGIN")
        card = _query(conn, task)
        conn.execute("COMMIT")
        return card
    finally:
        conn.close()


def read_card(path: Path, task: str, deadline: float) -> dict:
    """The card `task` of the board file `path`; `deadline` is an absolute `time.monotonic()` value."""
    if not isinstance(task, str) or not _TASK.fullmatch(task):
        raise ReadError("malformed")
    try:
        resolved = Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        raise ReadError("unreadable") from None
    if not resolved.is_file():
        raise ReadError("missing")
    uri = f"{resolved.as_uri()}?mode=ro"
    while True:
        if time.monotonic() >= deadline:
            raise ReadError("deadline")
        try:
            return _attempt(uri, task, deadline)
        except sqlite3.Error as error:
            if not _is_busy(error):
                raise ReadError(_classify(error)) from None
        time.sleep(max(0.0, min(_RETRY_SLEEP, deadline - time.monotonic())))


def db_runner(board_env: Optional[str], deadline: float,
              resolve: Callable[[str], Path] = db_path) -> Callable[..., CommandResult]:
    """A `Runner` that answers only `kanban.show_argv(board_env, <card id>)` from the board file.

    `board_env` is the worker's board slug (HERMES_KANBAN_BOARD); `deadline` is one absolute
    `time.monotonic()` value shared by every call of this runner. `runner.failure` holds the reason
    of the last failure ("" until the first one).
    """
    board_ok = isinstance(board_env, str) and _BOARD.fullmatch(board_env) is not None

    def runner(argv: list[str], timeout: float = 0) -> CommandResult:
        def fail(code: int, failure: str, stderr: str = "") -> CommandResult:
            runner.failure = failure
            return CommandResult(code, "", stderr or f"conveyor reader: {failure}")

        if not board_ok:
            return fail(2, "board")
        task = argv[5] if isinstance(argv, list) and len(argv) == 7 else None
        if not isinstance(task, str) or not _TASK.fullmatch(task) or argv != kanban.show_argv(board_env, task):
            return fail(2, "refused")
        try:
            limit = min(deadline, time.monotonic() + float(timeout))
        except (TypeError, ValueError):
            return fail(2, "refused")
        try:
            path = resolve(board_env)
        except Exception:
            return fail(1, "unresolved")
        try:
            card = read_card(path, task, limit)
        except NotFound:
            return CommandResult(1, "", f"no such task: {task}")
        except ReadError as error:
            return fail(1, error.reason)
        except Exception:
            return fail(1, "unreadable")
        return CommandResult(0, json.dumps(card), "")

    runner.failure = ""
    return runner
