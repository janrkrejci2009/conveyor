"""Merge queue: merge an approved pull request with no LLM, after a reviewer completes a card.

The `kanban_task_completed` hook only writes a small file into a queue directory, because the
hook runs on the caller's thread with no timeout and no retry.
"""

from __future__ import annotations

import contextvars
import fcntl
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Protocol, Sequence

from . import checkout, doctor, guard, mirror, modes, safegit

PLUGIN = doctor.PLUGIN
METHODS = ("squash", "merge", "rebase")
DEFAULT_METHOD = "squash"
DEFAULT_MAX_ATTEMPTS = 5
ERROR_LIMIT = 2000
PENDING, DONE, FAILED = "pending", "done", "failed"
STATES = (PENDING, DONE, FAILED)
LOCK_NAME = ".lock"
HEAD_CHANGED = "head branch was modified"
LEAK_EXIT_CODE = 2
BASE_BRANCH = "main"
ACTIONS_APP_ID = 15368  # the GitHub App that runs GitHub Actions
DEFAULT_CI_WAIT_MINUTES = 60
VIEW_FIELDS = "state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository"
CHAIN_PROOF = "conveyor_chain"
REQUIRED = "conveyor_required"
REVIEW_REQUESTED = "review_requested"
CHANGES_REQUESTED = "changes_requested"
RELAY_PREFIX = "conveyor: approved by"

# Entry files and the card notice carry only these fixed texts, never the command's stderr or a received value.
REASONS = {
    "card-mismatch": "the card Kanban showed is not the queued card",
    "not-done": "the card is not done",
    "no-completed-run": "the card has no completed run",
    "run-mismatch": "the queued run is not the last completed run of the card",
    "no-worker-evidence": "the last completed run was not executed by a dispatched worker",
    "not-reviewer": "the profile that completed the card does not have review as its one role",
    "not-approved": "the last completion is not an approval",
    "approved-sha-missing": "the approval has no approved_head_sha",
    "approved-sha-malformed": "the approved_head_sha of the approval is not a 40-character hex string",
    "no-handoff": "no implementer handoff carries conveyor_required",
    "handoff-after-approval": "the implementer's handoff came after the approval",
    "chain-incomplete": ("the approvals do not show every reviewer of the required chain approving the handed-off "
                         "commit in order"),
    "head-sha-malformed": "the head_sha of the implementer's handoff is not a 40-character hex string",
    "sha-mismatch": "the approved commit differs from the handed-off commit",
    "no-pr": "the implementer's handoff has no pull request in metadata.pr",
    "bad-pr-url": "the pull request of the implementer's handoff is not a GitHub pull request URL",
    "repo-not-allowed": "the repository of the pull request is not in merge_repos",
    "plan-review": "the card has no valid plan review",
    "gh-failed": "gh pr merge failed",
    "gh-timeout": "gh pr merge timed out",
    "view-failed": "gh pr view failed after the merge call",
    "not-merged": "not merged directly",
    "show-failed": "hermes kanban show failed",
    "head-changed": "the pull request head changed after approval",
    "secret-found": "the secret scan found a secret in the pull request diff",
    "scan-failed": "the secret scan could not run",
    "unreadable-entry": "unreadable queue file",
    "ci-not-configured": "no required checks are listed for this repository in merge_required_checks",
    "ci-not-enforced": "the protection of main on GitHub does not require the listed checks from everyone",
    "ci-failed": "required checks failed",
    "ci-timeout": "the required checks did not finish within merge_ci_wait_minutes",
    "ci-query-failed": "a GitHub read of the pull request, the protection or the checks failed",
    "wrong-base": "the pull request does not target main",
    "pr-closed": "the pull request was closed without a merge",
    "tests-changed": "the Architect's tests differ at the approved head from the tests commit and from main on GitHub",
    "main-read-failed": "the read of main on GitHub failed or came back in a shape conveyor does not know",
    "mirror-failed": "the queue's mirror could not be trusted or could not fetch the commit of main or of the approved head",
    "toca-github": "The pull request changes the workflows folder of GitHub; a human decides.",
    "workflow-diferente": "The workflows folder of the pull request is not the one of main; a human decides.",
    "leitura-falhou": ("The guard could not read the commits of the pull request in the mirror or the runs of GitHub "
                       "Actions, or the answer cannot be trusted."),
    "check-sem-run-do-workflow": ("A required check is not a job of a successful pull_request run of the workflow of "
                                  "main at the approved commit; a human decides."),
    "commit-pula-ci": "The message of the approved commit asks GitHub to skip the checks; a human decides.",
    "toca-superficie": "The pull request changes the frozen test setup after the Architect's tests commit; a human decides.",
    "toca-verificador": "The pull request changes the criteria verifier script; a human decides.",
    "base-moved": "A main andou depois da prova deste card; traga a main com git merge e repita as provas.",
    "acceptance-diverge": "O ACCEPTANCE do card tem outra contagem de critérios do que o handoff provou.",
    "acceptance-ilegivel": "O ACCEPTANCE do card não pôde ser lido com segurança.",
    "criterio-alterado": "O ACCEPTANCE do card não é o do critério registrado; um humano decide.",
    "tests-reapontado": "O campo TESTS do card não nomeia o commit do critério registrado; um humano decide.",
    "lock-ausente": "O card não tem critério registrado; registre o critério antes do merge.",
    "lock-ilegivel": "O critério registrado do card não pôde ser lido com segurança; um humano decide.",
    "lock-de-outro-card": "O critério registrado achado não é o deste card; um humano decide.",
}
CHAIN_INCOMPLETE = ("conveyor_chain does not show every reviewer of the chain the implementer's handoff requires "
                    "approving the handed-off head in order, the last one being the completing profile")


def relay_reason(reviewer: str, sha: str, following: str) -> str:
    """The reason of the return that records `reviewer`'s approval of `sha`, which is not the last one."""
    return f"{RELAY_PREFIX} {reviewer} at {sha}; the implementer hands the card to {following}"

_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
PR_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([0-9]+)$")
_GITHUB_SHA = re.compile(r"[0-9a-f]{40}")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})")


@dataclass(frozen=True)
class MergeSettings:
    enabled: bool = False
    repos: tuple[str, ...] = ()
    method: str = DEFAULT_METHOD
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    secret_scan: bool = True
    delete_branch: bool = True
    required_checks: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    ci_wait_minutes: int = DEFAULT_CI_WAIT_MINUTES
    unprotected_repos: tuple[str, ...] = ()
    v31: Any = None


@dataclass(frozen=True)
class Run:
    profile: str
    outcome: str
    metadata: Mapping[str, Any]
    id: Any = None
    summary: str = ""


@dataclass(frozen=True)
class Event:
    kind: str
    run_id: Any = None


@dataclass(frozen=True)
class Card:
    runs: tuple[Run, ...]
    task_id: str = ""
    status: str = ""
    events: tuple[Event, ...] = ()
    workspace: str = ""
    body: str = ""
    raw_body: str = ""  # the body as the card holds it, not stripped; the ACCEPTANCE v2 count reads it


@dataclass(frozen=True)
class Required:
    """The chain and commit that the implementer's handoff run pinned. `chain` is empty when the stored value is malformed."""
    index: int
    chain: tuple[str, ...]
    head_sha: str
    pr: str

    @property
    def valid(self) -> bool:
        return bool(self.chain) and all(self.chain) and bool(self.head_sha)


@dataclass(frozen=True)
class Decision:
    outcome: str
    reason: str
    url: str = ""
    sha: str = ""
    code: str = ""


class Busy(Exception):
    """Another runner holds the queue lock."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class Entry:
    board: str
    task_id: str
    run_id: Any = None
    profile_name: str = ""
    enqueued_at: str = ""
    attempts: int = 0
    last_error: str = ""
    last_exit_code: Optional[int] = None
    ci_waiting_since: str = ""


@dataclass(frozen=True)
class Outcome:
    board: str
    task_id: str
    decision: str
    action: str
    detail: str
    attempts: int = 0
    stderr: str = ""

    @property
    def bad(self) -> bool:
        return self.action in ("rejected", "failed")


class Runner(Protocol):
    """Runs one command. `stdin` is passed only to the secret scanner."""

    def __call__(self, argv: Sequence[str], stdin: Optional[str] = None) -> CommandResult: ...


@dataclass(frozen=True)
class View:
    """What `gh pr view` said. `status` is `merged`, `not-merged`, or `view-failed`; `state` is GitHub's own word."""
    status: str
    commit: str = ""
    stderr: str = ""
    head: str = ""
    base: str = ""
    same_repo: bool = False
    head_sha: str = ""
    state: str = ""
    returncode: Optional[int] = None


Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# The environment the merge proof adds to each of its git children. It rides in a context variable, so it
# reaches the git commands that `run_command` starts on the proof's own thread and context, and never
# `os.environ`: the merge queue runs on a thread of the dispatcher, which starts processes of its own.
# Replacement objects off, and the grafts file moved to a path no one can create (a file under
# `/dev/null`), so neither `refs/replace` nor `info/grafts` of the shared repository rewrites main.
PROOF_GIT_ENV: Mapping[str, str] = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": "/dev/null/conveyor-no-grafts"}
_proof_env: contextvars.ContextVar[Optional[Mapping[str, str]]] = contextvars.ContextVar("conveyor_proof_env",
                                                                                         default=None)


def _child_env(argv: Sequence[str]) -> Optional[dict[str, str]]:
    """The environment of one child: this process's plus the proof's, for a git child of the proof; else None."""
    extra = _proof_env.get()
    if not extra or not argv or argv[0] != "git":
        return None
    return {**os.environ, **extra}


def run_command(argv: Sequence[str], stdin: Optional[str] = None) -> CommandResult:
    options: dict[str, Any] = {}
    env = _child_env(argv)
    if env is not None:
        options["env"] = env
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=600, check=False, input=stdin,
                              **options)
    except FileNotFoundError:
        return CommandResult(127, "", f"command not found: {argv[0]}")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timed out: {argv[0]}")
    return CommandResult(done.returncode, done.stdout, done.stderr)


def _bool(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes", "on", "1"))


def _flag(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes", "on", "1"):
        return True
    if isinstance(value, str) and value.strip().lower() in ("false", "no", "off", "0"):
        return False
    return default


def _required_checks(value: Any) -> dict[str, tuple[str, ...]]:
    """`owner/repo` (lower case) to its required check names. A repo with no usable name has no entry."""
    result: dict[str, tuple[str, ...]] = {}
    if not isinstance(value, dict):
        return result
    for repo, names in value.items():
        if not isinstance(repo, str) or not repo.strip() or not isinstance(names, (list, tuple)):
            continue
        kept = tuple(dict.fromkeys(name.strip() for name in names if isinstance(name, str) and name.strip()))
        if kept:
            result[repo.strip().lower()] = kept
    return result


def _unprotected_repos(value: Any) -> tuple[str, ...]:
    """The owner/repo names, trimmed and in lower case. Anything but a string or a list grants nothing."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return ()
    names = (item.strip().lower() for item in value if isinstance(item, str))
    return tuple(name for name in names if _REPO.match(name))


def settings_from(get: Callable[..., Any]) -> MergeSettings:
    """`get(key, default=...)` is `ctx.get_config` or any lookalike."""
    repos = get("merge_repos", default=[])
    if isinstance(repos, str):
        repos = [repos]
    if not isinstance(repos, (list, tuple)):
        repos = []
    method = get("merge_method", default=DEFAULT_METHOD)
    method = method.strip().lower() if isinstance(method, str) else ""
    attempts = get("merge_max_attempts", default=DEFAULT_MAX_ATTEMPTS)
    if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 1:
        attempts = DEFAULT_MAX_ATTEMPTS
    wait = get("merge_ci_wait_minutes", default=DEFAULT_CI_WAIT_MINUTES)
    if isinstance(wait, bool) or not isinstance(wait, int) or wait < 1:
        wait = DEFAULT_CI_WAIT_MINUTES
    return MergeSettings(
        enabled=_bool(get("merge_enabled", default=False)),
        repos=tuple(item.strip() for item in repos if isinstance(item, str) and item.strip()),
        method=method if method in METHODS else DEFAULT_METHOD,
        max_attempts=attempts,
        secret_scan=_flag(get("merge_secret_scan", default=True), True),
        delete_branch=_flag(get("merge_delete_branch", default=True), True),
        required_checks=_required_checks(get("merge_required_checks", default={})),
        ci_wait_minutes=wait,
        unprotected_repos=_unprotected_repos(get("merge_unprotected_repos", default=[])),
        v31=get("v31", default=None),
    )


def settings_from_config(config: Any) -> MergeSettings:
    section: Any = config
    for key in ("plugins", "entries", PLUGIN, "settings"):
        section = section.get(key) if isinstance(section, dict) else None
    values = section if isinstance(section, dict) else {}
    return settings_from(lambda key, default=None: values.get(key, default))


def load_settings(env: Optional[Mapping[str, str]] = None) -> MergeSettings:
    """Read the config.yaml of the profile that runs this process."""
    from ruamel.yaml import YAML

    source: Mapping[str, str] = os.environ if env is None else env
    home = Path(source.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    path = home / "config.yaml"
    if not path.is_file():
        return MergeSettings()
    return settings_from_config(YAML(typ="safe").load(path.read_text(encoding="utf-8")) or {})


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_card(text: str) -> Card:
    """Parse `hermes kanban show --json` output. Raises ValueError when no card is in it."""
    decoder = json.JSONDecoder()
    data: Any = None
    for start, char in enumerate(text):
        if char != "{":
            continue
        try:
            data, _ = decoder.raw_decode(text[start:])
            break
        except ValueError:
            continue
    if not isinstance(data, dict) or not isinstance(data.get("runs"), list):
        raise ValueError("no card with a runs list in the output")
    runs = []
    for item in data["runs"]:
        if not isinstance(item, dict):
            continue
        metadata = item.get("metadata")
        runs.append(Run(_text(item.get("profile")), _text(item.get("outcome")),
                        metadata if isinstance(metadata, dict) else {}, _int(item.get("id")), _text(item.get("summary"))))
    events = tuple(Event(_text(item.get("kind")), _int(item.get("run_id")))
                   for item in data.get("events") or [] if isinstance(item, dict))
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    return Card(tuple(runs), _text(task.get("id")), _text(task.get("status")), events, _text(task.get("workspace_path")),
                _text(task.get("body")), task.get("body") if isinstance(task.get("body"), str) else "")


def _has_worker_evidence(card: Card, run_id: Optional[int]) -> bool:
    """A run a dispatched worker executed has `claimed` and `worker_bound` events under its id.

    A run that `hermes kanban complete` synthesizes on an unclaimed card (kanban_db
    `_synthesize_ended_run`) has only `completed`, so a CLI approval in the reviewer's
    name has neither.
    """
    if run_id is None:
        return False
    kinds = {event.kind for event in card.events if event.run_id == run_id}
    return {"claimed", "worker_bound"} <= kinds


def _names(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(name.strip() if isinstance(name, str) else "" for name in value)


def _same_names(left: Sequence[str], right: Sequence[str]) -> bool:
    return len(left) == len(right) and all(a.lower() == b.lower() for a, b in zip(left, right))


def profile_roles(root: Path, profile: str) -> list[doctor.Role]:
    """The roles a profile loads, read the way doctor reads them."""
    if not profile:
        return []
    return doctor.roles_of(doctor.read_profile(root, profile))


def required_handoff(runs: Sequence[Run]) -> Optional[Required]:
    """The newest `review_requested` run whose metadata has `conveyor_required` and whose profile is not in that chain.

    conveyor writes that key into the implementer's handoff before Hermes stores it, and no
    run can rewrite an earlier one, so this is the chain the card must pass. The rule reads
    only the card, so it holds after a profile's role changes.
    """
    for index in range(len(runs) - 1, -1, -1):
        run = runs[index]
        if run.outcome != REVIEW_REQUESTED or REQUIRED not in run.metadata:
            continue
        value = run.metadata[REQUIRED]
        data = value if isinstance(value, dict) else {}
        chain = _names(data.get("chain"))
        if any(name.lower() == run.profile.lower() for name in chain):
            continue
        return Required(index, chain, _text(data.get("head_sha")), _text(run.metadata.get("pr")))
    return None


def _relayed(card: Card, required: Required, before: int) -> bool:
    """Each reviewer but the last has a dispatched run before `before` that returned the card with its relay reason."""
    for position, reviewer in enumerate(required.chain[:-1]):
        expected = relay_reason(reviewer, required.head_sha, required.chain[position + 1]).lower()
        if not any(run.outcome == CHANGES_REQUESTED and run.profile.lower() == reviewer.lower()
                   and run.summary.lower() == expected and _has_worker_evidence(card, run.id)
                   for run in card.runs[:before]):
            return False
    return True


def _chain_complete(proof: Any, required: Required, profile: str) -> bool:
    """A model can write the proof, so `decide` also checks it against the handoff and the completer's role."""
    if not isinstance(proof, dict) or not required.valid:
        return False
    return (_same_names(_names(proof.get("chain")), required.chain)
            and _same_names(_names(proof.get("approvals")), required.chain)
            and _text(proof.get("head_sha")).lower() == required.head_sha.lower()
            and required.chain[-1].lower() == profile.lower())


def decide(card: Card, settings: MergeSettings, roles: Callable[[str], Sequence[doctor.Role]], *,
           task_id: str = "", run_id: Any = None,
           plan_review: Optional[Callable[[Card], str]] = None) -> Decision:
    """Pure decision. `roles(profile)` returns the roles a profile loads.
    `plan_review(card)` returns why the card has no valid plan review, or "" when it has one.

    The pull request, the head and the chain come from the implementer's handoff run, never
    from the completion. Reasons name a field and never carry the rejected value, except a
    pull request URL that matched the GitHub pattern and a 40-character hex sha.
    """
    def reject(code: str, reason: str) -> Decision:
        return Decision("reject", reason, code=code)

    if card.task_id != task_id:
        return reject("card-mismatch", "task.id differs from the queued task id")
    if not any(_text(run.metadata.get("pr")) for run in card.runs) and required_handoff(card.runs) is None:
        return Decision("skip", "the card has no pull request")
    if card.status != "done":
        return reject("not-done", "task.status is not `done`")
    completed = [index for index, run in enumerate(card.runs) if run.outcome == "completed"]
    if not completed:
        return reject("no-completed-run", "the card has no completed run")
    approval_index = completed[-1]
    last = card.runs[approval_index]
    if run_id is not None and (last.id is None or str(last.id) != str(run_id)):
        return reject("run-mismatch", "run_id differs from the id of the last completed run")
    if not _has_worker_evidence(card, last.id):
        return reject("no-worker-evidence", "the last completed run has no claimed and worker_bound events")
    if list(roles(last.profile)) != [doctor.Role.REVIEW]:
        return reject("not-reviewer", "the profile that completed the card does not have review as its one role")
    if _text(last.metadata.get("review_outcome")) != "approved":
        return reject("not-approved", "review_outcome is not `approved`")
    approved = _text(last.metadata.get("approved_head_sha"))
    if not approved:
        return reject("approved-sha-missing", "approved_head_sha is missing")
    if not _SHA.match(approved):
        return reject("approved-sha-malformed", "approved_head_sha is not a 40-character hex string")
    required = required_handoff(card.runs)
    if required is None:
        return reject("no-handoff", "no review request by a profile outside its own chain carries conveyor_required")
    if required.index > approval_index:
        return reject("handoff-after-approval", "the implementer's handoff came after the approval")
    if not required.valid:
        return reject("chain-incomplete", CHAIN_INCOMPLETE)
    url, head = required.pr, required.head_sha
    if not _SHA.match(head):
        return reject("head-sha-malformed", "head_sha is not a 40-character hex string")
    if head.lower() != approved.lower():
        return reject("sha-mismatch", f"approved_head_sha {approved} differs from the handed-off head_sha {head}")
    if not _chain_complete(last.metadata.get(CHAIN_PROOF), required, last.profile) \
            or not _relayed(card, required, approval_index):
        return reject("chain-incomplete", CHAIN_INCOMPLETE)
    if not url:
        return reject("no-pr", REASONS["no-pr"])
    found = PR_URL.match(url)
    if not found:
        return reject("bad-pr-url", "pr is not a https://github.com/<owner>/<repo>/pull/<number> URL")
    repo = f"{found.group(1)}/{found.group(2)}"
    if repo.lower() not in {item.lower() for item in settings.repos}:
        return reject("repo-not-allowed", f"{repo} is not in merge_repos")
    if plan_review is not None:
        try:
            why = plan_review(card)
        except Exception as error:
            why = f"conveyor: plan review: could not check the plan review ({type(error).__name__})."
        if why:
            return reject("plan-review", why)
    return Decision("merge", f"approved at {approved}", url=url, sha=approved)


def gh_command(decision: Decision, method: str) -> list[str]:
    return ["gh", "pr", "merge", decision.url, f"--{method}", "--match-head-commit", decision.sha]


def queue_dir(root: Path) -> Path:
    return root / "plugin-data" / PLUGIN / "merge-queue"


def _stamp(clock: Clock) -> str:
    return clock().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_atomic(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _publish(path: Path, data: Mapping[str, Any]) -> bool:
    """Write `data` to `path` atomically. Returns False and writes nothing when `path` exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
        try:
            os.link(temp, path)
        except FileExistsError:
            return False
        return True
    finally:
        Path(temp).unlink(missing_ok=True)


def enqueue(root: Path, *, board: Any, task_id: Any, run_id: Any = None, profile_name: Any = "",
            clock: Clock = _utc_now) -> Optional[Path]:
    """Queue one completion. Returns the file written, or None when the names are unusable or the
    same completion is already pending, done, or failed."""
    board_name = _text(board) or "default"
    task = _text(task_id)
    if not _NAME.match(board_name) or not _NAME.match(task):
        return None
    name = f"{board_name}--{task}"
    if run_id is not None:
        run = str(run_id)
        if not _NAME.match(run):
            return None
        name = f"{name}--{run}"
    base = queue_dir(root)
    if any((base / state / f"{name}.json").exists() for state in STATES):
        return None
    path = base / PENDING / f"{name}.json"
    written = _publish(path, {
        "board": board_name,
        "task_id": task,
        "run_id": run_id,
        "profile_name": _text(profile_name),
        "enqueued_at": _stamp(clock),
        "attempts": 0,
    })
    return path if written else None


def has_pending(root: Path) -> bool:
    pending = queue_dir(root) / PENDING
    return pending.is_dir() and any(pending.glob("*.json"))


def read_entry(path: Path) -> Entry:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("queue file is not an object")
    board, task = _text(data.get("board")), _text(data.get("task_id"))
    if not _NAME.match(board) or not _NAME.match(task):
        raise ValueError("queue file has no board or task_id")
    attempts = _int(data.get("attempts"))
    error = _text(data.get("last_error"))
    return Entry(
        board=board, task_id=task, run_id=data.get("run_id"),
        profile_name=_text(data.get("profile_name")), enqueued_at=_text(data.get("enqueued_at")),
        attempts=attempts if attempts is not None else 0,
        last_error=error if error in REASONS else "",
        last_exit_code=_int(data.get("last_exit_code")),
        ci_waiting_since=_text(data.get("ci_waiting_since")),
    )


def _entry_data(entry: Entry) -> dict[str, Any]:
    data: dict[str, Any] = {
        "board": entry.board, "task_id": entry.task_id, "run_id": entry.run_id,
        "profile_name": entry.profile_name, "enqueued_at": entry.enqueued_at, "attempts": entry.attempts,
    }
    if entry.last_error:
        data["last_error"] = entry.last_error
    if entry.last_exit_code is not None:
        data["last_exit_code"] = entry.last_exit_code
    if entry.ci_waiting_since:
        data["ci_waiting_since"] = entry.ci_waiting_since
    return data


def clean_error(text: str) -> str:
    """For the operator's terminal only: the last ERROR_LIMIT characters, GitHub tokens removed."""
    return _SECRET.sub("[redacted]", text.strip())[-ERROR_LIMIT:]


@contextmanager
def _exclusive(base: Path) -> Iterator[None]:
    """Hold an exclusive non-blocking flock on `<queue>/.lock`. Raises Busy when another runner has it."""
    base.mkdir(parents=True, exist_ok=True)
    with open(base / LOCK_NAME, "a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Busy() from None
        yield


def _kanban_show(runner: Runner, entry: Entry) -> Card:
    result = runner(["hermes", "kanban", "--board", entry.board, "show", entry.task_id, "--json"])
    if result.returncode != 0:
        raise _ShowFailed(result.stderr)
    try:
        return parse_card(result.stdout)
    except ValueError:
        raise _ShowFailed("") from None


def _plan_review_for(card: Card, root: Path, runner: Runner, entry: Entry) -> Optional[Callable[[Card], str]]:
    """The plan-review check of a card whose implementer opted in, or None when it did not.

    The implementer is the profile of the handoff run. A profile whose config cannot be read is
    treated as opted in, because the card cannot show that it is not.
    """
    from . import plan_review  # imported here: plan_review needs kanban, which needs this module

    required = required_handoff(card.runs)
    if required is None:
        return None
    profile = card.runs[required.index].profile
    try:
        facts = doctor.read_profile(root, profile)
    except Exception as error:
        message = f"conveyor: plan review: could not read the config of profile {profile} ({type(error).__name__})."
        return lambda found: message
    if not facts.config_found or not facts.plan_review_set:
        return None

    def show(task: str) -> Optional[str]:
        shown = runner(["hermes", "kanban", "--board", entry.board, "show", task, "--json"])
        return shown.stdout if shown.returncode == 0 else None

    return lambda found: plan_review.refusal(found.body, task_id=entry.task_id, board=entry.board, show=show,
                                             directory=plan_review.receipts_dir(root), settings=facts.plan_review,
                                             families=facts.families)


class _ShowFailed(Exception):
    def __init__(self, stderr: str) -> None:
        super().__init__("show-failed")
        self.stderr = stderr


def _view(runner: Runner, url: str) -> View:
    result = runner(["gh", "pr", "view", url, "--json", VIEW_FIELDS])
    if result.returncode != 0:
        return View("view-failed", stderr=result.stderr, returncode=result.returncode)
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return View("view-failed")
    if not isinstance(data, dict):
        return View("view-failed")
    commit = data.get("mergeCommit")
    oid = _text(commit.get("oid")) if isinstance(commit, dict) else ""
    merged = data.get("state") == "MERGED"
    return View("merged" if merged else "not-merged", oid if merged and _SHA.match(oid) else "",
                head=_text(data.get("headRefName")), base=_text(data.get("baseRefName")),
                same_repo=data.get("isCrossRepository") is False, head_sha=_text(data.get("headRefOid")),
                state=_text(data.get("state")))


def _scan(runner: Runner, url: str) -> tuple[str, Optional[int], str]:
    """Returns (`clean`, `leak` or `scan-failed`; exit code; text for the terminal).

    `--exit-code 2` tells a leak from a gitleaks error, which exits 1.
    """
    diff = runner(["gh", "pr", "diff", url, "--patch"])
    if diff.returncode != 0:
        return "scan-failed", diff.returncode, diff.stderr
    scan = runner(["gitleaks", "stdin", "--no-banner", "--redact", "--exit-code", str(LEAK_EXIT_CODE)], stdin=diff.stdout)
    text = scan.stdout + scan.stderr
    if scan.returncode == 0:
        return "clean", None, ""
    if scan.returncode == LEAK_EXIT_CODE:
        return "leak", scan.returncode, text
    return "scan-failed", scan.returncode, text


class _ReadFailed(Exception):
    """A GitHub read failed or came back in a shape conveyor does not know. Carries the exit code only."""

    def __init__(self, exit_code: Optional[int] = None) -> None:
        super().__init__("ci-query-failed")
        self.exit_code = exit_code


_REPO = re.compile(r"^(?!\.{1,2}/)[A-Za-z0-9_.-]+/(?!\.{1,2}$)[A-Za-z0-9_.-]+$")


def _is_actions(app_id: Any) -> bool:
    return isinstance(app_id, int) and not isinstance(app_id, bool) and app_id == ACTIONS_APP_ID


def _gh_json(result: CommandResult) -> Any:
    if result.returncode != 0:
        raise _ReadFailed(result.returncode)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise _ReadFailed() from None


def _enforced(branch: Any, rules: Any, names: Sequence[str]) -> bool:
    """True when GitHub would hold every listed check on the base branch for everyone, administrators included."""
    if not isinstance(branch, dict) or branch.get("protected") is not True:
        return False
    protection = branch.get("protection")
    required = protection.get("required_status_checks") if isinstance(protection, dict) else None
    if not isinstance(required, dict) or required.get("enforcement_level") != "everyone":
        return False
    checks = required.get("checks")
    if not isinstance(checks, list):
        return False
    for name in names:
        pinned = [item for item in checks if isinstance(item, dict) and item.get("context") == name]
        if not pinned or not all(_is_actions(item.get("app_id")) for item in pinned):
            return False
    return not any(rule.get("type") == "merge_queue" for rule in rules)


def _read_policy(runner: Runner, repo: str, names: Sequence[str]) -> str:
    """`ok` or `ci-not-enforced`. Always runs both reads. Raises _ReadFailed."""
    branch = runner(["gh", "api", f"repos/{repo}/branches/{BASE_BRANCH}"])
    rules = runner(["gh", "api", f"repos/{repo}/rules/branches/{BASE_BRANCH}"])
    branch_data, rules_data = _gh_json(branch), _gh_json(rules)
    if not isinstance(branch_data, dict) or not isinstance(rules_data, list) \
            or not all(isinstance(rule, dict) for rule in rules_data):
        raise _ReadFailed()
    return "ok" if _enforced(branch_data, rules_data, names) else "ci-not-enforced"


def _read_listed_policy(runner: Runner, repo: str, names: Sequence[str]) -> str:
    """For a repository in merge_unprotected_repos: `unprotected`, `ok` or `ci-not-enforced`. Raises _ReadFailed.

    Reads the branch once. Only a literal `protected: false` lets the pass go on without the rules; a failed
    or odd read never counts as an unprotected branch. A protected branch needs the full policy.
    """
    branch_data = _gh_json(runner(["gh", "api", f"repos/{repo}/branches/{BASE_BRANCH}"]))
    if not isinstance(branch_data, dict) or not isinstance(branch_data.get("protected"), bool):
        raise _ReadFailed()
    if branch_data["protected"] is False:
        return "unprotected"
    rules_data = _gh_json(runner(["gh", "api", f"repos/{repo}/rules/branches/{BASE_BRANCH}"]))
    if not isinstance(rules_data, list) or not all(isinstance(rule, dict) for rule in rules_data):
        raise _ReadFailed()
    return "ok" if _enforced(branch_data, rules_data, names) else "ci-not-enforced"


def _read_ci(runner: Runner, repo: str, sha: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The check runs and the commit statuses of `sha`. Always runs both reads. Raises _ReadFailed."""
    runs_result = runner(["gh", "api", "--paginate", "--slurp", f"repos/{repo}/commits/{sha}/check-runs?per_page=100"])
    status_result = runner(["gh", "api", f"repos/{repo}/commits/{sha}/status"])
    pages, combined = _gh_json(runs_result), _gh_json(status_result)
    if not isinstance(pages, list) or not isinstance(combined, dict):
        raise _ReadFailed()
    runs: list[dict[str, Any]] = []
    for page in pages:
        found = page.get("check_runs") if isinstance(page, dict) else None
        if not isinstance(found, list) or not all(isinstance(item, dict) for item in found):
            raise _ReadFailed()
        runs.extend(found)
    statuses = combined.get("statuses")
    if not isinstance(statuses, list) or not all(isinstance(item, dict) for item in statuses):
        raise _ReadFailed()
    return runs, statuses


def ci_verdict(runs: Sequence[Mapping[str, Any]], statuses: Sequence[Mapping[str, Any]], sha: str,
               names: Sequence[str]) -> tuple[str, tuple[str, ...]]:
    """`pass`, `pending` or `fail`, and the failed names in the order of `names`. Raises _ReadFailed on a malformed run.

    Only a check run of GitHub Actions on exactly `sha` counts. Within one check suite the run with the
    highest id replaces the earlier ones (a rerun), and every suite of a name has to pass.
    """
    latest = _latest_checks(runs, sha, names)
    red: set[str] = set()
    waiting: set[str] = set()
    for name in names:
        current = [run for (run_name, _), run in latest.items() if run_name == name]
        if not current:
            waiting.add(name)
        for run in current:
            if run.get("status") != "completed":
                waiting.add(name)
            elif run.get("conclusion") != "success":
                red.add(name)
    for item in statuses:
        context, state = item.get("context"), item.get("state")
        if not isinstance(context, str) or context not in names or state == "success":
            continue
        (red if state in ("failure", "error") else waiting).add(context)
    failed = tuple(name for name in names if name in red)
    if failed:
        return "fail", failed
    return ("pending" if waiting else "pass"), ()


def _latest_checks(runs: Sequence[Mapping[str, Any]], sha: str,
                   names: Sequence[str]) -> dict[tuple[str, Any], Mapping[str, Any]]:
    """The check runs `ci_verdict` reads: (name, suite id) -> the run with the highest id. Raises _ReadFailed."""
    latest: dict[tuple[str, Any], Mapping[str, Any]] = {}
    for run in runs:
        name = run.get("name")
        app = run.get("app")
        head = run.get("head_sha")
        if not isinstance(name, str) or name not in names or not _is_actions(app.get("id") if isinstance(app, dict) else None):
            continue
        if not isinstance(head, str) or head.lower() != sha.lower():
            continue
        run_id = _int(run.get("id"))
        suite = run.get("check_suite")
        suite_id = _int(suite.get("id")) if isinstance(suite, dict) else None
        if run_id is None:
            raise _ReadFailed()
        key = (name, suite_id)
        if key not in latest or run_id > latest[key]["id"]:
            latest[key] = run
    return latest


# The piece `merge_check_run` of `v31`: every check the verdict accepted has to be a job of a pull_request run of
# the workflow of main at the approved head. Its answer is "" (go on), a refusal code, or a retry code with an exit code.
CHECK_RUN_PIECE = "merge_check_run"
NO_RUN, SKIPS_CI, UNREADABLE = "check-sem-run-do-workflow", "commit-pula-ci", "leitura-falhou"
WORKFLOW_DIFFERS = "workflow-diferente"
WORKFLOWS = ".github/workflows/"
_SKIP_MARKER = re.compile(r"\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\]|skip-checks:\s*true", re.IGNORECASE)
_HTTP_404 = re.compile(r"\bHTTP 404\b")
_BLOB = re.compile(r"([0-9a-f]{40}) blob [0-9]+")


class _CheckRunStop(Exception):
    """The answer of the piece before its end: a refusal code, or a retry code with the exit code."""

    def __init__(self, code: str, exit_code: Optional[int] = None, retry: bool = False) -> None:
        super().__init__(code)
        self.code, self.exit_code, self.retry = code, exit_code, retry


def _actions_pages(runner: Runner, path: str, key: str) -> list[dict[str, Any]]:
    """The items of a `gh api --paginate --slurp` read whose pages hold the list `key`.

    404 is `check-sem-run-do-workflow`; any other failed call is the retry `ci-query-failed` (5xx, 429, timeout);
    an answer that is not a non-empty list of pages of objects is `leitura-falhou`.
    """
    result = runner(["gh", "api", "--paginate", "--slurp", path])
    if result.returncode != 0:
        if _HTTP_404.search(result.stderr or ""):
            raise _CheckRunStop(NO_RUN)
        raise _CheckRunStop("ci-query-failed", result.returncode, retry=True)
    try:
        pages = json.loads(result.stdout)
    except ValueError:
        raise _CheckRunStop(UNREADABLE) from None
    if not isinstance(pages, list) or not pages:
        raise _CheckRunStop(UNREADABLE)
    items: list[dict[str, Any]] = []
    for page in pages:
        found = page.get(key) if isinstance(page, dict) else None
        if not isinstance(found, list) or not all(isinstance(item, dict) for item in found):
            raise _CheckRunStop(UNREADABLE)
        items.extend(found)
    return items


def _mirror_text(place: Path, *args: str, stdin: Optional[str] = None) -> str:
    done = safegit.run(["git", f"--git-dir={place}", *args], env=safegit.env("none"), stdin=stdin, text=False)
    if done.returncode != 0 or not isinstance(done.stdout, (bytes, str)):
        raise _CheckRunStop(UNREADABLE)
    return done.stdout if isinstance(done.stdout, str) else done.stdout.decode("utf-8", "surrogateescape")


def _skips_ci(place: Path, head: str) -> bool:
    """The message of the approved commit (only that commit) holds a skip marker, in any case."""
    raw = _mirror_text(place, "cat-file", "commit", head)
    if "\n\n" not in raw:
        raise _CheckRunStop(UNREADABLE)
    return bool(_SKIP_MARKER.search(raw.split("\n\n", 1)[1]))


def _clean_path(path: str) -> bool:
    parts = path.split("/")
    return (path.startswith(WORKFLOWS) and all(part not in ("", ".", "..") for part in parts)
            and all(char.isprintable() for char in path))


def _same_workflows(place: Path, head: str, main: str, paths: Sequence[str]) -> bool:
    """Each path is a workflow file that the tip of main holds with the blob the head holds."""
    if not all(_clean_path(path) for path in paths):
        return False
    queries = [f"{sha}:{path}" for path in paths for sha in (main, head)]
    answers = _mirror_text(place, "cat-file", "--batch-check", stdin="\n".join(queries) + "\n")
    if not answers.endswith("\n"):
        raise _CheckRunStop(UNREADABLE)
    lines = answers[:-1].split("\n")
    if len(lines) != len(queries):
        raise _CheckRunStop(UNREADABLE)
    blobs: list[Optional[str]] = []
    for query, line in zip(queries, lines):
        found = _BLOB.fullmatch(line)
        if found:
            blobs.append(found.group(1))
        elif line == f"{query} missing" or re.fullmatch(r"[0-9a-f]{40} [a-z]+ [0-9]+", line):
            blobs.append(None)  # absent, or not a file
        else:
            raise _CheckRunStop(UNREADABLE)
    return all(blobs[n] is not None and blobs[n] == blobs[n + 1] for n in range(0, len(blobs), 2))


def _check_run_answer(runner: Runner, root: Path, repo: str, head: str, names: Sequence[str],
                      checks: Sequence[Mapping[str, Any]]) -> str:
    """"" when every name has an accepted check that is a job of an accepted run; else raises _CheckRunStop."""
    owner, name = repo.split("/", 1)
    with _proof_git_env():
        main = _github_main(runner, owner, name)
        if main is None:
            raise _CheckRunStop("main-read-failed", retry=True)
        synced = _sync_mirror(root, owner, name, main, head)
        if synced.place is None:
            raise _CheckRunStop(synced.error, synced.exit_code, retry=True)
        if _skips_ci(synced.place, head):
            return SKIPS_CI
        runs = _actions_pages(runner, f"repos/{repo}/actions/runs?head_sha={head}&per_page=100", "workflow_runs")
        candidates = [run for run in runs if run.get("event") == "pull_request" and run.get("status") == "completed"
                      and run.get("conclusion") == "success" and isinstance(run.get("head_sha"), str)
                      and run["head_sha"].lower() == head]
        if not candidates:
            return NO_RUN
        if not all(_int(run.get("id")) is not None and isinstance(run.get("path"), str) for run in candidates):
            raise _CheckRunStop(UNREADABLE)
        if not _same_workflows(synced.place, head, main, sorted({run["path"] for run in candidates})):
            return WORKFLOW_DIFFERS
    jobs: set[int] = set()
    for run_id in dict.fromkeys(run["id"] for run in candidates):
        for job in _actions_pages(runner, f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", "jobs"):
            job_id = _int(job.get("id"))
            if job_id is None:
                raise _CheckRunStop(UNREADABLE)
            jobs.add(job_id)
    latest = _latest_checks(checks, head, names)
    for check_name in names:
        if not any(_int(run.get("id")) in jobs for (run_name, _), run in latest.items() if run_name == check_name):
            return NO_RUN
    return ""


def _check_run_step(runner: Runner, root: Path, settings: MergeSettings, repo: str, view: View, head: str,
                    names: Sequence[str], checks: Sequence[Mapping[str, Any]],
                    task_id: str) -> Optional[tuple[str, Optional[int], bool]]:
    """The piece `merge_check_run`: None to go on, else (code, exit code, retry).

    Off, a repository not in merge_unprotected_repos and a fork read nothing. Shadow writes one line for the refusal
    that would have happened (`leitura-falhou` for any failed read) and never refuses or retries.
    """
    mode = modes.modo(settings.v31, CHECK_RUN_PIECE)
    if mode == modes.OFF or repo.lower() not in settings.unprotected_repos or not view.same_repo:
        return None
    head = head.lower()
    try:
        code = _check_run_answer(runner, root, repo, head, names, checks)
        stop: Optional[tuple[str, Optional[int], bool]] = (code, None, False) if code else None
    except _CheckRunStop as error:
        stop = (error.code, error.exit_code, error.retry)
    except _ReadFailed:
        stop = (UNREADABLE, None, False)
    if stop is None or mode != modes.SHADOW:
        return stop
    code, _, retried = stop
    modes.registrar(root, settings.v31, CHECK_RUN_PIECE, task_id, UNREADABLE if retried else code, head)
    return None


def ci_probe(repo: str, sha: str, names: Sequence[str], runner: Runner = run_command) -> dict[str, str]:
    """Read-only: the four `gh api` GET reads of the real pass, and what conveyor would conclude from them."""
    if not _REPO.match(repo) or not _SHA.match(sha) or not names or not all(isinstance(n, str) and n for n in names):
        raise ValueError("ci_probe needs owner/repo, a 40-character sha and at least one check name")
    try:
        policy = _read_policy(runner, repo, names)
    except _ReadFailed:
        policy = "ci-query-failed"
    try:
        runs, statuses = _read_ci(runner, repo, sha)
        verdict = ci_verdict(runs, statuses, sha, names)[0]
    except _ReadFailed:
        verdict = "ci-query-failed"
    return {"policy": policy, "ci": verdict}


def _parse_stamp(text: str) -> Optional[datetime]:
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _delete_branch(runner: Runner, url: str, view: View) -> bool:
    """Never raises and never changes the merge outcome."""
    found = PR_URL.match(url)
    segments = view.head.split("/")
    if not found or not view.head or not view.same_repo or view.head == view.base:
        return False
    if any(part in ("", ".", "..") for part in segments):
        return False
    ref = urllib.parse.quote(view.head, safe="/")
    result = runner(["gh", "api", "-X", "DELETE", f"repos/{found.group(1)}/{found.group(2)}/git/refs/heads/{ref}"])
    return result.returncode == 0


def _comment(runner: Runner, entry: Entry, url: str, view: View) -> bool:
    if not (view.commit and view.head and view.base):
        return False
    text = f"MERGE: {view.commit} ({view.head} -> {view.base}) {url}"
    return runner(["hermes", "kanban", "--board", entry.board, "comment", entry.task_id, text]).returncode == 0


# Codes that move a request to failed/ without a comment on the card.
NO_NOTICE_CODES = frozenset({"mirror-failed"})


def _notice(runner: Runner, entry: Entry, code: str) -> bool:
    """Comment on the card that the queue stopped, with the fixed text of `code`. Never raises."""
    text = f"merge queue stopped: {code} \u2014 {REASONS[code]}"
    try:
        return runner(["hermes", "kanban", "--board", entry.board, "comment", entry.task_id, text]).returncode == 0
    except Exception:
        return False


def _sync_checkout(runner: Runner, entry: Entry, workspace: str, url: str, base: str, root: Path) -> str:
    """Move the local checkout to the merged base. Returns the status it records; never raises."""
    try:
        found = PR_URL.match(url)
        result = checkout.sync(workspace, f"{found.group(1)}/{found.group(2)}" if found else "", base, root=root)
        if result.detail and not result.ok:
            runner(["hermes", "kanban", "--board", entry.board, "comment", entry.task_id, result.detail])
        return result.status
    except Exception:
        return "error"


@contextmanager
def _proof_git_env() -> Iterator[None]:
    """Give each git child that `run_command` starts in the block `PROOF_GIT_ENV` (no replacements, no grafts).

    `refs/replace` and `info/grafts` sit in the repository a card's worktree shares, and the implementer
    writes there, so a proof that reads GitHub's main by sha must not read it through a replacement or a
    graft. Only the children get the variables, in their own `env=`; `os.environ` stays as it is. A runner
    that does not start its git commands through `run_command` does not get them.
    """
    token = _proof_env.set(PROOF_GIT_ENV)
    try:
        yield
    finally:
        _proof_env.reset(token)


def _proof_raw(argv: Sequence[str], stdin: bytes = b"") -> Any:
    """The `raw` of the proof: `gates.run_bytes` with the minimal environment of `safegit.env("none")`.

    The command check is the gate's own (`gates._allowed`): only `merge-file --object-id -p <T> <B> <M>`
    and `hash-object --stdin` run; any other command, or one that cannot start, gives exit -1.
    """
    from . import gates

    if gates._allowed(argv) is None:
        return gates.BytesResult(-1, b"")
    try:
        done = subprocess.run(list(argv), input=stdin, capture_output=True, timeout=600, check=False,
                              env=safegit.env("none"))
    except (OSError, subprocess.SubprocessError):
        return gates.BytesResult(-1, b"")
    return gates.BytesResult(done.returncode, done.stdout)


def _github_main(runner: Runner, owner: str, name: str) -> Optional[str]:
    """The sha of `main` of the pull request's repository, read on GitHub, or None when the read is unusable."""
    result = runner(["gh", "api", f"repos/{owner}/{name}/commits/main"])
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    sha = data.get("sha") if isinstance(data, dict) else None
    return sha if isinstance(sha, str) and _GITHUB_SHA.fullmatch(sha) else None


@dataclass(frozen=True)
class _Mirror:
    """The queue's mirror after `_sync_mirror`: its path, or None with the retry code and the fetch's exit code."""
    place: Optional[Path] = None
    error: str = ""
    exit_code: Optional[int] = None


def _sync_mirror(root: Path, owner: str, name: str, main: str, head: str) -> _Mirror:
    """Fetch `main` and `head` by sha into the queue's mirror of owner/name and check that it holds both commits.

    A failure is the retry code `mirror-failed`. Runs inside `_proof_git_env()`; every git call goes through `safegit.run`.
    """
    if not (_GITHUB_SHA.fullmatch(main) and _GITHUB_SHA.fullmatch(head)):
        return _Mirror(error="mirror-failed")
    place = mirror.ensure(safegit.run, root, owner, name)
    if place is None:
        return _Mirror(error="mirror-failed")
    shas = list(dict.fromkeys([main, head]))
    fetched = mirror.fetch(safegit.run, place, owner, name, shas)
    if fetched != 0:
        return _Mirror(error="mirror-failed", exit_code=fetched)
    for sha in shas:
        held = safegit.run(["git", f"--git-dir={place}", "cat-file", "-e", f"{sha}^{{commit}}"],
                           env=safegit.env("none"))
        if held.returncode != 0:
            return _Mirror(error="mirror-failed")
    return _Mirror(place=place)


def _acceptance_check(card: Card, settings: MergeSettings, root: Path, task_id: str, sha: str) -> str:
    """The refusal code of the piece `handoff_acceptance_v2`, or \"\" to go on.

    Off reads nothing. Shadow writes one line for each refusal that would have happened and always returns \"\".
    On compares the count of the live ACCEPTANCE section with the proofs of the handoff and never lets a body it
    cannot read pass.
    """
    from . import gates  # imported here: gates needs Card from this module

    mode = modes.modo(settings.v31, gates.PIECE)
    if mode == modes.OFF:
        return ""
    shadow = mode == modes.SHADOW
    found: list[str] = []
    try:
        required = required_handoff(card.runs)
        proofs = card.runs[required.index].metadata.get("acceptance") if required else None
        proved = len(proofs) if isinstance(proofs, list) else 0
        body = card.raw_body or card.body
        if not body.strip():
            found.append("leitura-falhou" if shadow else "acceptance-ilegivel")
        else:
            try:
                items = gates.criteria_v2(body)
            except gates.secao.CriterioIlegivel:
                items = []
            if not items:
                found.append("acceptance-ilegivel")
            else:
                if proved != len(items):
                    found.append("acceptance-diverge")
                if shadow and len(gates.criteria(body)) != len(items):
                    found.append("contagem-v1-v2")
    except Exception:
        found = ["leitura-falhou" if shadow else "acceptance-ilegivel"]
    if shadow:
        for code in found:
            modes.registrar(root, settings.v31, gates.PIECE, task_id, code, sha)
        return ""
    return found[0] if found else ""


def _criterio_lock_check(card: Card, settings: MergeSettings, root: Path, task_id: str, sha: str) -> tuple[str, str]:
    """The piece `criterio_lock`: (refusal code, tests commit of the lock). Never raises.

    Off reads nothing: ("", ""). On: no lock, an unreadable lock, the lock of another card or a read error (counted as
    `lock-ilegivel`) is the refusal; with a valid lock the first of `criterio-alterado` and `tests-reapontado` that
    applies is the refusal, else the lock's `tests_commit` replaces the TESTS field of the live body. Shadow writes
    one line per code found (a read error is `leitura-falhou`), never refuses and keeps the live body: ("", "").
    """
    from . import gates, lock  # imported here: gates needs Card from this module

    mode = modes.modo(settings.v31, lock.PIECE)
    if mode == modes.OFF:
        return "", ""
    shadow = mode == modes.SHADOW
    try:
        data = lock.ler_lock(root, task_id)
    except Exception as error:
        code = error.code if isinstance(error, lock.LockError) else lock.READ_FAILED
        found = [code]
    else:
        try:
            found = lock.comparar(data, card.raw_body or card.body, gates.brief_field(card.body, "TESTS"))
        except Exception:
            found = [lock.READ_FAILED]
    if shadow:
        for code in found:
            modes.registrar(root, settings.v31, lock.PIECE, task_id, code, sha)
        return "", ""
    if found:
        return (lock.UNREADABLE if found[0] == lock.READ_FAILED else found[0]), ""
    return "", data["tests_commit"]


# The piece `merge_base_moved` of `v31`: the tip of main on GitHub has to be an ancestor of the approved head, and one
# repository gets one merge per pass (`run_queue` call).
BASE_MOVED_PIECE = "merge_base_moved"
BASE_MOVED = "base-moved"
WAIT_MERGED = "repo-merged-this-pass"


def process(path: Path, *, root: Path, settings: MergeSettings, runner: Runner, clock: Clock, dry_run: bool,
            guard_cache: Optional[dict[tuple[str, ...], str]] = None,
            merged_repos: Optional[set[str]] = None) -> Outcome:
    from . import gates  # imported here: gates needs Card from this module

    base = queue_dir(root)
    cache = guard_cache if guard_cache is not None else {}  # (repo, head, main, tests, card) -> answer, one pass

    def finish(entry: Entry, state: str, extra: Mapping[str, Any]) -> None:
        if dry_run:
            return
        _write_atomic(base / state / path.name, {**_entry_data(entry), **extra})
        path.unlink(missing_ok=True)

    try:
        entry = read_entry(path)
    except (ValueError, OSError):
        broken = Entry(board="", task_id=path.stem)
        reason = REASONS["unreadable-entry"]
        finish(broken, FAILED, {"code": "unreadable-entry", "reason": reason, "failed_at": _stamp(clock)})
        return Outcome("", path.stem, "reject", "rejected", reason)

    def write_failed(failed_entry: Entry, code: str, reason: str) -> None:
        """The one place that writes failed/ for a readable entry: it comments on the card first, except for NO_NOTICE_CODES."""
        extra: dict[str, Any] = {"code": code, "reason": reason, "failed_at": _stamp(clock)}
        if not dry_run:
            extra["commented"] = False if code in NO_NOTICE_CODES else _notice(runner, failed_entry, code)
        finish(failed_entry, FAILED, extra)

    def fail_now(code: str, reason: str, decision: str, stderr: str = "") -> Outcome:
        write_failed(entry, code, reason)
        action = "dry-run" if dry_run else "rejected"
        return Outcome(entry.board, entry.task_id, decision, action, reason, entry.attempts, clean_error(stderr))

    def retry(code: str, exit_code: Optional[int], stderr: str) -> Outcome:
        failed_entry = replace(entry, attempts=entry.attempts + 1, last_error=code, last_exit_code=exit_code)
        shown = clean_error(stderr)
        if failed_entry.attempts >= settings.max_attempts:
            reason = REASONS[code] + (f" with exit code {exit_code}" if exit_code is not None else "")
            write_failed(failed_entry, code, reason)
            return Outcome(entry.board, entry.task_id, "merge", "failed", code, failed_entry.attempts, shown)
        if not dry_run:
            _write_atomic(path, _entry_data(failed_entry))
        return Outcome(entry.board, entry.task_id, "merge", "retry", code, failed_entry.attempts, shown)

    try:
        card = _kanban_show(runner, entry)
    except _ShowFailed as error:
        return retry("show-failed", None, error.stderr)

    decision = decide(card, settings, lambda profile: profile_roles(root, profile),
                      task_id=entry.task_id, run_id=entry.run_id,
                      plan_review=_plan_review_for(card, root, runner, entry))
    if decision.outcome == "skip":
        if not dry_run:
            path.unlink(missing_ok=True)
        return Outcome(entry.board, entry.task_id, "skip", "dry-run" if dry_run else "removed", decision.reason, entry.attempts)
    if decision.outcome == "reject":
        return fail_now(decision.code, decision.reason, "reject")
    tests = gates.brief_field(card.body, "TESTS")
    if dry_run:
        line = " ".join(gh_command(decision, settings.method)) + "; ci: not checked (dry-run)"
        if tests:
            line += "; tests: not checked (dry-run)"
        return Outcome(entry.board, entry.task_id, "merge", "dry-run", line, entry.attempts)
    refused, locked = _criterio_lock_check(card, settings, root, entry.task_id, decision.sha)
    if refused:
        return fail_now(refused, REASONS[refused], "reject")
    tests = locked or tests
    refused = _acceptance_check(card, settings, root, entry.task_id, decision.sha)
    if refused:
        return fail_now(refused, REASONS[refused], "reject")

    def record_merge(view: View, *, reconciled: bool, tests_check: str = "", ci_policy: str = "") -> Outcome:
        done: dict[str, Any] = {"pr": decision.url, "merged_head_sha": decision.sha, "merged_at": _stamp(clock)}
        if not tests:
            done["tests_check"] = "no-tests-field"
        elif tests_check:
            done["tests_check"] = tests_check
        if reconciled:
            done["reconciled"] = True
        if ci_policy:
            done["ci_policy"] = ci_policy
        if view.commit:
            done["merge_commit"] = view.commit
        done["branch_deleted"] = settings.delete_branch and _delete_branch(runner, decision.url, view)
        done["commented"] = _comment(runner, entry, decision.url, view)
        if card.workspace and view.base:
            done["local_checkout"] = _sync_checkout(runner, entry, card.workspace, decision.url, view.base, root)
        finish(entry, DONE, done)
        if not reconciled and merged_repos is not None:
            merged_repos.add(repo.lower())  # a reconciled card was not merged by this pass
        return Outcome(entry.board, entry.task_id, "merge", "merged", decision.url, entry.attempts)

    def head_or_base_wrong(view: View) -> Optional[Outcome]:
        if view.head_sha.lower() != decision.sha.lower():
            return fail_now("head-changed", REASONS["head-changed"], "reject")
        if view.base != BASE_BRANCH:
            return fail_now("wrong-base", REASONS["wrong-base"], "reject")
        return None

    def prove_tests(repo: str) -> Optional[Outcome]:
        """The Architect's tests against main as GitHub holds it now. None when proven, else the outcome."""
        owner, name = repo.split("/", 1)
        main = _github_main(runner, owner, name)
        if main is None:
            return retry("main-read-failed", None, "")
        head = decision.sha
        synced = _sync_mirror(root, owner, name, main, head)
        if synced.place is None:
            return retry(synced.error, synced.exit_code, "")
        place = synced.place

        def mirror_git(argv: Sequence[str]) -> Any:
            return safegit.run(argv, env=safegit.env("none"))

        refusal = gates.tests_refusal(mirror_git, str(place), tests, head, main=main, raw=_proof_raw)
        if refusal:
            runner(["hermes", "kanban", "--board", entry.board, "comment", entry.task_id, refusal])
            return fail_now("tests-changed", REASONS["tests-changed"], "reject")
        return None

    def guard_step(repo: str, view: View) -> Optional[Outcome]:
        """The piece `merge_guard`: None to go on, else the outcome. Off, an unlisted repository and a fork read nothing."""
        mode = modes.modo(settings.v31, guard.PIECE)
        if mode == modes.OFF or repo.lower() not in settings.unprotected_repos or not view.same_repo:
            return None
        shadow = mode == modes.SHADOW
        owner, name = repo.split("/", 1)
        head = decision.sha.lower()

        def noted(code: str) -> None:
            modes.registrar(root, settings.v31, guard.PIECE, entry.task_id, code, decision.sha)

        def unreadable(retry_code: str, exit_code: Optional[int]) -> Optional[Outcome]:
            if shadow:
                noted(guard.UNREADABLE)
                return None
            return retry(retry_code, exit_code, "")

        with _proof_git_env():
            main = _github_main(runner, owner, name)
            if main is None:
                return unreadable("main-read-failed", None)
            key = (repo.lower(), head, main, tests, entry.task_id if tests else "")  # the manifest is per card
            answer = cache.get(key)
            if answer is None:
                synced = _sync_mirror(root, owner, name, main, head)
                if synced.place is None:
                    return unreadable(synced.error, synced.exit_code)
                answer = guard.inspect(synced.place, head, main, tests=tests, card=entry.task_id)
                if answer != guard.UNREADABLE:
                    cache[key] = answer
        if not answer:
            return None
        if answer == guard.NO_MANIFEST:  # not a refusal: the merge goes on
            if shadow:
                noted(answer)
            return None
        if shadow:
            noted(answer)
            return None
        return fail_now(answer, REASONS[answer], "reject")

    def base_moved_step(repo: str, view: View) -> Optional[Outcome]:
        """The piece `merge_base_moved`: None to go on, else the outcome. Off, an unlisted repository and a fork read nothing."""
        mode = modes.modo(settings.v31, BASE_MOVED_PIECE)
        if mode == modes.OFF or repo.lower() not in settings.unprotected_repos or not view.same_repo:
            return None
        shadow = mode == modes.SHADOW
        if not shadow and merged_repos is not None and repo.lower() in merged_repos:
            return Outcome(entry.board, entry.task_id, "merge", "waiting", WAIT_MERGED, entry.attempts)
        owner, name = repo.split("/", 1)

        def unreadable(retry_code: str, exit_code: Optional[int]) -> Optional[Outcome]:
            if shadow:
                modes.registrar(root, settings.v31, BASE_MOVED_PIECE, entry.task_id, UNREADABLE, decision.sha)
                return None
            return retry(retry_code, exit_code, "")

        head = decision.sha.lower()
        with _proof_git_env():
            main = _github_main(runner, owner, name)
            if main is None:
                return unreadable("main-read-failed", None)
            synced = _sync_mirror(root, owner, name, main, head)
            if synced.place is None:
                return unreadable(synced.error, synced.exit_code)
            asked = safegit.run(["git", f"--git-dir={synced.place}", "merge-base", "--is-ancestor", main, head],
                                env=safegit.env("none"))
        if asked.returncode == 0:
            return None
        if asked.returncode != 1:
            return unreadable("mirror-failed", asked.returncode)
        if shadow:
            modes.registrar(root, settings.v31, BASE_MOVED_PIECE, entry.task_id, BASE_MOVED, decision.sha)
            return None
        return fail_now(BASE_MOVED, REASONS[BASE_MOVED], "reject")

    found = PR_URL.match(decision.url)
    repo = f"{found.group(1)}/{found.group(2)}" if found else ""
    before = _view(runner, decision.url)
    if before.status == "view-failed" or not (before.state and before.head_sha and before.base):
        return retry("ci-query-failed", before.returncode, "")
    wrong = head_or_base_wrong(before)
    if wrong:
        return wrong
    if before.state == "MERGED":
        # Merged at the approved commit on main by someone else, or by an earlier pass that died before it recorded it.
        return record_merge(before, reconciled=True)
    if before.state == "CLOSED":
        return fail_now("pr-closed", REASONS["pr-closed"], "reject")
    if before.state != "OPEN":
        return retry("ci-query-failed", None, "")
    names = settings.required_checks.get(repo.lower(), ())
    if not names:
        return fail_now("ci-not-configured", REASONS["ci-not-configured"], "reject")
    guarded = guard_step(repo, before)
    if guarded:
        return guarded
    moved = base_moved_step(repo, before)
    if moved:
        return moved
    unprotected = False
    try:
        if repo.lower() in settings.unprotected_repos:
            policy = _read_listed_policy(runner, repo, names)
            unprotected = policy == "unprotected"
        else:
            policy = _read_policy(runner, repo, names)
        if policy not in ("ok", "unprotected"):
            return fail_now("ci-not-enforced", REASONS["ci-not-enforced"], "reject")
        runs, statuses = _read_ci(runner, repo, decision.sha)
        verdict, red = ci_verdict(runs, statuses, decision.sha, names)
    except _ReadFailed as error:
        return retry("ci-query-failed", error.exit_code, "")
    if verdict == "fail":
        return fail_now("ci-failed", "required checks failed: " + ", ".join(red), "reject")
    if verdict == "pending":
        since = _parse_stamp(entry.ci_waiting_since)
        if since is None:
            _write_atomic(path, _entry_data(replace(entry, ci_waiting_since=_stamp(clock))))
        elif clock().astimezone(timezone.utc) - since >= timedelta(minutes=settings.ci_wait_minutes):
            return fail_now("ci-timeout", REASONS["ci-timeout"], "reject")
        return Outcome(entry.board, entry.task_id, "merge", "waiting", "ci-pending", entry.attempts)
    stop = _check_run_step(runner, root, settings, repo, before, decision.sha, names, runs, entry.task_id)
    if stop:
        return retry(stop[0], stop[1], "") if stop[2] else fail_now(stop[0], REASONS[stop[0]], "reject")
    if settings.secret_scan:
        scan_verdict, scan_code, scan_text = _scan(runner, decision.url)
        if scan_verdict == "leak":
            return fail_now("secret-found", REASONS["secret-found"], "reject", scan_text)
        if scan_verdict == "scan-failed":
            return retry("scan-failed", scan_code, scan_text)
    proved = ""
    if tests:
        with _proof_git_env():
            refused = prove_tests(repo)
        if refused:
            return refused
        proved = "proven"
    result = runner(gh_command(decision, settings.method))
    if result.returncode != 0:
        if HEAD_CHANGED in result.stderr.lower():
            return fail_now("head-changed", REASONS["head-changed"], "reject", result.stderr)
        return retry("gh-timeout" if result.returncode == 124 else "gh-failed", result.returncode, result.stderr)
    view = _view(runner, decision.url)
    if view.status == "view-failed":
        return fail_now("view-failed", REASONS["view-failed"], "merge", view.stderr)
    if view.status == "not-merged":
        # The PR may sit on auto-merge or in a merge queue: take it off so a later push cannot merge it.
        runner(["gh", "pr", "merge", decision.url, "--disable-auto"])
        return fail_now("not-merged", REASONS["not-merged"], "merge")
    # gh reports success for a pull request that is already merged, at whatever head it merged.
    # The base is detected after the fact: the protection of main on GitHub is what holds it before.
    wrong = head_or_base_wrong(view)
    if wrong:
        return wrong
    return record_merge(view, reconciled=False, tests_check=proved, ci_policy="unprotected" if unprotected else "")


def run_queue(root: Path, settings: MergeSettings, *, runner: Runner = run_command, clock: Clock = _utc_now,
              dry_run: bool = False) -> list[Outcome]:
    """Process the pending entries under an exclusive lock. Raises Busy when another runner holds it."""
    if not settings.enabled:
        return []
    base = queue_dir(root)
    with _exclusive(base):
        pending = base / PENDING
        paths = sorted(pending.glob("*.json")) if pending.is_dir() else []
        guard_cache: dict[tuple[str, ...], str] = {}  # one pass reads the mirror once for the same head and main
        merged_repos: set[str] = set()  # the repositories this pass merged for real (`merge_base_moved` waits on them)
        return [process(path, root=root, settings=settings, runner=runner, clock=clock, dry_run=dry_run,
                        guard_cache=guard_cache, merged_repos=merged_repos)
                for path in paths]


def render_run(outcomes: Sequence[Outcome], as_json: bool) -> str:
    if as_json:
        return json.dumps([
            {"board": o.board, "task_id": o.task_id, "decision": o.decision, "action": o.action,
             "detail": o.detail, "attempts": o.attempts, **({"stderr": o.stderr} if o.stderr else {})}
            for o in outcomes
        ], indent=2)
    if not outcomes:
        return ""
    lines = []
    for o in outcomes:
        lines.append(f"{o.action:8} {o.board}/{o.task_id} {o.decision}: {o.detail}")
        if o.stderr:
            lines.append(f"         stderr: {o.stderr}")
    return "\n".join(lines)


def status(root: Path) -> dict[str, list[dict[str, Any]]]:
    base = queue_dir(root)
    result: dict[str, list[dict[str, Any]]] = {}
    for state in STATES:
        entries = []
        folder = base / state
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                data = {"unreadable": True}
            entries.append({"file": path.name, **(data if isinstance(data, dict) else {})})
        result[state] = entries
    return result


def render_status(report: Mapping[str, Sequence[Mapping[str, Any]]], as_json: bool) -> str:
    if as_json:
        return json.dumps({"counts": {state: len(report[state]) for state in STATES}, **report}, indent=2)
    lines = []
    for state in STATES:
        lines.append(f"{state}: {len(report[state])}")
        for item in report[state]:
            extra = item.get("reason") or item.get("last_error") or item.get("pr") or ""
            lines.append(f"  {item['file']} attempts={item.get('attempts', 0)}" + (f" {extra}" if extra else ""))
    return "\n".join(lines)


def setup_parser(subparsers) -> None:
    merge = subparsers.add_parser("merge", help="Show the merge queue, or print what the next pass would do")
    commands = merge.add_subparsers(dest="merge_command")
    dry = commands.add_parser("dry-run", help="Print each decision the next pass would make; run no gh and move no file")
    dry.set_defaults(dry_run=True)
    dry.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    show = commands.add_parser("status", help="List pending, done, and failed merge requests")
    show.add_argument("--json", action="store_true", help="Print machine-readable JSON")


def handle(args, settings: MergeSettings, *, root: Optional[Path] = None, runner: Runner = run_command,
           clock: Clock = _utc_now) -> int:
    """The CLI only reads: merging itself runs from the Kanban dispatch tick."""
    home = doctor.hermes_root() if root is None else root
    command = getattr(args, "merge_command", None)
    if command == "status":
        print(render_status(status(home), bool(getattr(args, "json", False))))
        return 0
    if command == "dry-run":
        if not settings.enabled:
            print("Merging is disabled: set merge_enabled to true to turn it on. Nothing was read or changed.")
            return 0
        try:
            outcomes = run_queue(home, settings, runner=runner, clock=clock, dry_run=True)
        except Busy:
            print("Another merge run is in progress. Nothing was read or changed.")
            return 0
        text = render_run(outcomes, bool(args.json))
        if text:
            print(text)
        return 0
    print("Usage: hermes conveyor merge {dry-run [--json] | status [--json]}")
    return 2
