"""Run git with a minimal environment, and check the config of a repository against a closed list of keys.

`run` starts one command with exactly the environment it is given and never raises. `env` builds that environment
from scratch: no token, no `GIT_*` variable of the parent, hooks, fsmonitor, submodule recursion and automatic
maintenance switched off, and only the protocols the caller names. `config_refusal` reads the local and worktree
config of a repository with one command and answers "" when every key is on the closed list, or the fixed `REFUSAL`
text when one is not. The text never names a key, a subsection, a value or an error of git.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Any, Callable, Sequence

TIMEOUT_SECONDS = 600
NETWORK_PROTOCOL = "https"
FETCH_FLAGS = ("--quiet", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules", "--no-auto-maintenance")
REFUSAL = "the git config of the checkout has a key conveyor does not allow"

_PARENT_VARIABLES = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")
_PROTECTIONS = (
    ("core.hooksPath", "/dev/null"),
    ("core.fsmonitor", "false"),
    ("core.commitGraph", "false"),
    ("submodule.recurse", "false"),
    ("fetch.recurseSubmodules", "false"),
    ("maintenance.auto", "false"),
    ("gc.auto", "0"),
)
_SCOPES_THAT_COUNT = ("local", "worktree")
# Keys with no subsection, as "section.key"; and keys under any subsection, as "section" -> keys.
_ALLOWED_PLAIN = frozenset({
    "core.repositoryformatversion", "core.filemode", "core.bare", "core.logallrefupdates", "core.ignorecase",
    "core.precomposeunicode", "core.hookspath", "core.untrackedcache",
    "extensions.worktreeconfig", "extensions.objectformat",
    "push.autosetupremote",
    "user.name", "user.email",
})
_ALLOWED_SUBSECTION = {
    "branch": frozenset({"remote", "merge", "vscode-merge-base"}),
    "remote": frozenset({"url", "fetch"}),
}


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: Any
    stderr: Any


Run = Callable[..., Result]


def run(argv: Sequence[str], *, env: dict, stdin: Any = None, text: bool = True) -> Result:
    """Run `argv` with exactly `env`. Any failure to get a clean answer is `Result(-1, "", "")`; it never raises."""
    empty = "" if text else b""
    try:
        data = stdin.encode("utf-8") if isinstance(stdin, str) else stdin
        feed = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
        done = subprocess.run(list(argv), env=env, capture_output=True, timeout=TIMEOUT_SECONDS, check=False, **feed)
        if not text:
            return Result(done.returncode, done.stdout, done.stderr)
        return Result(done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8"))
    except Exception:  # noqa: BLE001 - the contract is that no failure escapes
        return Result(-1, empty, empty)


def env(protocols: str) -> dict:
    """The environment of a git child, built from scratch. `protocols` is the value of GIT_ALLOW_PROTOCOL."""
    built = {name: os.environ[name] for name in _PARENT_VARIABLES if name in os.environ}
    built["GIT_ALLOW_PROTOCOL"] = protocols
    built["GIT_TERMINAL_PROMPT"] = "0"
    built["GIT_NO_REPLACE_OBJECTS"] = "1"
    built["GIT_GRAFT_FILE"] = "/dev/null/conveyor-no-grafts"
    built["GIT_CONFIG_COUNT"] = str(len(_PROTECTIONS))
    for index, (key, value) in enumerate(_PROTECTIONS):
        built[f"GIT_CONFIG_KEY_{index}"] = key
        built[f"GIT_CONFIG_VALUE_{index}"] = value
    return built


def _allowed(name: str) -> bool:
    name = name.lower()
    section, dot, rest = name.partition(".")
    if not dot or not rest:
        return False
    if "." not in rest:
        return name in _ALLOWED_PLAIN
    subsection_and_key = rest.rsplit(".", 1)
    return subsection_and_key[1] in _ALLOWED_SUBSECTION.get(section, ())


def config_refusal(run: Run, directory: Any) -> str:
    """"" when the local and worktree config of `directory` has only keys of the closed list, else `REFUSAL`."""
    argv = ["git", "-C", str(directory), "config", "--no-includes", "--null", "--name-only", "--show-scope", "--list"]
    result = run(argv, env=env("none"))
    if result.returncode != 0 or not isinstance(result.stdout, str):
        return REFUSAL
    fields = result.stdout.split("\0")
    if fields and fields[-1] == "":
        fields.pop()
    if len(fields) % 2:
        return REFUSAL
    for scope, name in zip(fields[0::2], fields[1::2]):
        if not scope:
            return REFUSAL
        if scope in _SCOPES_THAT_COUNT and not _allowed(name):
            return REFUSAL
    return ""
