"""Refuse a handoff that breaks the definition of done, before Hermes accepts it.

The implementer's `kanban_request_review` must carry the proof of every ACCEPTANCE criterion
of the brief, and must leave the Architect's tests as they were. The Architect writes those
tests first and names their commit in the brief's `TESTS` field.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Optional, Sequence

from .merge import Card

Git = Callable[[Sequence[str]], Any]
SHOWN = Callable[[], Optional[Card]]
BLOCK = "kanban_block"
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
FIELD = re.compile(r"^[\s>*_`#-]*([A-Z][A-Z ]+?)[\s*_`]*:[\s*_]*(.*)$")
ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
UNVERIFIED_WORDS = re.compile(r"accept|aceite|criteri|critéri", re.IGNORECASE)
LISTED_FILES = 8


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def brief_field(body: str, name: str) -> str:
    """The text after `NAME:` on its line, without the markdown around it. \"\" when the field is missing."""
    for line in body.splitlines():
        found = FIELD.match(line)
        if found and found.group(1).strip() == name:
            return found.group(2).strip()
    return ""


def criteria(body: str) -> list[str]:
    """The list lines under `ACCEPTANCE:` up to the next field."""
    found, inside = [], False
    for line in body.splitlines():
        field = FIELD.match(line)
        if field and field.group(1).strip().isupper():
            if inside:
                break
            inside = field.group(1).strip() == "ACCEPTANCE"
            inline = field.group(2).strip()
            if inside and inline:
                found.append(inline)
            continue
        item = ITEM.match(line)
        if inside and item:
            found.append(item.group(1))
    return found


def _refuse(message: str) -> str:
    return f"conveyor: {message}"


def proof_refusal(metadata: dict, count: int, expected: Sequence[str] = ()) -> str:
    """The refusal for a handoff whose `acceptance` is not one proof per criterion, or \"\"."""
    proofs = metadata.get("acceptance")
    shape = ("metadata.acceptance must be a list with one object per ACCEPTANCE criterion: "
             "{\"criterion\": the criterion, \"command\": the proof you ran on this Mac, \"exit_code\": its exit code, "
             "\"output\": what it printed}.")
    if not isinstance(proofs, list) or not proofs:
        return _refuse(f"the handoff has no proof of the ACCEPTANCE criteria. {shape} Run each proof, then call "
                       "kanban_request_review again. If you cannot prove a criterion, post a kanban_comment that says "
                       f"what is missing and call {BLOCK}.")
    for index, item in enumerate(proofs, 1):
        if not isinstance(item, dict):
            return _refuse(f"metadata.acceptance item {index} is not an object. {shape}")
        for key in ("criterion", "command", "output"):
            if not _text(item.get(key)):
                return _refuse(f"metadata.acceptance item {index} has no {key}. {shape}")
        if isinstance(item.get("exit_code"), bool) or not isinstance(item.get("exit_code"), int):
            return _refuse(f"metadata.acceptance item {index} has no integer exit_code. {shape}")
    if len(proofs) < count:
        return _refuse(f"the brief has {count} ACCEPTANCE criteria and metadata.acceptance proves {len(proofs)}. {shape}")
    for item in _unverified(metadata):
        text = item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
        lowered = text.lower()
        if UNVERIFIED_WORDS.search(text) or any(c.lower() in lowered for c in expected if c):
            return _refuse("metadata.not_verified holds an ACCEPTANCE criterion, and a criterion that is not proven "
                           "does not pass. Prove it with a mock or a fake on this Mac. If you cannot, post a "
                           f"kanban_comment that says what you could not prove and why, and call {BLOCK}.")
    return ""


def _unverified(metadata: dict) -> list:
    value = metadata.get("not_verified")
    if isinstance(value, list):
        return value
    return [value] if value else []


def tests_refusal(git: Git, workspace: str, tests: str, head: str) -> str:
    """The refusal when a file of the Architect's tests commit differs at `head`, or \"\"."""
    named = SHA.search(tests.replace("`", " ").lower())
    if not named:
        return _refuse(f"the TESTS field of the brief ({tests or 'empty'}) names no commit. Post a kanban_comment "
                       f"for the Architect that says so and call {BLOCK}.")
    if not workspace or not os.path.isdir(workspace):
        return _refuse("the card's workspace is missing, so conveyor could not check the TESTS commit. Call "
                       "kanban_request_review again.")
    base = ["git", "-C", workspace, "--literal-pathspecs"]
    resolved = git([*base, "rev-parse", "--verify", "--quiet", f"{named.group(0)}^{{commit}}"])
    if resolved.returncode != 0 or not resolved.stdout.strip():
        return _refuse(f"the TESTS commit {named.group(0)} is not in this repository. Post a kanban_comment for the "
                       f"Architect and call {BLOCK}.")
    sha = resolved.stdout.strip()
    if git([*base, "merge-base", "--is-ancestor", sha, head]).returncode != 0:
        return _refuse(f"the TESTS commit {sha} is not part of the commit you hand over ({head}). Work on the "
                       "card's branch, on top of that commit, and hand over again.")
    listed = git([*base, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-z", sha])
    files = [name for name in listed.stdout.split("\0") if name]
    if listed.returncode != 0 or not files:
        return _refuse(f"the TESTS commit {sha} changes no file, so there are no tests to keep. Post a kanban_comment "
                       f"for the Architect and call {BLOCK}.")
    moved = git([*base, "diff", "--name-only", "--no-renames", "-z", sha, head, "--", *files])
    changed = [name for name in moved.stdout.split("\0") if name]
    if moved.returncode != 0:
        return _refuse("conveyor could not compare the TESTS commit with your commit. Call kanban_request_review again.")
    if not changed:
        return ""
    shown = ", ".join(changed[:LISTED_FILES]) + (f" and {len(changed) - LISTED_FILES} more" if len(changed) > LISTED_FILES else "")
    return _refuse(f"the Architect's tests (commit {sha}) differ in your commit {head}: {shown}. Restore them with "
                   f"`git checkout {sha} -- <path>`, commit, and call kanban_request_review again. If a test is "
                   "wrong, do not edit it: post a kanban_comment with the test, the value you expected and why, "
                   f"and call {BLOCK} so the Architect corrects it.")


def handoff_refusal(args: Any, *, show: SHOWN, git: Git) -> str:
    """The refusal for the implementer's `kanban_request_review` of a code change, or \"\". Never raises."""
    try:
        metadata = args.get("metadata") if isinstance(args, dict) else None
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        if not isinstance(metadata, dict):
            return ""
        head = _text(metadata.get("head_sha"))
        if not head:
            return ""
        refusal = proof_refusal(metadata, 0)
        if refusal:
            return refusal
        card = show()
        if card is None:
            return _refuse("conveyor could not read the card, so it did not check the handoff. Call "
                           "kanban_request_review again.")
        expected = criteria(card.body)
        refusal = proof_refusal(metadata, len(expected), expected)
        if refusal:
            return refusal
        tests = brief_field(card.body, "TESTS")
        if not tests:
            return _refuse("the brief has no TESTS field, so there is no commit of the Architect's tests to keep. Post "
                           f"a kanban_comment for the Architect that says so and call {BLOCK}.")
        return tests_refusal(git, card.workspace, tests, head)
    except Exception:
        return _refuse("conveyor could not check the handoff. Call kanban_request_review again.")
