"""Merge queue: merge an approved pull request with no LLM, after a reviewer completes a card.

The `kanban_task_completed` hook only writes a small file into a queue directory, because the
hook runs on the caller's thread with no timeout and no retry. `hermes conveyor merge run`
reads each queued card, decides with a pure function, and runs `gh pr merge` at the commit
the reviewer approved. Conveyor merges only when a human set `merge_enabled` and listed the
repository in `merge_repos`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from . import doctor

PLUGIN = doctor.PLUGIN
METHODS = ("squash", "merge", "rebase")
DEFAULT_METHOD = "squash"
DEFAULT_MAX_ATTEMPTS = 5
ERROR_LIMIT = 2000
PENDING, DONE, FAILED = "pending", "done", "failed"
STATES = (PENDING, DONE, FAILED)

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


@dataclass(frozen=True)
class Card:
    runs: tuple[Run, ...]


@dataclass(frozen=True)
class Decision:
    outcome: str
    reason: str
    url: str = ""
    sha: str = ""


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


@dataclass(frozen=True)
class Outcome:
    board: str
    task_id: str
    decision: str
    action: str
    detail: str
    attempts: int = 0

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
                        metadata if isinstance(metadata, dict) else {}))
    return Card(tuple(runs))


# Decision

def decide(card: Card, settings: MergeSettings, reviewer_roles: Callable[[str], Sequence[doctor.Role]]) -> Decision:
    """Pure decision. `reviewer_roles(profile)` returns the roles a profile loads."""
    url = ""
    for run in card.runs:
        url = _text(run.metadata.get("pr")) or url
    if not url:
        return Decision("skip", "the card has no pull request")

    def reject(reason: str) -> Decision:
        return Decision("reject", reason, url=url)

    completed = [run for run in card.runs if run.outcome == "completed"]
    if not completed:
        return reject("the card has no completed run")
    last = completed[-1]
    if list(reviewer_roles(last.profile)) != [doctor.Role.REVIEW]:
        return reject(f"profile `{last.profile}` completed the card and does not have review as its one role")
    outcome = _text(last.metadata.get("review_outcome"))
    if outcome != "approved":
        return reject(f"review_outcome is `{outcome}`, not `approved`")
    sha = _text(last.metadata.get("approved_head_sha"))
    if not sha:
        return reject("approved_head_sha is missing")
    if not _SHA.match(sha):
        return reject("approved_head_sha is not a 40-character hex string")
    handed_off = ""
    for run in card.runs:
        handed_off = _text(run.metadata.get("head_sha")) or handed_off
    if handed_off and handed_off.lower() != sha.lower():
        return reject(f"approved_head_sha {sha} differs from the latest handed-off head_sha {handed_off}")
    found = _PR_URL.match(url)
    if not found:
        return reject(f"`{url}` is not a https://github.com/<owner>/<repo>/pull/<number> URL")
    repo = f"{found.group(1)}/{found.group(2)}"
    if repo.lower() not in {item.lower() for item in settings.repos}:
        return reject(f"{repo} is not in merge_repos")
    return Decision("merge", f"approved at {sha}", url=url, sha=sha)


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


def enqueue(root: Path, *, board: Any, task_id: Any, run_id: Any = None, profile_name: Any = "",
            clock: Clock = _utc_now) -> Optional[Path]:
    """Queue one card. Returns the file written, or None when the card has no usable names or is already pending."""
    board_name = _text(board) or "default"
    task = _text(task_id)
    if not _NAME.match(board_name) or not _NAME.match(task):
        return None
    path = queue_dir(root) / PENDING / f"{board_name}--{task}.json"
    if path.exists():
        return None
    _write_atomic(path, {
        "board": board_name,
        "task_id": task,
        "run_id": run_id,
        "profile_name": _text(profile_name),
        "enqueued_at": _stamp(clock),
        "attempts": 0,
    })
    return path


def read_entry(path: Path) -> Entry:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("queue file is not an object")
    board, task = _text(data.get("board")), _text(data.get("task_id"))
    if not _NAME.match(board) or not _NAME.match(task):
        raise ValueError("queue file has no board or task_id")
    attempts = data.get("attempts")
    return Entry(
        board=board, task_id=task, run_id=data.get("run_id"),
        profile_name=_text(data.get("profile_name")), enqueued_at=_text(data.get("enqueued_at")),
        attempts=attempts if isinstance(attempts, int) and not isinstance(attempts, bool) else 0,
        last_error=_text(data.get("last_error")),
    )


def _entry_data(entry: Entry) -> dict[str, Any]:
    data: dict[str, Any] = {
        "board": entry.board, "task_id": entry.task_id, "run_id": entry.run_id,
        "profile_name": entry.profile_name, "enqueued_at": entry.enqueued_at, "attempts": entry.attempts,
    }
    if entry.last_error:
        data["last_error"] = entry.last_error
    return data


def clean_error(text: str) -> str:
    """The last ERROR_LIMIT characters, with anything that looks like a GitHub token removed."""
    return _SECRET.sub("[redacted]", text.strip())[-ERROR_LIMIT:]


# Runner

def _kanban_show(runner: Runner, entry: Entry) -> Card:
    result = runner(["hermes", "kanban", "--board", entry.board, "show", entry.task_id, "--json"])
    if result.returncode != 0:
        raise ValueError(f"hermes kanban show exited {result.returncode}: {clean_error(result.stderr)}")
    return parse_card(result.stdout)


def process(path: Path, *, root: Path, settings: MergeSettings, runner: Runner, clock: Clock, dry_run: bool) -> Outcome:
    base = queue_dir(root)

    def finish(entry: Entry, state: str, extra: Mapping[str, Any]) -> None:
        if dry_run:
            return
        _write_atomic(base / state / path.name, {**_entry_data(entry), **extra})
        path.unlink(missing_ok=True)

    try:
        entry = read_entry(path)
    except (ValueError, OSError) as error:
        broken = Entry(board="", task_id=path.stem)
        finish(broken, FAILED, {"reason": f"unreadable queue file: {error}", "failed_at": _stamp(clock)})
        return Outcome("", path.stem, "reject", "rejected", f"unreadable queue file: {error}")

    def retry(error: str) -> Outcome:
        failed_entry = replace(entry, attempts=entry.attempts + 1, last_error=clean_error(error))
        if failed_entry.attempts >= settings.max_attempts:
            finish(failed_entry, FAILED, {"reason": failed_entry.last_error, "failed_at": _stamp(clock)})
            return Outcome(entry.board, entry.task_id, "merge", "failed", failed_entry.last_error, failed_entry.attempts)
        if not dry_run:
            _write_atomic(path, _entry_data(failed_entry))
        return Outcome(entry.board, entry.task_id, "merge", "retry", failed_entry.last_error, failed_entry.attempts)

    try:
        card = _kanban_show(runner, entry)
    except ValueError as error:
        return retry(str(error))

    def roles(profile: str) -> list[doctor.Role]:
        if not profile:
            return []
        return doctor.roles_of(doctor.read_profile(root, profile))

    decision = decide(card, settings, roles)
    if decision.outcome == "skip":
        if not dry_run:
            path.unlink(missing_ok=True)
        return Outcome(entry.board, entry.task_id, "skip", "dry-run" if dry_run else "removed", decision.reason, entry.attempts)
    if decision.outcome == "reject":
        finish(entry, FAILED, {"reason": decision.reason, "failed_at": _stamp(clock)})
        return Outcome(entry.board, entry.task_id, "reject", "dry-run" if dry_run else "rejected", decision.reason, entry.attempts)
    if dry_run:
        return Outcome(entry.board, entry.task_id, "merge", "dry-run",
                       " ".join(gh_command(decision, settings.method)), entry.attempts)
    result = runner(gh_command(decision, settings.method))
    if result.returncode == 0:
        finish(entry, DONE, {"pr": decision.url, "merged_head_sha": decision.sha, "merged_at": _stamp(clock)})
        return Outcome(entry.board, entry.task_id, "merge", "merged", decision.url, entry.attempts)
    return retry(result.stderr or f"gh exited {result.returncode}")


def run_queue(root: Path, settings: MergeSettings, *, runner: Runner = run_command, clock: Clock = _utc_now,
              dry_run: bool = False) -> list[Outcome]:
    pending = queue_dir(root) / PENDING
    paths = sorted(pending.glob("*.json")) if pending.is_dir() else []
    return [process(path, root=root, settings=settings, runner=runner, clock=clock, dry_run=dry_run) for path in paths]


def render_run(outcomes: Sequence[Outcome], as_json: bool) -> str:
    if as_json:
        return json.dumps([
            {"board": o.board, "task_id": o.task_id, "decision": o.decision, "action": o.action,
             "detail": o.detail, "attempts": o.attempts}
            for o in outcomes
        ], indent=2)
    if not outcomes:
        return "Nothing is pending."
    return "\n".join(f"{o.action:8} {o.board}/{o.task_id} {o.decision}: {o.detail}" for o in outcomes)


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
        outcomes = run_queue(home, settings, runner=runner, clock=clock, dry_run=bool(args.dry_run))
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
