"""A dispatch tick rolls back a partial creation, including its event."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
hermes_source = Path.home() / ".hermes" / "hermes-agent"
if hermes_source.is_dir() and str(hermes_source) not in sys.path:
    sys.path.append(str(hermes_source))

# Match the shared fixture module's optional dependencies before importing it.
pytest.importorskip("hermes_cli.kanban_db", reason="the Hermes source is not installed")
pytest.importorskip("hermes_cli.kanban_db_connect")
pytest.importorskip("hermes_cli.kanban_db_schedule")
pytest.importorskip("hermes_cli.kanban_db_boards")
from test_improvement import Context, factory, kb  # noqa: E402, F401 (shared disposable board fixture)


def test_an_explicit_null_setting_leaves_the_feature_off_without_warning(factory, caplog):
    ctx = Context({"improvement": None})
    factory.plugin.register(ctx)
    ctx.hooks["on_kanban_dispatch_tick"](board="default", dry_run=False, outcome="idle")
    assert factory.made() == []
    assert not [record for record in caplog.records if record.name == "conveyor"]


def test_a_failed_creation_rolls_back_and_keeps_existing_data(factory, monkeypatch, caplog):
    # Local SQLite only; no subprocess, waiting or network.
    def snapshot():
        return tuple(
            list(factory.conn.execute(query))
            for query in ("SELECT * FROM tasks ORDER BY id", "SELECT * FROM task_events ORDER BY id")
        )

    before = snapshot()
    create = kb.create_task
    attempts = []

    def fail_after_create(conn, **kwargs):
        attempts.append(create(conn, **kwargs))
        raise RuntimeError("synthetic private detail")

    with monkeypatch.context() as patch:
        patch.setattr(kb, "create_task", fail_after_create)
        assert factory.tick() == []
    assert len(attempts) == 1
    assert snapshot() == before
    warnings = [record.getMessage() for record in caplog.records if record.name == "conveyor"]
    assert warnings == ["conveyor: improvement tick failed: RuntimeError"]

    assert len(factory.tick()) == 1
