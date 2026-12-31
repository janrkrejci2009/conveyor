"""Acceptance tests for `hermes conveyor waits` and flow_reader (written by the Architect; frozen TESTS commit).

The command reads one board file read-only, turns the events of every blocked or triage card into
wait episodes with flow_waits.derive_waits, and prints the open waits with their age.
Boards are SQLite files in tmp_path with the DDL of `tasks` and `task_events` copied here, because
the CI of this repo has no Hermes; hermes_cli.kanban_db is a fake module. Every id, board and
text here is invented; times are small integers.
"""

import argparse
import json
import re
import sqlite3
import sys
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
B1 = "b-um"
B2 = "b-dois"
NOW = 1_000_000
MARK = "SEGREDO-MARCADOR-777"
A, B, C, D = "t_0000000a", "t_0000000b", "t_0000000c", "t_0000000d"
INITIAL = {"reason": "initial_status", "status": "blocked", "actor": "architect"}
ROW_KEYS = {"board", "task_id", "event_id", "tipo", "idade_s"}
TOP_KEYS = {"esperas", "indeterminados", "rejeitados", "sem_linha"}

# Literal DDL (reduced to the columns this feature reads) of the Hermes board.
DDL_TASKS = (
    "CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT, assignee TEXT, "
    "status TEXT NOT NULL, created_at INTEGER NOT NULL)"
)
DDL_EVENTS = (
    "CREATE TABLE task_events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
    "run_id INTEGER, kind TEXT NOT NULL, payload TEXT, created_at INTEGER NOT NULL)"
)


def flow_reader():
    from conveyor import flow_reader as module

    return module


def P(value):
    return json.dumps(value)


def seed(path, cards, events, *, tables=True):
    """cards: {task_id: status}; events: [(task_id, kind, payload_text_or_None, created_at)] in id order."""
    conn = sqlite3.connect(path)
    conn.execute(DDL_TASKS)
    if tables:
        conn.execute(DDL_EVENTS)
    for task_id, status in cards.items():
        conn.execute("INSERT INTO tasks (id, title, status, created_at) VALUES (?, 'x', ?, 0)", (task_id, status))
    if tables:
        for task_id, kind, payload, created_at in events:
            conn.execute(
                "INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?, NULL, ?, ?, ?)",
                (task_id, kind, payload, created_at),
            )
    conn.commit()
    conn.close()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    monkeypatch.delenv("HERMES_KANBAN_BOARD", raising=False)
    monkeypatch.setattr(time, "time", lambda: NOW + 0.7)


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    """A fake hermes_cli.kanban_db. Like the real resolver, it honors the pin of HERMES_KANBAN_DB for any board."""
    import os

    boards = {}
    fake = types.ModuleType("hermes_cli.kanban_db")

    def kanban_db_path(board=None):
        if not isinstance(board, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", board):
            raise ValueError("invalid board slug")
        pinned = os.environ.get("HERMES_KANBAN_DB")
        if pinned:
            return Path(pinned)
        return boards.get(board, tmp_path / f"{board}.db")

    fake.kanban_db_path = kanban_db_path
    package = types.ModuleType("hermes_cli")
    package.kanban_db = fake
    monkeypatch.setitem(sys.modules, "hermes_cli", package)
    monkeypatch.setitem(sys.modules, "hermes_cli.kanban_db", fake)
    return boards


def run(argv, capsys):
    """Parse and run `hermes conveyor <argv>` through the registered CLI; return (exit code, stdout, stderr)."""
    import conveyor

    parser = argparse.ArgumentParser(prog="hermes conveyor")
    conveyor.setup_cli(parser)
    args = parser.parse_args(argv)
    code = conveyor.handle_cli(args)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def waits_json(board, capsys):
    code, out, err = run(["waits", "--board", board, "--json"], capsys)
    assert code == 0 and err == ""
    return json.loads(out)


def ro_connect(path):
    return sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)


# --- read_events -----------------------------------------------------------------------------


def test_read_events_returns_only_events_of_blocked_and_triage_cards_in_id_order(tmp_path):
    path = tmp_path / "b.db"
    seed(path, {A: "blocked", B: "triage", C: "ready", D: "done"}, [
        (A, "blocked", P({"kind": "needs_input"}), 10),
        (C, "blocked", P({"kind": "needs_input"}), 11),
        (B, "block_loop_detected", P({"reason": "loop"}), 12),
        (D, "completed", None, 13),
        (A, "heartbeat", None, 14),
    ])
    with ro_connect(path) as conn:
        events = flow_reader().read_events(conn, B1)
    assert [(e["task_id"], e["kind"], e["event_id"]) for e in events] == [
        (A, "blocked", 1), (B, "block_loop_detected", 3), (A, "heartbeat", 5)]
    assert all(set(e) == {"board", "task_id", "event_id", "kind", "payload", "run_id", "created_at"} for e in events)
    assert {e["board"] for e in events} == {B1}
    assert events[0]["payload"] == {"kind": "needs_input"} and events[0]["created_at"] == 10
    assert events[0]["run_id"] is None


def test_read_events_is_an_empty_list_when_nothing_is_blocked(tmp_path):
    path = tmp_path / "b.db"
    seed(path, {A: "ready", B: "done"}, [(A, "blocked", P({"kind": "needs_input"}), 10), (A, "unblocked", None, 11)])
    with ro_connect(path) as conn:
        assert flow_reader().read_events(conn, B1) == []


def test_read_events_is_none_on_any_sqlite_error(tmp_path):
    path = tmp_path / "b.db"
    seed(path, {A: "blocked"}, [], tables=False)
    with ro_connect(path) as conn:
        assert flow_reader().read_events(conn, B1) is None
    assert flow_reader().read_events(sqlite3.connect(":memory:"), B1) is None


def test_read_events_payload_null_or_empty_is_none_and_unreadable_json_is_not_a_dict(tmp_path):
    path = tmp_path / "b.db"
    nested = "[" * 100_000 + "]" * 100_000
    seed(path, {A: "blocked"}, [
        (A, "heartbeat", None, 1),
        (A, "heartbeat", "", 2),
        (A, "heartbeat", P({"k": 1}), 3),
        (A, "heartbeat", "{not json", 4),
        (A, "heartbeat", nested, 5),
    ])
    with ro_connect(path) as conn:
        payloads = [e["payload"] for e in flow_reader().read_events(conn, B1)]
    assert payloads[0] is None and payloads[1] is None
    assert payloads[2] == {"k": 1}
    assert not isinstance(payloads[3], dict) and payloads[3] is not None
    assert not isinstance(payloads[4], dict) and payloads[4] is not None


def test_flow_reader_only_reads(tmp_path):
    source = (ROOT / "flow_reader.py").read_text(encoding="utf-8")
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|PRAGMA|VACUUM)\b", source)
    assert "mode=ro" in source


# --- the command: what is listed --------------------------------------------------------------


def test_waits_lists_an_open_block_with_its_age(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input", "reason": "pergunta"}), NOW - 90)])
    data = waits_json(B1, capsys)
    assert data == {
        "esperas": [{"board": B1, "task_id": A, "event_id": 1, "tipo": "bloqueio", "idade_s": 90}],
        "indeterminados": 0, "rejeitados": 0, "sem_linha": 0,
    }


def test_waits_a_card_in_triage_appears_with_block_loop_detected(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "triage"}, [(A, "block_loop_detected", P({"reason": "loop"}), NOW - 30)])
    data = waits_json(B1, capsys)
    assert [(r["task_id"], r["tipo"], r["idade_s"]) for r in data["esperas"]] == [(A, "triage", 30)]


def test_waits_a_card_that_gave_up_and_stays_blocked_appears(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [(A, "gave_up", P({"retry_status": "ready"}), NOW - 5)])
    data = waits_json(B1, capsys)
    assert [(r["tipo"], r["idade_s"]) for r in data["esperas"]] == [("gave_up", 5)]


def test_waits_cards_already_released_or_back_in_todo_or_ready_do_not_appear(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "ready", B: "todo", C: "running"}, [
        (A, "blocked", P({"kind": "needs_input"}), NOW - 500),
        (A, "unblocked", None, NOW - 400),
        (B, "gave_up", P({"retry_status": "ready"}), NOW - 300),
        (C, "blocked", P({"kind": "dependency"}), NOW - 200),
        (C, "unblocked", None, NOW - 100),
    ])
    assert waits_json(B1, capsys) == {"esperas": [], "indeterminados": 0, "rejeitados": 0, "sem_linha": 0}


def test_waits_a_blocked_card_whose_wait_was_released_is_out_of_esperas_and_counted_in_sem_linha(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [
        (A, "blocked", P({"kind": "needs_input"}), NOW - 500),
        (A, "unblocked", None, NOW - 400),
        (A, "status", P({"status": "blocked"}), NOW - 300),
    ])
    assert waits_json(B1, capsys) == {"esperas": [], "indeterminados": 0, "rejeitados": 0, "sem_linha": 1}


def test_waits_cards_created_blocked_or_in_triage_or_moved_by_the_panel_are_counted_not_silent(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked", B: "triage", C: "blocked", D: "blocked"}, [
        (A, "created", P({"assignee": "developer"}), NOW - 900),
        (A, "blocked", P(INITIAL), NOW - 900),
        (B, "created", P({"assignee": "architect"}), NOW - 800),
        (C, "status", P({"status": "blocked"}), NOW - 700),
        (D, "blocked", P({"kind": "needs_input"}), NOW - 60),
    ])
    data = waits_json(B1, capsys)
    assert [r["task_id"] for r in data["esperas"]] == [D]
    assert data["sem_linha"] == 3 and data["indeterminados"] == 0 and data["rejeitados"] == 0


def test_waits_payload_null_or_empty_is_a_normal_open_wait(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked", B: "blocked"}, [(A, "blocked", None, NOW - 90), (B, "blocked", "", NOW - 40)])
    data = waits_json(B1, capsys)
    assert [(r["task_id"], r["tipo"], r["idade_s"]) for r in data["esperas"]] == [(A, "bloqueio", 90), (B, "bloqueio", 40)]
    assert data["indeterminados"] == 0 and data["rejeitados"] == 0 and data["sem_linha"] == 0


@pytest.mark.parametrize("raw", ["{not json", "[" * 100_000 + "]" * 100_000], ids=["invalid-json", "nested-json"])
def test_waits_unreadable_payload_is_indeterminate_not_rejected_and_never_crashes(hermes, capsys, raw):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [(A, "blocked", raw, NOW - 90)])
    data = waits_json(B1, capsys)
    assert data == {"esperas": [], "indeterminados": 1, "rejeitados": 0, "sem_linha": 1}


def test_waits_two_boards_do_not_mix(hermes, tmp_path, capsys):
    hermes[B1] = tmp_path / "um.db"
    hermes[B2] = tmp_path / "dois.db"
    seed(hermes[B1], {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 10)])
    seed(hermes[B2], {B: "blocked"}, [(B, "blocked", P({"kind": "dependency"}), NOW - 20)])
    one, two = waits_json(B1, capsys), waits_json(B2, capsys)
    assert [(r["board"], r["task_id"]) for r in one["esperas"]] == [(B1, A)]
    assert [(r["board"], r["task_id"]) for r in two["esperas"]] == [(B2, B)]


def test_waits_orders_the_oldest_first_with_unknown_age_last(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked", B: "blocked", C: "blocked", D: "blocked"}, [
        (A, "blocked", P({"kind": "needs_input"}), NOW - 50),
        (B, "blocked", P({"kind": "needs_input"}), NOW - 500),
        (C, "blocked", P({"kind": "needs_input"}), NOW + 500),
        (D, "blocked", P({"kind": "needs_input"}), NOW - 50),
    ])
    rows = waits_json(B1, capsys)["esperas"]
    assert [(r["task_id"], r["idade_s"]) for r in rows] == [(B, 500), (A, 50), (D, 50), (C, None)]


def test_waits_age_uses_the_integer_clock_of_the_command(hermes, capsys, monkeypatch):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 90)])
    monkeypatch.setattr(time, "time", lambda: NOW + 1000.9)
    row = waits_json(B1, capsys)["esperas"][0]
    assert row["idade_s"] == 1090 and isinstance(row["idade_s"], int)


# --- the command: output ------------------------------------------------------------------------


def test_waits_json_has_exactly_the_documented_keys(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 90)])
    data = waits_json(B1, capsys)
    assert set(data) == TOP_KEYS
    assert all(set(row) == ROW_KEYS for row in data["esperas"])


def test_waits_empty_board_exits_zero_in_both_formats(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "done"}, [])
    code, out, err = run(["waits", "--board", B1], capsys)
    assert (code, err) == (0, "") and out == "indeterminados=0 rejeitados=0 sem_linha=0\n"
    code, out, err = run(["waits", "--board", B1, "--json"], capsys)
    assert (code, err) == (0, "")
    assert json.loads(out) == {"esperas": [], "indeterminados": 0, "rejeitados": 0, "sem_linha": 0}


def test_waits_text_is_a_short_table_then_the_counts(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked", B: "blocked", C: "blocked"}, [
        (A, "blocked", P({"kind": "needs_input"}), NOW - 90),
        (B, "block_loop_detected", P({"reason": "loop"}), NOW + 500),
        (C, "blocked", P(INITIAL), NOW - 10),
    ])
    code, out, err = run(["waits", "--board", B1], capsys)
    assert (code, err) == (0, "")
    assert out == (
        "task_id  tipo  idade_s  event_id\n"
        f"{A}  bloqueio  90  1\n"
        f"{B}  triage  ?  2\n"
        "indeterminados=0 rejeitados=0 sem_linha=1\n"
    )


def test_waits_never_prints_payload_text(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked", B: "blocked", C: "blocked"}, [
        (A, "blocked", P({"kind": "needs_input", "reason": MARK}), NOW - 90),
        (B, "blocked", '{"reason": "' + MARK + '", broken', NOW - 80),
        (C, "blocked", P({**INITIAL, "reason": MARK}), NOW - 70),
    ])
    for argv in (["waits", "--board", B1], ["waits", "--board", B1, "--json"]):
        code, out, err = run(argv, capsys)
        assert code == 0 and MARK not in out and MARK not in err


# --- the command: unavailable, resolver and read-only ---------------------------------------------


def test_waits_missing_table_is_unavailable_exit_1_with_the_exact_line(hermes, capsys):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [], tables=False)
    for argv in (["waits", "--board", B1], ["waits", "--board", B1, "--json"]):
        assert run(argv, capsys) == (1, "indisponível\n", "")


def test_waits_missing_board_file_is_unavailable_and_creates_nothing(hermes, tmp_path, capsys):
    path = tmp_path / f"{B1}.db"
    assert not path.exists()
    assert run(["waits", "--board", B1], capsys) == (1, "indisponível\n", "")
    assert not path.exists() and not list(tmp_path.glob("*.db*"))


def test_waits_opens_the_board_with_a_read_only_uri(hermes, tmp_path, capsys, monkeypatch):
    path = sys.modules["hermes_cli.kanban_db"].kanban_db_path(B1)
    seed(path, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 90)])
    real = sqlite3.connect
    seen = []

    def spy(*args, **kwargs):
        conn = real(*args, **kwargs)
        target = args[0] if args else kwargs["database"]
        try:
            conn.execute("CREATE TABLE probe (x)")
            outcome = "wrote"
        except sqlite3.OperationalError as error:
            outcome = str(error)
        seen.append((target, kwargs.get("uri"), outcome))
        return conn

    monkeypatch.setattr(sqlite3, "connect", spy)
    assert run(["waits", "--board", B1], capsys)[0] == 0
    assert seen == [(f"{Path(path).absolute().as_uri()}?mode=ro", True, "attempt to write a readonly database")]


def test_waits_resolves_the_path_with_the_hermes_resolver_for_the_board_given(hermes, tmp_path, capsys):
    hermes[B1] = tmp_path / "um.db"
    hermes[B2] = tmp_path / "dois.db"
    seed(hermes[B1], {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 10)])
    seed(hermes[B2], {B: "blocked"}, [(B, "blocked", P({"kind": "needs_input"}), NOW - 20)])
    assert [r["task_id"] for r in waits_json(B2, capsys)["esperas"]] == [B]


def test_waits_a_worker_pin_of_another_board_is_unavailable(hermes, tmp_path, capsys, monkeypatch):
    pinned = tmp_path / "pinned.db"
    seed(pinned, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 10)])
    monkeypatch.setenv("HERMES_KANBAN_DB", str(pinned))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", B1)
    assert run(["waits", "--board", B2], capsys) == (1, "indisponível\n", "")
    assert run(["waits", "--board", B2, "--json"], capsys) == (1, "indisponível\n", "")


def test_waits_a_worker_pin_without_a_pinned_board_name_is_unavailable(hermes, tmp_path, capsys, monkeypatch):
    pinned = tmp_path / "pinned.db"
    seed(pinned, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 10)])
    monkeypatch.setenv("HERMES_KANBAN_DB", str(pinned))
    assert run(["waits", "--board", B1], capsys) == (1, "indisponível\n", "")


def test_waits_a_worker_pin_of_the_same_board_reads_the_pinned_file(hermes, tmp_path, capsys, monkeypatch):
    pinned = tmp_path / "pinned.db"
    seed(pinned, {A: "blocked"}, [(A, "blocked", P({"kind": "needs_input"}), NOW - 10)])
    monkeypatch.setenv("HERMES_KANBAN_DB", str(pinned))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", B1)
    assert [r["task_id"] for r in waits_json(B1, capsys)["esperas"]] == [A]


def test_waits_a_resolver_that_raises_is_unavailable(hermes, capsys, monkeypatch):
    def boom(board=None):
        raise ValueError("invalid board slug")

    monkeypatch.setattr(sys.modules["hermes_cli.kanban_db"], "kanban_db_path", boom)
    assert run(["waits", "--board", B1], capsys) == (1, "indisponível\n", "")


def test_waits_without_hermes_installed_is_unavailable(capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_cli.kanban_db", None)
    monkeypatch.delitem(sys.modules, "hermes_cli", raising=False)
    assert run(["waits", "--board", B1], capsys) == (1, "indisponível\n", "")


def test_waits_an_invalid_board_slug_is_unavailable(hermes, capsys):
    assert run(["waits", "--board", "Nao Existe/../x"], capsys) == (1, "indisponível\n", "")


def test_waits_needs_a_board_and_an_empty_board_is_unavailable(hermes, capsys):
    import conveyor

    parser = argparse.ArgumentParser(prog="hermes conveyor")
    conveyor.setup_cli(parser)
    with pytest.raises(SystemExit) as error:
        parser.parse_args(["waits"])
    assert error.value.code == 2
    capsys.readouterr()
    assert run(["waits", "--board", ""], capsys) == (1, "indisponível\n", "")


# --- registration, usage and docs -------------------------------------------------------------------


def test_usage_line_names_waits_and_the_other_commands(capsys):
    code, out, err = run([], capsys)
    assert code == 2
    assert out.startswith("Usage: hermes conveyor {doctor ")
    assert "merge {dry-run" in out and "waits --board" in out


def test_flow_reader_follows_the_setup_parser_and_handle_pattern():
    module = flow_reader()
    assert callable(module.setup_parser) and callable(module.handle) and callable(module.read_events)
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="conveyor_command")
    module.setup_parser(commands)
    args = parser.parse_args(["waits", "--board", B1, "--json"])
    assert (args.conveyor_command, args.board, args.json) == ("waits", B1, True)
    other = types.SimpleNamespace(conveyor_command="doctor")
    assert module.handle(other) == 2


def test_the_reference_documents_the_command_and_its_counts():
    text = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    assert "`hermes conveyor waits --board <board> [--json]`" in text
    for token in ("indeterminados", "rejeitados", "sem_linha", "indisponível"):
        assert f"`{token}`" in text, token
    assert "episode" in text and "HERMES_KANBAN_DB" in text


def test_the_changelog_lists_the_command():
    assert "`hermes conveyor waits" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
