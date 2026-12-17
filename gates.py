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
import sys
from typing import Any, Callable, NamedTuple, Optional, Sequence

from . import lock, modes
from .merge import PR_URL, REASONS, Card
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
                  local_main: bool = False, raw: Optional[Raw] = None, surface: Optional[dict] = None) -> str:
    """The refusal when a file of the Architect's tests commit differs at `head`, or \"\".

    Without `main` and `local_main` a file must be exactly as in the tests commit T. With them, a file
    that main changed may also be the clean three-way merge of T, its parent B and the main M that
    `head` holds: `main=<sha>` names the main, `local_main=True` reads `refs/remotes/origin/main`.

    `surface` (None: today's rule) also checks the frozen test surface against the manifest of T, after the rule
    above passes: `{"card": <task id>, "mode": "on" | "shadow", "report": <optional callable(code)>}`. "on" refuses;
    "shadow" never refuses and calls `report(code)` once for each code it finds (see `_surface_check`).
    """
    refusal = _tests_rule(git, workspace, tests, head, main=main, local_main=local_main, raw=raw)
    if refusal or surface is None:
        return refusal
    return _surface_check(git, raw or run_bytes, workspace, tests, head, main, local_main, surface)


def _tests_rule(git: Git, workspace: str, tests: str, head: str, *, main: Optional[str], local_main: bool,
                raw: Optional[Raw]) -> str:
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


SURFACE_PIECE = "handoff_surface"
NO_MANIFEST, OUTSIDE, EDITED, UNREADABLE = ("sem-manifesto", "superficie-fora-do-manifesto", "superficie-editada",
                                            "leitura-falhou")
CARD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
SURFACE_WORDS = ("the frozen test surface (pytest configuration, conftest files, Python start-up hooks, installed "
                 "package metadata, .criterio and .github: the paths of verificador.manifesto.SUPERFICIE_PADRAO)")


class _SurfaceUnreadable(Exception):
    """A read the surface check needs failed. `what` names the thing, never its content."""

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


class _SurfaceFound(NamedTuple):
    tests: str
    merge_base: str
    outside: list
    edited: list


def _surface_patterns() -> Callable[[str], bool]:
    """`verificador.manifesto.na_superficie`, imported on first use. The import leaves `sys.path` as it was."""
    saved = list(sys.path)
    try:
        from .verificador import manifesto
    finally:
        sys.path[:] = saved
    return manifesto.na_superficie


def _printable(text: str) -> str:
    return "".join(char if char.isprintable() else f"\\u{ord(char):04x}" for char in text)


def _manifest_of(card: str) -> str:
    return f".criterio/{card}.json"


def _surface_check(git: Git, raw: Raw, workspace: str, tests: str, head: str, main: Optional[str], local_main: bool,
                   surface: Any) -> str:
    """The surface rule D3 for a head that passed the rule of the files of T. Never raises.

    Shadow codes: `sem-manifesto` (T has no `.criterio/<card>.json`: accepted in every mode), `superficie-fora-do-
    manifesto`, `superficie-editada`, `leitura-falhou` (no retry; in mode on, a refusal).
    """
    given = surface if isinstance(surface, dict) else {}
    mode = given.get("mode")
    if mode == modes.OFF:
        return ""
    shadow = mode == modes.SHADOW  # any other mode is on: a guard that cannot read its mode does not open
    report = given.get("report")

    def tell(code: str) -> None:
        if shadow and callable(report):
            try:
                report(code)
            except Exception:
                pass

    card = given.get("card")
    try:
        found = _surface_findings(git, raw, workspace, tests, head, main, local_main, card)
    except Exception as error:
        tell(UNREADABLE)
        if shadow:
            return ""
        return _surface_unreadable_refusal(error.what if isinstance(error, _SurfaceUnreadable) else "the history",
                                           head, card)
    if found is None:
        tell(NO_MANIFEST)
        return ""
    if shadow:
        for code, paths in ((OUTSIDE, found.outside), (EDITED, found.edited)):
            if paths:
                tell(code)
        return ""
    if not found.outside and not found.edited:
        return ""
    return _surface_refusal(found, head, card)


def _surface_findings(git: Git, raw: Raw, workspace: str, tests: str, head: str, main: Optional[str],
                      local_main: bool, card: Any) -> Optional[_SurfaceFound]:
    """The surface paths the head changes outside the manifest of T, or None when T has no manifest.

    A listed path is kept when its blob at the head is the blob of T or, as in the rule of the files of T, the clean
    three-way merge of T, its parent B and the main M the head holds (`_judge`): a clean `git merge origin/main`.
    """
    if not isinstance(card, str) or not CARD_ID.fullmatch(card):
        raise _SurfaceUnreadable("the card id")
    if not isinstance(head, str) or not head or head.startswith("-"):
        raise _SurfaceUnreadable("your commit")
    base = ["git", "-C", workspace, "--literal-pathspecs"]
    named = SHA.search(tests.replace("`", " ").lower()) if isinstance(tests, str) else None
    if not named:
        raise _SurfaceUnreadable("the TESTS commit")
    sha = _surface_commit(git, base, named.group(0), "the TESTS commit")
    tip = _surface_commit(git, base, head, "your commit")
    path = _manifest_of(card)
    try:
        entry = _entry(git, base, sha, path)
    except _Unreadable:
        raise _SurfaceUnreadable("the manifest") from None
    if entry is None:
        return None
    if not _regular(entry):
        raise _SurfaceUnreadable("the manifest")
    shown = git([*base, "show", "--no-textconv", f"{sha}:{path}"])  # one read, no retry
    if shown.returncode != 0 or not isinstance(shown.stdout, str):
        raise _SurfaceUnreadable("the manifest")
    try:
        data = json.loads(shown.stdout)
    except ValueError:
        raise _SurfaceUnreadable("the manifest") from None
    listed = data.get("arquivos") if isinstance(data, dict) else None
    if not isinstance(listed, dict) or not listed:
        raise _SurfaceUnreadable("the manifest")
    frozen = {name for name in listed if isinstance(name, str)} | {path}
    remote = _surface_main(git, base, main, local_main)
    bases = git([*base, "merge-base", tip, remote])
    merge_base = bases.stdout.strip() if bases.returncode == 0 and isinstance(bases.stdout, str) else ""
    if not FULL_SHA.fullmatch(merge_base):
        raise _SurfaceUnreadable("the merge base of your commit and main")
    moved = git([*base, "diff", "--name-only", "--no-renames", "--no-ext-diff", "--no-textconv",
                 "--ignore-submodules=none", "-z", merge_base, tip, "--"])
    if moved.returncode != 0:
        raise _SurfaceUnreadable("the paths your commit changes")
    on_surface = _surface_patterns()
    outside, edited = [], []
    merged = _SurfaceMerged(git, raw, workspace, base, sha, tip, remote)
    for name in sorted({name for name in moved.stdout.split("\0") if name}):
        if not on_surface(name):
            continue
        if name not in frozen:
            outside.append(name)
            continue
        try:
            same = _entry(git, base, tip, name) == _entry(git, base, sha, name)
        except _Unreadable:
            raise _SurfaceUnreadable("the files of the surface") from None
        if not same and not merged.holds(name):
            edited.append(name)
    return _SurfaceFound(sha, merge_base, outside, edited)


class _SurfaceMerged:
    """Whether a listed path of the head is the clean three-way merge of T, B and the main M the head holds.

    B and M are read once, on the first path that needs them, with the helpers of the rule of the files of T. With no
    single parent B or no supported topology (`_held_main` gives None) there is no merge to accept: only the blob of T.
    """

    def __init__(self, git: Git, raw: Raw, workspace: str, base: list, sha: str, tip: str, remote: str) -> None:
        self.git, self.raw, self.workspace, self.base = git, raw, workspace, base
        self.sha, self.tip, self.remote = sha, tip, remote
        self.read, self.parent, self.held = False, None, None

    def _commits(self) -> None:
        if self.read:
            return
        parents = self.git([*self.base, "rev-list", "--parents", "-n", "1", self.sha])
        if parents.returncode != 0 or not isinstance(parents.stdout, str) or not parents.stdout.split():
            raise _SurfaceUnreadable("the parents of the TESTS commit")
        above = parents.stdout.split()[1:]
        if len(above) == 1:
            self.parent = above[0]
            try:
                self.held = _held_main(self.git, self.base, self.sha, self.parent, self.tip, self.remote, _Seen())
            except _Unreadable:
                raise _SurfaceUnreadable("how your commit and main are related") from None
        self.read = True

    def holds(self, path: str) -> bool:
        self._commits()
        if self.parent is None or self.held is None:
            return False
        kind = _judge(self.git, self.raw, self.workspace, self.base, path, self.parent, self.sha, self.held, self.tip)
        if kind == "error":
            raise _SurfaceUnreadable("the three-way merge of the files of the surface")
        return kind == "ok"


def _surface_commit(git: Git, base: list, rev: str, what: str) -> str:
    found = git([*base, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"])
    sha = found.stdout.strip() if found.returncode == 0 and isinstance(found.stdout, str) else ""
    if not FULL_SHA.fullmatch(sha):
        raise _SurfaceUnreadable(what)
    return sha


def _surface_main(git: Git, base: list, main: Optional[str], local_main: bool) -> str:
    if main is not None:
        given = main.strip().lower() if isinstance(main, str) else ""
        if not FULL_SHA.fullmatch(given):
            raise _SurfaceUnreadable("the main commit")
        return _surface_commit(git, base, given, "the main commit")
    if not local_main:
        raise _SurfaceUnreadable("main")
    found = git([*base, "rev-parse", "--verify", "--quiet", MAIN_REF])
    sha = found.stdout.strip() if found.returncode == 0 and isinstance(found.stdout, str) else ""
    if not FULL_SHA.fullmatch(sha):
        raise _SurfaceUnreadable("refs/remotes/origin/main")
    return sha


def _surface_refusal(found: _SurfaceFound, head: str, card: Any) -> str:
    sha, merge_base = found.tests, found.merge_base
    parts = [f"your commit {_printable(head)} changes {SURFACE_WORDS} beyond what the Architect froze in the "
             f"manifest {_manifest_of(card)} of the TESTS commit {sha}."]
    room = LISTED_FILES
    if found.outside:
        listed = _shown([_printable(name) for name in found.outside], room)
        room = max(room - len(found.outside), 0)
        parts.append(f"Paths the manifest does not list: {listed}. Undo each change: give a path back the content it "
                     f"has at {merge_base} (the merge base of your commit and main) with `git checkout {merge_base} -- "
                     "<path>`, or remove a path you added with `git rm <path>`, commit, and call kanban_request_review "
                     "again.")
    if found.edited:
        listed = _shown([_printable(name) for name in found.edited], room)
        parts.append(f"Paths the manifest lists that differ from the TESTS commit: {listed}. Restore them with "
                     f"`git checkout {sha} -- <path>`, commit, and call kanban_request_review again.")
    parts.append("If the card needs a change of the surface (a new dependency in pyproject.toml, a conftest), do not "
                 "make it: post a kanban_comment for the Architect with the paths and call "
                 f"{BLOCK}, so the Architect puts it in the TESTS commit and its manifest.")
    return _refuse(" ".join(parts))


def _surface_unreadable_refusal(what: str, head: Any, card: Any) -> str:
    manifest = _manifest_of(card) if isinstance(card, str) and CARD_ID.fullmatch(card) else "of the card"
    shown = _printable(head) if isinstance(head, str) else "unknown"
    return _refuse(f"conveyor could not read {what}, so it could not check {SURFACE_WORDS} of your commit {shown} "
                   f"against the manifest {manifest} of the TESTS commit. Call kanban_request_review again. If this "
                   f"repeats, post a kanban_comment for the Architect that says so and call {BLOCK}.")


def _surface_report(root: Any, v31: Any, card: str, head: str) -> Callable[[str], None]:
    """The shadow writer of the piece `handoff_surface`: one line (peca, card, codigo, sha = head). Never raises."""

    def report(code: str) -> None:
        if root is None:
            return
        try:
            modes.registrar(root, v31, SURFACE_PIECE, card, code, head)
        except Exception:
            return

    return report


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


def _lock_refusal(codes: Sequence[str]) -> str:
    listed = "; ".join(f"{code} ({REASONS[code]})" for code in codes)
    return _refuse(f"the card does not match its registered criterion (the lock of the plan review): {listed} Do not "
                   "edit the brief or the tests to make them match: post a kanban_comment for the Architect with these "
                   f"codes and call {BLOCK}.")


class _LockView(NamedTuple):
    """What the piece `criterio_lock` found at the handoff, read once: `found` holds the codes in order (a lock error
    or the comparison) and `tests` the `tests_commit` of a valid lock the live body agrees with (else "")."""
    mode: str
    found: tuple
    tests: str


def _lock_view(root: Any, v31: Any, card: Card, body: str) -> _LockView:
    """Read the lock of the card and compare the live body with it. Writes nothing and never raises.

    Off reads nothing. With no Hermes root the piece on finds `lock-ilegivel` and the shadow finds nothing (there is no
    place to write a line).
    """
    mode = modes.modo(v31, lock.PIECE)
    if mode == modes.OFF:
        return _LockView(mode, (), "")
    if root is None:
        return _LockView(mode, () if mode == modes.SHADOW else (lock.UNREADABLE,), "")
    try:
        data = lock.ler_lock(root, card.task_id)
    except Exception as error:
        return _LockView(mode, (error.code if isinstance(error, lock.LockError) else lock.READ_FAILED,), "")
    try:
        found = tuple(lock.comparar(data, body))
    except Exception:
        found = (lock.READ_FAILED,)
    return _LockView(mode, found, "" if found else data["tests_commit"])


def _criterio_lock(view: _LockView, root: Any, v31: Any, card: Card, head: str) -> str:
    """The refusal of the piece `criterio_lock` at the handoff, or "". Never raises.

    On: an unreadable lock, the lock of another card, a read error (reported as `lock-ilegivel`) or no Hermes root
    refuse; no lock does not (today's rule on the live body goes on; the merge queue is the gate for it); a valid lock
    that the live body disagrees with refuses with every code. Shadow never refuses and writes one line per code found.
    """
    if view.mode == modes.SHADOW:
        for code in view.found:
            try:
                modes.registrar(root, v31, lock.PIECE, card.task_id, code, head)
            except Exception:
                continue
        return ""
    if view.mode != modes.ON:
        return ""
    codes: list[str] = []
    for code in view.found:
        code = lock.UNREADABLE if code == lock.READ_FAILED else code
        if code != lock.ABSENT and code not in codes:
            codes.append(code)
    return _lock_refusal(codes) if codes else ""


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
        view = _lock_view(root, v31, card, unstripped)
        expected = criteria(card.body)
        if view.mode == modes.ON and view.tests:
            # A valid lock the live body agrees with: the ACCEPTANCE section is the registered one (same hash), so the
            # criteria are its v2 items; a quoted `> ACCEPTANCE:` elsewhere in the body is not counted.
            expected = criteria_v2(unstripped)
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
        refusal = _criterio_lock(view, root, v31, card, head)
        if refusal:
            return refusal
        tests = view.tests if view.mode == modes.ON and view.tests else brief_field(card.body, "TESTS")
        surface_mode = modes.modo(v31, SURFACE_PIECE)
        report = _surface_report(root, v31, card.task_id, head)
        if not tests:
            if surface_mode == modes.SHADOW:
                report(NO_MANIFEST)
            return _refuse("the brief has no TESTS field, so there is no commit of the Architect's tests to keep. Post "
                           f"a kanban_comment for the Architect that says so and call {BLOCK}.")
        surface = None
        if surface_mode != modes.OFF:
            surface = {"card": card.task_id, "mode": surface_mode, "report": report}
        return tests_refusal(git, card.workspace, tests, head, local_main=True, raw=raw, surface=surface)
    except Exception:
        return _refuse("conveyor could not check the handoff. Call kanban_request_review again.")
