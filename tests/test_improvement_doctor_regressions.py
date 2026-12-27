"""Local SQLite regressions for the improvement doctor (no subprocesses or network)."""

import sys
from contextlib import closing
from pathlib import Path

from conveyor import doctor

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_improvement_doctor import INVALID, PREFIX, STUCK, mine, world  # noqa: E402, F401


def test_corrupt_database_is_reported_without_changing_it(world):
    world.settle()
    path = world.board_file()
    path.write_bytes(b"synthetic invalid SQLite header\n" * 100)
    before = (path.read_bytes(), path.stat().st_mtime_ns)

    first = world.report(idle_minutes=0)
    second = world.report(idle_minutes=0)

    assert first == second
    assert first.ok
    invalid = mine(first, INVALID)
    assert len(invalid) == 2
    assert any("`board`" in finding.message for finding in invalid)
    assert any("`idle_minutes`" in finding.message for finding in invalid)
    assert not mine(first, STUCK)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_named_board_uses_a_literal_key_prefix_and_escaped_database_path(world, monkeypatch):
    from hermes_cli.kanban_db_boards import create_board

    monkeypatch.setenv("HERMES_KANBAN_HOME", str(world.home.root / "local ?# database"))
    board = "sample_work"
    create_board(board)
    with closing(world.kbc.connect(board=board)) as conn:
        backlog = world.kb.create_task(conn, title="Synthetic backlog", initial_status="blocked")
        expected = world.kb.create_task(
            conn, title="Synthetic title", body="Synthetic body", initial_status="blocked",
            idempotency_key=f"{PREFIX}{board}:example",
        )
        ignored = world.kb.create_task(
            conn, title="Synthetic other title", initial_status="blocked",
            idempotency_key=f"{PREFIX}sample-work:example",
        )

    report = world.report(board=board, backlog_card=backlog)

    (finding,) = report.findings
    assert (finding.level, finding.code) == (doctor.Level.WARNING, STUCK)
    assert expected in finding.message and ignored not in finding.message
    assert "Synthetic" not in finding.message
