"""`hermes_cli/kanban_db_connect.py` of Hermes v0.23.6+2657, reduced to `connect` and `write_txn`.

`connect` waits for a lock as long as `HERMES_KANBAN_BUSY_TIMEOUT_MS` says (120 s by default), and its queries,
the read of the journal mode among them, wait too, so a locked board can hold it before it returns.

The real `connect` opens the board's database read-only when this process is fenced, and the real
`write_txn` refuses a fenced process. The paths are resolved the way `kanban_db_path` does: the
`HERMES_KANBAN_DB` pin of a worker wins, else the board's own directory under `HERMES_KANBAN_HOME`.
"""

import contextlib
import os
import re
import sqlite3
from pathlib import Path

from agent.delegation_context import kanban_path_is_fenced

_SLUG = re.compile(r"^[a-z0-9][a-z0-9\-_]{0,63}$")


def board_path(board):
    pin = os.environ.get("HERMES_KANBAN_DB", "").strip()
    if pin:
        return Path(pin).expanduser()
    slug = (board or "").strip().lower()
    if not _SLUG.match(slug):
        raise ValueError("kanban board slug is not valid")
    return Path(os.environ["HERMES_KANBAN_HOME"]) / "boards" / slug / "kanban.db"


def connect(db_path=None, *, board=None):
    path = db_path if db_path is not None else board_path(board)
    if kanban_path_is_fenced(path):
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    if not path.exists():
        raise ValueError("kanban board does not exist")
    busy_ms = int(os.environ.get("HERMES_KANBAN_BUSY_TIMEOUT_MS", "120000"))
    conn = sqlite3.connect(path, isolation_level=None, timeout=busy_ms / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode")  # the installed `connect` reads the journal mode before it returns
    return conn


@contextlib.contextmanager
def write_txn(conn, *, allow_nested=False):
    from hermes_cli import kanban_db as _kb

    _kb._assert_not_delegated_child_mutation(_main_db_file(conn))
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        with contextlib.suppress(sqlite3.OperationalError):
            conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def _main_db_file(conn):
    for _seq, name, file in conn.execute("PRAGMA database_list"):
        if name == "main":
            return file or None
    return None
