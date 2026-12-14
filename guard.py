"""The merge guard: does a pull request touch the `.github` folder, the verifier or the frozen surface after T?

`inspect` answers from the queue's local mirror (a bare repository) with `git` only, through `safegit.run` and the
environment of `safegit.env("none")`; it never uses GitHub's REST API for a diff or a commit. It answers one of:

  * ``""``: nothing it checks was touched, and the `.github` tree of the head is the one of the tip of main;
  * `TOUCHES` (`toca-github`): the diff `merge-base(main, head)..head`, read with no path filter, names a path of the
    folder, or one commit of the pull request (a commit in the middle that a later commit reverts counts) has a
    `.github` tree that no parent has, which is how an edit hidden in a merge commit shows;
  * `VERIFIER` (`toca-verificador`): the diff names a path whose last component is `verificar_criterios.py` (any
    folder, NFD and casefold), with or without a TESTS field or a manifest;
  * `SURFACE` (`toca-superficie`): with a TESTS field that names a commit T and the manifest `.criterio/<card>.json`
    of T, a path of the surface (`SUPERFICIE_PADRAO` of `verificador/manifesto.py`) that the diff names is not as T
    left it (a path of the manifest, or the manifest itself, with another entry at the head), is outside the manifest
    and is not a new `test_*.py`/`*_test.py`, or a merge commit of the pull request holds a surface entry that none
    of its parents holds;
  * `NO_MANIFEST` (`sem-manifesto`): T has no manifest of this card. This is NOT a refusal: the merge goes on;
  * `DIFFERS` (`workflow-diferente`): the `.github` tree of the head is not the one of the tip of main;
  * `UNREADABLE` (`leitura-falhou`): a shallow mirror, a list that is not a list of 40-hex shas, no merge-base, a
    `-z` list that does not end in NUL, an empty diff for commits that exist, a T the mirror does not hold, a card id
    that is not an id, a manifest that is empty, truncated, not JSON or not of the known shape, or any git call that
    failed.

The order is: `toca-github`, `toca-verificador`, what depends on T, `workflow-diferente`. A commit that only main has
is out of the commits of the pull request (`rev-list <head> ^<main>`), and so is what main brought through a merge
(the diff starts at the merge-base). The caller reads the tip of main and fetches the mirror; a failure of either is
the caller's retry, not an answer of this module.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import unicodedata
from types import ModuleType
from typing import Optional, Sequence

from . import safegit

PIECE = "merge_guard"
FOLDER = ".github"
TOUCHES, DIFFERS, UNREADABLE = "toca-github", "workflow-diferente", "leitura-falhou"
SURFACE, VERIFIER, NO_MANIFEST = "toca-superficie", "toca-verificador", "sem-manifesto"
VERIFIER_NAME = "verificar_criterios.py"
MANIFEST_FOLDER = ".criterio"
_SHA = re.compile(r"[0-9a-f]{40}")
_OBJECT = re.compile(r"[0-9a-f]{40} (tree|blob) [0-9]+")
_NAMED = re.compile(r"\b[0-9a-f]{7,40}\b")  # how the gates read the TESTS field
_CARD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_RAW = re.compile(r":([0-7]{6}) ([0-7]{6}) ([0-9a-f]{40}) ([0-9a-f]{40}) ([ADMT])")
_TREE_ENTRY = re.compile(r"([0-7]{6}) (blob|tree|commit) ([0-9a-f]{40})\t(.*)", re.DOTALL)
_ABSENT = ("000000", "0" * 40)


def _manifesto() -> ModuleType:
    """`verificador.manifesto`, imported on first use, as `gates._surface_patterns` does; `sys.path` stays as it was."""
    saved = list(sys.path)
    try:
        from .verificador import manifesto
    finally:
        sys.path[:] = saved
    return manifesto


class _Unreadable(Exception):
    """A read of the mirror failed or came back in a shape this module does not know."""


def _git(git_dir: object, *args: str, stdin: Optional[str] = None) -> str:
    done = safegit.run(["git", f"--git-dir={git_dir}", *args], env=safegit.env("none"), stdin=stdin, text=False)
    if done.returncode != 0 or not isinstance(done.stdout, (bytes, str)):
        raise _Unreadable
    return done.stdout if isinstance(done.stdout, str) else done.stdout.decode("utf-8", "surrogateescape")


def _lines(text: str) -> list[str]:
    """The lines of an answer that has to end in a newline, or no line for an empty answer."""
    if not text:
        return []
    if not text.endswith("\n"):
        raise _Unreadable
    return text[:-1].split("\n")


def _zlist(text: str) -> list[str]:
    """The fields of a `-z` answer, which has to end in NUL, or no field for an empty answer."""
    if not text:
        return []
    if not text.endswith("\0"):
        raise _Unreadable
    return text[:-1].split("\0")


def _commits(git_dir: object, head: str, main: str) -> list[tuple[str, tuple[str, ...]]]:
    """Each commit of the pull request with its parents: `rev-list --parents <head> ^<main>`."""
    found = []
    for line in _lines(_git(git_dir, "rev-list", "--parents", head, f"^{main}")):
        shas = line.split(" ")
        if not all(_SHA.fullmatch(sha) for sha in shas):
            raise _Unreadable
        found.append((shas[0], tuple(shas[1:])))
    return found


def _raw_diff(git_dir: object, old: str, new: str) -> dict[str, tuple[str, tuple[str, str]]]:
    """Each path that differs between two commits: path -> (status, (mode, object) at `new`). No renames, `-z`."""
    fields = _zlist(_git(git_dir, "diff-tree", "-r", "--raw", "--no-renames", "--no-abbrev", "-z", old, new))
    if len(fields) % 2:
        raise _Unreadable
    changed: dict[str, tuple[str, tuple[str, str]]] = {}
    for header, path in zip(fields[0::2], fields[1::2]):
        found = _RAW.fullmatch(header)
        if not found or not path or path in changed:
            raise _Unreadable
        changed[path] = (found.group(5), (found.group(2), found.group(4)))
    return changed


def _diff(git_dir: object, head: str, main: str, count: int) -> dict[str, tuple[str, tuple[str, str]]]:
    """The diff of the pull request, merge-base to head with no path filter; empty for commits that exist is unreadable."""
    base = _git(git_dir, "merge-base", main, head).strip()
    if not _SHA.fullmatch(base):
        raise _Unreadable
    changed = _raw_diff(git_dir, base, head)
    if count and not changed:
        raise _Unreadable
    return changed


def _folders(git_dir: object, shas: Sequence[str]) -> dict[str, Optional[str]]:
    """The object id of the `.github` entry of each commit's tree, or None when the commit has none."""
    unique = list(dict.fromkeys(shas))
    queries = [f"{sha}^{{tree}}" for sha in unique] + [f"{sha}:{FOLDER}" for sha in unique]
    answers = _lines(_git(git_dir, "cat-file", "--batch-check", stdin="\n".join(queries) + "\n"))
    if len(answers) != len(queries):
        raise _Unreadable
    trees, entries = answers[: len(unique)], answers[len(unique):]
    if not all(re.fullmatch(r"[0-9a-f]{40} tree [0-9]+", tree) for tree in trees):
        raise _Unreadable
    folders: dict[str, Optional[str]] = {}
    for sha, query, answer in zip(unique, queries[len(unique):], entries):
        if answer == f"{query} missing":
            folders[sha] = None
        elif _OBJECT.fullmatch(answer):
            folders[sha] = answer.split(" ")[0]
        else:
            raise _Unreadable
    return folders


def _unchanged(folders: dict[str, Optional[str]], commit: str, parents: Sequence[str]) -> bool:
    """The `.github` tree of a commit is the one of a parent (any parent of a merge); a commit with no parent has none."""
    if not parents:
        return folders[commit] is None
    return any(folders[parent] == folders[commit] for parent in parents)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFD", text).casefold()


def _is_verifier(path: str) -> bool:
    """The last component of the path is `verificar_criterios.py`, compared with NFD and casefold."""
    return _fold(path.rsplit("/", 1)[-1]) == _fold(VERIFIER_NAME)


def _named_commit(tests: str) -> str:
    """The first hexadecimal word of 7 to 40 characters of the TESTS field, backticks ignored, or ""."""
    named = _NAMED.search((tests or "").replace("`", " ").lower())
    return named.group(0) if named else ""


def _resolve(git_dir: object, named: str) -> str:
    """The full sha of the commit T that the mirror holds for `named`; a T it does not hold is unreadable."""
    sha = _git(git_dir, "rev-parse", "--verify", "--quiet", f"{named}^{{commit}}").strip()
    if not _SHA.fullmatch(sha) or not sha.startswith(named):
        raise _Unreadable
    return sha


def _tree(git_dir: object, commit: str) -> dict[str, tuple[str, str, str]]:
    """Every leaf of the tree of a commit: path -> (mode, type, object), read with `ls-tree -r -z`."""
    entries: dict[str, tuple[str, str, str]] = {}
    for field in _zlist(_git(git_dir, "ls-tree", "-r", "-z", "--full-tree", commit)):
        found = _TREE_ENTRY.fullmatch(field)
        if not found or not found.group(4) or found.group(4) in entries:
            raise _Unreadable
        entries[found.group(4)] = (found.group(1), found.group(2), found.group(3))
    return entries


def _manifest_files(git_dir: object, tree: dict[str, tuple[str, str, str]], path: str) -> Optional[set[str]]:
    """The paths of `arquivos` of the manifest blob at `path` of T, None when T has no such entry."""
    if any(name.startswith(path + "/") for name in tree):
        raise _Unreadable  # a folder where the manifest should be
    entry = tree.get(path)
    if entry is None:
        return None
    mode, kind, oid = entry
    if mode not in ("100644", "100755") or kind != "blob":
        raise _Unreadable
    done = safegit.run(["git", f"--git-dir={git_dir}", "cat-file", "blob", oid], env=safegit.env("none"), text=False)
    data = done.stdout
    if done.returncode != 0 or not isinstance(data, bytes) or not data:
        raise _Unreadable
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != oid:
        raise _Unreadable  # a short or wrong read
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _Unreadable from None
    if not isinstance(parsed, dict) or type(parsed.get("versao")) is not int or parsed["versao"] != 1:
        raise _Unreadable
    files = parsed.get("arquivos")
    if not isinstance(files, dict):
        raise _Unreadable
    return set(files)


def _hidden_in_merge(git_dir: object, commit: str, parents: Sequence[str]) -> bool:
    """A merge commit holds a surface entry that none of its parents holds for the same path."""
    common: Optional[set[str]] = None
    for parent in parents:
        changed = set(_raw_diff(git_dir, parent, commit))
        common = changed if common is None else common & changed
    return any(_manifesto().na_superficie(path) for path in common or ())


def _surface(git_dir: object, changed: dict[str, tuple[str, tuple[str, str]]],
             commits: Sequence[tuple[str, tuple[str, ...]]], tests: str, card: str) -> str:
    """The answer that depends on T: "", `SURFACE` or `NO_MANIFEST`; raises `_Unreadable` on a bad read."""
    named = _named_commit(tests)
    if not named:
        return ""
    if not isinstance(card, str) or not _CARD.fullmatch(card):
        raise _Unreadable
    t = _resolve(git_dir, named)
    t_tree = _tree(git_dir, t)
    own = f"{MANIFEST_FOLDER}/{card}.json"
    frozen = _manifest_files(git_dir, t_tree, own)
    if frozen is None:
        return NO_MANIFEST
    manifesto = _manifesto()
    for path, (status, entry) in changed.items():
        if not manifesto.na_superficie(path):
            continue
        if path in frozen or path == own:
            held = t_tree.get(path)
            if held is None or entry != (held[0], held[2]):
                return SURFACE
        elif not (status == "A" and manifesto.e_arquivo_de_teste(path)):
            return SURFACE
    for commit, parents in commits:
        if len(parents) >= 2 and _hidden_in_merge(git_dir, commit, parents):
            return SURFACE
    return ""


def inspect(git_dir: object, head: str, main: str, tests: str = "", card: str = "") -> str:
    """The answer for `head` against `main`, both 40-hex shas the mirror holds; see the module text.

    `tests` is the TESTS field of the live card body and `card` the task id; with neither, the surface is not read.
    """
    try:
        if not (_SHA.fullmatch(head) and _SHA.fullmatch(main)):
            raise _Unreadable
        if _git(git_dir, "rev-parse", "--is-shallow-repository").strip() != "false":
            raise _Unreadable
        commits = _commits(git_dir, head, main)
        diff = _diff(git_dir, head, main, len(commits))
        if any(name == FOLDER or name.startswith(FOLDER + "/") for name in diff):
            return TOUCHES
        shas = [head, main] + [sha for commit, parents in commits for sha in (commit, *parents)]
        folders = _folders(git_dir, shas)
        for commit, parents in commits:
            if not _unchanged(folders, commit, parents):
                return TOUCHES
        if any(_is_verifier(name) for name in diff):
            return VERIFIER
        surface = _surface(git_dir, diff, commits, tests, card)
        if surface == SURFACE:
            return SURFACE
        if folders[head] != folders[main]:
            return DIFFERS
        return surface
    except _Unreadable:
        return UNREADABLE
