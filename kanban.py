"""What conveyor asks of the Hermes Kanban from a hook: tool names, `hermes kanban show`, and the terminal tool."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any, Callable, Optional

from .merge import CommandResult

CHANGES_TOOL = "kanban_request_changes"
COMMENT_TOOL = "kanban_comment"
BLOCK_TOOL = "kanban_block"
TERMINAL_TOOL = "terminal"
# Hermes cuts a pre_tool_call callback off after 30 seconds and then blocks the tool call.
# Two commands at this limit stay under that.
TIMEOUT_SECONDS = 12
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
Runner = Callable[[list[str], int], Any]
Dispatch = Callable[[str, dict], Any]


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def tool_succeeded(result: Any) -> bool:
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return False
    return isinstance(result, dict) and result.get("ok") is True


def show_argv(board: str, task: str) -> list[str]:
    return ["hermes", "kanban", "--board", board, "show", task, "--json"]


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


def parse_terminal(result: Any, read: Callable[[str], str]) -> CommandResult:
    """The terminal tool's JSON result as a command result. Exit code 124 when it carries no exit code.

    A result whose output overflowed the tool's window carries `full_output_path`, the whole
    output, which `read` returns.
    """
    try:
        data = json.loads(result) if isinstance(result, str) else result
    except ValueError:
        return CommandResult(124, "", "the terminal tool returned no JSON")
    if not isinstance(data, dict):
        return CommandResult(124, "", "the terminal tool returned no JSON object")
    code, error = data.get("exit_code"), _text(data.get("error"))
    if not isinstance(code, int) or isinstance(code, bool):
        return CommandResult(124, "", error or "the terminal tool returned no exit code")
    output = data.get("output") if isinstance(data.get("output"), str) else ""
    spill = _text(data.get("full_output_path"))
    if spill:
        try:
            output = read(spill)
        except OSError:
            return CommandResult(124, "", "the terminal tool's full output could not be read")
    return CommandResult(code, output, error)


def _read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def terminal_runner(dispatch: Dispatch, read: Callable[[str], str] = _read_text) -> Runner:
    """Run a command through `ctx.dispatch_tool("terminal", ...)`, the supported way for a hook to run `hermes`."""
    def run(argv: list[str], timeout: int) -> CommandResult:
        command = " ".join(shlex.quote(part) for part in argv)
        try:
            result = dispatch(TERMINAL_TOOL, {"command": command, "timeout": timeout})
        except Exception as error:
            return CommandResult(124, "", type(error).__name__)
        return parse_terminal(result, read)
    return run
