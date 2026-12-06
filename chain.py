"""Review a card with an ordered chain of reviewer profiles, on the same card.

The implementer's profile sets `review_chain`. The implementer's handoff pins the
chain and the commit. Each approval but the last returns the card to the
implementer with the native `kanban_request_changes`, run from the reviewer's own
pre_tool_call, and the implementer's next run hands the card on with
`kanban_request_review`, which conveyor sends to the next reviewer. That relay
keeps the original implementer as the card's implementer, so any return reaches
it. The last approval completes the card natively and carries the full ordered
proof in its metadata, which the merge queue checks. The chain state lives in
one file per card.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Optional

from .doctor import hermes_root
from .reviewer import WORKER_SESSION
from .stage_model import CHANGES_TOOL, SAFE_NAME, TIMEOUT_SECONDS, show_argv, tool_succeeded

COMPLETE_TOOL = "kanban_complete"
APPROVED = "approved"
PROOF_KEY = "conveyor_chain"
RELAY_PREFIX = "conveyor: approved by"

Runner = Callable[[list[str], int], Any]
Dispatch = Callable[[str, dict], Any]


@dataclass(frozen=True)
class Chain:
    """One card's review chain, pinned at the implementer's handoff.

    `approvals` is always a proper prefix of `chain`: the last approval completes
    the card and is never stored.
    """
    implementer: str
    chain: tuple[str, ...]
    head_sha: str
    approvals: tuple[str, ...]

    @property
    def next(self) -> str:
        return self.chain[len(self.approvals)]

    @property
    def is_last(self) -> bool:
        return len(self.approvals) == len(self.chain) - 1


@dataclass(frozen=True)
class Handoff:
    """The implementer's handoff: the state to write once the call lands, or a refusal."""
    state: Optional[Chain] = None
    refusal: str = ""


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _same(left: str, right: str) -> bool:
    return left.lower() == right.lower()


def read_setting(get_config: Callable[..., Any]) -> tuple[str, ...]:
    """`review_chain` as a tuple of profile names. Anything but a list counts as unset."""
    value = get_config("review_chain", default=[])
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(name.strip() for name in value if isinstance(name, str) and name.strip())


def parse(data: Any) -> Chain:
    """Raises ValueError, KeyError or TypeError for a file of any other shape."""
    names = tuple(_text(name) for name in data["chain"])
    approvals = tuple(_text(name) for name in data["approvals"])
    head = _text(data["head_sha"])
    if not names or not all(names) or not head or len(approvals) >= len(names) \
            or approvals != names[:len(approvals)]:
        raise ValueError("not a chain")
    return Chain(_text(data["implementer"]), names, head, approvals)


def to_data(state: Chain) -> dict:
    return {
        "implementer": state.implementer,
        "chain": list(state.chain),
        "head_sha": state.head_sha,
        "approvals": list(state.approvals),
    }


def chains_dir(root: Optional[Path] = None) -> Path:
    return (hermes_root() if root is None else root) / "plugin-data" / "conveyor" / "chains"


def chain_path(directory: Path, board: str, task: str) -> Optional[Path]:
    if not (SAFE_NAME.fullmatch(board) and SAFE_NAME.fullmatch(task)):
        return None
    return directory / f"{board}--{task}.json"


def read_chain(path: Path) -> Optional[Chain]:
    """A file in any other shape counts as missing."""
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

    A handoff of the same commit with the same chain keeps the approvals; any other
    starts the chain again.
    """
    if session_source != WORKER_SESSION or not _own_card(args, own_task):
        return None
    named = _text(args.get("reviewer")) if isinstance(args, dict) else ""
    wanted = review_chain or ((named,) if named else ())
    if not wanted:
        return None
    head = _text(_metadata(args).get("head_sha"))
    if not head:
        return Handoff(refusal="conveyor needs metadata.head_sha on kanban_request_review: the commit you hand "
                               "over, from `git rev-parse HEAD`. Call kanban_request_review again with it.")
    keep = (previous is not None and previous.chain == wanted and _same(previous.head_sha, head)
            and bool(previous.approvals))
    state = Chain(_text(profile), wanted, head, previous.approvals if keep and previous else ())
    if review_chain and named and not _same(named, state.next):
        return Handoff(refusal=f"conveyor sends this card to {state.next}, the next reviewer in review_chain, "
                               f"not to {named}. Call kanban_request_review again with no reviewer.")
    return Handoff(state)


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
    return {"action": "modify", "args": {"reviewer": plan.state.next}} if plan.state else None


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


def approval_refusal(metadata: dict, state: Chain) -> str:
    """Why this completion by the expected reviewer is not an approval of the pinned head, or ""."""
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
    """The completion metadata that shows every reviewer of the chain approved the pinned head, in order."""
    return {"chain": list(state.chain), "head_sha": state.head_sha, "approvals": list(state.approvals)}


def relay_reason(reviewer: str, sha: str, following: str) -> str:
    return f"{RELAY_PREFIX} {reviewer} at {sha}; the implementer hands the card to {following}"


def _dispatched(dispatch: Dispatch, name: str, args: dict) -> bool:
    try:
        return tool_succeeded(dispatch(name, args))
    except Exception:
        return False


def on_completion(tool_name: Any, args: Any, *, profile: Any, session_source: Any, own_task: str, board: str,
                  run_id: str, directory: Path, runner: Runner, dispatch: Dispatch) -> Optional[dict]:
    """The pre_tool_call answer for a reviewer's `kanban_complete`. Never raises."""
    try:
        if tool_name != COMPLETE_TOOL or session_source != WORKER_SESSION or not _own_card(args, own_task):
            return None
        path = chain_path(directory, board, own_task)
        state = read_chain(path) if path is not None else None
        me = _text(profile)
        if path is None or state is None or not any(_same(me, name) for name in state.chain):
            return None
        if not _same(me, state.next):
            return _block(f"conveyor: {state.next} reviews this card next, not {me}, so it did not complete "
                          "the card. Your run is over: call no other Kanban tool and stop.")
        shown = runner(show_argv(board, own_task), TIMEOUT_SECONDS)
        live = run_is_live(shown.stdout, run_id) if shown.returncode == 0 else None
        if live is None:
            return _block("conveyor could not read the card to check that this run still owns it, so it did not "
                          "complete the card. Call kanban_complete again with the same metadata.")
        if not live:
            return None
        metadata = _metadata(args)
        refusal = approval_refusal(metadata, state)
        if refusal:
            return _block(refusal)
        approved = replace(state, approvals=state.approvals + (state.next,))
        if state.is_last:
            return {"action": "modify", "args": {"metadata": {**metadata, PROOF_KEY: proof(approved)}}}
        return _hand_off(state, approved, path, own_task, dispatch)
    except Exception:
        return _block("conveyor could not check this approval, so it did not complete the card. "
                      "Call kanban_complete again with the same metadata.")


def _hand_off(state: Chain, approved: Chain, path: Path, task: str, dispatch: Dispatch) -> dict:
    reviewer, following = state.next, approved.next
    reason = relay_reason(reviewer, state.head_sha, following)
    if not _dispatched(dispatch, CHANGES_TOOL, {"task_id": task, "reason": reason}):
        return _block(f"conveyor could not return the card to the implementer for the hand-off to {following}, "
                      "so it recorded nothing. Call kanban_complete again with the same metadata.")
    try:
        write_chain(path, approved)
    except OSError:
        return _block(f"conveyor returned the card to the implementer but could not record your approval, so "
                      f"{reviewer} reviews it again. Your run is over: call no other Kanban tool and stop.")
    return _block(f"conveyor recorded your approval at {state.head_sha} and returned the card to the implementer, "
                  f"who hands it to {following}. Your run is over: call no other Kanban tool and stop.")
