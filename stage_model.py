"""Run a card's review on a different model than its implementation.

A card's model override belongs to the card, so the review run and every later
implementer run use whatever override is set. This module changes it by
subprocess when the card enters review and puts the implementer's value back
when the card is returned. The implementer's value lives in one file per card
under the Hermes home, because the implementer and the reviewer are different
profiles. No model decides any of it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from .doctor import hermes_root
from .reviewer import REVIEW_TOOL, WORKER_SESSION

CHANGES_TOOL = "kanban_request_changes"
COMMENT_TOOL = "kanban_comment"
TIMEOUT_SECONDS = 20
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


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
        return Override(self.review_model, self.review_provider)


@dataclass(frozen=True)
class Decision:
    action: Action
    target: Override = Override()
    record: Optional[Override] = None  # the implementer's override to store before switching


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


def decide(tool_name: Any, args: Any, result: Any, settings: Settings, own_task: str,
           session_source: Any, state: Optional[Override], current: Optional[Override]) -> Decision:
    """What to do after a tool call. `state` is the stored implementer override, `current` the card's override now."""
    if not settings.review_model or session_source != WORKER_SESSION or not own_task:
        return NOTHING
    if tool_name not in (REVIEW_TOOL, CHANGES_TOOL) or not tool_succeeded(result):
        return NOTHING
    target = _text(args.get("task_id")) if isinstance(args, dict) else ""
    if target and target != own_task:
        return NOTHING
    if tool_name == REVIEW_TOOL:
        if state is None and current is None:
            return NOTHING
        return Decision(Action.SWITCH, settings.review, record=current if state is None else None)
    if state is None:
        return NOTHING
    return Decision(Action.RESTORE, state)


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


def state_dir(root: Optional[Path] = None) -> Path:
    return (hermes_root() if root is None else root) / "plugin-data" / "conveyor" / "cards"


def state_path(directory: Path, board: str, task: str) -> Optional[Path]:
    if not (SAFE_NAME.fullmatch(board) and SAFE_NAME.fullmatch(task)):
        return None
    return directory / f"{board}--{task}.json"


def read_state(path: Path) -> Optional[Override]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Override(_text(data.get("model")), _text(data.get("provider")))
    except (OSError, ValueError, AttributeError):
        return None


def write_state(path: Path, override: Override) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps({"model": override.model, "provider": override.provider}), encoding="utf-8")
    os.replace(partial, path)


def run_subprocess(argv: list[str], timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(argv, 124, "", str(error))


Runner = Callable[[list[str], int], Any]
Commenter = Callable[[str, str], None]


def _ran(runner: Runner, argv: list[str]) -> Optional[Any]:
    outcome = runner(argv, TIMEOUT_SECONDS)
    return outcome if outcome.returncode == 0 else None


def after_tool_call(tool_name: Any, args: Any, result: Any, *, settings: Settings, own_task: str, board: str,
                    session_source: Any, directory: Path, runner: Runner, comment: Commenter) -> Decision:
    """Run the model change a finished tool call calls for. Never raises."""
    try:
        return _after_tool_call(tool_name, args, result, settings, own_task, board, session_source,
                                directory, runner, comment)
    except Exception:
        return NOTHING


def _after_tool_call(tool_name, args, result, settings, own_task, board, session_source, directory, runner, comment):
    path = state_path(directory, board, own_task)
    if path is None:
        return NOTHING
    state = read_state(path)
    current: Optional[Override] = None
    if tool_name == REVIEW_TOOL and state is None and decide(
            tool_name, args, result, settings, own_task, session_source, Override(), None).action is Action.SWITCH:
        shown = _ran(runner, show_argv(board, own_task))
        current = parse_override(shown.stdout) if shown else None
        if current is None:
            _report(comment, own_task, "read the card's current model, so the review model was not set")
            return NOTHING
    decision = decide(tool_name, args, result, settings, own_task, session_source, state, current)
    if decision.action is Action.NOTHING:
        return decision
    what = "switch the card to the review model" if decision.action is Action.SWITCH else "restore the implementer's model"
    try:
        if decision.record is not None:
            write_state(path, decision.record)
    except OSError:
        _report(comment, own_task, f"save the implementer's model, so it did not {what}")
        return NOTHING
    if _ran(runner, set_model_argv(board, own_task, decision.target)) is None:
        _report(comment, own_task, what)
    return decision


def _report(comment: Commenter, task: str, what: str) -> None:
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


def register(ctx, *, env: Optional[Mapping[str, str]] = None, directory: Optional[Path] = None,
             runner: Runner = run_subprocess) -> None:
    source: Mapping[str, str] = os.environ if env is None else env

    def where() -> Path:
        return state_dir() if directory is None else directory

    def comment(task: str, body: str) -> None:
        ctx.dispatch_tool(COMMENT_TOOL, {"task_id": task, "body": body})

    def on_post_tool_call(tool_name=None, args=None, result=None, **kwargs):
        if tool_name not in (REVIEW_TOOL, CHANGES_TOOL):
            return None
        try:
            after_tool_call(
                tool_name, args, result,
                settings=read_settings(ctx.get_config), own_task=source.get("HERMES_KANBAN_TASK", ""),
                board=source.get("HERMES_KANBAN_BOARD", ""), session_source=ctx.session_source(),
                directory=where(), runner=runner, comment=comment,
            )
        except Exception:
            pass
        return None

    def on_task_completed(task_id=None, board=None, **kwargs):
        try:
            forget_card(where(), _text(board) or source.get("HERMES_KANBAN_BOARD", ""), _text(task_id))
        except Exception:
            pass
        return None

    ctx.register_hook("post_tool_call", on_post_tool_call)
    ctx.register_hook("kanban_task_completed", on_task_completed)
