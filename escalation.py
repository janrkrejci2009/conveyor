"""Stop a card that keeps coming back, and hand the decision to the Architect.

A reviewer that returns a card for the third time, counting only real returns, may not call
`kanban_request_changes`. It blocks the card instead, and the Architect decides: raise the model
the card runs on, or rewrite the definition of ready. The count starts again after any block.

The Architect raises the model with the native `hermes kanban set-model`. conveyor keeps that model
as the card's escalation model, once per card, and makes it count for the implementer's rounds
only: it sets the card's override when the dispatcher claims the card for an implementer, and
clears it when the card leaves the implementer, so every reviewer runs on its own profile's model.
Nothing here is transactional. A failed set or clear is logged, and the next claim or exit repeats it.
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Protocol

from .chain import chain_path
from .doctor import hermes_root
from .merge import RELAY_PREFIX, Card

log = logging.getLogger("conveyor")

LIMIT = 3
BLOCKED = "blocked"
RETURNED = "changes_requested"


def real_returns(card: Card) -> int:
    """Returns since the card was last blocked. The relay between two reviewers is not a return."""
    count = 0
    for run in card.runs:
        if run.outcome == BLOCKED:
            count = 0
        elif run.outcome == RETURNED and not run.summary.lower().startswith(RELAY_PREFIX):
            count += 1
    return count


def refusal(card: Card, reason: str) -> str:
    """The refusal for a `kanban_request_changes` that would be the LIMIT-th real return, or \"\"."""
    if reason.strip().lower().startswith(RELAY_PREFIX) or real_returns(card) + 1 < LIMIT:
        return ""
    return ("conveyor: this would be the 3rd return of this card, so the Architect decides what happens next. Do "
            "not call kanban_request_changes. Post your findings with kanban_comment, with the commands you ran and "
            "their exit codes. Then call kanban_block with kind needs_input and a reason that says: returned 3 "
            "times; the Architect must decide whether to raise the model the card runs on or to rewrite the DoR "
            "(the definition, the criteria and proofs, and the tests; splitting or cancelling the card also counts).")


@dataclass(frozen=True)
class View:
    """What conveyor reads of a card: its status, its assignee and its model override."""
    status: str = ""
    assignee: str = ""
    model: str = ""
    provider: str = ""


class Cards(Protocol):
    def view(self, board: str, task: str) -> Optional[View]: ...

    def set_override(self, board: str, task: str, model: str, provider: str) -> bool: ...

    def block(self, board: str, task: str, reason: str) -> bool: ...


def kanban_cards() -> Cards:
    """The board that this process's Hermes reads and writes. Imported late: tests and doctor need no Hermes."""
    from hermes_cli import kanban_db as kb
    from hermes_cli import kanban_db_connect as kbc

    class Board:
        def view(self, board: str, task: str) -> Optional[View]:
            with closing(kbc.connect(board=board or None)) as conn:
                found = kb.get_task(conn, task)
            if found is None:
                return None
            return View(found.status or "", found.assignee or "", found.model_override or "",
                        found.provider_override or "")

        def set_override(self, board: str, task: str, model: str, provider: str) -> bool:
            with closing(kbc.connect(board=board or None)) as conn:
                return bool(kb.set_model_override(conn, task, model or None, provider or None))

        def block(self, board: str, task: str, reason: str) -> bool:
            with closing(kbc.connect(board=board or None)) as conn:
                return bool(kb.block_task(conn, task, reason=reason, kind="needs_input"))

    return Board()


def escalations_dir(root: Optional[Path] = None) -> Path:
    return (hermes_root() if root is None else root) / "plugin-data" / "conveyor" / "escalations"


def read_escalation(directory: Path, board: str, task: str) -> Optional[tuple[str, str]]:
    path = chain_path(directory, board, task)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path is not None else None
        model = data["model"].strip()
        return (model, str(data.get("provider") or "").strip()) if model else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def forget_escalation(directory: Path, board: str, task: str) -> None:
    path = chain_path(directory, board, task)
    if path is not None:
        path.unlink(missing_ok=True)


def record(cards: Cards, directory: Path, board: str, task: str) -> str:
    """After a model change on a card: keep it as the escalation model when the card is not running.

    Returns `recorded`, `again` (the card already has one; the first stays), or `ignored`."""
    view = cards.view(board, task)
    if view is None or not view.model or view.status == "running":
        return "ignored"
    if read_escalation(directory, board, task) is not None:
        log.warning("conveyor: card %s already has an escalation model; a second change does not replace it", task)
        return "again"
    return "recorded" if _write(directory, board, task, view) else "ignored"


def _write(directory: Path, board: str, task: str, view: View) -> bool:
    path = chain_path(directory, board, task)
    if path is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps({"model": view.model, "provider": view.provider}), encoding="utf-8")
    os.replace(partial, path)
    return True


def apply(cards: Cards, directory: Path, board: str, task: str) -> str:
    """When the dispatcher claims the card for an implementer: put the escalation model on it.

    A card that reaches an implementer with a model but no escalation on file is recorded here: the
    process that ran `set-model` may not have loaded conveyor, and only an escalation puts a model on a card."""
    wanted = read_escalation(directory, board, task)
    view = cards.view(board, task)
    if wanted is None:
        if view is not None and view.model and _write(directory, board, task, view):
            return "recorded"
        return "none"
    if view is None or (view.model, view.provider) == wanted:
        return "kept"
    return "set" if cards.set_override(board, task, *wanted) else "failed"


def clear(cards: Cards, directory: Path, board: str, task: str) -> str:
    """When the card leaves the implementer: take the escalation model off, for the reviewers."""
    if read_escalation(directory, board, task) is None:
        return "none"
    view = cards.view(board, task)
    if view is None or not view.model:
        return "kept"
    return "cleared" if cards.set_override(board, task, "", "") else "failed"


def warn_if_overridden(cards: Cards, board: str, task: str) -> bool:
    """A reviewer's worker was spawned: say so when the card still has an override."""
    view = cards.view(board, task)
    if view is None or not view.model:
        return False
    log.warning("conveyor: card %s was handed to reviewer %s with the model override %s; it should run on the "
                "reviewer's own model", task, view.assignee, view.model)
    return True
