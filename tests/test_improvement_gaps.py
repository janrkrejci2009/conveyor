"""Dispatch regressions on a disposable board; no network or concurrency waits."""

import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from time import time
from types import SimpleNamespace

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
from test_improvement import PREFIX, factory, kb, kbc  # noqa: E402, F401 (shared board fixture)


def test_a_moving_todo_of_another_profile_unblocks_counted_work(factory):
    root = factory.card("outside-worker", status="ready")
    middle = factory.card("outside-worker", status="todo", parents=[root])
    factory.card("developer", status="todo", parents=[middle])
    factory.age(120)

    assert factory.tick() == []


@pytest.mark.parametrize("status, same_day", [("blocked", False), ("archived", True)],
                         ids=["open-on-another-day", "archived-today"])
def test_a_card_committed_before_the_write_transaction_takes_the_quota(factory, monkeypatch, status, same_day):
    now = time()
    day = date.fromtimestamp(now).isoformat() if same_day else "2000-01-01"
    key = f"{PREFIX}default:{day}"
    write_txn = kb.write_txn
    inserted = []

    with monkeypatch.context() as patch:
        # Use a stable local day even if the tick runs across midnight.
        patch.setattr(factory.plugin.improvement, "time", SimpleNamespace(time=lambda: now))

        def open_transaction_after_other_writer(conn):
            # Interleave one commit after the first quota read but before the lock.
            patch.setattr(kb, "write_txn", write_txn)
            with closing(kbc.connect(board="default")) as other:
                inserted.append(factory.card("outside-worker", status=status, key=key, conn=other))
            return write_txn(conn)

        patch.setattr(kb, "write_txn", open_transaction_after_other_writer)
        made = factory.tick()

    assert len(inserted) == 1
    assert made == inserted
