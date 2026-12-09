"""Run a card's review on a different model than its implementation.

Hermes reads a card's model override once, when it admits a run, so the override
has to change before the tool call that hands the card over commits. With
`review_model` set, the card moves to that model. With it empty, the card's
override is cleared, so each reviewer runs on its own profile's model. Both
overrides live in one file per card under the Hermes home, because the implementer
and the reviewer are different profiles and only the implementer's profile reads
`review_model`. No model decides any of it, and a failed change never stops the
tool call. Every side effect waits for proof that the calling run is still the
card's active run, so a stale run changes nothing.

The hook runs inside the worker's own process and starts `hermes kanban` itself. It does
not use the `terminal` tool: the terminal of a worker is fenced, and Hermes refuses every
Kanban write that a command run there makes. The fence marker is in the environment of the
terminal's children only, not in the worker's process.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from .doctor import hermes_root
from .merge import CommandResult
from .reviewer import REVIEW_TOOL, WORKER_SESSION

CHANGES_TOOL = "kanban_request_changes"
COMMENT_TOOL = "kanban_comment"
# Hermes cuts a pre_tool_call callback off after 30 seconds and then blocks the tool call.
# One `show`, one `set-model` and one `show` that confirms it, at this limit, stay under that.
TIMEOUT_SECONDS = 8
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


def set_model_argv(board: str, task: str, override: Override) -> list[str]:
    argv = ["hermes", "kanban", "--board", board, "set-model", task]
    if not override.model:
        return argv + ["none"]
    argv.append(override.model)
    if override.provider:
        argv += ["--provider", override.provider]
    return argv


def show_argv(board: str, task: str) -> list[str]:
    return ["hermes", "kanban", "--board", board, "show", task, "--json"]


def parse_override(output: str) -> Optional[Override]:
    try:
        task = json.loads(output)["task"]
        return Override(_text(task.get("model_override")), _text(task.get("provider_override")))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _first_object(text: str) -> Any:
    decoder = json.JSONDecoder()
    for start, char in enumerate(text):
        if char == "{":
            try:
                return decoder.raw_decode(text[start:])[0]
            except ValueError:
                continue
    return None


def run_is_live(show_output: str, run_id: str) -> Optional[bool]:
    """Whether `run_id` is the card's active run, from `hermes kanban show --json`; None when unreadable.

    `show --json` has no `current_run_id`. Hermes keeps exactly the active run open
    (`current_run_id IS NULL` if and only if the run row is terminal), so an open
    run with this id is the active one.
    """
    data = _first_object(show_output)
    runs = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        return None
    if not run_id:
        return False
    for run in runs:
        if isinstance(run, dict) and str(run.get("id")) == run_id:
            return run.get("ended_at") is None
    return False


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


Runner = Callable[[list[str], int], Any]


def run_local(argv: list[str], timeout: int) -> CommandResult:
    """Run `argv` as a child of the worker's process, with the worker's environment. Never raises.

    That environment has no fence marker, so Hermes lets `hermes kanban set-model` write.
    The exit code is 127 for a missing command and 124 for a timeout or any other failure to run it.
    """
    try:
        done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                              check=False, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        return CommandResult(127, "", f"command not found: {argv[0]}")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timed out: {argv[0]}")
    except Exception as error:
        return CommandResult(124, "", type(error).__name__)
    return CommandResult(done.returncode, done.stdout, done.stderr)


Commenter = Callable[[str, str], None]


def _ran(runner: Runner, argv: list[str]) -> Optional[Any]:
    outcome = runner(argv, TIMEOUT_SECONDS)
    return outcome if outcome.returncode == 0 else None


def _live_card(runner: Runner, board: str, task: str, run_id: str) -> tuple[Optional[bool], str]:
    """Whether `run_id` is the card's active run, and the card's `show --json` output.

    The first value is None when the card cannot be read, and False for a stale run.
    """
    outcome = _ran(runner, show_argv(board, task))
    live = run_is_live(outcome.stdout, run_id) if outcome is not None else None
    return live, outcome.stdout if outcome is not None else ""


def before_tool_call(tool_name: Any, args: Any, *, settings: Settings, own_task: str, board: str,
                     session_source: Any, run_id: str, directory: Path, runner: Runner,
                     comment: Commenter) -> Decision:
    """Change the card's model before the tool call commits, when `run_id` is the card's active run. Never raises."""
    try:
        return _before_tool_call(tool_name, args, settings, own_task, board, session_source, run_id,
                                 directory, runner, comment)
    except Exception:
        return NOTHING


def _before_tool_call(tool_name, args, settings, own_task, board, session_source, run_id, directory, runner, comment):
    path = state_path(directory, board, own_task)
    if path is None:
        decision = decide_before(tool_name, args, settings, own_task, session_source, None)
        if decision.action is not Action.NOTHING:
            _report(comment, own_task, _what(decision.action), "the board or card name is unusable")
        return NOTHING
    decision = decide_before(tool_name, args, settings, own_task, session_source, read_state(path))
    if decision.action is Action.NOTHING:
        return decision
    live, shown = _live_card(runner, board, own_task, run_id)
    if live is None:
        _report(comment, own_task, _what(decision.action), "the card could not be read")
        return NOTHING
    if not live:
        return NOTHING
    if decision.record:
        current = parse_override(shown)
        if current is None:
            _report(comment, own_task, "read the card's current model, so the review model was not set",
                    "the card's model could not be read")
            return NOTHING
        if not decision.target.model and current == Override():
            return NOTHING
        try:
            write_state(path, State(current, settings.review))
        except OSError:
            _report(comment, own_task, "save the implementer's model, so it did not switch the card to the review model",
                    "the state file could not be written")
            return NOTHING
    _change(runner, comment, board, own_task, decision.target, decision.action)
    return decision


def after_tool_call(tool_name: Any, args: Any, result: Any, *, settings: Settings, own_task: str, board: str,
                    session_source: Any, run_id: str, directory: Path, runner: Runner,
                    comment: Commenter) -> Decision:
    """Undo `before_tool_call` when the tool call failed. Never raises."""
    try:
        path = state_path(directory, board, own_task)
        if path is None:
            return NOTHING
        decision = decide_after(tool_name, args, result, settings, own_task, session_source, read_state(path))
        if decision.action is Action.NOTHING:
            return NOTHING
        live, _ = _live_card(runner, board, own_task, run_id)
        if live is None:
            _report(comment, own_task, _what(decision.action), "the card could not be read")
            return NOTHING
        if not live:
            return NOTHING
        _change(runner, comment, board, own_task, decision.target, decision.action)
        return decision
    except Exception:
        return NOTHING


def _what(action: Action) -> str:
    return "switch the card to the review model" if action is Action.SWITCH else "restore the implementer's model"


def _change(runner: Runner, comment: Commenter, board: str, task: str, target: Override, action: Action) -> None:
    """Set the card's override, then read the card again: only a card that shows the target counts as changed."""
    if target.provider and not target.model:
        _report(comment, task, _what(action), "a provider without a model is not an override")
        return
    if _ran(runner, set_model_argv(board, task, target)) is None:
        _report(comment, task, _what(action), "set-model failed")
        return
    shown = _ran(runner, show_argv(board, task))
    if shown is None or parse_override(shown.stdout) != target:
        _report(comment, task, _what(action), "the card does not show the new model")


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
