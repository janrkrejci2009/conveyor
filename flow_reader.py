"""Report open waits from the event history of one Kanban board."""

import argparse
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import flow_waits, reader


def _decode_payload(raw: str | bytes | None) -> object:
    if raw is None or raw == "" or raw == b"":
        return None
    try:
        return json.loads(raw)
    except (ValueError, RecursionError, TypeError):
        return "?"  # A non-dict makes derive_waits flag the record as invalid.


def read_events(conn: sqlite3.Connection, board: str) -> list[dict] | None:
    """Read events for currently blocked or triage cards; None means the read failed."""
    try:
        rows = conn.execute("""
            SELECT e.task_id, e.id, e.kind, e.payload, e.run_id, e.created_at
            FROM task_events e JOIN tasks t ON t.id = e.task_id
            WHERE t.status IN ('blocked', 'triage')
            ORDER BY e.id
        """)
        return [
            {
                "board": board,
                "task_id": task_id,
                "event_id": event_id,
                "kind": kind,
                "payload": _decode_payload(payload),
                "run_id": run_id,
                "created_at": created_at,
            }
            for task_id, event_id, kind, payload, run_id, created_at in rows
        ]
    except sqlite3.Error:
        return None


def _board_events(board: str) -> list[dict] | None:
    try:
        path = reader.db_path(board).absolute()
        # Match the normalization in Hermes's board resolver before comparing paths.
        pinned = os.environ.get("HERMES_KANBAN_DB", "").strip()
        if (
            pinned
            and os.environ.get("HERMES_KANBAN_BOARD") != board
            and path == Path(pinned).expanduser().absolute()
        ):
            return None  # Hermes can return the worker's pinned path for a different board.
        uri = f"{path.as_uri()}?mode=ro"
    except Exception:
        return None  # Resolver errors never expose a path or argument in the output.

    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            return read_events(conn, board)
    except sqlite3.Error:
        return None


def _report(events: list[dict], now: int) -> dict:
    derived = flow_waits.derive_waits(events, now)
    waits = []
    indeterminate = 0
    for episode in derived["episodios"]:
        if episode["estado"] == "indeterminado":
            indeterminate += 1
        elif episode["estado"] == "aberto" and episode["liberado_event_id"] is None:
            age = episode["idade_s"]
            waits.append({
                "board": episode["board"],
                "task_id": episode["task_id"],
                "event_id": episode["inicio_event_id"],
                "tipo": episode["tipo"],
                "idade_s": None if age is None else int(age),
            })
    waits.sort(key=lambda row: (row["idade_s"] is None, -(row["idade_s"] or 0), row["task_id"], row["event_id"]))
    tasks_without_waits = {event["task_id"] for event in events} - {row["task_id"] for row in waits}
    return {
        "esperas": waits,
        "indeterminados": indeterminate,
        "rejeitados": derived["rejeitados"],
        "sem_linha": len(tasks_without_waits),
    }


def _render_text(report: dict) -> str:
    lines = []
    if report["esperas"]:
        lines.append("task_id  tipo  idade_s  event_id")
        for row in report["esperas"]:
            age = "?" if row["idade_s"] is None else row["idade_s"]
            lines.append(f"{row['task_id']}  {row['tipo']}  {age}  {row['event_id']}")
    lines.append("indeterminados={indeterminados} rejeitados={rejeitados} sem_linha={sem_linha}".format_map(report))
    return "\n".join(lines)


def setup_parser(subparsers) -> None:
    waits = subparsers.add_parser("waits", help="List open waits on a Kanban board (read-only)")
    waits.add_argument("--board", required=True, help="Board to read")
    waits.add_argument("--json", action="store_true", help="Print machine-readable JSON")


def handle(args: argparse.Namespace) -> int:
    if getattr(args, "conveyor_command", None) != "waits":
        print("Usage: hermes conveyor waits --board <board> [--json]")
        return 2
    board = getattr(args, "board", None)
    events = _board_events(board) if isinstance(board, str) and board.strip() else None
    if events is None:
        print("indisponível")
        return 1
    now = int(time.time())
    report = _report(events, now)
    print(json.dumps(report) if args.json else _render_text(report))
    return 0
