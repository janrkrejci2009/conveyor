"""Merge queue: merge an approved pull request with no LLM, after a reviewer completes a card.

The `kanban_task_completed` hook only writes a small file into a queue directory, because the
hook runs on the caller's thread with no timeout and no retry. `hermes conveyor merge run`
reads each queued card, decides with a pure function, and runs `gh pr merge` at the commit
the reviewer approved. Conveyor merges only when a human set `merge_enabled` and listed the
repository in `merge_repos`. One runner holds an exclusive lock on the queue at a time.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

from . import doctor

PLUGIN = doctor.PLUGIN
METHODS = ("squash", "merge", "rebase")
DEFAULT_METHOD = "squash"
DEFAULT_MAX_ATTEMPTS = 5
ERROR_LIMIT = 2000
PENDING, DONE, FAILED = "pending", "done", "failed"
STATES = (PENDING, DONE, FAILED)
LOCK_NAME = ".lock"
HEAD_CHANGED = "head branch was modified"

# Fixed codes are all an entry file ever stores about a failure. The text is fixed too.
REASONS = {
    "gh-failed": "gh pr merge failed",
    "gh-timeout": "gh pr merge timed out",
    "view-failed": "gh pr view failed after the merge call",
    "not-merged": "not merged directly",
    "show-failed": "hermes kanban show failed",
    "head-changed": "the pull request head changed after approval",
    "unreadable-entry": "unreadable queue file",
}

_SHA = re.compile(r"^[0-9a-fA-F]{40}$")
_PR_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([0-9]+)$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SECRET = re.compile(r"(gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})")


@dataclass(frozen=True)
class MergeSettings:
    enabled: bool = False
    repos: tuple[str, ...] = ()
    method: str = DEFAULT_METHOD
    max_attempts: int = DEFAULT_MAX_ATTEMPTS


@dataclass(frozen=True)
class Run:
    profile: str
    outcome: str
    metadata: Mapping[str, Any]
    id: Any = None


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


Runner = Callable[[Sequence[str]], CommandResult]
Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def run_command(argv: Sequence[str]) -> CommandResult:
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=600, check=False)
    except FileNotFoundError:
        return CommandResult(127, "", f"command not found: {argv[0]}")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timed out: {argv[0]}")
    return CommandResult(done.returncode, done.stdout, done.stderr)


# Settings

def _bool(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes", "on", "1"))


def settings_from(get: Callable[..., Any]) -> MergeSettings:
    """Parse settings once. `get(key, default=...)` is `ctx.get_config` or any lookalike."""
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
    return MergeSettings(
        enabled=_bool(get("merge_enabled", default=False)),
        repos=tuple(item.strip() for item in repos if isinstance(item, str) and item.strip()),
        method=method if method in METHODS else DEFAULT_METHOD,
        max_attempts=attempts,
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


# Parsing the card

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
                        metadata if isinstance(metadata, dict) else {}, _int(item.get("id"))))
    events = tuple(Event(_text(item.get("kind")), _int(item.get("run_id")))
                   for item in data.get("events") or [] if isinstance(item, dict))
    task = data.get("task") if isinstance(data.get("task"), dict) else {}
    return Card(tuple(runs), _text(task.get("id")), _text(task.get("status")), events)


# Decision

def _has_worker_evidence(card: Card, run_id: Optional[int]) -> bool:
    """A run a dispatched worker executed has `claimed` and `worker_bound` events under its id.

    The dispatcher writes `claimed` when it opens the run and the worker process writes
    `worker_bound` once it holds the claim. A completion made with `hermes kanban complete`
    on a card nobody claimed gets a synthesized run (kanban_db `_synthesize_ended_run`) whose
    only event is `completed`, so a CLI approval made in the reviewer's name has neither.
    """
    if run_id is None:
        return False
    kinds = {event.kind for event in card.events if event.run_id == run_id}
    return {"claimed", "worker_bound"} <= kinds


def decide(card: Card, settings: MergeSettings, reviewer_roles: Callable[[str], Sequence[doctor.Role]], *,
           task_id: str = "", run_id: Any = None) -> Decision:
    """Pure decision. `reviewer_roles(profile)` returns the roles a profile loads.

    Reasons name a field and never carry the rejected value, except a pull request URL that
    matched the GitHub pattern and a 40-character hex sha.
    """
    def reject(code: str, reason: str) -> Decision:
        return Decision("reject", reason, code=code)

    if card.task_id != task_id:
        return reject("card-mismatch", "task.id differs from the queued task id")
    if not any(_text(run.metadata.get("pr")) for run in card.runs):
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
    if list(reviewer_roles(last.profile)) != [doctor.Role.REVIEW]:
        return reject("not-reviewer", "the profile that completed the card does not have review as its one role")
    if _text(last.metadata.get("review_outcome")) != "approved":
        return reject("not-approved", "review_outcome is not `approved`")
    approved = _text(last.metadata.get("approved_head_sha"))
    if not approved:
        return reject("approved-sha-missing", "approved_head_sha is missing")
    if not _SHA.match(approved):
        return reject("approved-sha-malformed", "approved_head_sha is not a 40-character hex string")
    handoff_index = -1
    for index, run in enumerate(card.runs):
        if _text(run.metadata.get("pr")) and _text(run.metadata.get("head_sha")):
            handoff_index = index
    if handoff_index < 0:
        return reject("no-handoff", "no run has both pr and head_sha")
    handoff = card.runs[handoff_index]
    url, head = _text(handoff.metadata.get("pr")), _text(handoff.metadata.get("head_sha"))
    newest_pr = ""
    for run in card.runs:
        newest_pr = _text(run.metadata.get("pr")) or newest_pr
    if newest_pr != url:
        return reject("pr-changed", "a later run changed pr without an approval")
    if handoff_index > approval_index:
        return reject("handoff-after-approval", "the handoff of pr and head_sha came after the approval")
    if not _SHA.match(head):
        return reject("head-sha-malformed", "head_sha is not a 40-character hex string")
    if head.lower() != approved.lower():
        return reject("sha-mismatch", f"approved_head_sha {approved} differs from the handed-off head_sha {head}")
    found = _PR_URL.match(url)
    if not found:
        return reject("bad-pr-url", "pr is not a https://github.com/<owner>/<repo>/pull/<number> URL")
    repo = f"{found.group(1)}/{found.group(2)}"
    if repo.lower() not in {item.lower() for item in settings.repos}:
        return reject("repo-not-allowed", f"{repo} is not in merge_repos")
    return Decision("merge", f"approved at {approved}", url=url, sha=approved)


def gh_command(decision: Decision, method: str) -> list[str]:
    return ["gh", "pr", "merge", decision.url, f"--{method}", "--match-head-commit", decision.sha]


# Queue files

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
    return data


def clean_error(text: str) -> str:
    """For the operator's terminal only: the last ERROR_LIMIT characters, GitHub tokens removed."""
    return _SECRET.sub("[redacted]", text.strip())[-ERROR_LIMIT:]


# Runner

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


class _ShowFailed(Exception):
    def __init__(self, stderr: str) -> None:
        super().__init__("show-failed")
        self.stderr = stderr


def _view(runner: Runner, url: str) -> tuple[str, str, str]:
    """Run `gh pr view` after a merge call. Returns (status, merge commit sha or "", stderr) where
    status is `merged`, `not-merged`, or `view-failed`."""
    result = runner(["gh", "pr", "view", url, "--json", "state,mergeCommit"])
    if result.returncode != 0:
        return "view-failed", "", result.stderr
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return "view-failed", "", ""
    if not isinstance(data, dict):
        return "view-failed", "", ""
    if data.get("state") != "MERGED":
        return "not-merged", "", ""
    commit = data.get("mergeCommit")
    oid = _text(commit.get("oid")) if isinstance(commit, dict) else ""
    return "merged", oid if _SHA.match(oid) else "", ""


def process(path: Path, *, root: Path, settings: MergeSettings, runner: Runner, clock: Clock, dry_run: bool) -> Outcome:
    base = queue_dir(root)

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

    def fail_now(code: str, reason: str, decision: str, stderr: str = "") -> Outcome:
        finish(entry, FAILED, {"code": code, "reason": reason, "failed_at": _stamp(clock)})
        action = "dry-run" if dry_run else "rejected"
        return Outcome(entry.board, entry.task_id, decision, action, reason, entry.attempts, clean_error(stderr))

    def retry(code: str, exit_code: Optional[int], stderr: str) -> Outcome:
        failed_entry = replace(entry, attempts=entry.attempts + 1, last_error=code, last_exit_code=exit_code)
        shown = clean_error(stderr)
        if failed_entry.attempts >= settings.max_attempts:
            reason = REASONS[code] + (f" with exit code {exit_code}" if exit_code is not None else "")
            finish(failed_entry, FAILED, {"code": code, "reason": reason, "failed_at": _stamp(clock)})
            return Outcome(entry.board, entry.task_id, "merge", "failed", code, failed_entry.attempts, shown)
        if not dry_run:
            _write_atomic(path, _entry_data(failed_entry))
        return Outcome(entry.board, entry.task_id, "merge", "retry", code, failed_entry.attempts, shown)

    try:
        card = _kanban_show(runner, entry)
    except _ShowFailed as error:
        return retry("show-failed", None, error.stderr)

    def roles(profile: str) -> list[doctor.Role]:
        if not profile:
            return []
        return doctor.roles_of(doctor.read_profile(root, profile))

    decision = decide(card, settings, roles, task_id=entry.task_id, run_id=entry.run_id)
    if decision.outcome == "skip":
        if not dry_run:
            path.unlink(missing_ok=True)
        return Outcome(entry.board, entry.task_id, "skip", "dry-run" if dry_run else "removed", decision.reason, entry.attempts)
    if decision.outcome == "reject":
        return fail_now(decision.code, decision.reason, "reject")
    if dry_run:
        return Outcome(entry.board, entry.task_id, "merge", "dry-run",
                       " ".join(gh_command(decision, settings.method)), entry.attempts)
    result = runner(gh_command(decision, settings.method))
    if result.returncode != 0:
        if HEAD_CHANGED in result.stderr.lower():
            return fail_now("head-changed", REASONS["head-changed"], "reject", result.stderr)
        return retry("gh-timeout" if result.returncode == 124 else "gh-failed", result.returncode, result.stderr)
    view_state, commit, view_stderr = _view(runner, decision.url)
    if view_state == "view-failed":
        return fail_now("view-failed", REASONS["view-failed"], "merge", view_stderr)
    if view_state == "not-merged":
        # The PR may sit on auto-merge or in a merge queue: take it off so a later push cannot merge it.
        runner(["gh", "pr", "merge", decision.url, "--disable-auto"])
        return fail_now("not-merged", REASONS["not-merged"], "merge")
    done: dict[str, Any] = {"pr": decision.url, "merged_head_sha": decision.sha, "merged_at": _stamp(clock)}
    if commit:
        done["merge_commit"] = commit
    finish(entry, DONE, done)
    return Outcome(entry.board, entry.task_id, "merge", "merged", decision.url, entry.attempts)


def run_queue(root: Path, settings: MergeSettings, *, runner: Runner = run_command, clock: Clock = _utc_now,
              dry_run: bool = False) -> list[Outcome]:
    """Process the pending entries under an exclusive lock. Raises Busy when another runner holds it.

    Returns nothing, and touches nothing, when `merge_enabled` is off.
    """
    if not settings.enabled:
        return []
    base = queue_dir(root)
    with _exclusive(base):
        pending = base / PENDING
        paths = sorted(pending.glob("*.json")) if pending.is_dir() else []
        return [process(path, root=root, settings=settings, runner=runner, clock=clock, dry_run=dry_run)
                for path in paths]


def render_run(outcomes: Sequence[Outcome], as_json: bool) -> str:
    if as_json:
        return json.dumps([
            {"board": o.board, "task_id": o.task_id, "decision": o.decision, "action": o.action,
             "detail": o.detail, "attempts": o.attempts, **({"stderr": o.stderr} if o.stderr else {})}
            for o in outcomes
        ], indent=2)
    if not outcomes:
        return "Nothing is pending."
    lines = []
    for o in outcomes:
        lines.append(f"{o.action:8} {o.board}/{o.task_id} {o.decision}: {o.detail}")
        if o.stderr:
            lines.append(f"         stderr: {o.stderr}")
    return "\n".join(lines)


# Status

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


# Command line and plugin wiring

def setup_parser(subparsers) -> None:
    merge = subparsers.add_parser("merge", help="Merge approved pull requests from the merge queue")
    commands = merge.add_subparsers(dest="merge_command")
    run = commands.add_parser("run", help="Process the pending merge requests")
    run.add_argument("--dry-run", action="store_true", help="Print each decision; run no gh and move no file")
    run.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    show = commands.add_parser("status", help="List pending, done, and failed merge requests")
    show.add_argument("--json", action="store_true", help="Print machine-readable JSON")


def handle(args, settings: MergeSettings, *, root: Optional[Path] = None, runner: Runner = run_command,
           clock: Clock = _utc_now) -> int:
    home = doctor.hermes_root() if root is None else root
    command = getattr(args, "merge_command", None)
    if command == "status":
        print(render_status(status(home), bool(getattr(args, "json", False))))
        return 0
    if command == "run":
        if not settings.enabled:
            print("Merging is disabled: set merge_enabled to true to turn it on. Nothing was read or changed.")
            return 0
        try:
            outcomes = run_queue(home, settings, runner=runner, clock=clock, dry_run=bool(args.dry_run))
        except Busy:
            print("Another merge run is in progress. Nothing was read or changed.")
            return 0
        print(render_run(outcomes, bool(args.json)))
        return 1 if any(o.bad for o in outcomes) else 0
    print("Usage: hermes conveyor merge {run [--dry-run] [--json] | status [--json]}")
    return 2


def register(ctx) -> None:
    def on_task_completed(task_id=None, profile_name=None, board=None, run_id=None, **kwargs):
        if not _bool(ctx.get_config("merge_enabled", default=False)):
            return None
        enqueue(doctor.hermes_root(), board=board, task_id=task_id, run_id=run_id, profile_name=profile_name)
        return None

    ctx.register_hook("kanban_task_completed", on_task_completed)
