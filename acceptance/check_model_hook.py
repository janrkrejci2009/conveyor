#!/usr/bin/env python3
"""Run the model hook of this checkout against the installed Hermes, on a throwaway board, with a fenced terminal.

conveyor's model hook changes a card's model from the worker's own process. Hermes fences the children of a worker's
terminal tool with `HERMES_DELEGATED_CHILD_CONTEXT` and refuses every Kanban write they make, so the hook must never
depend on the terminal. This script builds a card on a throwaway board, claims it as a worker would, registers the
plugin with a context whose `terminal` tool is fenced, calls the hooks the way Hermes does, and reads the card's model
and events back from the board's database:

    HERMES_KANBAN_HOME=<an empty directory> python3 acceptance/run_in_hermes.py acceptance/check_model_hook.py

It has to run with the Python that can import `hermes_cli`, which `run_in_hermes.py` starts. `HERMES_KANBAN_HOME` must be a directory of its own, so
that it can never write to the board you work on, and `HERMES_KANBAN_DB` and `HERMES_DELEGATED_CHILD_CONTEXT` must be
unset: the process of a worker has no fence marker, and the script gives the marker to the terminal's children only.
It exits 0 when every check holds, 1 when one does not, and 2 when it could not run the checks.
"""

import contextlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence

MARKER = "HERMES_DELEGATED_CHILD_CONTEXT"
BOARD = "conveyor-model-probe"
IMPLEMENTER = ("probe-implementer-model", "probe-implementer-provider")
REVIEW = ("probe-review-model", "probe-review-provider")
IMPLEMENTER_CONFIG = "skills:\n  auto_load:\n    - conveyor:worker-contract\n    - conveyor:implement\n"
FENCE_MESSAGE = "cannot mutate Kanban"
PROBE = "hermes kanban --board {board} set-model {task} probe-x"
OK = json.dumps({"ok": True})
FAILED = json.dumps({"error": "the tool call failed"})
Cli = Callable[[Sequence[str], Mapping[str, str]], "subprocess.CompletedProcess[str]"]


def run_cli(argv: Sequence[str], env: Mapping[str, str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(list(argv), capture_output=True, text=True, errors="replace", timeout=120, env=dict(env),
                          stdin=subprocess.DEVNULL, check=False)


class Context:
    """The plugin context of a worker. Its `terminal` tool is the fenced one: the commands it runs carry the marker."""

    def __init__(self, env: Mapping[str, str], cli: Cli, fence: str):
        self.settings = {"review_model": REVIEW[0], "review_provider": REVIEW[1]}
        self.profile_name = "impl"
        self.hooks, self.comments, self.terminal_calls = {}, [], []
        self._env, self._cli, self._fence = env, cli, fence

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return "kanban"

    def in_delegated_child(self):
        return False

    def dispatch_tool(self, name, args):
        if name == "terminal":
            self.terminal_calls.append(args["command"])
            done = self._cli(["sh", "-c", args["command"]], {**self._env, MARKER: self._fence})
            return json.dumps({"output": done.stdout + done.stderr, "exit_code": done.returncode, "error": None})
        if name == "kanban_comment":
            self.comments.append(args["body"])
        return "{}"

    def pre(self, tool: str):
        return self.hooks["pre_tool_call"](tool_name=tool, args={})

    def post(self, tool: str, result: str):
        return self.hooks["post_tool_call"](tool_name=tool, args={}, result=result)


@contextlib.contextmanager
def environment(**changes: Optional[str]):
    """Set (or, for None, remove) variables of this process, and put them back."""
    saved = {name: os.environ.get(name) for name in changes}
    try:
        for name, value in changes.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def load_plugin(checkout: Path):
    name = "conveyor_under_check"
    for loaded in [loaded for loaded in sys.modules if loaded == name or loaded.startswith(f"{name}.")]:
        del sys.modules[loaded]
    spec = importlib.util.spec_from_file_location(name, checkout / "__init__.py",
                                                  submodule_search_locations=[str(checkout)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def check(env: Mapping[str, str], checkout: Path, cli: Cli = run_cli, out=print) -> int:
    home = env.get("HERMES_KANBAN_HOME", "").strip()
    if not home or not os.path.isabs(home) or env.get("HERMES_KANBAN_DB") or env.get(MARKER):
        out("not run: set HERMES_KANBAN_HOME to a directory of its own, and leave HERMES_KANBAN_DB and "
            f"{MARKER} unset, so that no board you work on can be written.")
        return 2
    try:
        from hermes_cli import kanban_db as kb
        from hermes_cli import kanban_db_connect as connection
    except Exception as error:
        out(f"not run: this Python cannot import the Kanban layer of Hermes ({type(error).__name__}). Run the script "
            "with the Python of the Hermes install.")
        return 2
    with environment(HERMES_HOME=str(Path(home) / "plugin-home"), HERMES_KANBAN_TASK=None, HERMES_KANBAN_RUN_ID=None,
                     HERMES_KANBAN_BOARD=None):
        try:
            profile = Path(home) / "plugin-home" / "profiles" / "impl"
            profile.mkdir(parents=True, exist_ok=True)
            (profile / "config.yaml").write_text(IMPLEMENTER_CONFIG, encoding="utf-8")
            kb.create_board(BOARD)
            conn = connection.connect(board=BOARD)
            task = kb.create_task(conn, title="model hook probe", assignee="impl",
                                  model_override=IMPLEMENTER[0], provider_override=IMPLEMENTER[1])
            claimed = kb.claim_task(conn, task)
            run = claimed.current_run_id if claimed is not None else None
            pin = str(kb.kanban_db_path(board=BOARD))
            plugin = load_plugin(checkout)
        except Exception as error:
            out(f"not run: the throwaway board, its card or the plugin could not be set up ({type(error).__name__}).")
            return 2
        if run is None:
            out("not run: the card of the throwaway board could not be claimed.")
            return 2
        try:
            return _checks(env, cli, out, kb, conn, task, run, pin, home, plugin)
        finally:
            conn.close()


def _checks(env, cli, out, kb, conn, task, run, pin, home, plugin) -> int:
    def override():
        card = kb.get_task(conn, task)
        return (card.model_override, card.provider_override)

    def writes():
        return [event for event in kb.list_events(conn, task) if event.kind == "model_override_set"]

    ctx = Context(env, cli, home)
    worker = dict(HERMES_KANBAN_TASK=task, HERMES_KANBAN_BOARD=BOARD, HERMES_KANBAN_RUN_ID=str(run),
                  HERMES_KANBAN_DB=pin)

    def fail(what: str) -> int:
        out(f"FAIL {what}")
        return 1

    def forget() -> None:
        ctx.hooks["kanban_task_completed"](task_id=task, board=BOARD)

    shown = json.loads(ctx.dispatch_tool("terminal", {"command": PROBE.format(board=BOARD, task=task)}))
    if shown["exit_code"] == 0 or override() != IMPLEMENTER:
        return fail("the terminal of a worker was not refused a Kanban write: this Hermes does not fence it, so "
                    "the checks below prove nothing.")
    if FENCE_MESSAGE not in shown["output"]:
        out("not run: the command of the fenced terminal failed, but not with the fence's message, so it is not "
            "known that it was refused by the fence (is `hermes` on PATH?).")
        return 2
    out("ok   a Kanban write from a command of the fenced terminal is refused, and the card is unchanged")

    with environment(**worker):
        plugin.register(ctx)
        ctx.pre("kanban_request_review")
        if override() != REVIEW or len(writes()) != 1 or ctx.comments:
            return fail("kanban_request_review did not put the review model on the card from the worker's process.")
        out("ok   kanban_request_review puts the review model and provider on the card, with one model_override_set event")

        ctx.post("kanban_request_review", FAILED)
        if override() != IMPLEMENTER or len(writes()) != 2 or ctx.comments:
            return fail("a failed kanban_request_review did not put the implementer's model back.")
        out("ok   a failed kanban_request_review puts the implementer's model and provider back")

        ctx.pre("kanban_request_review")
        ctx.post("kanban_request_review", OK)
        ctx.settings = {}
        ctx.pre("kanban_request_changes")
        if override() != IMPLEMENTER or ctx.comments:
            return fail("kanban_request_changes did not restore the implementer's model.")
        out("ok   kanban_request_changes restores the implementer's model and provider")

        forget()
        ctx.settings = {"review_model": "", "review_provider": ""}
        ctx.pre("kanban_request_review")
        if override() != (None, None) or ctx.comments:
            return fail("an empty review_model did not clear the model and the provider.")
        out("ok   an empty review_model clears the model and the provider")
        ctx.pre("kanban_request_changes")
        forget()
        ctx.settings = {"review_model": REVIEW[0], "review_provider": REVIEW[1]}

    before = len(writes())
    with environment(**{**worker, "HERMES_KANBAN_RUN_ID": str(run + 1000)}):
        ctx.pre("kanban_request_review")
    if override() != IMPLEMENTER or len(writes()) != before or ctx.comments:
        return fail("a run that is not the card's active run changed the card or posted a comment.")
    out("ok   a run that is not the card's active run changes nothing")

    with environment(**worker, **{MARKER: home}):
        ctx.pre("kanban_request_review")
    if override() != IMPLEMENTER or len(writes()) != before or len(ctx.comments) != 1:
        return fail("a hook inside a fenced process did not stop, or did not post exactly one comment.")
    out("ok   a hook that finds its own process fenced writes nothing and posts one comment")

    ctx.comments.clear()
    if not kb.block_task(conn, task, reason="probe") or kb.get_task(conn, task).current_run_id is not None:
        out("not run: the run of the throwaway card could not be ended.")
        return 2
    with environment(**worker):
        ctx.pre("kanban_request_review")
    if override() != IMPLEMENTER or len(writes()) != before or ctx.comments:
        return fail("a run that has ended changed the card or posted a comment.")
    out("ok   a run that has ended changes nothing")

    ctx.comments.clear()
    try:
        archived = kb.archive_task(conn, task)
    except Exception as error:
        out(f"not run: the throwaway card could not be archived ({type(error).__name__}).")
        return 2
    if not archived or kb.get_task(conn, task).status != "archived":
        out("not run: the throwaway card could not be archived.")
        return 2
    with environment(**worker):
        ctx.pre("kanban_request_review")
    if override() != IMPLEMENTER or len(writes()) != before or len(ctx.comments) != 1:
        return fail("an archived card was written, or the hook did not post exactly one comment.")
    out("ok   an archived card is not written, and the hook posts one comment")

    if ctx.terminal_calls != [PROBE.format(board=BOARD, task=task)]:
        return fail("a hook used the terminal tool.")
    out("ok   no hook used the terminal tool")
    return 0


if __name__ == "__main__":
    sys.exit(check(os.environ, Path(__file__).resolve().parent.parent))
