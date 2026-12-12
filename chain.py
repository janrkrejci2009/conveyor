"""Review a card with an ordered chain of reviewer profiles, on the same card.

The implementer's profile sets `review_chain`. The implementer's handoff pins the
chain and the commit twice: in the handoff run's metadata as `conveyor_required`,
which Hermes stores and no reviewer can rewrite, and in one state file per card,
which records the approvals so far. Each approval but the last is recorded, then
returns the card to the implementer with the native `kanban_request_changes`, run
from the reviewer's own pre_tool_call, and the implementer's next run hands the
card on with `kanban_request_review`, which conveyor sends to the next reviewer.
A reviewer never requests review, so the original implementer stays the card's
implementer and any return reaches it. The last approval completes the card
natively and carries the full ordered proof, which the merge queue checks
against `conveyor_required`.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Optional

from .doctor import Role, hermes_root
from .merge import REQUIRED, Required, parse_card, relay_reason, required_handoff
from .reviewer import WORKER_SESSION
from .kanban import CHANGES_TOOL, SAFE_NAME, TIMEOUT_SECONDS, run_is_live, show_argv, tool_succeeded

COMPLETE_TOOL = "kanban_complete"
APPROVED = "approved"
PROOF_KEY = "conveyor_chain"

Runner = Callable[[list[str], int], Any]
Dispatch = Callable[[str, dict], Any]
Roles = Callable[[str], Any]


@dataclass(frozen=True)
class Chain:
    """`approvals` is a proper prefix of `chain`: the last approval completes the card and is never stored.

    `pr` is the pull request the handoff of `head_sha` named, carried to a relay that names none."""
    implementer: str
    chain: tuple[str, ...]
    head_sha: str
    approvals: tuple[str, ...]
    pr: str = ""

    @property
    def next(self) -> str:
        return self.chain[len(self.approvals)]

    @property
    def is_last(self) -> bool:
        return len(self.approvals) == len(self.chain) - 1


@dataclass(frozen=True)
class Handoff:
    state: Optional[Chain] = None
    refusal: str = ""


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _same(left: str, right: str) -> bool:
    return left.lower() == right.lower()


def read_setting(get_config: Callable[..., Any]) -> tuple[str, ...]:
    value = get_config("review_chain", default=[])
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(name.strip() for name in value if isinstance(name, str) and name.strip())


def parse(data: Any) -> Chain:
    """Raises ValueError, KeyError or TypeError when `data` is not a stored chain."""
    names = tuple(_text(name) for name in data["chain"])
    approvals = tuple(_text(name) for name in data["approvals"])
    head = _text(data["head_sha"])
    if not names or not all(names) or not head or len(approvals) >= len(names) \
            or approvals != names[:len(approvals)]:
        raise ValueError("not a chain")
    return Chain(_text(data["implementer"]), names, head, approvals, _text(data.get("pr")))


def to_data(state: Chain) -> dict:
    return {
        "implementer": state.implementer,
        "chain": list(state.chain),
        "head_sha": state.head_sha,
        "approvals": list(state.approvals),
        "pr": state.pr,
    }


def chains_dir(root: Optional[Path] = None) -> Path:
    return (hermes_root() if root is None else root) / "plugin-data" / "conveyor" / "chains"


def chain_path(directory: Path, board: str, task: str) -> Optional[Path]:
    if not (SAFE_NAME.fullmatch(board) and SAFE_NAME.fullmatch(task)):
        return None
    return directory / f"{board}--{task}.json"


def read_chain(path: Path) -> Optional[Chain]:
    try:
        return parse(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write_chain(path: Path, state: Chain) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(to_data(state)), encoding="utf-8")
    os.replace(partial, path)


def forget_card(directory: Path, board: str, task: str) -> None:
    path = chain_path(directory, board, task)
    if path is not None:
        path.unlink(missing_ok=True)


def _metadata(args: Any) -> dict:
    value = args.get("metadata") if isinstance(args, dict) else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _own_card(args: Any, own_task: str) -> bool:
    target = _text(args.get("task_id")) if isinstance(args, dict) else ""
    return bool(own_task) and (not target or target == own_task)


def _block(message: str) -> dict:
    return {"action": "block", "message": message}


def plan_handoff(args: Any, *, review_chain: tuple[str, ...], profile: Any, session_source: Any, own_task: str,
                 previous: Optional[Chain]) -> Optional[Handoff]:
    """The implementer's `kanban_request_review`, or None when the chain is not in play.

    A handoff of the same commit with the same chain keeps the approvals. Any other handoff
    starts the chain again. A handoff of the same commit keeps its pull request.
    """
    if session_source != WORKER_SESSION or not _own_card(args, own_task):
        return None
    named = _text(args.get("reviewer")) if isinstance(args, dict) else ""
    wanted = review_chain or ((named,) if named else ())
    if not wanted:
        if REQUIRED in _metadata(args):
            return Handoff(refusal=f"conveyor writes metadata.{REQUIRED} itself. Call kanban_request_review again "
                                   "without it.")
        return None
    refusal = _chain_refusal(wanted, _text(profile), bool(review_chain))
    if refusal:
        return Handoff(refusal=refusal)
    head = _text(_metadata(args).get("head_sha"))
    if not head:
        return Handoff(refusal="conveyor needs metadata.head_sha on kanban_request_review: the commit you hand "
                               "over, from `git rev-parse HEAD`. Call kanban_request_review again with it.")
    same_head = previous is not None and _same(previous.head_sha, head)
    given = _text(_metadata(args).get("pr"))
    pinned = previous.pr if same_head and previous else ""
    if given and pinned and given != pinned:
        return Handoff(refusal=f"conveyor: the card was handed over at {head} with the pull request {pinned}, not "
                               f"{given}. Call kanban_request_review again with metadata.pr {pinned}, or push a new "
                               "commit and hand that over.")
    keep = same_head and previous is not None and previous.chain == wanted and bool(previous.approvals)
    state = Chain(_text(profile), wanted, head, previous.approvals if keep and previous else (), given or pinned)
    if review_chain and named and not _same(named, state.next):
        return Handoff(refusal=f"conveyor sends this card to {state.next}, the next reviewer in review_chain, "
                               f"not to {named}. Call kanban_request_review again with no reviewer.")
    return Handoff(state)


def _chain_refusal(wanted: tuple[str, ...], me: str, configured: bool) -> str:
    """The refusal for a chain that its own implementer is in or that names one reviewer twice, or ""."""
    if any(_same(name, me) for name in wanted):
        if not configured:
            return (f"conveyor: {me} handed this card over and cannot review it. Call kanban_request_review again "
                    "with another reviewer.")
        return (f"conveyor: review_chain lists {me}, the profile that hands this card over, so the card would be "
                f"reviewed by its own implementer. The operator must remove {me} from "
                "plugins.entries.conveyor.settings.review_chain.")
    seen: set[str] = set()
    for name in wanted:
        if name.lower() in seen:
            return (f"conveyor: review_chain lists {name} more than once, so one profile would review this card "
                    "twice. The operator must list each reviewer once in plugins.entries.conveyor.settings.review_chain.")
        seen.add(name.lower())
    return ""


def on_handoff(args: Any, *, review_chain: tuple[str, ...], profile: Any, session_source: Any, own_task: str,
               board: str, directory: Path) -> Optional[dict]:
    """The pre_tool_call answer for the implementer's `kanban_request_review`. Writes nothing."""
    path = chain_path(directory, board, own_task)
    plan = plan_handoff(args, review_chain=review_chain, profile=profile, session_source=session_source,
                        own_task=own_task, previous=read_chain(path) if path is not None else None)
    if plan is None:
        return None
    if plan.refusal:
        return _block(plan.refusal)
    if plan.state is None:
        return None
    required = {"chain": list(plan.state.chain), "head_sha": plan.state.head_sha}
    carried = {"pr": plan.state.pr} if plan.state.pr else {}
    return {"action": "modify", "args": {"reviewer": plan.state.next,
                                         "metadata": {**_metadata(args), **carried, REQUIRED: required}}}


def reviewer_handoff(args: Any, *, profile: Any, session_source: Any, own_task: str, board: str, directory: Path,
                     roles: Roles) -> Optional[dict]:
    """The pre_tool_call answer for a worker's `kanban_request_review`: a block for a reviewer, None otherwise.

    Hermes records the profile that requests review as the card's implementer, so a reviewer
    that requested review would take the card over and could replace the chain. A reviewer is
    a profile with the review role or one in the chain pinned for this card. A profile whose
    role cannot be read is refused too.
    """
    if session_source != WORKER_SESSION:
        return None
    me = _text(profile)
    try:
        loaded = roles(me)
    except Exception:
        return _block(f"conveyor could not read the role of {me} from its config.yaml, so it did not hand the card "
                      f"over. Call kanban_block and ask the operator to run `hermes conveyor doctor {me}`.")
    path = chain_path(directory, board, own_task) if _own_card(args, own_task) else None
    pinned = read_chain(path) if path is not None else None
    if Role.REVIEW not in loaded and not (pinned and any(_same(me, name) for name in pinned.chain)):
        return None
    return _block(f"conveyor: {me} reviews cards and never requests review. To approve, call "
                  "kanban_complete with metadata.review_outcome \"approved\" and approved_head_sha. To return the "
                  "card to the implementer, call kanban_request_changes.")


def after_handoff(args: Any, result: Any, *, review_chain: tuple[str, ...], profile: Any, session_source: Any,
                  own_task: str, board: str, directory: Path) -> None:
    """Pin the chain once Hermes accepted the handoff, so a rejected or stale call writes nothing."""
    path = chain_path(directory, board, own_task)
    if path is None or not tool_succeeded(result):
        return
    plan = plan_handoff(args, review_chain=review_chain, profile=profile, session_source=session_source,
                        own_task=own_task, previous=read_chain(path))
    if plan is not None and plan.state is not None and not plan.refusal:
        write_chain(path, plan.state)


def approval_refusal(metadata: dict, state: Chain) -> str:
    """The refusal message for a completion that does not approve the pinned head, or ""."""
    if _text(metadata.get("review_outcome")) != APPROVED:
        return ("conveyor: this card is in a review chain, so kanban_complete must carry metadata.review_outcome "
                "\"approved\". To return the card, call kanban_request_changes. To stop for a human, call kanban_block.")
    approved = _text(metadata.get("approved_head_sha"))
    if not approved:
        return (f"conveyor needs metadata.approved_head_sha on an approval. The card was handed over at "
                f"{state.head_sha}: review that commit and call kanban_complete again with it.")
    if not _same(approved, state.head_sha):
        return (f"conveyor: the card was handed over at {state.head_sha}, not {approved}. Review "
                f"{state.head_sha} and call kanban_complete again with it as approved_head_sha, "
                "or return the card with kanban_request_changes.")
    return ""


def proof(state: Chain) -> dict:
    return {"chain": list(state.chain), "head_sha": state.head_sha, "approvals": list(state.approvals)}


def _dispatched(dispatch: Dispatch, name: str, args: dict) -> bool:
    try:
        return tool_succeeded(dispatch(name, args))
    except Exception:
        return False


def _matches(state: Chain, required: Required) -> bool:
    return (len(state.chain) == len(required.chain)
            and all(_same(a, b) for a, b in zip(state.chain, required.chain))
            and _same(state.head_sha, required.head_sha))


def _hand_over_again(required: Required) -> dict:
    return _block(f"conveyor has no record of the review chain this card was handed over with "
                  f"({', '.join(required.chain) or 'unreadable'} at {required.head_sha or 'no commit'}), so it did "
                  "not complete the card. Call kanban_request_changes with the reason \"conveyor: the chain record is "
                  "missing; the implementer hands the card over again\".")


IMPLEMENTER_COMPLETE = ("conveyor: the implementer never completes a card; call kanban_request_review with "
                        "metadata.head_sha, metadata.pr and metadata.acceptance (the last reviewer completes it)")


def implementer_complete(tool_name: Any, args: Any, *, profile: Any, session_source: Any, own_task: str,
                         roles: Callable[[str], Any]) -> Optional[dict]:
    """A block for a worker's `kanban_complete` on its own card when its profile has the implement role and not the review role.

    The rule reads only the profile's roles, never the card. When the roles cannot be read it
    returns None and leaves the call to `on_completion`. Never raises.
    """
    try:
        if tool_name != COMPLETE_TOOL or session_source != WORKER_SESSION or not _own_card(args, own_task):
            return None
        mine = set(roles(_text(profile)))
        if Role.IMPLEMENT in mine and Role.REVIEW not in mine:
            return _block(IMPLEMENTER_COMPLETE)
    except Exception:
        return None
    return None


def on_completion(tool_name: Any, args: Any, *, profile: Any, session_source: Any, own_task: str, board: str,
                  run_id: str, directory: Path, runner: Runner, dispatch: Dispatch) -> Optional[dict]:
    """The pre_tool_call answer for a worker's `kanban_complete` on its own card. Never raises.

    The chain in play is the one the implementer's latest handoff run pinned. A card with
    none passes through.
    """
    try:
        if tool_name != COMPLETE_TOOL or session_source != WORKER_SESSION or not _own_card(args, own_task):
            return None
        path = chain_path(directory, board, own_task)
        if path is None:
            return None
        shown = runner(show_argv(board, own_task), TIMEOUT_SECONDS)
        live = run_is_live(shown.stdout, run_id) if shown.returncode == 0 else None
        if live is None:
            return _block("conveyor could not read the card to check that this run still owns it, so it did not "
                          "complete the card. Call kanban_complete again with the same metadata.")
        if not live:
            return None
        required = required_handoff(parse_card(shown.stdout).runs)
        if required is None:
            return None
        if not required.valid:
            return _hand_over_again(required)
        me = _text(profile)
        if not any(_same(me, name) for name in required.chain):
            return _block(f"conveyor: the implementer handed this card to the review chain "
                          f"{', '.join(required.chain)}, and {me} is not in it, so it did not "
                          "complete the card. To hand the card over again, call kanban_request_review. To stop "
                          "for a human, call kanban_block.")
        state = read_chain(path)
        if state is None or not _matches(state, required):
            return _hand_over_again(required)
        metadata = _metadata(args)
        if _same(me, state.next):
            refusal = approval_refusal(metadata, state)
            if refusal:
                return _block(refusal)
            approved = replace(state, approvals=state.approvals + (state.next,))
            if state.is_last:
                return {"action": "modify", "args": {"metadata": {**metadata, PROOF_KEY: proof(approved)}}}
            return _hand_off(state, approved, path, own_task, dispatch)
        if state.approvals and _same(me, state.approvals[-1]):
            refusal = approval_refusal(metadata, state)
            if refusal:
                return _block(refusal)
            return _return_card(me, state.head_sha, state.next, own_task, dispatch)
        return _block(f"conveyor: {state.next} reviews this card next, not {me}, so it did not complete the card. "
                      f"Call kanban_request_changes with the reason \"conveyor: {state.next} reviews this card next; "
                      "the implementer hands the card over again\".")
    except Exception:
        return _block("conveyor could not check this approval, so it did not complete the card. "
                      "Call kanban_complete again with the same metadata.")


def _hand_off(state: Chain, approved: Chain, path: Path, task: str, dispatch: Dispatch) -> dict:
    """Record the approval before the return, so the implementer's relay run always reads it."""
    try:
        write_chain(path, approved)
    except OSError:
        return _block("conveyor could not record your approval, so it did not return the card. "
                      "Call kanban_complete again with the same metadata.")
    return _return_card(state.next, state.head_sha, approved.next, task, dispatch)


def _return_card(reviewer: str, sha: str, following: str, task: str, dispatch: Dispatch) -> dict:
    reason = relay_reason(reviewer, sha, following)
    if not _dispatched(dispatch, CHANGES_TOOL, {"task_id": task, "reason": reason}):
        return _block(f"conveyor recorded your approval at {sha} but could not return the card to the implementer "
                      f"for the hand-off to {following}. Call kanban_complete again with the same metadata.")
    return _block(f"conveyor recorded your approval at {sha} and returned the card to the implementer, "
                  f"who hands it to {following}. Your run is over: call no other Kanban tool and stop.")
