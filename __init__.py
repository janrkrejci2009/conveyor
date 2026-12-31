"""conveyor: run software work through the Hermes Kanban with role skills."""

from __future__ import annotations

import argparse
import logging
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import (
    chain,
    checkout,
    doctor,
    escalation,
    flow_reader,
    gates,
    improvement,
    kanban,
    links,
    merge,
    plan_review,
    prompt_section,
    reader,
    triage_guard,
)
from .reviewer import REVIEW_TOOL, WORKER_SESSION, route_review

if TYPE_CHECKING:
    from hermes_cli.plugins import PluginContext

log = logging.getLogger("conveyor")

SKILLS_DIR = Path(__file__).parent / "skills"
# One deadline for all the reads of one hook invocation. It holds with `plugins.hook_callback_timeout` >= 30 s.
READ_DEADLINE_SECONDS = 20.0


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
    flow_reader.setup_parser(commands)


def handle_cli(args: argparse.Namespace) -> int:
    command = getattr(args, "conveyor_command", None)
    if command == "doctor":
        return doctor.handle(args)
    if command == "merge":
        return merge.handle(args, merge.load_settings())
    if command == "waits":
        return flow_reader.handle(args)
    print("Usage: hermes conveyor {doctor [profile ...] [--json] | merge {dry-run [--json] | status [--json]}"
          " | waits --board <board> [--json]}")
    return 2


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _cards() -> escalation.Cards:
    return escalation.kanban_cards()


def _spawn(work) -> threading.Thread:
    """Run `work` on a daemon thread: a merge pass can take minutes and must not hold the Kanban tick."""
    thread = threading.Thread(target=work, name="conveyor-merge", daemon=True)
    thread.start()
    return thread


def register(ctx: PluginContext) -> None:
    for name, path in skill_files().items():
        ctx.register_skill(name, path)

    runner = kanban.terminal_runner(ctx.dispatch_tool)

    def roles(profile: str) -> list:
        facts = doctor.read_profile(doctor.hermes_root(), profile)
        if not facts.config_found:
            raise FileNotFoundError("the profile has no config.yaml")
        return doctor.roles_of(facts)

    attempts: list = []
    reserved: dict = {}

    def plan_covered(name: str):
        """(True, settings, families) when `name` is an implementer profile that opted in to plan review, else (False, None, None)."""
        facts = doctor.read_profile(doctor.hermes_root(), name)
        if not facts.config_found or doctor.Role.IMPLEMENT not in doctor.roles_of(facts) or not facts.plan_review_set:
            return False, None, None
        return True, facts.plan_review, facts.families

    def plan_message(settings, board: str, task: str, read=runner, families=None) -> str:
        """Why the card has no valid plan review, or "". An error in the rule is a refusal."""
        try:
            return plan_review.card_refusal(task_id=task, board=board, show=plan_review.reader(read, board),
                                            directory=plan_review.receipts_dir(), settings=settings,
                                            families=families)
        except Exception as error:
            log.warning("conveyor: plan review check of card %s failed: %s", task, type(error).__name__)
            return f"conveyor: plan review: could not check the plan review ({type(error).__name__})."

    def plan_barrier(read):
        """A block for each model turn and tool call of a covered implementer's worker that has no valid plan review.

        Nothing is kept between calls: every turn and every tool call reads the card and the receipts again."""
        try:
            if ctx.session_source() != WORKER_SESSION:
                return None
            covered, settings, families = plan_covered(_text(ctx.profile_name))
        except Exception:
            return None
        if not covered:
            return None
        message = plan_message(settings, os.environ.get("HERMES_KANBAN_BOARD", ""),
                               os.environ.get("HERMES_KANBAN_TASK", ""), read, families)
        return {"action": "block", "message": message} if message else None

    def invocation(hook):
        """Wrap a hook so that each call reads the card through a new in-process runner with one shared deadline.

        When the hook blocks and that runner recorded a failure, the block names the reason of the failure."""
        def run(*args, **kwargs):
            read = reader.db_runner(os.environ.get("HERMES_KANBAN_BOARD", ""),
                                    time.monotonic() + READ_DEADLINE_SECONDS)
            directive = hook(read, *args, **kwargs)
            if isinstance(directive, dict) and directive.get("action") == "block" and read.failure:
                return {"action": "block", "message": f"conveyor: could not read the card ({read.failure})"}
            return directive
        run.__name__ = getattr(hook, "__name__", "hook")
        return run

    @invocation
    def on_pre_llm_call(read, **kwargs):
        return plan_barrier(read)

    def plan_scope(tool_name, args) -> bool:
        return plan_review.in_scope(tool_name=tool_name, args=args, session_source=ctx.session_source(),
                                    own_task=os.environ.get("HERMES_KANBAN_TASK", ""), profile=ctx.profile_name,
                                    roles=roles)

    def plan_gate(tool_name, args, read):
        """Check the reviewer's round before the completion and reserve its slot. A refusal is a block."""
        reserved.clear()
        if not plan_scope(tool_name, args):
            return None
        try:
            directive, found = plan_review.gate(
                args=args, own=os.environ.get("HERMES_KANBAN_TASK", ""),
                board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                directory=plan_review.receipts_dir(), runner=read)
        except Exception as error:
            log.warning("conveyor: plan review check failed: %s", type(error).__name__)
            return {"action": "block", "message": "conveyor: plan review: could not check the round, so it did not "
                    "complete the card. Call kanban_complete again with the same metadata."}
        if found is not None:
            reserved["round"] = found
        return directive

    def write_plan_receipt(tool_name, args, result) -> None:
        found = reserved.pop("round", None)
        if found is None or not kanban.tool_succeeded(result) or not plan_scope(tool_name, args):
            return
        try:
            plan_review.write_receipt(
                plan_review.receipts_dir(), board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                task=os.environ.get("HERMES_KANBAN_TASK", ""), run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                profile=_text(ctx.profile_name), found=found, attempts=list(attempts))
        except Exception as error:
            log.warning("conveyor: could not write the plan-review receipt: %s", type(error).__name__)

    def on_model_attempt(provider=None, model=None, **kwargs):
        attempts.append([provider if isinstance(provider, str) else "", model if isinstance(model, str) else ""])
        return None

    def comment_rewrite(args):
        """A modify directive that swaps each pull request URL in the comment body for `owner/repo#number`.

        It never vetoes. Outside a conveyor role in a Kanban worker session, or on any internal error, the comment is left alone."""
        try:
            if ctx.session_source() != WORKER_SESSION or not isinstance(args, dict):
                return None
            if not {doctor.Role.IMPLEMENT, doctor.Role.REVIEW} & set(roles(_text(ctx.profile_name))):
                return None
            body = links.rewrite(args.get("body"))
        except Exception as error:
            log.warning("conveyor: comment rewrite failed: %s", type(error).__name__)
            return None
        return {"action": "modify", "args": {"body": body}} if body is not None else None

    @invocation
    def on_pre_tool_call(read, tool_name=None, args=None, **kwargs):
        barrier = plan_barrier(read)
        if barrier:
            return barrier
        if tool_name == kanban.COMMENT_TOOL:
            return comment_rewrite(args)
        if tool_name == triage_guard.TOOL:
            return triage_guard.on_block(tool_name, args, session_source=ctx.session_source(),
                                         profile=_text(ctx.profile_name), roles=roles)
        if tool_name == kanban.CHANGES_TOOL:
            return return_gate(args, read)
        if tool_name == chain.COMPLETE_TOOL:
            implementer = chain.implementer_complete(
                tool_name, args,
                profile=ctx.profile_name,
                session_source=ctx.session_source(),
                own_task=os.environ.get("HERMES_KANBAN_TASK", ""),
                roles=roles,
            )
            if implementer:
                return implementer
            directive = chain.on_completion(
                tool_name, args,
                profile=ctx.profile_name,
                session_source=ctx.session_source(),
                own_task=os.environ.get("HERMES_KANBAN_TASK", ""),
                board=os.environ.get("HERMES_KANBAN_BOARD", ""),
                run_id=os.environ.get("HERMES_KANBAN_RUN_ID", ""),
                directory=chain.chains_dir(),
                runner=read,
                dispatch=ctx.dispatch_tool,
            )
            if directive and directive.get("action") == "block":
                return directive
            return plan_gate(tool_name, args, read) or directive
        if tool_name != REVIEW_TOOL:
            return None
        refusal = chain.reviewer_handoff(args, roles=roles, **chain_scope())
        if refusal:
            return refusal
        gate = handoff_gate(args, read)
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
        return directive

    def read_card(read):
        shown = read(kanban.show_argv(os.environ.get("HERMES_KANBAN_BOARD", ""), os.environ.get("HERMES_KANBAN_TASK", "")),
                     kanban.TIMEOUT_SECONDS)
        if shown.returncode != 0:
            return None
        try:
            return merge.parse_card(shown.stdout)
        except ValueError:
            return None

    def return_gate(args, read):
        own = os.environ.get("HERMES_KANBAN_TASK", "")
        reason = args.get("reason") if isinstance(args, dict) else ""
        if ctx.session_source() != WORKER_SESSION or not chain._own_card(args, own):
            return None
        if isinstance(reason, str) and reason.strip().lower().startswith(merge.RELAY_PREFIX):
            return None
        card = read_card(read)
        if card is None:
            return {"action": "block", "message": "conveyor: could not read the card to count its returns, so it did "
                    "not return the card. Call kanban_request_changes again with the same reason."}
        message = escalation.refusal(card, reason if isinstance(reason, str) else "")
        return {"action": "block", "message": message} if message else None

    def handoff_gate(args, read):
        own = os.environ.get("HERMES_KANBAN_TASK", "")
        if ctx.session_source() != WORKER_SESSION or not chain._own_card(args, own):
            return None
        with merge._proof_git_env():  # every git of the handoff, `merge.run_command` too, runs with no replacements or grafts
            message = gates.handoff_refusal(args, show=lambda: read_card(read), git=merge.run_command,
                                            v31=ctx.get_config("v31", default=None), root=doctor.hermes_root(),
                                            raw=merge._proof_raw)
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
        if tool_name == chain.COMPLETE_TOOL:
            write_plan_receipt(tool_name, args, result)
        if tool_name == REVIEW_TOOL:
            try:
                chain.after_handoff(args, result, review_chain=chain.read_setting(ctx.get_config), **chain_scope())
            except Exception as error:
                log.warning("conveyor: review chain handoff failed: %s", type(error).__name__)
            if kanban.tool_succeeded(result):
                leave_implementer(os.environ.get("HERMES_KANBAN_BOARD", ""), os.environ.get("HERMES_KANBAN_TASK", ""))
        return None

    def leave_implementer(board, task) -> None:
        """The card left the implementer: its escalation model must not reach the reviewers."""
        if not task:
            return
        try:
            result = escalation.clear(_cards(), escalation.escalations_dir(), board, task)
            if result == "failed":
                log.warning("conveyor: could not clear the model override of card %s; the next claim repeats it", task)
        except Exception as error:
            log.warning("conveyor: clearing the model override of card %s failed: %s", task, type(error).__name__)

    def on_task_blocked(task_id=None, board=None, **kwargs):
        leave_implementer(_text(board) or os.environ.get("HERMES_KANBAN_BOARD", ""), _text(task_id))

    def refuse_at_claim(name: str, board: str, task: str) -> None:
        """Block the card of a covered implementer that has no valid plan review, so the Architect sees it.

        Best effort: when the block fails, the worker gate still stops every turn and tool call."""
        try:
            covered, settings, families = plan_covered(name)
            # The dispatcher has no agent session, so the terminal tool may not run there: ask `hermes` directly then.
            message = plan_message(settings, board, task, plan_review.with_fallback(runner, plan_review.process_runner), families) \
                if covered else ""
            if message and not _cards().block(board, task, f"{message} The Architect must add a valid PLAN REVIEW line."):
                log.warning("conveyor: could not block card %s that has no valid plan review", task)
        except Exception as error:
            log.warning("conveyor: blocking card %s without a valid plan review failed: %s", task, type(error).__name__)

    def on_task_claimed(task_id=None, board=None, assignee=None, **kwargs):
        """Runs in the dispatcher, after the claim and before the spawn. Only an implementer's card is touched."""
        try:
            name = _text(assignee)
            if not name or doctor.Role.IMPLEMENT not in roles(name):
                return
            refuse_at_claim(name, _text(board), _text(task_id))
            if escalation.apply(_cards(), escalation.escalations_dir(), _text(board), _text(task_id)) == "failed":
                log.warning("conveyor: could not set the escalation model on card %s", task_id)
        except Exception as error:
            log.warning("conveyor: setting the escalation model on card %s failed: %s", task_id, type(error).__name__)

    def on_task_updated(task_id=None, board=None, changed_fields=(), **kwargs):
        try:
            if "model_override" in (changed_fields or ()):
                escalation.record(_cards(), escalation.escalations_dir(), _text(board), _text(task_id))
        except Exception as error:
            log.warning("conveyor: recording the model of card %s failed: %s", task_id, type(error).__name__)

    def on_worker_spawned(task_id=None, board=None, assignee=None, **kwargs):
        try:
            name = _text(assignee)
            if name and doctor.Role.REVIEW in roles(name):
                escalation.warn_if_overridden(_cards(), _text(board), _text(task_id))
        except Exception as error:
            log.warning("conveyor: checking the model of card %s failed: %s", task_id, type(error).__name__)

    def on_task_completed(task_id=None, profile_name=None, board=None, run_id=None, **kwargs):
        def warn(step, error):
            log.warning("conveyor: %s failed for board=%s card=%s run=%s: %s",
                        step, board, task_id, run_id, type(error).__name__)

        name = (board.strip() if isinstance(board, str) else "") or os.environ.get("HERMES_KANBAN_BOARD", "")
        task = task_id.strip() if isinstance(task_id, str) else ""
        try:
            escalation.forget_escalation(escalation.escalations_dir(), name, task)
        except Exception as error:
            warn("escalation cleanup", error)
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

    def on_dispatch_tick(dry_run=False, board=None, outcome=None, **kwargs):
        if not dry_run and outcome != "skipped_locked":
            try:
                improvement.on_tick(ctx.get_config, doctor.hermes_root(), board)
            except Exception as error:
                log.warning("conveyor: improvement tick failed: %s", type(error).__name__)
        try:
            settings = merge.settings_from(ctx.get_config)
            root = doctor.hermes_root()
            if dry_run or not settings.enabled or not merge.has_pending(root):
                return None
            _spawn(lambda: merge_pass(root, settings))
        except Exception as error:
            log.warning("conveyor: merge tick failed: %s", type(error).__name__)
        return None

    ctx.register_hook("pre_llm_call", on_pre_llm_call)
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("post_tool_call", on_post_tool_call)
    ctx.register_hook("pre_api_request", on_model_attempt)
    ctx.register_hook("pre_auxiliary_call", on_model_attempt)
    ctx.register_hook("kanban_task_completed", on_task_completed)
    ctx.register_hook("on_kanban_dispatch_tick", on_dispatch_tick)
    ctx.register_hook("kanban_task_claimed", on_task_claimed)
    ctx.register_hook("kanban_task_blocked", on_task_blocked)
    ctx.register_hook("on_kanban_task_updated", on_task_updated)
    ctx.register_hook("on_kanban_worker_spawned", on_worker_spawned)
    def contract_roles(profile: str) -> list:
        """The roles for the prompt section: a skills.auto_load that is not a list is an error, not "no role"."""
        facts = doctor.read_profile(doctor.hermes_root(), profile)
        if not facts.config_found:
            raise FileNotFoundError("the profile has no config.yaml")
        if "skills.auto_load" in facts.not_lists:
            raise ValueError("skills.auto_load is not a list")
        from ruamel.yaml import YAML

        config_path = doctor.profile_dir(doctor.hermes_root(), profile) / "config.yaml"
        prompt_section.check_config_shape(YAML(typ="safe").load(config_path.read_text(encoding="utf-8")))
        return doctor.roles_of(facts)

    register_contract = getattr(ctx, "register_system_prompt_section", None)
    if callable(register_contract):
        try:
            register_contract(prompt_section.SECTION_ID, prompt_section.content_for(ctx, contract_roles, SKILLS_DIR),
                              position=prompt_section.POSITION, max_chars=prompt_section.MAX_CHARS)
        except Exception as error:
            log.warning("conveyor: could not register the prompt section (%s); workers get the role contract "
                        "from the skills only", type(error).__name__)
    else:
        log.warning("conveyor: this Hermes has no prompt section API, so the role contract reaches workers "
                    "through the skills only")
    ctx.register_cli_command(
        name="conveyor",
        help="Check the conveyor role profiles and run the merge queue",
        setup_fn=setup_cli,
        handler_fn=handle_cli,
    )
