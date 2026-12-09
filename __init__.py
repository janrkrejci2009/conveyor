"""conveyor: run software work through the Hermes Kanban with role skills."""

from __future__ import annotations

import argparse
import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from . import chain, checkout, doctor, gates, kanban, merge, stage_model
from .reviewer import REVIEW_TOOL, WORKER_SESSION, route_review

if TYPE_CHECKING:
    from hermes_cli.plugins import PluginContext

log = logging.getLogger("conveyor")

SKILLS_DIR = Path(__file__).parent / "skills"


def skill_files() -> dict[str, Path]:
    return {
        child.name: child / "SKILL.md"
        for child in sorted(SKILLS_DIR.iterdir())
        if (child / "SKILL.md").is_file()
    }


def setup_cli(subparser: argparse.ArgumentParser) -> None:
    commands = subparser.add_subparsers(dest="conveyor_command")
    doctor.setup_parser(commands)
    merge.setup_parser(commands)


def handle_cli(args: argparse.Namespace) -> int:
    command = getattr(args, "conveyor_command", None)
    if command == "doctor":
        return doctor.handle(args)
    if command == "merge":
        return merge.handle(args, merge.load_settings())
    print("Usage: hermes conveyor {doctor [profile ...] [--json] | merge {dry-run [--json] | status [--json]}}")
    return 2


def _spawn(work) -> threading.Thread:
    """Run `work` on a daemon thread: a merge pass can take minutes and must not hold the Kanban tick."""
    thread = threading.Thread(target=work, name="conveyor-merge", daemon=True)
    thread.start()
    return thread


def register(ctx: PluginContext) -> None:
    for name, path in skill_files().items():
        ctx.register_skill(name, path)

    def comment(task: str, body: str) -> None:
        ctx.dispatch_tool(stage_model.COMMENT_TOOL, {"task_id": task, "body": body})

    changed: set[tuple[str, str]] = set()
    runner = stage_model.terminal_runner(ctx.dispatch_tool)

    def stage(call, tool_name, args, *extra) -> stage_model.Decision:
        try:
            return call(
                tool_name, args, *extra,
                settings=stage_model.read_settings(ctx.get_config),
                own_task=os.environ.get("HERMES_KANBAN_TASK", ""),
                board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                session_source=ctx.session_source(),
                run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                directory=stage_model.state_dir(),
                runner=runner,
                comment=comment,
            )
        except Exception:
            return stage_model.NOTHING

    def remember(tool_name, decision) -> None:
        if decision.action is not stage_model.Action.NOTHING:
            changed.add((os.environ.get("HERMES_KANBAN_TASK", ""), tool_name))

    def roles(profile: str) -> list:
        facts = doctor.read_profile(doctor.hermes_root(), profile)
        if not facts.config_found:
            raise FileNotFoundError("the profile has no config.yaml")
        return doctor.roles_of(facts)

    def on_pre_tool_call(tool_name=None, args=None, **kwargs):
        if tool_name == stage_model.CHANGES_TOOL:
            remember(tool_name, stage(stage_model.before_tool_call, tool_name, args))
            return None
        if tool_name == chain.COMPLETE_TOOL:
            return chain.on_completion(
                tool_name, args,
                profile=ctx.profile_name,
                session_source=ctx.session_source(),
                own_task=os.environ.get("HERMES_KANBAN_TASK", ""),
                board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                directory=chain.chains_dir(),
                runner=runner,
                dispatch=ctx.dispatch_tool,
            )
        if tool_name != REVIEW_TOOL:
            return None
        refusal = chain.reviewer_handoff(args, roles=roles, **chain_scope())
        if refusal:
            return refusal
        gate = handoff_gate(args)
        if gate:
            return gate
        review_chain = chain.read_setting(ctx.get_config)
        directive = route_review(
            tool_name, args,
            review_chain=review_chain,
            profile=ctx.profile_name,
            session_source=ctx.session_source(),
            own_task=os.environ.get("HERMES_KANBAN_TASK", ""),
        )
        if directive and directive.get("action") == "block":
            return directive
        try:
            handoff = chain.on_handoff(args, review_chain=review_chain, **chain_scope())
        except Exception as error:
            log.warning("conveyor: review chain handoff failed: %s", type(error).__name__)
            handoff = None
        if handoff and handoff.get("action") == "block":
            return handoff
        directive = handoff or directive
        final = dict(args) if isinstance(args, dict) else {}
        if directive and directive.get("action") == "modify":
            final.update(directive.get("args") or {})
        remember(tool_name, stage(stage_model.before_tool_call, tool_name, final))
        return directive

    def read_card():
        shown = runner(kanban.show_argv(os.environ.get("HERMES_KANBAN_BOARD", ""), os.environ.get("HERMES_KANBAN_TASK", "")),
                       kanban.TIMEOUT_SECONDS)
        if shown.returncode != 0:
            return None
        try:
            return merge.parse_card(shown.stdout)
        except ValueError:
            return None

    def handoff_gate(args):
        own = os.environ.get("HERMES_KANBAN_TASK", "")
        if ctx.session_source() != WORKER_SESSION or not chain._own_card(args, own):
            return None
        message = gates.handoff_refusal(args, show=read_card, git=merge.run_command)
        return {"action": "block", "message": message} if message else None

    def chain_scope() -> dict:
        return {
            "profile": ctx.profile_name,
            "session_source": ctx.session_source(),
            "own_task": os.environ.get("HERMES_KANBAN_TASK", ""),
            "board": os.environ.get("HERMES_KANBAN_BOARD", ""),
            "directory": chain.chains_dir(),
        }

    def on_post_tool_call(tool_name=None, args=None, result=None, **kwargs):
        if tool_name == REVIEW_TOOL:
            try:
                chain.after_handoff(args, result, review_chain=chain.read_setting(ctx.get_config), **chain_scope())
            except Exception as error:
                log.warning("conveyor: review chain handoff failed: %s", type(error).__name__)
        if tool_name in (REVIEW_TOOL, stage_model.CHANGES_TOOL) and \
                (os.environ.get("HERMES_KANBAN_TASK", ""), tool_name) in changed:
            changed.discard((os.environ.get("HERMES_KANBAN_TASK", ""), tool_name))
            stage(stage_model.after_tool_call, tool_name, args, result)
        return None

    def on_task_completed(task_id=None, profile_name=None, board=None, run_id=None, **kwargs):
        def warn(step, error):
            log.warning("conveyor: %s failed for board=%s card=%s run=%s: %s",
                        step, board, task_id, run_id, type(error).__name__)

        name = (board.strip() if isinstance(board, str) else "") or os.environ.get("HERMES_KANBAN_BOARD", "")
        task = task_id.strip() if isinstance(task_id, str) else ""
        try:
            stage_model.forget_card(stage_model.state_dir(), name, task)
        except Exception as error:
            warn("stage-model cleanup", error)
        try:
            chain.forget_card(chain.chains_dir(), name, task)
        except Exception as error:
            warn("review-chain cleanup", error)
        try:
            if merge.settings_from(ctx.get_config).enabled:
                merge.enqueue(doctor.hermes_root(), board=board, task_id=task_id, run_id=run_id,
                              profile_name=profile_name)
        except Exception as error:
            warn("merge enqueue", error)
        return None

    def merge_pass(root: Path, settings: merge.MergeSettings) -> None:
        try:
            for outcome in merge.run_queue(root, settings):
                if outcome.bad:
                    log.warning("conveyor: merge %s for board=%s card=%s: %s", outcome.action, outcome.board,
                                outcome.task_id, outcome.detail)
        except merge.Busy:
            pass
        except Exception as error:
            log.warning("conveyor: merge pass failed: %s", type(error).__name__)

    def on_dispatch_tick(dry_run=False, **kwargs):
        try:
            settings = merge.settings_from(ctx.get_config)
            root = doctor.hermes_root()
            if dry_run or not settings.enabled or not merge.has_pending(root):
                return None
            _spawn(lambda: merge_pass(root, settings))
        except Exception as error:
            log.warning("conveyor: merge tick failed: %s", type(error).__name__)
        return None

    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("post_tool_call", on_post_tool_call)
    ctx.register_hook("kanban_task_completed", on_task_completed)
    ctx.register_hook("on_kanban_dispatch_tick", on_dispatch_tick)
    ctx.register_cli_command(
        name="conveyor",
        help="Check the conveyor role profiles and run the merge queue",
        setup_fn=setup_cli,
        handler_fn=handle_cli,
    )
