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
event, prepares the implementer's file, and only then commits. A run that lost the card
changes nothing and leaves no file behind, and the file is published only after the
commit, so a transaction that did not commit leaves none. The board gets a fixed time:
a call that has not reached its commit when the time is up is rolled back and changes nothing,
even if the database answers later. The hook does not use the `terminal` tool: the terminal of a
worker is fenced, and Hermes refuses every Kanban write that a command run there makes. The
fence marker is in the environment of the terminal's children only, not in the worker's process.
"""

from __future__ import annotations

import json
import contextvars
import logging
import os
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Protocol

from .doctor import hermes_root
from .merge import Run
from .reviewer import REVIEW_TOOL, WORKER_SESSION

CHANGES_TOOL = "kanban_request_changes"
COMMENT_TOOL = "kanban_comment"
# Hermes cuts a pre_tool_call callback off after 30 seconds and then blocks the tool call. A hook call
# gives the board BOARD_SECONDS to answer, opening the database included. A write that is not at its
# commit when that time is up is rolled back and writes nothing, even if the database answers later.
# A write that is already committing gets BOARD_GRACE_SECONDS more (it ends in milliseconds once it has
# the database's write lock), and the comment about a failure gets COMMENT_SECONDS: 20 seconds at most.
BOARD_SECONDS = 12.0
BOARD_GRACE_SECONDS = 5.0
COMMENT_SECONDS = 3.0
# Per attempt, once connected: Hermes retries the start and the end of a write transaction five times.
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
    previous: Override = Override()  # what the card carried before the change, once it was written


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


class PendingState:
    """A state file written next to its place and not yet in it."""

    def __init__(self, path: Path, partial: Path):
        self.path, self.partial = path, partial

    def publish(self) -> None:
        os.replace(self.partial, self.path)

    def discard(self) -> None:
        try:
            self.partial.unlink(missing_ok=True)
        except OSError:
            pass


def prepare_state(path: Path, state: State) -> PendingState:
    """Write `state` beside `path`. Only `publish` puts it in place, so a change that did not commit leaves no file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    body = {
        "implementer": {"model": state.implementer.model, "provider": state.implementer.provider},
        "review": {"model": state.review.model, "provider": state.review.provider},
    }
    try:
        partial.write_text(json.dumps(body), encoding="utf-8")
    except OSError:
        PendingState(path, partial).discard()
        raise
    return PendingState(path, partial)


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


Prepare = Callable[[Override], PendingState]


class Kanban(Protocol):
    def read(self, board: str, task: str, run_id: str) -> CardView:
        """Raises `BoardError` when the card cannot be read in time."""

    def switch(self, board: str, task: str, run_id: str, target: Override,
               prepare: Optional[Prepare] = None) -> Switched:
        """Set the card's override to `target` when `run_id` is the card's active run, in one transaction.

        `prepare` gets the override the card had, inside the transaction and after the write, and returns
        a file that is published once the transaction has committed and discarded when it has not: when it
        raises, the write is rolled back. Raises `BoardError` when the card cannot be written, and writes
        nothing after it raised.
        """


def _owns(current: Any, run_id: str) -> bool:
    return current is not None and run_id.isdigit() and str(current) == run_id


class UnknownOutcome(BoardError):
    """The write was at its commit when the time ran out, so the card may carry the target.

    `previous` is the override the card carried before, so that the undo can put it back.
    """

    def __init__(self, message: str, previous: Override):
        super().__init__(message)
        self.previous = previous


class _Abandoned(BoardError):
    """The caller's time ran out before the write reached its commit: the transaction is rolled back."""


class _Job:
    """Who decides how far a write may go: the thread that wants it, or the caller whose time ran out.

    waiting -> writing (the thread holds the write lock) -> committing (the thread passed the last gate
    before the commit). The caller can stop a job that is waiting or writing; one that is committing
    ends by itself, in milliseconds.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = "waiting"
        self.previous = Override()

    def begin(self) -> bool:
        with self._lock:
            if self._state != "waiting":
                return False
            self._state = "writing"
            return True

    def commit(self, previous: Override) -> bool:
        """The last gate before the commit: once passed, the caller waits for the write instead of stopping it."""
        with self._lock:
            if self._state != "writing":
                return False
            self._state = "committing"
            self.previous = previous
            return True

    def give_up(self) -> bool:
        """True when the job will write nothing. False when it is committing and has to be waited for."""
        with self._lock:
            if self._state == "waiting":
                self._state = "cancelled"
            elif self._state == "writing":
                self._state = "abandoned"
            return self._state != "committing"


class HermesKanban:
    """The board's database, through the Kanban layer of the Hermes that runs this process.

    Those modules are not a public plugin API, so every one is imported when it is used, and a
    missing or changed one is a failure of the one call that needed it.
    """

    def _bounded(self, job: _Job, work: Callable[[], Any]) -> Any:
        """Run `work` on its own thread and give the board BOARD_SECONDS. Once the time is up, `work` is
        stopped unless it is committing: a stopped `work` writes nothing, even when the database answers
        later. One that is committing gets BOARD_GRACE_SECONDS, and past them the outcome is unknown."""
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["value"] = work()
            except BaseException as error:
                box["error"] = error

        thread = threading.Thread(target=contextvars.copy_context().run, args=(run,), name="conveyor-board",
                                  daemon=True)
        thread.start()
        thread.join(BOARD_SECONDS)
        if thread.is_alive():
            if job.give_up():
                raise BoardError("the board did not answer in time")
            thread.join(BOARD_GRACE_SECONDS)
            if thread.is_alive():
                raise UnknownOutcome("the board did not confirm the write in time", job.previous)
        if "error" in box:
            raise box["error"]
        return box["value"]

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
        return self._bounded(_Job(), lambda: self._read(board, task, run_id))

    def _read(self, board: str, task: str, run_id: str) -> CardView:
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
               prepare: Optional[Prepare] = None) -> Switched:
        job = _Job()
        return self._bounded(job, lambda: self._switch(board, task, run_id, target, prepare, job))

    def _switch(self, board: str, task: str, run_id: str, target: Override, prepare: Optional[Prepare],
                job: _Job) -> Switched:
        try:
            with self._open(board) as (kb, conn):
                pending: list[PendingState] = []
                attempted: list[Override] = []

                def record(previous: Override) -> None:
                    attempted.append(previous)
                    if prepare is not None:
                        pending.append(prepare(previous))

                try:
                    switched = self._write(kb, conn, task, run_id, target, record, job)
                except _Abandoned:
                    for file in pending:
                        file.discard()
                    raise
                except Exception:
                    # The update ran and the transaction then failed. A failed COMMIT is rolled back, but
                    # one that raised after it went through has written the card: the file goes with it.
                    if not (attempted and self._carries(conn, task, target)):
                        for file in pending:
                            file.discard()
                        raise
                    switched = Switched(Status.WRITTEN, attempted[0])
                if switched.status is not Status.WRITTEN:
                    return switched
                try:
                    kb.notify_task_updated(conn, task, ("model_override", "provider_override"))
                except Exception:
                    pass
                for file in pending:
                    try:
                        file.publish()
                    except OSError:
                        file.discard()
                        self._put_back(kb, conn, task, run_id, switched.previous)
                return switched
        except BoardError:
            raise
        except PermissionError:
            raise BoardError("the board refuses writes from this process") from None
        except Exception:
            raise BoardError("the card could not be updated") from None

    @staticmethod
    def _carries(conn: Any, task: str, target: Override) -> bool:
        try:
            row = conn.execute("SELECT model_override, provider_override FROM tasks WHERE id = ?", (task,)).fetchone()
        except Exception:
            return False
        return row is not None and Override(_text(row[0]), _text(row[1])) == target

    def _put_back(self, kb: Any, conn: Any, task: str, run_id: str, previous: Override) -> None:
        """The card was written and its file could not be put in place: the card goes back to what it carried."""
        try:
            self._write(kb, conn, task, run_id, previous, None, None)
        except Exception:
            raise BoardError("the implementer's model could not be saved, and the card could not be put back") from None
        raise StateFileError("the state file could not be written")

    @staticmethod
    def _write(kb: Any, conn: Any, task: str, run_id: str, target: Override, record: Optional[Callable[[Override], None]],
               job: Optional[_Job]) -> Switched:
        """What `kanban_db.set_model_override` does, with the run check in the same transaction as the write."""
        with kb.write_txn(conn):
            row = conn.execute(
                "SELECT status, current_run_id, model_override, provider_override FROM tasks WHERE id = ?",
                (task,)).fetchone()
            if row is None:
                raise BoardError("the card was not found")
            if row[0] == "archived":
                raise BoardError("the card is archived")
            if not _owns(row[1], run_id):
                return Switched(Status.STALE)
            try:
                model, provider = kb._validate_model_override(target.model, target.provider)
            except ValueError:
                raise BoardError("a provider without a model is not an override") from None
            previous = Override(_text(row[2]), _text(row[3]))
            if previous == Override(model or "", provider or ""):
                return Switched(Status.UNCHANGED, previous)
            if job is not None and not job.begin():
                raise _Abandoned("the board did not answer in time")
            changed = conn.execute(
                "UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ? AND current_run_id = ?",
                (model, provider, task, int(run_id)))
            if changed.rowcount != 1:
                raise BoardError("the card could not be updated")
            kb._append_event(conn, task, "model_override_set", {"model": model, "provider": provider})
            if record is not None:
                record(previous)
            if job is not None and not job.commit(previous):
                raise _Abandoned("the board did not answer in time")
            return Switched(Status.WRITTEN, previous)


Commenter = Callable[[str, str], None]


def in_background(post: Commenter) -> Commenter:
    """A commenter that never holds a hook for more than COMMENT_SECONDS.

    Posting a comment opens the board's database with the wait of Hermes itself (two minutes by default),
    and Hermes vetoes the tool call of a hook that runs past 30 seconds. The post runs on a thread of its
    own: the hook waits for it COMMENT_SECONDS at most, and when the board is still busy the post goes on in the
    background and lands once, when the board answers. The log already has the category of the failure.
    """

    def send(task: str, body: str) -> None:
        def run() -> None:
            try:
                post(task, body)
            except Exception:
                log.warning("conveyor: the comment about the failure could not be posted")

        thread = threading.Thread(target=contextvars.copy_context().run, args=(run,), name="conveyor-comment",
                                  daemon=True)
        thread.start()
        thread.join(COMMENT_SECONDS)
        if thread.is_alive():
            log.warning("conveyor: the comment about the failure is still waiting for the board")

    return send


def before_tool_call(tool_name: Any, args: Any, *, settings: Settings, own_task: str, board: str,
                     session_source: Any, run_id: str, directory: Path, kanban: Kanban,
                     comment: Commenter) -> Decision:
    """Change the card's model before the tool call commits, when `run_id` is the card's active run.

    Returns the decision only when the card was written, with the override the card carried
    right before: the undo after a failed tool call puts that back. Never raises.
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

    def prepare(previous: Override) -> PendingState:
        try:
            return prepare_state(path, State(previous, settings.review))
        except OSError:
            raise StateFileError("the state file could not be written") from None

    try:
        switched = kanban.switch(board, own_task, run_id, decision.target, prepare if decision.record else None)
    except StateFileError as error:
        _report(comment, own_task, "save the implementer's model, so it did not switch the card to the review model",
                str(error))
        return NOTHING
    except UnknownOutcome as error:
        # The card may carry the target: the decision, with what it carried before, arms the undo.
        _report(comment, own_task, _what(decision.action), _category(error))
        return replace(decision, previous=error.previous)
    except Exception as error:
        _report(comment, own_task, _what(decision.action), _category(error))
        return NOTHING
    return replace(decision, previous=switched.previous) if switched.status is Status.WRITTEN else NOTHING


def after_tool_call(tool_name: Any, args: Any, result: Any, *, settings: Settings, own_task: str, board: str,
                    session_source: Any, run_id: str, directory: Path, kanban: Kanban,
                    comment: Commenter, previous: Override) -> Decision:
    """Undo `before_tool_call` when the tool call failed, by putting `previous` back: the override
    that call's change replaced. Never raises."""
    try:
        path = state_path(directory, board, own_task)
        if path is None:
            return NOTHING
        decision = decide_after(tool_name, args, result, settings, own_task, session_source, read_state(path))
        if decision.action is Action.NOTHING:
            return NOTHING
        try:
            switched = kanban.switch(board, own_task, run_id, previous)
        except Exception as error:
            _report(comment, own_task, _what(decision.action), _category(error))
            return NOTHING
        return replace(decision, target=previous) if switched.status is Status.WRITTEN else NOTHING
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
