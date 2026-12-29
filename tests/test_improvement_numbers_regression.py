"""Additional dispatch-hook cases on a disposable board; budget: 5 seconds per case."""

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
hermes_source = Path.home() / ".hermes" / "hermes-agent"
if hermes_source.is_dir() and str(hermes_source) not in sys.path:
    sys.path.append(str(hermes_source))
pytest.importorskip("hermes_cli.kanban_db", reason="the Hermes source is not installed")
pytest.importorskip("hermes_cli.kanban_db_connect")
pytest.importorskip("hermes_cli.kanban_db_dispatch")
from test_improvement_numbers import FAILED, HEADER, count, factory, kb, kbc, read, wait  # noqa: E402, F401


def test_manual_promotion_starts_the_wait(factory):
    task = factory.card(initial_status="blocked")
    assert kb.promote_task(factory.conn, task, actor="operator")[0]
    factory.claim(task)
    factory.settle()
    factory.stamp(task, "created", 500)
    factory.wait(task, ready=240, claimed=210, ready_kind="promoted_manual")
    assert wait(read(factory.tick())["espera antes da 1ª rodada"]) == (30, 30, [(task, 30)])


def test_ready_event_in_the_claim_second_but_after_the_claim_is_ignored(factory):
    task = factory.card()
    factory.block(task, "needs_input")
    assert kb.unblock_task(factory.conn, task)
    factory.settle()
    factory.wait(task, ready=240, claimed=210)
    with kb.write_txn(factory.conn):
        factory.conn.execute(
            "UPDATE task_events SET created_at = (SELECT created_at FROM task_events WHERE id = ?) WHERE id = ?",
            (factory.events(task, "claimed")[0], factory.events(task, "unblocked")[0]),
        )
    assert wait(read(factory.tick())["espera antes da 1ª rodada"]) == (30, 30, [(task, 30)])


@pytest.mark.parametrize("payload", [None, "", "null", "{}"])  # missing, empty, null and partial

def test_block_without_a_type_is_counted_as_untyped(factory, payload):
    task = factory.card()
    factory.block(task, "needs_input")
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE task_events SET payload = ? WHERE id = ?",
                             (payload, factory.events(task, "blocked")[0]))
    assert count(factory.numbers()["bloqueios sem tipo"]) == (1, [(task, 1)])


def test_malformed_event_payload_gets_a_fixed_notice_without_details(factory):
    task = factory.card()
    factory.back(task)
    factory.settle()
    marker = "synthetic malformed payload"
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE task_events SET payload = ? WHERE id = ?",
                             (marker, factory.events(task, "changes_requested")[0]))
    body = factory.tick()
    assert body.split("\n\n")[-1] == FAILED
    assert marker not in body


def test_failed_run_query_does_not_publish_partial_numbers_or_change_history(factory, monkeypatch):
    task = factory.card()
    factory.back(task)
    factory.settle()
    original = kb.get_task(factory.conn, task)
    events = factory.events(task, "changes_requested")
    connect = kbc.connect

    def deny_outcome(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_authorizer(lambda action, table, column, *_: sqlite3.SQLITE_DENY
                            if (action, table, column) == (sqlite3.SQLITE_READ, "task_runs", "outcome")
                            else sqlite3.SQLITE_OK)
        return conn

    monkeypatch.setattr(kbc, "connect", deny_outcome)
    body = factory.tick()
    assert body.split("\n\n")[-1] == FAILED
    assert factory.tick() == body  # a retry does not add a card or replace the first body
    assert kb.get_task(factory.conn, task).body == original.body
    assert factory.events(task, "changes_requested") == events


def test_invalid_task_id_is_not_rendered_as_card_text(factory, monkeypatch):
    marker = "not-a-task-id\n- synthetic line"
    with monkeypatch.context() as patch:
        patch.setattr(kb, "_new_task_id", lambda: marker)
        task = factory.card()
    factory.back(task)
    factory.settle()
    body = factory.tick()
    assert body.split("\n\n")[-1] == FAILED
    assert marker not in body


def test_binary_task_id_tied_with_text_gets_a_fixed_notice(factory, monkeypatch):
    text_id = factory.card()
    marker = b"t_aaaaaaaa"
    with monkeypatch.context() as patch:
        patch.setattr(kb, "_new_task_id", lambda: marker)
        binary_id = factory.card()
    factory.back(text_id)
    factory.back(binary_id)
    factory.settle()
    events = factory.events(binary_id, "changes_requested")
    body = factory.tick()
    assert body.split("\n\n")[-1] == FAILED
    assert marker.decode() not in body
    assert factory.tick() == body
    assert factory.events(binary_id, "changes_requested") == events


def test_fractional_waits_keep_exact_ranking_but_show_whole_minutes(factory):
    tasks = sorted(factory.card() for _ in range(4))
    for task in tasks:
        factory.claim(task)
    factory.settle()
    # Two pairs share their displayed minutes; the two middle waits average 30 minutes.
    with kb.write_txn(factory.conn):
        for task, seconds in zip(tasks, (1770.25, 1785.5, 1815.5, 1830.75)):
            factory.conn.execute(
                "UPDATE task_events SET created_at = "
                "(SELECT created_at FROM task_events WHERE id = ?) - ? WHERE id = ?",
                (factory.events(task, "claimed")[0], seconds, factory.events(task, "created")[0]),
            )
    assert wait(read(factory.tick())["espera antes da 1ª rodada"]) == (
        30, 30, [(tasks[3], 30), (tasks[2], 30), (tasks[1], 29), (tasks[0], 29)],
    )


def test_nonfinite_ready_time_gets_a_fixed_notice(factory):
    tasks = [factory.card() for _ in range(3)]
    for task in tasks:
        factory.claim(task)
    factory.settle()
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE task_events SET created_at = ? WHERE id = ?",
                             (float("-inf"), factory.events(tasks[0], "created")[0]))
    assert factory.tick().split("\n\n")[-1] == FAILED


def test_successful_tick_keeps_the_first_numbers_on_a_repeat(factory):
    task = factory.card()
    factory.back(task)
    factory.settle()
    body = factory.tick()
    assert body.count(HEADER) == 1
    assert count(read(body)["devoluções"]) == (1, [(task, 1)])
    assert factory.tick() == body
