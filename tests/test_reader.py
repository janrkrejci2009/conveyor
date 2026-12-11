"""Acceptance tests: reader.read_card and reader.db_runner on synthetic SQLite boards (card "Leitura em processo 1/2").

No Hermes is needed: every read gets the board path as a parameter (`resolve=` for db_runner).
The live contract against two real Hermes runtimes is tests/test_reader_live.py.
"""

import hashlib
import importlib
import json
import os
import sqlite3
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reader_contract import RUN_KEYS, TASK_KEYS, TOP_KEYS, create_board  # noqa: E402

CARD = "t_0000abcd"
PARENT_B = "t_0000beef"
PARENT_A = "t_0000aaaa"
OTHER = "t_0000c0de"
MISSING = "t_0000dead"


@pytest.fixture
def reader():
    return importlib.import_module("conveyor.reader")


@pytest.fixture
def kanban():
    return importlib.import_module("conveyor.kanban")


def _fill(path: Path) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)",
                     (CARD, "synthetic card", "GOAL: g\nTESTS: 0000000\nação", "running", "developer",
                      "/tmp/synthetic-wt", "synthetic/branch", "claude-sonnet-5-5", None))
        conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)",
                     (OTHER, "other card", "other body", "done", "qa-reviewer", None, None, None, None))
        for parent in (PARENT_B, PARENT_A):
            conn.execute("INSERT INTO task_links VALUES (?,?)", (parent, CARD))
        conn.execute("INSERT INTO task_links VALUES (?,?)", (CARD, OTHER))
        # Inserted out of order on purpose: runs sort by (started_at, id), events by (created_at, id).
        conn.execute("INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (7, CARD, "developer", "running", None, None, None, None, 4242, 200, None))
        conn.execute("INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (5, CARD, "developer", "done", "blocked", "wait", None, json.dumps({"k": [1, {"x": None}]}),
                      4241, 100, 150))
        conn.execute("INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (6, CARD, "developer", "done", "crashed", None, "boom", None, None, 100, 120))
        rows = [(30, CARD, 7, "heartbeat", json.dumps({"n": 2}), 300),
                (10, CARD, None, "created", json.dumps({"assignee": "developer"}), 100),
                (20, CARD, 5, "claimed", None, 100),
                (25, CARD, 7, "heartbeat", json.dumps({"n": 1}), 300)]
        conn.executemany("INSERT INTO task_events VALUES (?,?,?,?,?,?)", rows)
        conn.execute("INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (9, OTHER, "qa-reviewer", "done", "completed", "ok", None, json.dumps({"review_outcome": "approved"}),
                      None, 50, 60))
        conn.execute("INSERT INTO task_events VALUES (?,?,?,?,?,?)", (40, OTHER, 9, "claimed", None, 50))
        conn.execute("INSERT INTO task_events VALUES (?,?,?,?,?,?)", (41, OTHER, 9, "worker_bound", None, 50))
    conn.close()


EXPECTED = {
    "task": {"id": CARD, "title": "synthetic card", "body": "GOAL: g\nTESTS: 0000000\nação", "status": "running",
             "assignee": "developer", "workspace_path": "/tmp/synthetic-wt", "branch_name": "synthetic/branch",
             "model_override": "claude-sonnet-5-5", "provider_override": None},
    "parents": [PARENT_A, PARENT_B],
    "runs": [
        {"id": 5, "profile": "developer", "status": "done", "outcome": "blocked", "summary": "wait", "error": None,
         "metadata": {"k": [1, {"x": None}]}, "worker_pid": 4241, "started_at": 100, "ended_at": 150},
        {"id": 6, "profile": "developer", "status": "done", "outcome": "crashed", "summary": None, "error": "boom",
         "metadata": None, "worker_pid": None, "started_at": 100, "ended_at": 120},
        {"id": 7, "profile": "developer", "status": "running", "outcome": None, "summary": None, "error": None,
         "metadata": None, "worker_pid": 4242, "started_at": 200, "ended_at": None},
    ],
    "events": [
        {"kind": "created", "payload": {"assignee": "developer"}, "created_at": 100, "run_id": None},
        {"kind": "claimed", "payload": None, "created_at": 100, "run_id": 5},
        {"kind": "heartbeat", "payload": {"n": 1}, "created_at": 300, "run_id": 7},
        {"kind": "heartbeat", "payload": {"n": 2}, "created_at": 300, "run_id": 7},
    ],
}


@pytest.fixture
def board(tmp_path):
    folder = tmp_path / "board"
    folder.mkdir()
    path = folder / "kanban.db"
    create_board(path)
    _fill(path)
    return path


def _later(seconds=5.0):
    return time.monotonic() + seconds


def _fingerprint(path: Path):
    with sqlite3.connect(path) as conn:
        master = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
    conn.close()
    return hashlib.sha256(path.read_bytes()).hexdigest(), master, sorted(p.name for p in path.parent.iterdir())


# --- Acceptance 2: read_card, read-only, deadline and errors ------------------------------------


def test_read_card_returns_the_projection_in_hermes_order(reader, board):
    assert reader.read_card(board, CARD, _later()) == EXPECTED


def test_read_card_returns_exactly_the_contract_keys(reader, board):
    card = reader.read_card(board, CARD, _later())
    assert tuple(card) == TOP_KEYS
    assert tuple(card["task"]) == TASK_KEYS
    assert all(tuple(run) == RUN_KEYS for run in card["runs"])
    assert "current_run_id" not in card["task"]
    assert all("id" not in event for event in card["events"])


def test_read_card_reads_another_card_of_the_same_board(reader, board):
    card = reader.read_card(board, OTHER, _later())
    assert card["task"]["id"] == OTHER
    assert card["parents"] == [CARD]
    assert [run["id"] for run in card["runs"]] == [9]


def test_read_card_leaves_the_file_and_the_folder_untouched(reader, board):
    before = _fingerprint(board)
    reader.read_card(board, CARD, _later())
    with pytest.raises(reader.NotFound):
        reader.read_card(board, MISSING, _later())
    assert _fingerprint(board) == before


def test_a_missing_card_is_not_found_and_not_a_read_error(reader, board):
    with pytest.raises(reader.NotFound) as caught:
        reader.read_card(board, MISSING, _later())
    assert not isinstance(caught.value, reader.ReadError)


def test_a_missing_file_is_a_read_error_and_creates_nothing(reader, tmp_path):
    path = tmp_path / "nowhere" / "kanban.db"
    path.parent.mkdir()
    with pytest.raises(reader.ReadError) as caught:
        reader.read_card(path, CARD, _later())
    assert caught.value.reason != "deadline"
    assert str(path) not in str(caught.value)
    assert list(path.parent.iterdir()) == []


@pytest.mark.parametrize("skip", [{"skip_table": "task_events"}, {"skip_table": "task_links"},
                                  {"skip_column": "tasks.branch_name"}, {"skip_column": "task_runs.metadata"},
                                  {"skip_column": "task_events.run_id"}])
def test_a_missing_table_or_column_is_incompatible(reader, tmp_path, skip):
    path = tmp_path / "kanban.db"
    create_board(path, **skip)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO tasks (id) VALUES (?)", (CARD,))
    conn.close()
    with pytest.raises(reader.ReadError) as caught:
        reader.read_card(path, CARD, _later())
    assert caught.value.reason == "incompatible"


@pytest.mark.parametrize("sql", [
    "UPDATE task_runs SET metadata = '{not json' WHERE id = 5",
    "UPDATE task_events SET payload = '[1,' WHERE id = 30",
    "UPDATE tasks SET body = CAST(X'47c328ff' AS TEXT) WHERE id = 't_0000abcd'",
    "UPDATE task_runs SET summary = CAST(X'ff' AS TEXT) WHERE id = 7",
])
def test_invalid_json_or_invalid_text_is_a_visible_read_error(reader, board, sql):
    with sqlite3.connect(board) as conn:
        conn.execute(sql)
    conn.close()
    with pytest.raises(reader.ReadError) as caught:
        reader.read_card(board, CARD, _later())
    assert caught.value.reason not in ("deadline", "")


def _hold(path: Path, setup: list[str], ready: threading.Event, release: threading.Event):
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    for sql in setup:
        conn.execute(sql)
    ready.set()
    release.wait(30)
    conn.execute("ROLLBACK")
    conn.close()


def _assert_deadline_under_a_lock(reader, path: Path, setup: list[str]):
    ready, release = threading.Event(), threading.Event()
    holder = threading.Thread(target=_hold, args=(path, setup, ready, release))
    holder.start()
    try:
        assert ready.wait(10)
        started = time.monotonic()
        with pytest.raises(reader.ReadError) as caught:
            reader.read_card(path, CARD, started + 1.5)
        took = time.monotonic() - started
    finally:
        release.set()
        holder.join(30)
    assert caught.value.reason == "deadline"
    assert took <= 1.5 + 1.0, f"took {took:.2f}s"


def test_a_rollback_journal_lock_ends_in_deadline_within_the_deadline(reader, board):
    _assert_deadline_under_a_lock(reader, board, ["BEGIN EXCLUSIVE", "UPDATE tasks SET title = 'x'"])


def test_a_wal_exclusive_lock_ends_in_deadline_within_the_deadline(reader, board):
    with sqlite3.connect(board) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    conn.close()
    _assert_deadline_under_a_lock(reader, board, ["PRAGMA locking_mode=EXCLUSIVE", "BEGIN IMMEDIATE",
                                                  "UPDATE tasks SET title = 'x'"])


def test_a_wal_board_without_shm_in_a_read_only_folder_is_a_read_error_not_deadline(reader, board):
    with sqlite3.connect(board) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    conn.close()
    folder = board.parent
    assert sorted(p.name for p in folder.iterdir()) == ["kanban.db"], "the WAL files must be gone after the close"
    folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        started = time.monotonic()
        with pytest.raises(reader.ReadError) as caught:
            reader.read_card(board, CARD, started + 5)
        assert time.monotonic() - started < 5
        assert caught.value.reason != "deadline"
        assert sorted(p.name for p in folder.iterdir()) == ["kanban.db"]
    finally:
        folder.chmod(stat.S_IRWXU)


# --- Acceptance 3: db_runner -------------------------------------------------------------------


def _runner(reader, board_env, path, seen=None):
    def resolve(board):
        if seen is not None:
            seen.append(board)
        return path
    return reader.db_runner(board_env, _later(), resolve=resolve)


def test_db_runner_answers_show_of_its_board_with_the_projection_as_json(reader, kanban, board):
    seen = []
    runner = _runner(reader, "alpha", board, seen)
    done = runner(kanban.show_argv("alpha", CARD), kanban.TIMEOUT_SECONDS)
    assert (done.returncode, done.stderr) == (0, "")
    assert json.loads(done.stdout) == EXPECTED
    assert seen == ["alpha"]
    assert runner.failure == ""


def test_db_runner_reads_another_card_of_the_same_board(reader, kanban, board):
    done = _runner(reader, "alpha", board)(kanban.show_argv("alpha", OTHER), 12)
    assert done.returncode == 0
    assert json.loads(done.stdout)["task"]["id"] == OTHER


def test_db_runner_reports_a_missing_card_like_hermes(reader, kanban, board):
    done = _runner(reader, "alpha", board)(kanban.show_argv("alpha", MISSING), 12)
    assert (done.returncode, done.stdout, done.stderr) == (1, "", f"no such task: {MISSING}")


@pytest.mark.parametrize("argv", [
    ["hermes", "kanban", "--board", "beta", "show", CARD, "--json"],
    ["hermes", "kanban", "--board", "alpha", "show", "t_0000ABCD", "--json"],
    ["hermes", "kanban", "--board", "alpha", "show", "t_000abcd", "--json"],
    ["hermes", "kanban", "--board", "alpha", "show", "t_0000abcd0", "--json"],
    ["hermes", "kanban", "--board", "alpha", "show", "../t_0000abcd", "--json"],
    ["hermes", "kanban", "--board", "alpha", "show", CARD],
    ["hermes", "kanban", "--board", "alpha", "comment", CARD, "x"],
    ["hermes", "kanban", "show", CARD, "--json"],
    ["gh", "pr", "view", "1"],
])
def test_db_runner_refuses_another_board_a_malformed_id_or_another_command(reader, board, argv):
    seen = []
    done = _runner(reader, "alpha", board, seen)(argv, 12)
    assert done.returncode != 0
    assert done.stdout == ""
    assert seen == []


@pytest.mark.parametrize("board_env", [None, "", "Alpha", "../alpha", "alpha/x", " alpha"])
def test_db_runner_refuses_everything_when_the_worker_board_is_not_a_normalized_slug(reader, kanban, board, board_env):
    seen = []
    runner = _runner(reader, board_env, board, seen)
    done = runner(kanban.show_argv(board_env or "alpha", CARD), 12)
    assert done.returncode != 0
    assert seen == []
    assert runner.failure != ""


def test_db_runner_keeps_the_reason_of_its_last_failure(reader, kanban, tmp_path):
    path = tmp_path / "kanban.db"
    create_board(path, skip_table="task_events")
    runner = _runner(reader, "alpha", path)
    done = runner(kanban.show_argv("alpha", CARD), 12)
    assert done.returncode != 0
    assert runner.failure == "incompatible"


def test_db_runner_hides_the_path_when_resolving_it_fails(reader, kanban):
    def resolve(board):
        raise ValueError("/Users/someone/private/kanban.db")
    runner = reader.db_runner("alpha", _later(), resolve=resolve)
    done = runner(kanban.show_argv("alpha", CARD), 12)
    assert done.returncode != 0
    assert "/Users/someone" not in done.stdout + done.stderr + runner.failure


def test_db_runner_reports_deadline_when_its_deadline_has_passed(reader, kanban, board):
    runner = reader.db_runner("alpha", time.monotonic() - 1, resolve=lambda b: board)
    done = runner(kanban.show_argv("alpha", CARD), 12)
    assert done.returncode != 0
    assert runner.failure == "deadline"


def test_the_projection_feeds_every_reader_of_show_json(reader, kanban, board):
    """merge.parse_card, kanban.run_is_live and the plan-review readers get what they read today."""
    merge = importlib.import_module("conveyor.merge")
    text = _runner(reader, "alpha", board)(kanban.show_argv("alpha", CARD), 12).stdout
    card = merge.parse_card(text)
    assert (card.task_id, card.status, card.workspace, card.body) == (
        CARD, "running", "/tmp/synthetic-wt", EXPECTED["task"]["body"])
    assert [(run.id, run.profile, run.outcome, run.summary) for run in card.runs] == [
        (5, "developer", "blocked", "wait"), (6, "developer", "crashed", ""), (7, "developer", "", "")]
    assert card.runs[0].metadata == {"k": [1, {"x": None}]}
    assert [(event.kind, event.run_id) for event in card.events] == [
        ("created", None), ("claimed", 5), ("heartbeat", 7), ("heartbeat", 7)]
    assert kanban.run_is_live(text, "7") is True
    assert kanban.run_is_live(text, "5") is False
    data = json.loads(text)
    assert {"id", "body", "status"} <= set(data["task"])
    assert {"id", "outcome", "profile", "metadata", "summary", "ended_at"} <= set(data["runs"][0])
    assert {"kind", "run_id"} <= set(data["events"][0])
    assert isinstance(data["parents"], list)


def test_the_reader_imports_no_hermes_at_module_load(reader):
    source = Path(reader.__file__).read_text(encoding="utf-8")
    top = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert not any("hermes_cli" in line for line in top), "import hermes_cli.kanban_db only inside db_path"
    assert "subprocess" not in source
    assert "kanban_db.connect" not in source and "kbc.connect" not in source


def test_db_path_resolves_through_hermes_kanban_db_path(reader, monkeypatch, tmp_path):
    import types
    calls = []
    fake = types.ModuleType("hermes_cli.kanban_db")
    fake.kanban_db_path = lambda board=None: calls.append(board) or tmp_path / f"{board}.db"
    monkeypatch.setitem(sys.modules, "hermes_cli", types.ModuleType("hermes_cli"))
    monkeypatch.setitem(sys.modules, "hermes_cli.kanban_db", fake)
    assert reader.db_path("alpha") == tmp_path / "alpha.db"
    assert calls == ["alpha"]
