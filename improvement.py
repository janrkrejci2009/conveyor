"""Create one planner card on an idle board, at most once per local day."""

from __future__ import annotations

import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable

from . import doctor, merge

KEY_PREFIX = "conveyor:improvement:"
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
TASK_ID = re.compile(r"t_[0-9a-f]{8}")
REQUIRED = {"board", "planner", "workers", "backlog_card"}
ACTIVE = {"ready", "running", "review"}
FINISHED = {"done", "archived"}
BODY = (
    "Leia o card {backlog} e os comentários dele. Pule item já anotado neles. Escolha UM item já decidido e "
    "ainda não feito. Sem nenhum, só abra melhoria se um problema apareceu 3 vezes ou mais na janela: diga o "
    "número de hoje e o que deve melhorar. Senão, conclua com 'nada que valha hoje'. Com item: siga o fluxo "
    "normal de plano e revisão; crie os cards com priority -1 e escreva no corpo de cada um que os cards que "
    "saírem dele também usam priority -1. Depois de criar, comente no card {backlog} o item e os ids. "
    "Conclua este card."
)


@dataclass(frozen=True)
class Settings:
    board: str
    planner: str
    workers: tuple[str, ...]
    backlog_card: str
    idle_minutes: int


def _matches(pattern: re.Pattern[str], name: object) -> bool:
    return isinstance(name, str) and pattern.fullmatch(name) is not None


def parse_settings(raw: object) -> Settings | None:
    if not isinstance(raw, dict) or not REQUIRED <= raw.keys() <= REQUIRED | {"idle_minutes"}:
        return None
    board, planner, workers, backlog = (raw[key] for key in ("board", "planner", "workers", "backlog_card"))
    idle = raw.get("idle_minutes", 60)
    if not (_matches(SLUG, board) and _matches(SLUG, planner) and _matches(TASK_ID, backlog)):
        return None
    if not isinstance(workers, list) or not workers or not all(_matches(SLUG, name) for name in workers):
        return None
    if type(idle) is not int or idle < 1:
        return None
    return Settings(board, planner, tuple(workers), backlog, idle)


def _has_quota(conn: sqlite3.Connection, key: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM tasks WHERE idempotency_key = ? "
        "OR (idempotency_key GLOB ? AND status NOT IN ('done', 'archived')) LIMIT 1",
        (key, KEY_PREFIX + "*"),
    ).fetchone() is None


def _active(status: str | None, deadline: int | None) -> bool:
    return status in ACTIVE or (status == "scheduled" and deadline is not None)


def _todo_can_advance(conn: sqlite3.Connection, counted: set[str]) -> bool:
    # Start with todos whose parents are independently satisfied, then follow
    # the links to unlock their children. A cycle can never unlock itself.
    waiting: dict[str, int] = defaultdict(int)
    children: dict[str, list[str]] = defaultdict(list)
    for task, parent, parent_status, deadline in conn.execute("""
        SELECT t.id, link.parent_id, p.status, p.scheduled_until
        FROM tasks t
        LEFT JOIN task_links link ON link.child_id = t.id
        LEFT JOIN tasks p ON p.id = link.parent_id
        WHERE t.status = 'todo'
    """):
        if parent is None or parent_status in FINISHED or _active(parent_status, deadline):
            waiting.setdefault(task, 0)
        else:
            waiting[task] += 1
            children[parent].append(task)
    unlocked = [task for task, count in waiting.items() if count == 0]
    while unlocked:
        task = unlocked.pop()
        if task in counted:
            return True
        for child in children.get(task, ()):
            waiting[child] -= 1
            if waiting[child] == 0:
                unlocked.append(child)
    return False


def _has_work(conn: sqlite3.Connection, profiles: tuple[str, ...], slots: str) -> bool:
    todos = set()
    for task, status, deadline in conn.execute(
        f"SELECT id, status, scheduled_until FROM tasks WHERE assignee IN ({slots}) "
        "AND status IN ('ready', 'running', 'review', 'scheduled', 'todo')",
        profiles,
    ):
        if _active(status, deadline):
            return True
        if status == "todo":
            todos.add(task)
    return bool(todos) and _todo_can_advance(conn, todos)


def _last_activity(conn: sqlite3.Connection, profiles: tuple[str, ...], slots: str) -> int | None:
    return conn.execute(f"""
        WITH counted AS (SELECT id FROM tasks WHERE assignee IN ({slots}))
        SELECT MAX(activity) FROM (
            SELECT MAX(created_at) AS activity FROM task_events WHERE task_id IN (SELECT id FROM counted)
            UNION ALL
            SELECT MAX(ended_at) FROM task_runs WHERE task_id IN (SELECT id FROM counted)
        )
    """, profiles).fetchone()[0]


def _is_idle(conn: sqlite3.Connection, profiles: tuple[str, ...], slots: str, now: float, minutes: int) -> bool:
    if _has_work(conn, profiles, slots):
        return False
    last = _last_activity(conn, profiles, slots)
    return last is not None and now - last >= minutes * 60


def on_tick(get_config: Callable[..., object], root: Path, board: object) -> None:
    settings = parse_settings(get_config("improvement", default={}))
    if settings is None or settings.board != board:
        return
    board = settings.board
    profiles = tuple(dict.fromkeys((settings.planner, *settings.workers)))
    if any(not (doctor.profile_dir(root, name) / "config.yaml").is_file() for name in profiles):
        return
    if doctor.Role.IMPLEMENT in doctor.roles_of(doctor.read_profile(root, settings.planner)):
        return

    # Like the escalation adapter, import Hermes only when the hook needs it.
    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc

    # connect() initializes a missing file. Never use it to discover a board.
    if not kb.board_exists(board) or not kb.kanban_db_path(board=board).is_file():
        return
    if merge.settings_from(get_config).enabled and merge.has_pending(root):
        return
    slots = ",".join("?" for _ in profiles)
    with closing(kbc.connect(board=board)) as conn:
        now = time.time()
        if not _has_quota(conn, f"{KEY_PREFIX}{board}:{date.fromtimestamp(now).isoformat()}"):
            return
        if not _is_idle(conn, profiles, slots, now, settings.idle_minutes):
            return
        with kb.write_txn(conn):
            # Another tick may have written since the first read. Check again
            # in the same transaction as create_task, using the local date now.
            now = time.time()
            today = date.fromtimestamp(now).isoformat()
            key = f"{KEY_PREFIX}{board}:{today}"
            if not _has_quota(conn, key) or kb.get_task(conn, settings.backlog_card) is None:
                return
            if not _is_idle(conn, profiles, slots, now, settings.idle_minutes):
                return
            kb.create_task(
                conn, title=f"Melhoria: puxar a próxima ({today})",
                body=BODY.format(backlog=settings.backlog_card), assignee=settings.planner,
                priority=-1, workspace_kind="scratch", created_by="conveyor", idempotency_key=key,
            )
