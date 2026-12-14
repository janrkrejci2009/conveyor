"""Refuse a handoff that breaks the definition of done, before Hermes accepts it.

The implementer's `kanban_request_review` must carry the proof of every ACCEPTANCE criterion
of the brief, and must leave the Architect's tests as they were. The Architect writes those
tests first and names their commit in the brief's `TESTS` field.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from typing import Any, Callable, NamedTuple, Optional, Sequence

from . import modes
from .merge import PR_URL, Card
from .verificador import acceptance as secao

Git = Callable[[Sequence[str]], Any]
Raw = Callable[..., Any]
SHOWN = Callable[[], Optional[Card]]
BLOCK = "kanban_block"
PIECE = "handoff_acceptance_v2"
NO_PR = ("the handoff has no pull request. Push the card's branch, open the pull request against main, "
         "and call kanban_request_review again with metadata.pr set to its URL in the exact form "
         "https://github.com/<owner>/<repo>/pull/<number>.")
BAD_PR = ("metadata.pr is not a pull request URL in the exact form "
          "https://github.com/<owner>/<repo>/pull/<number>. Call kanban_request_review again with that URL in "
          "metadata.pr.")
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


def criteria_v2(body: str) -> list[str]:
    """The items of the ACCEPTANCE section v2 (indented items and `- CSV:` lines included).

    Raises `secao.CriterioIlegivel` when the section cannot be read without guessing (two headers, a body that is
    not text). A body with no ACCEPTANCE header has no item.
    """
    return secao.itens_da_secao(secao.secao_acceptance(body))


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


class BytesResult(NamedTuple):
    returncode: int
    stdout: bytes


def run_bytes(argv: Sequence[str], stdin: bytes = b"") -> BytesResult:
    """Run one of the two read-only git commands the gate sends through `raw`, with no shell and bytes in and out.

    Allowed: `merge-file --object-id -p <T> <B> <M>` and `hash-object --stdin` (no `-w`). Any other command is
    refused without running (exit -1, "could not compute" for the gate), and so is a command that cannot start.
    A binary file is left to `git merge-file`, which exits non-zero on it.
    """
    if _allowed(argv) is None:
        return BytesResult(-1, b"")
    try:
        done = subprocess.run(list(argv), input=stdin, capture_output=True, timeout=600, check=False)
    except (OSError, subprocess.SubprocessError):
        return BytesResult(-1, b"")
    return BytesResult(done.returncode, done.stdout)


OBJECT_ID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
ALLOWED = {
    "merge-file": ("merge-file", "--object-id", "-p"),
    "hash-object": ("hash-object", "--stdin"),
}
ARGS = {"merge-file": 3, "hash-object": 0}


def _allowed(argv: Sequence[str]) -> Optional[str]:
    """The name of the allowed command in `argv` (git -C <dir> <command> ...), or None."""
    parts = list(argv) if isinstance(argv, (list, tuple)) else []
    if len(parts) < 4 or not all(isinstance(part, str) for part in parts):
        return None
    if parts[0] != "git" or parts[1] != "-C" or not parts[2]:
        return None
    rest = parts[3:]
    for name, head in ALLOWED.items():
        if tuple(rest[:len(head)]) == head:
            operands = rest[len(head):]
            if len(operands) == ARGS[name] and all(OBJECT_ID.fullmatch(op) for op in operands):
                return name
    return None


MAIN_REF = "refs/remotes/origin/main^{commit}"
REGULAR = ("100644", "100755")
FULL_SHA = re.compile(r"[0-9a-f]{7,40}")
KINDS = ("restore", "merge", "unproven", "error")


class _Unreadable(Exception):
    """A read of the repository failed with a code that is not the documented "no"."""


class _Seen:
    """The parent B and the main M the gate has read so far, so a refusal for a failed read names them."""

    def __init__(self) -> None:
        self.parent: Optional[str] = None
        self.held: Optional[str] = None


def tests_refusal(git: Git, workspace: str, tests: str, head: str, *, main: Optional[str] = None,
                  local_main: bool = False, raw: Optional[Raw] = None) -> str:
    """The refusal when a file of the Architect's tests commit differs at `head`, or \"\".

    Without `main` and `local_main` a file must be exactly as in the tests commit T. With them, a file
    that main changed may also be the clean three-way merge of T, its parent B and the main M that
    `head` holds: `main=<sha>` names the main, `local_main=True` reads `refs/remotes/origin/main`.
    """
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
    if main is None and not local_main:
        return _old_rule(git, base, sha, head)
    seen = _Seen()
    try:
        return _with_main(git, raw or run_bytes, workspace, base, sha, head, main, seen)
    except Exception:
        return _could_not_compute(sha, head, seen.parent, seen.held, "the history")


def _files(git: Git, base: list, sha: str, strict: bool = False) -> tuple[list, str]:
    """The files of the tests commit. With `strict`, a failed read raises `_Unreadable` instead of
    reading as a commit with no file, so the three-way rule reports it as an error."""
    listed = git([*base, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "-z", sha])
    if strict and listed.returncode != 0:
        raise _Unreadable()
    files = [name for name in listed.stdout.split("\0") if name]
    if listed.returncode != 0 or not files:
        return [], _refuse(f"the TESTS commit {sha} changes no file, so there are no tests to keep. Post a "
                           f"kanban_comment for the Architect and call {BLOCK}.")
    return files, ""


def _old_rule(git: Git, base: list, sha: str, head: str) -> str:
    """Today's rule: every file of the tests commit is at `head` exactly as in the tests commit."""
    files, refusal = _files(git, base, sha)
    if refusal:
        return refusal
    moved = git([*base, "diff", "--name-only", "--no-renames", "-z", sha, head, "--", *files])
    changed = [name for name in moved.stdout.split("\0") if name]
    if moved.returncode != 0:
        return _refuse("conveyor could not compare the TESTS commit with your commit. Call kanban_request_review again.")
    if not changed:
        return ""
    return _restore_refusal(sha, head, changed)


def _shown(paths: Sequence[str], room: int = LISTED_FILES) -> str:
    listed = list(paths[:max(room, 0)])
    rest = len(paths) - len(listed)
    if not listed:
        return f"{rest} more, not listed"
    return ", ".join(listed) + (f" and {rest} more" if rest else "")


def _restore_refusal(sha: str, head: str, changed: Sequence[str]) -> str:
    return _refuse(f"the Architect's tests (commit {sha}) differ in your commit {head}: {_shown(changed)}. Restore "
                   f"them with `git checkout {sha} -- <path>`, commit, and call kanban_request_review again. If a "
                   "test is wrong, do not edit it: post a kanban_comment with the test, the value you expected and "
                   f"why, and call {BLOCK} so the Architect corrects it.")


def _could_not_compute(sha: str, head: str, parent: Optional[str], main: Optional[str], what: str) -> str:
    return _refuse(f"conveyor could not compute the three-way merge that checks the Architect's tests (commit {sha}) "
                   f"in your commit {head}: it could not read {what}. Call kanban_request_review again. If this "
                   f"repeats, post a kanban_comment for the Architect with the commits {sha}, {parent or 'unknown'} "
                   f"and {main or 'unknown'}, and call {BLOCK}.")


def _answer(done: Any, no: int = 1) -> bool:
    """True for exit 0, False for the documented "no" exit code, `_Unreadable` for anything else."""
    if done.returncode == 0:
        return True
    if done.returncode == no:
        return False
    raise _Unreadable()


def _with_main(git: Git, raw: Raw, workspace: str, base: list, sha: str, head: str, main: Optional[str],
               seen: _Seen) -> str:
    remote = None
    if main is not None:
        given = main.strip().lower() if isinstance(main, str) else ""
        found = git([*base, "rev-parse", "--verify", "--quiet", f"{given}^{{commit}}"]) if FULL_SHA.fullmatch(given) else None
        if found is not None and found.returncode not in (0, 1):
            return _could_not_compute(sha, head, None, None, f"the main commit {given}")
        if found is None or found.returncode != 0 or not found.stdout.strip():
            shown = given if FULL_SHA.fullmatch(given) else "unknown"
            return _refuse(f"the main commit {shown} is not a commit in this repository, so conveyor cannot check the "
                           f"Architect's tests (commit {sha}) in your commit {head} against main. Call "
                           "kanban_request_review again. If this repeats, post a kanban_comment for the Architect "
                           f"with the commits {sha} and {shown}, and call {BLOCK}.")
        remote = found.stdout.strip()
    parents = git([*base, "rev-list", "--parents", "-n", "1", sha])
    if parents.returncode != 0 or not parents.stdout.split():
        return _could_not_compute(sha, head, None, None, "the parents of the TESTS commit")
    above = parents.stdout.split()[1:]
    if len(above) >= 2:
        return _refuse(f"the TESTS commit {sha} has {len(above)} parents, and conveyor cannot list the files of a "
                       "merge commit, so it cannot check the Architect's tests. Do not edit them: post a "
                       f"kanban_comment for the Architect with the commit {sha}, and call {BLOCK}.")
    if not above:
        return _old_rule(git, base, sha, head)
    parent = seen.parent = above[0]
    try:
        files, refusal = _files(git, base, sha, strict=True)
    except _Unreadable:
        return _could_not_compute(sha, head, parent, None, "the files of the TESTS commit")
    if refusal:
        return refusal
    if remote is None:
        found = git([*base, "rev-parse", "--verify", "--quiet", MAIN_REF])
        try:
            if not _answer(found):
                return _old_rule(git, base, sha, head)
        except _Unreadable:
            return _could_not_compute(sha, head, parent, None, "refs/remotes/origin/main")
        remote = found.stdout.strip()
        if not remote:
            return _could_not_compute(sha, head, parent, None, "refs/remotes/origin/main")
    try:
        holds = _held_main(git, base, sha, parent, head, remote, seen)
    except _Unreadable:
        return _could_not_compute(sha, head, parent, seen.held, "how your commit and main are related")
    if holds is None:
        return _old_rule(git, base, sha, head)
    groups: dict[str, list] = {kind: [] for kind in KINDS}
    for path in files:
        try:
            kind = _judge(git, raw, workspace, base, path, parent, sha, holds, head)
        except Exception:
            kind = "error"
        if kind != "ok":
            groups[kind].append(path)
    if not any(groups.values()):
        return ""
    if groups["restore"] and not any(groups[kind] for kind in KINDS[1:]):
        return _restore_refusal(sha, head, groups["restore"])
    return _mixed_refusal(sha, parent, holds, head, groups)


def _held_main(git: Git, base: list, sha: str, parent: str, head: str, remote: str, seen: _Seen) -> Optional[str]:
    """The main M that `head` holds, when the topology is the supported one, or None."""
    bases = git([*base, "merge-base", "--all", head, remote])
    if not _answer(bases):
        return None
    found = bases.stdout.split()
    if len(found) != 1:
        return None
    held = seen.held = found[0]
    chain = git([*base, "rev-list", "--first-parent", remote])
    if chain.returncode != 0:
        raise _Unreadable()
    if held not in chain.stdout.split():
        return None
    if not _answer(git([*base, "merge-base", "--is-ancestor", parent, held])):
        return None
    if _answer(git([*base, "merge-base", "--is-ancestor", sha, held])):
        return None
    return held


def _entry(git: Git, base: list, rev: str, path: str) -> Optional[tuple]:
    """(mode, type, object id) of `path` at `rev`, or None when `rev` has no such path."""
    done = git([*base, "ls-tree", "--full-tree", "-z", rev, "--", path])
    if done.returncode != 0:
        raise _Unreadable()
    for record in done.stdout.split("\0"):
        meta, tab, name = record.partition("\t")
        if tab and name == path:
            mode, kind, oid = meta.split(" ")
            return mode, kind, oid
    return None


def _regular(entry: Optional[tuple]) -> bool:
    return entry is not None and entry[1] == "blob" and entry[0] in REGULAR


def _judge(git: Git, raw: Raw, workspace: str, base: list, path: str, parent: str, sha: str, held: str,
           head: str) -> str:
    """ok, restore, merge, unproven or error, for one file of the tests commit."""
    try:
        b, t, m, h = (_entry(git, base, rev, path) for rev in (parent, sha, held, head))
    except _Unreadable:
        return "error"
    if b == m:
        return "ok" if h == t else "restore"
    if not all(_regular(entry) for entry in (b, t, m, h)) or b[0] != m[0] or h[0] != t[0]:
        return "unproven"
    merged = raw(["git", "-C", workspace, "merge-file", "--object-id", "-p", t[2], b[2], m[2]])
    if not 0 <= merged.returncode <= 127:
        return "error"
    if merged.returncode != 0:
        return "unproven"
    hashed = raw(["git", "-C", workspace, "hash-object", "--stdin"], merged.stdout)
    expected = hashed.stdout.decode("ascii", "replace").strip() if isinstance(hashed.stdout, bytes) else ""
    if hashed.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", expected):
        return "error"
    return "ok" if expected == h[2] else "merge"


def _mixed_refusal(sha: str, parent: str, held: str, head: str, groups: dict) -> str:
    room, shown = LISTED_FILES, {}
    for kind in KINDS:
        if groups[kind]:
            shown[kind] = _shown(groups[kind], room)
            room = max(room - len(groups[kind]), 0)
    commits = f"the commits {sha}, {parent} and {held}"
    parts = [(f"the Architect's tests (commit {sha}) differ in your commit {head}. conveyor accepts a file of that "
              f"commit only as it is in {sha}, or, when main changed it, as the clean three-way merge of {sha} (the "
              f"tests), its parent {parent} (the base) and {held} (the main your commit holds).")]
    if "restore" in shown:
        parts.append(f"Files main did not change: {shown['restore']}. Restore them with `git checkout {sha} -- <path>`, "
                     "commit, and call kanban_request_review again. If a test is wrong, do not edit it: post a "
                     f"kanban_comment with the test, the value you expected and why, and call {BLOCK} so the "
                     "Architect corrects it.")
    if "merge" in shown:
        parts.append(f"Files that are not the clean three-way merge: {shown['merge']}. For each one, rebuild it in a "
                     f"temporary file outside the repository with `git merge-file --object-id -p {sha}:<path> "
                     f"{parent}:<path> {held}:<path> > <temporary file>`, check that the command exits 0, and only "
                     "then copy the temporary file over the file, commit, and call kanban_request_review again. Never "
                     "send the output straight onto the file, and do not restore these files from the tests commit. "
                     f"If the command does not exit 0, do not edit the file: post a kanban_comment for the Architect "
                     f"with the paths and {commits}, and call {BLOCK}.")
    if "unproven" in shown:
        parts.append("Files main changed in a way conveyor cannot prove is a clean three-way merge (a conflict, a "
                     "deleted, created or renamed file, a mode change, a symlink, a submodule or a binary file): "
                     f"{shown['unproven']}. Do not edit them: post a kanban_comment for the Architect with these "
                     f"paths and {commits}, and call {BLOCK}.")
    if "error" in shown:
        parts.append(f"Files for which conveyor could not compute the three-way merge: {shown['error']}. Call "
                     "kanban_request_review again. If this repeats, post a kanban_comment for the Architect with "
                     f"these paths and {commits}, and call {BLOCK}.")
    return _refuse(" ".join(parts))


def _unreadable_refusal() -> str:
    return _refuse("the ACCEPTANCE section of the brief cannot be read without guessing (two ACCEPTANCE headers, or a "
                   "body that is not text), so conveyor cannot count the criteria. Post a kanban_comment for the "
                   f"Architect that says so and call {BLOCK}.")


def _count_refusal(count: int, proved: int) -> str:
    return _refuse(f"the brief has {count} ACCEPTANCE criteria (the ACCEPTANCE section counts every list line, an "
                   f"indented one and a `- CSV:` line included) and metadata.acceptance proves {proved}. Prove exactly "
                   "one criterion per proof object, then call kanban_request_review again.")


def _shadow(root: Any, v31: Any, card: Card, head: str, metadata: dict, body: str) -> None:
    """Write one shadow line for each refusal the piece would have made. Never raises and never refuses."""
    try:
        if root is None:
            return
        proved = len(metadata.get("acceptance"))
        found: list[str] = []
        try:
            items = criteria_v2(body)
        except secao.CriterioIlegivel:
            found.append("acceptance-ilegivel")
        else:
            if proved != len(items):
                found.append("acceptance-diverge")
            if len(criteria(body)) != len(items):
                found.append("contagem-v1-v2")
        for code in found:
            modes.registrar(root, v31, PIECE, card.task_id, code, head)
    except Exception:
        return


def handoff_refusal(args: Any, *, show: SHOWN, git: Git, v31: Any = None, root: Any = None,
                    raw: Optional[Raw] = None) -> str:
    """The refusal for the implementer's `kanban_request_review` of a code change, or \"\". Never raises.

    `v31` is the raw `v31` setting and `root` the Hermes root where the shadow is written (None: nothing is written).
    `raw` runs the two read-only git commands of the three-way check (`run_bytes` when None); the worker's hook passes
    the shielded one of the merge.
    """
    try:
        metadata = args.get("metadata") if isinstance(args, dict) else None
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        if not isinstance(metadata, dict):
            return ""
        head = _text(metadata.get("head_sha"))
        if not head:
            return ""
        pr = _text(metadata.get("pr"))
        if not pr:
            return _refuse(NO_PR)
        if not PR_URL.match(pr):
            return _refuse(BAD_PR)
        mode = modes.modo(v31, PIECE)
        if not (mode == modes.ON and metadata.get("acceptance") == []):
            # With the piece on, an empty list waits for the card: the refusal then names the criteria and the 0 proofs.
            refusal = proof_refusal(metadata, 0)
            if refusal:
                if mode == modes.SHADOW and metadata.get("acceptance") == []:
                    # Shadow still observes a valid empty list; the legacy refusal stays as it is.
                    seen = show()
                    if seen is not None:
                        _shadow(root, v31, seen, head, metadata, seen.raw_body or seen.body)
                return refusal
        card = show()
        if card is None:
            return _refuse("conveyor could not read the card, so it did not check the handoff. Call "
                           "kanban_request_review again.")
        unstripped = card.raw_body or card.body  # the v2 count reads the body unstripped: a stripped indent would hide a header
        expected = criteria(card.body)
        if mode == modes.ON:
            try:
                expected = criteria_v2(unstripped)
            except secao.CriterioIlegivel:
                return _unreadable_refusal()
            proofs = metadata.get("acceptance")
            if expected and isinstance(proofs, list) and not proofs:
                return _count_refusal(len(expected), 0)
        elif mode == modes.SHADOW:
            _shadow(root, v31, card, head, metadata, unstripped)
        refusal = proof_refusal(metadata, len(expected), expected)
        if refusal:
            return refusal
        if mode == modes.ON and len(metadata["acceptance"]) != len(expected):
            return _count_refusal(len(expected), len(metadata["acceptance"]))
        tests = brief_field(card.body, "TESTS")
        if not tests:
            return _refuse("the brief has no TESTS field, so there is no commit of the Architect's tests to keep. Post "
                           f"a kanban_comment for the Architect that says so and call {BLOCK}.")
        return tests_refusal(git, card.workspace, tests, head, local_main=True, raw=raw)
    except Exception:
        return _refuse("conveyor could not check the handoff. Call kanban_request_review again.")
