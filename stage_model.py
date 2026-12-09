"""Run a card's review on a different model than its implementation.

Hermes reads a card's model override once, when it admits a run, so the override
has to change before the tool call that hands the card over commits. With
`review_model` set, the card moves to that model. With it empty, the card's
override is cleared, so each reviewer runs on its own profile's model. Both
overrides live in one file per card under the Hermes home, because the implementer
and the reviewer are different profiles and only the implementer's profile reads
`review_model`. No model decides any of it, and a failed change never stops the
tool call.

The hook runs inside the worker's own process and reaches the board's database
through Hermes's Kanban layer, in one write transaction: it checks that the calling
run is still the card's active run, writes the override and the `model_override_set`
event, and only then commits. A run that lost the card changes nothing and leaves no
file behind. The hook does not use the `terminal` tool: the terminal of a worker is
fenced, and Hermes refuses every Kanban write that a command run there makes. The fence
marker is in the environment of the terminal's children only, not in the worker's process.
"""

from __future__ import annotations

import json
import logging
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Protocol

from .doctor import hermes_root
from .merge import Run
from .reviewer import REVIEW_TOOL, WORKER_SESSION

CHANGES_TOOL = "kanban_request_changes"
COMMENT_TOOL = "kanban_comment"
# Hermes cuts a pre_tool_call callback off after 30 seconds and then blocks the tool call. The
# board's connection waits for a lock this long per attempt, and Hermes retries the start and the end
# of a write transaction five times, so a hook call stays under that limit.
BUSY_TIMEOUT_MS = 1500
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

log = logging.getLogger("conveyor")


class Action(Enum):
    NOTHING = "nothing"
    SWITCH = "switch"
    RESTORE = "restore"


@dataclass(frozen=True)
class Override:
    """A card's model and provider override. Both empty means the card has none."""
    model: str = ""
    provider: str = ""


@dataclass(frozen=True)
class Settings:
    review_model: str = ""
    review_provider: str = ""

    @property
    def review(self) -> Override:
        if not self.review_model:
            return Override()
        return Override(self.review_model, self.review_provider)


@dataclass(frozen=True)
class State:
    """The implementer's override and the review override of one card."""
    implementer: Override
    review: Override


@dataclass(frozen=True)
class Decision:
    action: Action
    target: Override = Override()
    record: bool = False  # the card's current override must be read and stored first


NOTHING = Decision(Action.NOTHING)


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def read_settings(get_config: Callable[..., Any]) -> Settings:
    return Settings(
        review_model=_text(get_config("review_model", default="")),
        review_provider=_text(get_config("review_provider", default="")),
    )


def tool_succeeded(result: Any) -> bool:
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return False
    return isinstance(result, dict) and result.get("ok") is True


def _own_card(args: Any, own_task: str) -> bool:
    target = _text(args.get("task_id")) if isinstance(args, dict) else ""
    return not target or target == own_task


def decide_before(tool_name: Any, args: Any, settings: Settings, own_task: str, session_source: Any,
                  state: Optional[State]) -> Decision:
    """What to do before a tool call commits. `state` is the card's stored file, if any."""
    if session_source != WORKER_SESSION or not own_task or not _own_card(args, own_task):
        return NOTHING
    if tool_name == REVIEW_TOOL:
        if state is None:
            return Decision(Action.SWITCH, settings.review, record=True)
        return Decision(Action.SWITCH, state.review)
    if tool_name == CHANGES_TOOL and state is not None:
        return Decision(Action.RESTORE, state.implementer)
    return NOTHING


def decide_after(tool_name: Any, args: Any, result: Any, settings: Settings, own_task: str, session_source: Any,
                 state: Optional[State]) -> Decision:
    """Undoes `decide_before` when the tool call failed."""
    if session_source != WORKER_SESSION or not own_task or not _own_card(args, own_task) or state is None:
        return NOTHING
    if tool_succeeded(result):
        return NOTHING
    if tool_name == REVIEW_TOOL:
        return Decision(Action.RESTORE, state.implementer)
    if tool_name == CHANGES_TOOL:
        return Decision(Action.SWITCH, state.review)
    return NOTHING


def state_dir(root: Optional[Path] = None) -> Path:
    return (hermes_root() if root is None else root) / "plugin-data" / "conveyor" / "cards"


def state_path(directory: Path, board: str, task: str) -> Optional[Path]:
    if not (SAFE_NAME.fullmatch(board) and SAFE_NAME.fullmatch(task)):
        return None
    return directory / f"{board}--{task}.json"


def _override_from(data: Any) -> Override:
    if not isinstance(data, dict):
        raise ValueError("not an override")
    return Override(_text(data.get("model")), _text(data.get("provider")))


def read_state(path: Path) -> Optional[State]:
    """A file in any other shape counts as missing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return State(_override_from(data["implementer"]), _override_from(data["review"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_state(path: Path, state: State) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    body = {
        "implementer": {"model": state.implementer.model, "provider": state.implementer.provider},
        "review": {"model": state.review.model, "provider": state.review.provider},
    }
    partial.write_text(json.dumps(body), encoding="utf-8")
    os.replace(partial, path)


class BoardError(Exception):
    """A failure on the board. The message is a fixed category: never an id, a model or text from the board."""


class StateFileError(BoardError):
    """The implementer's override could not be stored, so the board was left as it was."""


class Status(Enum):
    WRITTEN = "written"      # the card now carries the target
    UNCHANGED = "unchanged"  # the card already carried the target, so nothing was written
    STALE = "stale"          # the calling run is not the card's active run, so nothing was touched


@dataclass(frozen=True)
class Switched:
    status: Status
    previous: Override = Override()


@dataclass(frozen=True)
class CardView:
    """A card as the review chain reads it: whether the calling run is its active run, and its runs in order."""
    live: bool
    override: Override
    runs: tuple[Run, ...]


Record = Callable[[Override], None]


class Kanban(Protocol):
    def read(self, board: str, task: str, run_id: str) -> CardView:
        """Raises `BoardError` when the card cannot be read."""

    def switch(self, board: str, task: str, run_id: str, target: Override,
               record: Optional[Record] = None) -> Switched:
        """Set the card's override to `target` when `run_id` is the card's active run, in one transaction.

        `record` gets the override the card had, inside the transaction and after the write: when it raises,
        the write is rolled back. Raises `BoardError` when the card cannot be written.
        """


def _owns(current: Any, run_id: str) -> bool:
    return current is not None and run_id.isdigit() and str(current) == run_id


class HermesKanban:
    """The board's database, through the Kanban layer of the Hermes that runs this process.

    Those modules are not a public plugin API, so every one is imported when it is used, and a
    missing or changed one is a failure of the one call that needed it.
    """

    @contextmanager
    def _open(self, board: str) -> Iterator[tuple[Any, Any]]:
        try:
            from hermes_cli import kanban_db as kb
            from hermes_cli import kanban_db_connect as connection
        except Exception:
            raise BoardError("the Kanban layer could not be loaded") from None
        try:
            conn = connection.connect(board=board)
        except PermissionError:
            raise BoardError("the board refuses writes from this process") from None
        except Exception:
            raise BoardError("the board could not be opened") from None
        try:
            conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            yield kb, conn
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def read(self, board: str, task: str, run_id: str) -> CardView:
        try:
            with self._open(board) as (kb, conn):
                card = kb.get_task(conn, task)
                if card is None:
                    raise BoardError("the card was not found")
                runs = tuple(
                    Run(_text(run.profile), _text(run.outcome),
                        run.metadata if isinstance(run.metadata, dict) else {}, int(run.id), _text(run.summary))
                    for run in kb.list_runs(conn, task))
                return CardView(_owns(card.current_run_id, run_id),
                                Override(_text(card.model_override), _text(card.provider_override)), runs)
        except BoardError:
            raise
        except Exception:
            raise BoardError("the card could not be read") from None

    def switch(self, board: str, task: str, run_id: str, target: Override,
               record: Optional[Record] = None) -> Switched:
        try:
            with self._open(board) as (kb, conn):
                switched = self._write(kb, conn, task, run_id, target, record)
                if switched.status is Status.WRITTEN:
                    try:
                        kb.notify_task_updated(conn, task, ("model_override", "provider_override"))
                    except Exception:
                        pass
                return switched
        except BoardError:
            raise
        except PermissionError:
            raise BoardError("the board refuses writes from this process") from None
        except Exception:
            raise BoardError("the card could not be updated") from None

    @staticmethod
    def _write(kb: Any, conn: Any, task: str, run_id: str, target: Override, record: Optional[Record]) -> Switched:
        """What `kanban_db.set_model_override` does, with the run check in the same transaction as the write."""
        with kb.write_txn(conn):
            row = conn.execute(
                "SELECT status, current_run_id, model_override, provider_override FROM tasks WHERE id = ?",
                (task,)).fetchone()
            if row is None:
                raise BoardError("the card was not found")
            if not _owns(row[1], run_id):
                return Switched(Status.STALE)
            if row[0] == "archived":
                raise BoardError("the card is archived")
            try:
                model, provider = kb._validate_model_override(target.model, target.provider)
            except ValueError:
                raise BoardError("a provider without a model is not an override") from None
            previous = Override(_text(row[2]), _text(row[3]))
            if previous == Override(model or "", provider or ""):
                return Switched(Status.UNCHANGED, previous)
            changed = conn.execute(
                "UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ? AND current_run_id = ?",
                (model, provider, task, int(run_id)))
            if changed.rowcount != 1:
                raise BoardError("the card could not be updated")
            kb._append_event(conn, task, "model_override_set", {"model": model, "provider": provider})
            if record is not None:
                record(previous)
            return Switched(Status.WRITTEN, previous)


Commenter = Callable[[str, str], None]


def before_tool_call(tool_name: Any, args: Any, *, settings: Settings, own_task: str, board: str,
                     session_source: Any, run_id: str, directory: Path, kanban: Kanban,
                     comment: Commenter) -> Decision:
    """Change the card's model before the tool call commits, when `run_id` is the card's active run.

    Returns the decision only when the card was written, which is what the undo after a failed
    tool call needs. Never raises.
    """
    try:
        return _before_tool_call(tool_name, args, settings, own_task, board, session_source, run_id,
                                 directory, kanban, comment)
    except Exception:
        return NOTHING


def _before_tool_call(tool_name, args, settings, own_task, board, session_source, run_id, directory, kanban, comment):
    path = state_path(directory, board, own_task)
    if path is None:
        decision = decide_before(tool_name, args, settings, own_task, session_source, None)
        if decision.action is not Action.NOTHING:
            _report(comment, own_task, _what(decision.action), "the board or card name is unusable")
        return NOTHING
    decision = decide_before(tool_name, args, settings, own_task, session_source, read_state(path))
    if decision.action is Action.NOTHING:
        return decision

    def store(previous: Override) -> None:
        try:
            write_state(path, State(previous, settings.review))
        except OSError:
            raise StateFileError("the state file could not be written") from None

    try:
        switched = kanban.switch(board, own_task, run_id, decision.target, store if decision.record else None)
    except StateFileError as error:
        _report(comment, own_task, "save the implementer's model, so it did not switch the card to the review model",
                str(error))
        return NOTHING
    except Exception as error:
        _report(comment, own_task, _what(decision.action), _category(error))
        return NOTHING
    return decision if switched.status is Status.WRITTEN else NOTHING


def after_tool_call(tool_name: Any, args: Any, result: Any, *, settings: Settings, own_task: str, board: str,
                    session_source: Any, run_id: str, directory: Path, kanban: Kanban,
                    comment: Commenter) -> Decision:
    """Undo `before_tool_call` when the tool call failed. Never raises."""
    try:
        path = state_path(directory, board, own_task)
        if path is None:
            return NOTHING
        decision = decide_after(tool_name, args, result, settings, own_task, session_source, read_state(path))
        if decision.action is Action.NOTHING:
            return NOTHING
        try:
            switched = kanban.switch(board, own_task, run_id, decision.target)
        except Exception as error:
            _report(comment, own_task, _what(decision.action), _category(error))
            return NOTHING
        return decision if switched.status is Status.WRITTEN else NOTHING
    except Exception:
        return NOTHING


def _category(error: Exception) -> str:
    return str(error) if isinstance(error, BoardError) else "the board could not be used"


def _what(action: Action) -> str:
    return "switch the card to the review model" if action is Action.SWITCH else "restore the implementer's model"


def _report(comment: Commenter, task: str, what: str, why: str) -> None:
    """Warn in the log (the reason is a category, never an id or a value) and comment on the card."""
    log.warning("conveyor: could not %s: %s", what, why)
    body = (f"conveyor could not {what}. The next run on this card may use the implementer's model "
            "instead of the one intended. Check the card's model with `hermes kanban show`.")
    try:
        comment(task, body)
    except Exception:
        pass


def forget_card(directory: Path, board: str, task: str) -> None:
    path = state_path(directory, board, task)
    if path is not None:
        path.unlink(missing_ok=True)
