"""Review a card with an ordered chain of reviewer profiles, on the same card.

The implementer's profile sets `review_chain`. Each approval but the last hands
the card to the next reviewer, and any return goes to the implementer, so no
model decides who reviews next. Hermes records the profile that calls
`kanban_request_review` as the card's implementer, and a reviewer must not
become that. So the hop runs the `hermes kanban` CLI from the reviewer's own
pre_tool_call: `request-changes` while the review run is active, then
`request-review`, which on a card in `ready` records the card's assignee, the
original implementer. The chain state lives in one file per card.
"""

from __future__ import annotations

import json
import os
import shlex
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

from .doctor import hermes_root
from .reviewer import WORKER_SESSION
from .stage_model import SAFE_NAME

COMPLETE_TOOL = "kanban_complete"
# Hermes cuts a pre_tool_call callback off after 30 seconds and then blocks the tool call.
# Two CLI calls at this limit plus one comment stay under that.
TIMEOUT_SECONDS = 12
APPROVED = "approved"

Runner = Callable[[list[str], int], Any]
Commenter = Callable[[str, str], None]


@dataclass(frozen=True)
class Approval:
    reviewer: str
    head_sha: str


@dataclass(frozen=True)
class Chain:
    """The state of one card's review chain. `chain[position]` reviews next."""
    implementer: str
    chain: tuple[str, ...]
    position: int
    approvals: tuple[Approval, ...]

    @property
    def current(self) -> str:
        return self.chain[self.position]

    @property
    def is_last(self) -> bool:
        return self.position == len(self.chain) - 1


class Step(Enum):
    PASS_THROUGH = "pass-through"
    FINAL = "final"
    HAND_OFF = "hand-off"
    NEEDS_SHA = "needs-sha"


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
    position = data["position"]
    if not names or not all(names) or type(position) is not int or not 0 <= position < len(names):
        raise ValueError("not a chain")
    approvals = tuple(Approval(_text(item["reviewer"]), _text(item["head_sha"])) for item in data["approvals"])
    return Chain(_text(data["implementer"]), names, position, approvals)


def to_data(state: Chain) -> dict:
    return {
        "implementer": state.implementer,
        "chain": list(state.chain),
        "position": state.position,
        "approvals": [{"reviewer": item.reviewer, "head_sha": item.head_sha} for item in state.approvals],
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


def handoff(previous: Optional[Chain], *, implementer: str, wanted: tuple[str, ...], head_sha: str) -> Chain:
    """The state after the implementer hands the card over. An unchanged commit keeps earlier approvals."""
    if (previous is not None and head_sha and previous.chain == wanted
            and previous.approvals and previous.approvals[-1].head_sha == head_sha):
        return replace(previous, implementer=implementer)
    return Chain(implementer, wanted, 0, ())


def approve(state: Chain, reviewer: str, head_sha: str) -> Chain:
    """Record `reviewer`'s approval. It replaces an earlier record of the same position."""
    approvals = state.approvals[:state.position] + (Approval(reviewer, head_sha),)
    return replace(state, approvals=approvals, position=state.position if state.is_last else state.position + 1)


def classify_completion(tool_name: Any, args: Any, *, state: Optional[Chain], profile: Any,
                        session_source: Any, own_task: str) -> Step:
    if (tool_name != COMPLETE_TOOL or session_source != WORKER_SESSION or state is None
            or not _own_card(args, own_task) or not _same(state.current, _text(profile))):
        return Step.PASS_THROUGH
    metadata = _metadata(args)
    if _text(metadata.get("review_outcome")) != APPROVED:
        return Step.PASS_THROUGH
    if not _text(metadata.get("approved_head_sha")):
        return Step.NEEDS_SHA
    return Step.FINAL if state.is_last else Step.HAND_OFF


def begin_review(args: Any, *, review_chain: tuple[str, ...], profile: Any, session_source: Any, own_task: str,
                 board: str, directory: Path) -> str:
    """Record the handoff and return the reviewer this call goes to, or "" when the chain is not in play."""
    if not review_chain or session_source != WORKER_SESSION or not _own_card(args, own_task):
        return ""
    named = _text(args.get("reviewer")) if isinstance(args, dict) else ""
    wanted = (named,) if named else review_chain
    path = chain_path(directory, board, own_task)
    if path is None:
        return wanted[0]
    head_sha = _text(_metadata(args).get("head_sha"))
    state = handoff(read_chain(path), implementer=_text(profile), wanted=wanted, head_sha=head_sha)
    write_chain(path, state)
    return state.current


def changes_argv(board: str, task: str, reason: str) -> list[str]:
    return ["hermes", "kanban", "--board", board, "request-changes", task, reason]


def review_argv(board: str, task: str, reviewer: str, summary: str, metadata: dict) -> list[str]:
    return ["hermes", "kanban", "--board", board, "request-review", task, "--reviewer", reviewer,
            "--summary", summary, "--metadata", json.dumps(metadata, separators=(",", ":"))]


def _block(message: str) -> dict:
    return {"action": "block", "message": message}


def on_completion(tool_name: Any, args: Any, *, profile: Any, session_source: Any, own_task: str, board: str,
                  directory: Path, runner: Runner, comment: Commenter) -> Optional[dict]:
    """The pre_tool_call answer for `kanban_complete`. Never raises."""
    try:
        path = chain_path(directory, board, own_task)
        state = read_chain(path) if path is not None else None
        step = classify_completion(tool_name, args, state=state, profile=profile,
                                   session_source=session_source, own_task=own_task)
        if step is Step.PASS_THROUGH or path is None or state is None:
            return None
        if step is Step.NEEDS_SHA:
            return _block("conveyor needs metadata.approved_head_sha on an approval, because the next "
                          "reviewer and the merge queue check it. Call kanban_complete again with it.")
        sha = _text(_metadata(args).get("approved_head_sha"))
        approved = approve(state, state.current, sha)
        write_chain(path, approved)
        if step is Step.FINAL:
            return None
        return _hand_off(state, approved, sha, board, own_task, runner, comment)
    except Exception:
        return _block("conveyor could not record this approval, so it did not complete the card. "
                      "Call kanban_block with the reason and stop.")


def _hand_off(before: Chain, after: Chain, sha: str, board: str, task: str, runner: Runner,
              comment: Commenter) -> dict:
    total, number, reviewer, following = len(before.chain), before.position + 1, before.current, after.current
    reason = f"conveyor: approved by {reviewer} at {sha}; review {number} of {total} passes to {following}"
    summary = (f"conveyor: review {number + 1} of {total}, approved so far by "
               f"{', '.join(item.reviewer for item in after.approvals)}")
    metadata = {"head_sha": sha, "conveyor_chain": {
        "chain": list(after.chain), "position": after.position,
        "approvals": [{"reviewer": item.reviewer, "head_sha": item.head_sha} for item in after.approvals]}}
    steps = [
        ("return the card to its implementer", changes_argv(board, task, reason)),
        (f"send the card to {following} for review", review_argv(board, task, following, summary, metadata)),
    ]
    for index, (what, argv) in enumerate(steps):
        outcome = runner(argv, TIMEOUT_SECONDS)
        if outcome.returncode != 0:
            remaining = "; then ".join(f"`{shlex.join(rest)}`" for _, rest in steps[index:])
            _report(comment, task, f"conveyor recorded the approval by {reviewer} at {sha} but could not {what}. "
                                   f"Run {remaining} to finish the hand-off.")
            return _block(f"conveyor recorded your approval but could not finish the hand-off to {following}. "
                          "It posted a comment on the card with the commands that finish it. "
                          "Your run is finished: call no other Kanban tool and stop.")
    return _block(f"conveyor recorded your approval at {sha} and handed the card to {following}, "
                  f"review {number + 1} of {total}. Your run is finished: call no other Kanban tool and stop.")


def _report(comment: Commenter, task: str, body: str) -> None:
    try:
        comment(task, body)
    except Exception:
        pass
