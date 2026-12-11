"""The queue's mirror of a GitHub repository: a bare repository under `<root>/plugin-data/conveyor/mirrors/`.

Boundary. The mirror lives outside ~/Fabrica-de-Codigo and only the queue uses it, under the lock of the queue.
That is not isolation from another process of the same Mac user. What it guarantees is that its files and its config
are independent of the checkout's, on the premise that the queue's root and the git executable are trusted.

`ensure` returns the mirror's path, or None when the mirror cannot be trusted; it never raises and creates nothing
for a bad name. `fetch` brings the ordered refspecs from GitHub with one git call. Every git call goes through the
`run` it is handed, with an environment from `safegit.env`. Production never lets the "file" protocol on the network.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any, Optional, Sequence

from . import safegit

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PARTS = ("plugin-data", "conveyor", "mirrors")


def _valid(part: str) -> bool:
    return isinstance(part, str) and _NAME.fullmatch(part) is not None and part not in (".", "..")


def path(root: Any, owner: str, name: str) -> Path:
    """`<root>/plugin-data/conveyor/mirrors/<owner>/<name>.git`; ValueError for an owner or name outside the rule."""
    if not _valid(owner) or not _valid(name):
        raise ValueError("owner and name must start with a letter or digit and hold only letters, digits, . _ -")
    return Path(root).joinpath(*_PARTS, owner, f"{name}.git")


def github_url(owner: str, name: str) -> str:
    return f"https://github.com/{owner}/{name}.git"


def _components(root: Path, target: Path) -> list[Path]:
    relative = target.relative_to(root)
    return [root.joinpath(*relative.parts[: index + 1]) for index in range(len(relative.parts))]


def _inside(root: Path, target: Path) -> bool:
    """No link between `root` and `target`, and the resolved target is still under the mirrors folder."""
    if any(part.is_symlink() for part in _components(root, target)):
        return False
    try:
        return target.resolve().is_relative_to(root.joinpath(*_PARTS).resolve())
    except (OSError, RuntimeError):
        return False


def _is_the_bare(run: Any, target: Path) -> bool:
    """True when git, told the exact git dir (no discovery), says it is bare and its absolute path is `target`."""
    done = run(["git", f"--git-dir={target}", "rev-parse", "--is-bare-repository", "--absolute-git-dir"],
               env=safegit.env("none"))
    if done.returncode != 0 or not isinstance(done.stdout, str):
        return False
    lines = done.stdout.splitlines()
    return len(lines) == 2 and lines[0] == "true" and lines[1] == str(target)


def _trusted(run: Any, target: Path) -> bool:
    return _is_the_bare(run, target) and safegit.config_refusal(run, target) == ""


def ensure(run: Any, root: Any, owner: str, name: str) -> Optional[Path]:
    """The mirror of owner/name, created when it does not exist; None when it is not safe to use."""
    try:
        expected = path(root, owner, name)
        base = Path(root).resolve()
        target = base.joinpath(*expected.relative_to(Path(root)).parts)
        if not _inside(base, target):
            return None
        if os.path.lexists(target):
            return expected if _trusted(run, target) else None
        target.parent.mkdir(parents=True, exist_ok=True)
        if not _inside(base, target):
            return None
        created = run(["git", "init", "--bare", "--quiet", str(target)], env=safegit.env("none"))
        if created.returncode == 0 and _trusted(run, target):
            return expected
        if _inside(base, target) and target.is_dir() and not target.is_symlink():
            shutil.rmtree(target, ignore_errors=True)
        return None
    except Exception:  # noqa: BLE001 - ensure answers None for anything it cannot vouch for
        return None


def fetch(run: Any, mirror_path: Any, owner: str, name: str, refspecs: Sequence[str]) -> int:
    """One `git fetch` of `refspecs` from GitHub into the mirror; returns git's exit code."""
    argv = ["git", f"--git-dir={mirror_path}", "fetch", *safegit.FETCH_FLAGS, "--refmap=", "--no-prune",
            github_url(owner, name), *refspecs]
    return run(argv, env=safegit.env(safegit.NETWORK_PROTOCOL)).returncode
