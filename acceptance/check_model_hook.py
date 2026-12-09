#!/usr/bin/env python3
"""Check that the command the model hook runs works from a worker's process and not from its terminal.

conveyor's hooks run `hermes kanban set-model` as a child of the worker's process. Hermes fences the children of a
worker's terminal tool with `HERMES_DELEGATED_CHILD_CONTEXT` and refuses every Kanban write from them, and the worker's
own process has no such marker. This script makes both facts visible on the installed Hermes, on a throwaway board:

    python3 acceptance/check_model_hook.py

It needs `hermes` on PATH and `HERMES_KANBAN_HOME` set to a directory of its own, so that it can never write to the
board you work on. It exits 0 when both facts hold, 1 when one does not, and 2 when it could not run the check.
"""

import json
import os
import re
import subprocess
import sys
from typing import Callable, Mapping, Optional, Sequence

MARKER = "HERMES_DELEGATED_CHILD_CONTEXT"
BOARD = "conveyor-model-probe"
Run = Callable[[Sequence[str], Mapping[str, str]], "subprocess.CompletedProcess[str]"]


def run(argv: Sequence[str], env: Mapping[str, str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(list(argv), capture_output=True, text=True, errors="replace", timeout=120, env=dict(env),
                          stdin=subprocess.DEVNULL, check=False)


def card_id(output: str) -> Optional[str]:
    """The id of the card `hermes kanban create` printed, or None."""
    found = re.search(r"\bt_[0-9a-f]{6,}\b", output)
    return found.group(0) if found else None


def override(shown: str) -> Optional[tuple]:
    try:
        task = json.loads(shown)["task"]
        return (task.get("model_override") or None, task.get("provider_override") or None)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def check(env: Mapping[str, str], runner: Run = run, out=print) -> int:
    home = env.get("HERMES_KANBAN_HOME", "").strip()
    if not home or not os.path.isabs(home) or env.get("HERMES_KANBAN_DB") or env.get(MARKER):
        out("not run: set HERMES_KANBAN_HOME to a directory of its own, and leave HERMES_KANBAN_DB and "
            f"{MARKER} unset, so that no board you work on can be written.")
        return 2
    base = ["hermes", "kanban", "--board", BOARD]
    created = runner(["hermes", "kanban", "boards", "create", BOARD], env)
    card = runner([*base, "create", "model hook probe"], env)
    task = card_id(card.stdout) if created.returncode == 0 and card.returncode == 0 else None
    if task is None:
        out(f"not run: the throwaway board and card could not be created (exit codes {created.returncode}, {card.returncode}).")
        return 2

    fenced = {**env, MARKER: home}
    refused = runner([*base, "set-model", task, "gpt-x", "--provider", "openai-codex"], fenced)
    if refused.returncode == 0:
        out("FAIL set-model succeeded from a child that carries the fence marker: the worker's terminal is not fenced "
            "on this Hermes, so the check below proves nothing.")
        return 1
    out("ok   set-model is refused from a child that carries the fence marker (the worker's terminal)")

    allowed = runner([*base, "set-model", task, "gpt-x", "--provider", "openai-codex"], env)
    switched = override(runner([*base, "show", task, "--json"], env).stdout)
    if allowed.returncode != 0 or switched != ("gpt-x", "openai-codex"):
        out(f"FAIL set-model from a child of the worker's process did not switch the card (exit code {allowed.returncode}).")
        return 1
    out("ok   set-model from a child of the worker's process switches the card, and show confirms it")

    cleared = runner([*base, "set-model", task, "none"], env)
    if cleared.returncode != 0 or override(runner([*base, "show", task, "--json"], env).stdout) != (None, None):
        out(f"FAIL set-model none did not clear the model and the provider (exit code {cleared.returncode}).")
        return 1
    out("ok   set-model none clears the model and the provider")
    return 0


if __name__ == "__main__":
    sys.exit(check(os.environ))
