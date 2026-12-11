"""Keep a conveyor role's repeated `kanban_block` out of `triage`.

Hermes v1.0.0 routes a card to `triage` when its worker blocks it again with the same kind
(`kanban_db._route_block`, `BLOCK_RECURRENCE_LIMIT`). Nobody in the factory takes a card out of
`triage`, so the card stops. `guard` runs in the worker's `pre_tool_call` of `kanban_block`:

* a repetition on a card WITHOUT goal_mode changes the call: `{"action": "modify"}` swaps the kind
  for the first of (needs_input, capability) that differs from the stored one, and the reason gets
  `PREFIX`; the tool then blocks the card normally;
* a repetition on a card WITH goal_mode (the tool only lets it block with dependency or
  needs_input) is written by conveyor itself with another kind and this worker's run id, and the
  tool call is vetoed with `{"action": "block"}`;
* anything else, and any error, leaves the tool alone (`None`).

Hermes' own loop breaker still applies to every other caller (the CLI, a profile with no conveyor
role, the same kind with an open parent). Errors and logs carry the error type only: never a
reason, an id or a value from the card.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .doctor import Role

log = logging.getLogger("conveyor")

TOOL = "kanban_block"
PREFIX = "conveyor: repeated block: "
KINDS = ("needs_input", "capability")  # the kinds conveyor picks, in order; never dependency or transient
VALID_KINDS = ("dependency", "needs_input", "capability", "transient")  # kanban_db.VALID_BLOCK_KINDS (v1.0.0)
_COVERED = (Role.IMPLEMENT, Role.REVIEW)
_RUN_ID = re.compile(r"[0-9]{1,18}")


@dataclass(frozen=True)
class Card:
    """The part of a Kanban card the guard decides on."""

    status: str
    block_kind: Optional[str]
    block_recurrences: int
    goal_mode: bool
    open_parent: bool


def _in_scope(tool_name, args, *, session_source, own_task, board) -> bool:
    if tool_name != TOOL or session_source != "kanban" or not isinstance(own_task, str) or not own_task:
        return False
    if not isinstance(args, dict):
        return False
    task = args.get("task_id")
    named_board = args.get("board")
    if task not in (None, "", own_task):
        return False
    return named_board in (None, "") or named_board == board


def _run_id(value: Any) -> Optional[int]:
    """The worker's run id as an integer, or None. Never a guess: None skips nothing, the caller writes nothing."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and _RUN_ID.fullmatch(value.strip()):
        return int(value.strip())
    return None


def _other_kind(stored: Optional[str]) -> str:
    return next(kind for kind in KINDS if kind != stored)


def _veto(kind: str) -> dict:
    return {"action": "block", "message": (
        f"conveyor: this card was already blocked once for the same reason, so conveyor blocked it for you with "
        f"kind {kind}. It is blocked now: do not call kanban_block again, do not call kanban_complete. "
        f"End your turn.")}


def _warn(step: str, error: BaseException) -> None:
    log.warning("conveyor: triage guard: %s failed: %s", step, type(error).__name__)


def guard(tool_name, args, *, session_source, profile, roles: Callable, own_task, board, run_id,
          read: Callable, block: Callable, redact: Callable, limit: int) -> Optional[dict]:
    """The directive for a `kanban_block` call, or None to leave the tool alone."""
    if not _in_scope(tool_name, args, session_source=session_source, own_task=own_task, board=board):
        return None
    # Only a call the tool would accept is touched: a missing or blank reason and a kind that is not
    # one of VALID_KINDS are left for the tool to refuse (same checks as tools/kanban_tools.py:_handle_block).
    raw_kind = args.get("kind")
    if raw_kind is not None and not (isinstance(raw_kind, str) and raw_kind in VALID_KINDS):
        return None
    raw_reason = args.get("reason")
    if not raw_reason or not str(raw_reason).strip():
        return None
    reason = str(raw_reason)

    try:
        if not any(role in _COVERED for role in roles(profile)):
            return None
    except Exception as error:
        _warn("reading the roles", error)
        return None
    try:
        card = read(board, own_task)
    except Exception as error:
        _warn("reading the card", error)
        return None
    if card is None or card.status != "running":
        return None

    kind = raw_kind  # None means "omitted", and it equals a stored None
    if kind == "dependency":
        if card.open_parent:
            return None
        kind = "needs_input"  # what Hermes does with a dependency that has no open parent
    if kind != card.block_kind or card.block_recurrences + 1 < limit:
        return None

    new_kind = _other_kind(card.block_kind)
    if not card.goal_mode:
        return {"action": "modify", "args": {"kind": new_kind, "reason": PREFIX + reason}}
    if kind != "needs_input":
        return None  # the tool refuses any other kind in goal_mode, so it never reaches triage

    number = _run_id(run_id)
    if number is None:
        return None
    try:
        text = redact(PREFIX + reason)
        if not isinstance(text, str) or not text:
            return None
    except Exception as error:
        _warn("redacting the reason", error)
        return None
    try:
        written = block(board, own_task, reason=text, kind=new_kind, run_id=number)
    except Exception as error:
        _warn("blocking the card", error)
        try:
            after = read(board, own_task)
        except Exception as again:
            _warn("reading the card after the block", again)
            return None
        if after is not None and after.status == "blocked" and after.block_kind == new_kind:
            return _veto(new_kind)
        return None
    return _veto(new_kind) if written else None


def _read_card(board: str, task: str) -> Optional[Card]:
    from hermes_cli import kanban_db as kb  # imported late: the test suite runs without Hermes
    from hermes_cli import kanban_db_connect as kbc

    conn = kbc.connect(board=board or None)
    try:
        found = kb.get_task(conn, task)
        if found is None:
            return None
        return Card(status=found.status, block_kind=found.block_kind,
                    block_recurrences=int(found.block_recurrences or 0), goal_mode=bool(found.goal_mode),
                    open_parent=bool(kb.unsatisfied_parents(conn, task)))
    finally:
        conn.close()


def _block_card(board: str, task: str, *, reason: str, kind: str, run_id: int) -> bool:
    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc

    conn = kbc.connect(board=board or None)
    try:
        return bool(kb.block_task(conn, task, reason=reason, kind=kind, expected_run_id=run_id))
    finally:
        conn.close()


def _redact(text: str) -> str:
    from agent.redact import redact_sensitive_text

    return redact_sensitive_text(text, force=True)


def _owned_task() -> str:
    """The task this execution OWNS (Hermes' own predicate): empty for a delegated child or a cron run in a worker."""
    from agent.delegation_context import owned_kanban_task

    return owned_kanban_task()


def _limit() -> int:
    from hermes_cli import kanban_db as kb

    return int(kb.BLOCK_RECURRENCE_LIMIT)


def on_block(tool_name, args, *, session_source, profile, roles) -> Optional[dict]:
    """`guard` with the real Hermes readers and writer, for the worker's own card. Any error leaves the tool alone."""
    try:
        own_task = os.environ.get("HERMES_KANBAN_TASK", "")
        # The inherited environment is not proof: a delegated child reads the same variables as its parent
        # but does not own the card, and the tool refuses it. The hook writes before the tool runs, so it
        # checks first, before any read or write.
        if not own_task or _owned_task() != own_task:
            return None
        return guard(tool_name, args, session_source=session_source, profile=profile, roles=roles,
                     own_task=own_task,
                     board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                     run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                     read=_read_card, block=_block_card, redact=_redact, limit=_limit())
    except Exception as error:
        _warn("deciding", error)
        return None
