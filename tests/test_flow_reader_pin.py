"""Regression tests for board isolation with a normalized worker database pin."""

import argparse
import json
import os
import sqlite3
import sys
import types
from contextlib import closing
from pathlib import Path

import pytest


@pytest.mark.parametrize("pin_form", ["surrounding-whitespace", "home-relative"])
def test_waits_checks_normalized_pin_before_opening_database(
    pin_form, plugin, tmp_path, monkeypatch, capsys
):
    """Use local SQLite only; allow at most one second for a fixture DB lock."""
    pinned_board = "sample-source"
    other_board = "sample-target"
    path = tmp_path / "pinned.db"
    with closing(sqlite3.connect(path, timeout=1)) as conn:
        conn.executescript("""
            CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT);
            CREATE TABLE task_events (id INTEGER PRIMARY KEY, task_id TEXT,
                                      kind TEXT, payload TEXT, run_id INTEGER,
                                      created_at INTEGER);
            INSERT INTO tasks VALUES ('t_0000009a', 'blocked');
            INSERT INTO task_events VALUES (1, 't_0000009a', 'blocked', NULL, NULL, 50);
        """)
    original = path.read_bytes()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    raw_pin = f" \t{path}\n" if pin_form == "surrounding-whitespace" else "~/pinned.db"
    monkeypatch.setenv("HERMES_KANBAN_DB", raw_pin)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", pinned_board)
    monkeypatch.setattr(plugin.flow_reader.time, "time", lambda: 100)

    # Model Hermes's worker resolver: it returns the normalized pin for any board.
    package = types.ModuleType("hermes_cli")
    resolver = types.ModuleType("hermes_cli.kanban_db")
    resolver.kanban_db_path = lambda board: Path(os.environ["HERMES_KANBAN_DB"].strip()).expanduser()
    package.kanban_db = resolver
    monkeypatch.setitem(sys.modules, "hermes_cli", package)
    monkeypatch.setitem(sys.modules, "hermes_cli.kanban_db", resolver)

    real_connect = sqlite3.connect
    opened = []

    def connect(database, *, uri):
        opened.append((database, uri))
        return real_connect(database, uri=uri, timeout=1)

    monkeypatch.setattr(sqlite3, "connect", connect)
    parser = argparse.ArgumentParser()
    plugin.setup_cli(parser)

    def waits(board, *flags):
        code = plugin.handle_cli(parser.parse_args(["waits", "--board", board, *flags]))
        return code, *capsys.readouterr()

    assert [waits(other_board), waits(other_board, "--json")] == [(1, "indisponível\n", "")] * 2
    assert opened == []

    for _ in range(2):
        code, output, error = waits(pinned_board, "--json")
        assert (code, error) == (0, "")
        assert json.loads(output) == {
            "esperas": [{"board": pinned_board, "task_id": "t_0000009a",
                         "event_id": 1, "tipo": "bloqueio", "idade_s": 50}],
            "indeterminados": 0,
            "rejeitados": 0,
            "sem_linha": 0,
        }
    assert opened == [(f"{path.as_uri()}?mode=ro", True)] * 2
    assert path.read_bytes() == original
