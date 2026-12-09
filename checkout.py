"""Bring the local checkout of a repository up to date after one of its pull requests merged.

The card's workspace is a worktree of the checkout, so git names the checkout. The checkout moves
only by fast-forward, when its base branch is the one checked out, clean, and holds no commit of
its own. Anything else is reported and left as it is. Nothing here raises or changes the merge.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

Run = Callable[[Sequence[str]], Any]
NOT_UPDATED = {
    "no-workspace": "the card's workspace is gone, so conveyor does not know which checkout to update",
    "not-a-checkout": "the card's workspace does not belong to a normal checkout",
    "wrong-remote": "the checkout's origin is not this repository",
    "fetch-failed": "git fetch failed",
    "not-on-base": "the checkout is not on the base branch",
    "dirty": "the base branch has uncommitted changes",
    "local-commits": "the base branch has commits that origin does not have",
    "ff-failed": "the fast-forward failed",
}


@dataclass(frozen=True)
class Sync:
    status: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status in ("updated", "current")


def _fail(status: str) -> Sync:
    return Sync(status, f"conveyor did not update the local checkout: {NOT_UPDATED[status]}.")


def _git(run: Run, directory: Path, *args: str):
    return run(["git", "-C", str(directory), *args])


def _out(result: Any) -> str:
    return result.stdout.strip() if result.returncode == 0 else ""


def checkout_of(run: Run, workspace: str) -> Optional[Path]:
    """The checkout that owns `workspace`, or None."""
    if not workspace or not os.path.isdir(workspace):
        return None
    common = _out(_git(run, Path(workspace), "rev-parse", "--path-format=absolute", "--git-common-dir"))
    path = Path(common) if common else None
    return path.parent if path is not None and path.name == ".git" else None


def sync(run: Run, workspace: str, repo: str, base: str) -> Sync:
    """`run(argv)` runs one command. `repo` is owner/name. Never raises."""
    try:
        return _sync(run, workspace, repo, base)
    except Exception:
        return _fail("ff-failed")


def _sync(run: Run, workspace: str, repo: str, base: str) -> Sync:
    if not workspace or not os.path.isdir(workspace):
        return _fail("no-workspace")
    directory = checkout_of(run, workspace)
    if directory is None:
        return _fail("not-a-checkout")
    remote = _out(_git(run, directory, "remote", "get-url", "origin")).lower().removesuffix("/").removesuffix(".git")
    if not remote.endswith(repo.lower()):
        return _fail("wrong-remote")
    if _git(run, directory, "fetch", "--quiet", "origin", base).returncode != 0:
        return _fail("fetch-failed")
    if _out(_git(run, directory, "rev-parse", "--abbrev-ref", "HEAD")) != base:
        return _fail("not-on-base")
    local = _out(_git(run, directory, "rev-parse", "HEAD"))
    remote_head = _out(_git(run, directory, "rev-parse", f"origin/{base}"))
    if not local or not remote_head:
        return _fail("ff-failed")
    if local == remote_head:
        return Sync("current")
    if _git(run, directory, "merge-base", "--is-ancestor", local, remote_head).returncode != 0:
        return _fail("local-commits")
    if _out(_git(run, directory, "status", "--porcelain", "--untracked-files=no")):
        return _fail("dirty")
    if _git(run, directory, "merge", "--ff-only", "--quiet", f"origin/{base}").returncode != 0:
        return _fail("ff-failed")
    return Sync("updated", f"conveyor moved the local {base} to {remote_head}.")
