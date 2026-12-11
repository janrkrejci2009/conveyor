"""Bring the local checkout of a repository up to date after one of its pull requests merged.

The card's workspace is a worktree of the checkout, so git names the checkout. The checkout moves
only by fast-forward, when its base branch is the one checked out, clean, and holds no commit of
its own. Anything else is reported and left as it is. Nothing here raises or changes the merge.

The checkout's config is written by the implementer, so every git call goes through `run` (`safegit.run`) with an
environment from `safegit.env`, and the config and the raw origin of the checkout are checked before anything is
written. The base comes from the queue's mirror (`mirror.py`) into the checkout over the `file` transport: the
checkout's own origin and credentials are never used to fetch.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from . import mirror, safegit

Run = Callable[..., Any]
_BASE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
NOT_UPDATED = {
    "no-workspace": "the card's workspace is gone, so conveyor does not know which checkout to update",
    "not-a-checkout": "the card's workspace does not belong to a normal checkout",
    "unsafe-config": safegit.REFUSAL,
    "wrong-remote": "the checkout's origin is not this repository",
    "fetch-failed": "git fetch failed",
    "not-on-base": "the checkout is not on the base branch",
    "dirty": "the base branch has uncommitted changes",
    "local-commits": "the base branch has commits that origin does not have",
    "status-failed": "git status failed",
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


def _fail(status: str) -> Sync:
    return Sync(status, f"conveyor did not update the local checkout: {NOT_UPDATED[status]}.")


def _git(run: Run, directory: Path, protocols: str, *args: str):
    return run(["git", "-C", str(directory), *args], env=safegit.env(protocols))


def _out(result: Any) -> str:
    return result.stdout.strip() if result.returncode == 0 and isinstance(result.stdout, str) else ""


def checkout_of(run: Run, workspace: str) -> Optional[Path]:
    """The checkout that owns `workspace`, or None."""
    if not workspace or not os.path.isdir(workspace):
        return None
    common = _out(_git(run, Path(workspace), "none", "rev-parse", "--path-format=absolute", "--git-common-dir"))
    path = Path(common) if common else None
    return path.parent if path is not None and path.name == ".git" else None


def _origin_is(run: Run, directory: Path, owner: str, name: str) -> bool:
    """True when the checkout's raw `remote.origin.url` is exactly one GitHub URL of owner/name."""
    done = _git(run, directory, "none", "config", "--no-includes", "--local", "--null", "--get-all", "remote.origin.url")
    if done.returncode != 0 or not isinstance(done.stdout, str):
        return False
    values = done.stdout.split("\0")
    if values and values[-1] == "":
        values.pop()
    if len(values) != 1:
        return False
    pattern = (r"(https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
               rf"{re.escape(owner)}/{re.escape(name)}(\.git)?/?")
    return re.fullmatch(pattern, values[0], re.IGNORECASE) is not None


def sync(workspace: str, repo: str, base: str, *, root: Any, run: Run = safegit.run) -> Sync:
    """`run(argv, env=...)` runs one git command. `repo` is owner/name; `root` is the queue's root. Never raises."""
    try:
        return _sync(workspace, repo, base, root, run)
    except Exception:  # noqa: BLE001 - the contract is that nothing escapes
        return _fail("ff-failed")


def _sync(workspace: str, repo: str, base: str, root: Any, run: Run) -> Sync:
    if not isinstance(base, str) or _BASE.fullmatch(base) is None:
        return _fail("not-on-base")
    if not workspace or not os.path.isdir(workspace):
        return _fail("no-workspace")
    directory = checkout_of(run, workspace)
    if directory is None:
        return _fail("not-a-checkout")
    if safegit.config_refusal(run, directory):
        return _fail("unsafe-config")
    owner, _, name = repo.partition("/")
    if not owner or not name or not _origin_is(run, directory, owner, name):
        return _fail("wrong-remote")
    mirror_path = mirror.ensure(run, root, owner, name)
    if mirror_path is None or mirror.fetch(run, mirror_path, owner, name, [f"+refs/heads/{base}:refs/heads/{base}"]) != 0:
        return _fail("fetch-failed")
    fetched = run(["git", "-C", str(directory), "fetch", *safegit.FETCH_FLAGS, "--refmap=", "--no-prune", str(mirror_path),
                   f"+refs/heads/{base}:refs/remotes/origin/{base}"], env=safegit.env("file"))
    if fetched.returncode != 0:
        return _fail("fetch-failed")
    if _out(_git(run, directory, "none", "symbolic-ref", "--quiet", "HEAD")) != f"refs/heads/{base}":
        return _fail("not-on-base")
    local = _out(_git(run, directory, "none", "rev-parse", "--verify", "--quiet", "HEAD^{commit}"))
    remote_head = _out(_git(run, directory, "none", "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base}^{{commit}}"))
    if not local or not remote_head:
        return _fail("ff-failed")
    if local == remote_head:
        return Sync("current")
    if _git(run, directory, "none", "merge-base", "--is-ancestor", local, remote_head).returncode != 0:
        return _fail("local-commits")
    status = _git(run, directory, "none", "status", "--porcelain=v1", "-z", "--untracked-files=no")
    if status.returncode != 0:
        return _fail("status-failed")
    if status.stdout:
        return _fail("dirty")
    if _git(run, directory, "none", "merge", "--ff-only", "--no-overwrite-ignore", "--quiet",
            f"refs/remotes/origin/{base}").returncode != 0:
        return _fail("ff-failed")
    return Sync("updated", f"conveyor moved the local {base} to {remote_head}.")
