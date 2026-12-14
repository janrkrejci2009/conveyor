"""The merge guard: does a pull request touch the `.github` folder (the workflows) of its repository?

`inspect` answers from the queue's local mirror (a bare repository) with `git` only, through `safegit.run` and the
environment of `safegit.env("none")`; it never uses GitHub's REST API for a diff or a commit. It answers one of:

  * ``""``: nothing under `.github` changed in any commit of the pull request, and the `.github` tree of the head is
    the one of the tip of main;
  * `TOUCHES` (`toca-github`): the diff `merge-base(main, head)..head`, read with no path filter, names a path of the
    folder, or one commit of the pull request (a commit in the middle that a later commit reverts counts) has a
    `.github` tree that no parent has, which is how an edit hidden in a merge commit shows;
  * `DIFFERS` (`workflow-diferente`): the `.github` tree of the head is not the one of the tip of main;
  * `UNREADABLE` (`leitura-falhou`): a shallow mirror, a list that is not a list of 40-hex shas, no merge-base, a
    `-z` list that does not end in NUL, an empty diff for commits that exist, or any git call that failed.

A commit that only main has is out of the commits of the pull request (`rev-list <head> ^<main>`). The caller reads
the tip of main and fetches the mirror; a failure of either is the caller's retry, not an answer of this module.
"""

from __future__ import annotations

import re
from typing import Optional, Sequence

from . import safegit

PIECE = "merge_guard"
FOLDER = ".github"
TOUCHES, DIFFERS, UNREADABLE = "toca-github", "workflow-diferente", "leitura-falhou"
_SHA = re.compile(r"[0-9a-f]{40}")
_OBJECT = re.compile(r"[0-9a-f]{40} (tree|blob) [0-9]+")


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


def _commits(git_dir: object, head: str, main: str) -> list[tuple[str, tuple[str, ...]]]:
    """Each commit of the pull request with its parents: `rev-list --parents <head> ^<main>`."""
    found = []
    for line in _lines(_git(git_dir, "rev-list", "--parents", head, f"^{main}")):
        shas = line.split(" ")
        if not all(_SHA.fullmatch(sha) for sha in shas):
            raise _Unreadable
        found.append((shas[0], tuple(shas[1:])))
    return found


def _touched(git_dir: object, head: str, main: str, count: int) -> bool:
    """True when the diff of the pull request, merge-base to head with no path filter, names the folder."""
    base = _git(git_dir, "merge-base", main, head).strip()
    if not _SHA.fullmatch(base):
        raise _Unreadable
    answer = _git(git_dir, "diff-tree", "-r", "--name-only", "--no-renames", "-z", base, head)
    if answer and not answer.endswith("\0"):
        raise _Unreadable
    names = answer[:-1].split("\0") if answer else []
    if count and not names:
        raise _Unreadable
    return any(name == FOLDER or name.startswith(FOLDER + "/") for name in names)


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


def inspect(git_dir: object, head: str, main: str) -> str:
    """The answer for `head` against `main`, both 40-hex shas the mirror holds; see the module text."""
    try:
        if not (_SHA.fullmatch(head) and _SHA.fullmatch(main)):
            raise _Unreadable
        if _git(git_dir, "rev-parse", "--is-shallow-repository").strip() != "false":
            raise _Unreadable
        commits = _commits(git_dir, head, main)
        if _touched(git_dir, head, main, len(commits)):
            return TOUCHES
        shas = [head, main] + [sha for commit, parents in commits for sha in (commit, *parents)]
        folders = _folders(git_dir, shas)
        for commit, parents in commits:
            if not _unchanged(folders, commit, parents):
                return TOUCHES
        return DIFFERS if folders[head] != folders[main] else ""
    except _Unreadable:
        return UNREADABLE
