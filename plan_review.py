"""Check a plan-review round when the reviewer completes it, write a write-once receipt, and bar a card without one.

A round is a reviewer's card whose body carries `PLAN SERIES:` and `PLAN ROUND:`. Round 1 opens
a series (the series is the card's own id). Round 2 names the series in its parents, answers the
author in `AUTHOR RESPONSE:` and lists the briefs it reviewed in `BRIEFS:`, one task id per line.

Before the completion, `gate` checks the round and reserves the series slot. After a successful
completion, `write_receipt` writes `<board>--<task>.json`, which pins the round, the reviewed
briefs and every model attempt the worker made. The slot is never released: when the completion
fails, that round of the series is spent and the Architect opens a new series.

An implementer profile opts in with `plugins.entries.conveyor.settings.plan_review`. Its card then
needs one `PLAN REVIEW: <round 1 id> <round 2 id>` line, and `refusal` checks the two receipts and the
two round cards that line names against the card's exact body. The worker gate, the claim and the
merge queue all ask `refusal`; a card that does not pass gets no model turn, no tool, no handoff and no merge.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .doctor import Role, hermes_root
from .gates import FIELD
from .kanban import SAFE_NAME, TIMEOUT_SECONDS, show_argv
from .merge import CommandResult
from .reviewer import WORKER_SESSION

log = logging.getLogger("conveyor")

COMPLETE_TOOL = "kanban_complete"
VERDICTS = ("approved", "blocked")
TASK_ID = re.compile(r"t_[0-9a-f]{8}")
ITEM_ID = re.compile(r"(?:-\s+)?(\S+)")
SERIES_FIELD, ROUND_FIELD, RESPONSE_FIELD, BRIEFS_FIELD = "PLAN SERIES", "PLAN ROUND", "AUTHOR RESPONSE", "BRIEFS"

Runner = Callable[[list[str], int], Any]
Roles = Callable[[str], Any]


class Refused(Exception):
    """A round that cannot be completed. The message names a field and an id, never the card's text."""


@dataclass(frozen=True)
class Round:
    series: str
    number: int
    verdict: str
    body_sha256: str
    briefs: dict


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _refuse(message: str) -> Refused:
    return Refused(f"conveyor: plan review: {message}")


def _block(message: str) -> dict:
    return {"action": "block", "message": message}


def sha256(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def receipts_dir(root: Optional[Path] = None) -> Path:
    return (hermes_root() if root is None else root) / "plugin-data" / "conveyor" / "plan-reviews"


def receipt_path(directory: Path, board: str, task: str) -> Optional[Path]:
    if not (SAFE_NAME.fullmatch(board) and SAFE_NAME.fullmatch(task)):
        return None
    return directory / f"{board}--{task}.json"


def read_receipt(directory: Path, board: str, task: str) -> Optional[dict]:
    """The stored receipt of `task`, or None when it is missing, unreadable, not JSON, or of another card."""
    path = receipt_path(directory, board, task)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("board") != board or data.get("task_id") != task:
        return None
    return data


def _fields(body: str, name: str) -> list[tuple[int, str]]:
    found = []
    for index, line in enumerate(body.splitlines()):
        match = FIELD.match(line)
        if match and match.group(1).strip() == name:
            found.append((index, match.group(2).strip()))
    return found


def _one_field(body: str, name: str, own: str) -> tuple[int, str]:
    found = _fields(body, name)
    if len(found) != 1:
        raise _refuse(f"card {own} must have exactly one {name} field and has {len(found)}.")
    return found[0]


def _brief_ids(body: str, own: str) -> list[str]:
    index, inline = _one_field(body, BRIEFS_FIELD, own)
    if inline:
        raise _refuse(f"card {own}: the {BRIEFS_FIELD} field must list one task id per line below it, not text on the same line.")
    ids: list[str] = []
    for line in body.splitlines()[index + 1:]:
        if not line.strip():
            break
        item = ITEM_ID.fullmatch(line.strip())
        if not item or not TASK_ID.fullmatch(item.group(1)):
            raise _refuse(f"card {own}: a line of {BRIEFS_FIELD} is not a task id (t_ and 8 lowercase hex digits).")
        ids.append(item.group(1))
    if not ids:
        raise _refuse(f"card {own}: {BRIEFS_FIELD} lists no task id.")
    if len(set(ids)) != len(ids):
        raise _refuse(f"card {own}: {BRIEFS_FIELD} lists a task id more than once.")
    return ids


def has_plan_fields(body: str) -> bool:
    return bool(_fields(body, SERIES_FIELD) or _fields(body, ROUND_FIELD))


def parse_header(body: str, own: str, parents: list[str]) -> tuple[str, int, list[str]]:
    """(series, round, brief ids) of a round, or raises Refused. Brief ids are empty for round 1."""
    _, series = _one_field(body, SERIES_FIELD, own)
    _, number = _one_field(body, ROUND_FIELD, own)
    if number not in ("1", "2"):
        raise _refuse(f"card {own}: {ROUND_FIELD} must be 1 or 2.")
    if not TASK_ID.fullmatch(series):
        raise _refuse(f"card {own}: {SERIES_FIELD} is not a task id (t_ and 8 lowercase hex digits).")
    if number == "1":
        if series != own:
            raise _refuse(f"card {own}: in round 1 {SERIES_FIELD} must be the card's own id.")
        return series, 1, []
    if series == own:
        raise _refuse(f"card {own}: in round 2 {SERIES_FIELD} must be the id of round 1, not the card's own id.")
    if series not in parents:
        raise _refuse(f"card {own}: round 1 ({series}) is not a parent of this card.")
    index, response = _one_field(body, RESPONSE_FIELD, own)
    following = body.splitlines()[index + 1:index + 2]
    if not response and not (following and following[0].strip() and not FIELD.match(following[0])):
        raise _refuse(f"card {own}: {RESPONSE_FIELD} is empty.")
    return series, 2, _brief_ids(body, own)


def _first_object(text: str) -> Any:
    decoder = json.JSONDecoder()
    for start, char in enumerate(text):
        if char == "{":
            try:
                return decoder.raw_decode(text[start:])[0]
            except ValueError:
                continue
    return None


def _read(runner: Runner, board: str, task: str, what: str) -> dict:
    shown = runner(show_argv(board, task), TIMEOUT_SECONDS)
    data = _first_object(shown.stdout) if shown.returncode == 0 else None
    card = data.get("task") if isinstance(data, dict) else None
    if not isinstance(card, dict) or _text(card.get("id")) != task or not isinstance(card.get("body"), str) \
            or not isinstance(data.get("events", []), list):
        raise _refuse(f"could not read {what} {task}.")
    return data


def _time(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _events(data: dict) -> list[dict]:
    return [event for event in data.get("events") or [] if isinstance(event, dict)]


def _claimed_at(data: dict, run_id: str, own: str) -> float:
    times = [_time(event.get("created_at")) for event in _events(data)
             if event.get("kind") == "claimed" and str(event.get("run_id")) == run_id]
    if not run_id or not times or None in times:
        raise _refuse(f"card {own}: the claim of run {run_id or 'unknown'} is not in the card's events.")
    return max(times)  # type: ignore[type-var]


def _edited_after(data: dict, moment: float) -> bool:
    for event in _events(data):
        if event.get("kind") == "edited":
            when = _time(event.get("created_at"))
            if when is None or when > moment:
                return True
    return False


def _parents(data: dict) -> list[str]:
    found = []
    for item in data.get("parents") or []:
        found.append(_text(item.get("id")) if isinstance(item, dict) else _text(item))
    return found


def _metadata(args: Any) -> dict:
    value = args.get("metadata") if isinstance(args, dict) else None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def reserve(directory: Path, board: str, series: str, number: int) -> None:
    """Take the slot of this round of the series. Raises FileExistsError when it is taken."""
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    os.close(os.open(directory / f"{board}--{series}--r{number}.slot", flags, 0o600))


def check(args: Any, *, own: str, board: str, run_id: str, directory: Path, runner: Runner) -> Optional[Round]:
    """The checked round of the own card, or None when the card has no plan fields. Raises Refused."""
    if not SAFE_NAME.fullmatch(board) or not TASK_ID.fullmatch(own):
        return None
    data = _read(runner, board, own, "the card")
    body = data["task"]["body"]
    if not has_plan_fields(body):
        return None
    series, number, brief_ids = parse_header(body, own, _parents(data))
    verdict = _metadata(args).get("plan_verdict")
    if not isinstance(verdict, str) or verdict not in VERDICTS:
        raise _refuse(f"metadata.plan_verdict of card {own} must be exactly approved or blocked.")
    claimed = _claimed_at(data, run_id, own)
    if _edited_after(data, claimed):
        raise _refuse(f"card {own} was edited after run {run_id} claimed it.")
    path = receipt_path(directory, board, own)
    if path is not None and path.exists():
        raise _refuse(f"card {own} already has a receipt.")
    if number == 2:
        first = read_receipt(directory, board, series)
        if first is None or first.get("series") != series or first.get("round") != 1:
            raise _refuse(f"card {own}: round 1 ({series}) has no receipt.")
    briefs = {}
    for brief in brief_ids:
        card = _read(runner, board, brief, "the brief")
        if _edited_after(card, claimed):
            raise _refuse(f"card {own}: brief {brief} was edited during the review.")
        text = _text(card["task"]["body"])
        if not text:
            raise _refuse(f"card {own}: brief {brief} has no body.")
        briefs[brief] = sha256(text)
    try:
        reserve(directory, board, series, number)
    except FileExistsError:
        raise _refuse(f"round {number} of series {series} is already taken.") from None
    except OSError as error:
        raise _refuse(f"could not reserve round {number} of series {series} ({type(error).__name__}).") from None
    return Round(series, number, verdict, sha256(body), briefs)


def in_scope(*, tool_name: Any, args: Any, session_source: Any, own_task: str, profile: Any, roles: Roles) -> bool:
    """Whether this `kanban_complete` is the reviewer's worker completing its own card."""
    if tool_name != COMPLETE_TOOL or session_source != WORKER_SESSION or not own_task:
        return False
    target = _text(args.get("task_id")) if isinstance(args, dict) else ""
    if target and target != own_task:
        return False
    try:
        return Role.REVIEW in roles(_text(profile))
    except Exception:
        return False


def gate(*, args: Any, own: str, board: str, run_id: str, directory: Path, runner: Runner) -> tuple[Optional[dict], Optional[Round]]:
    """(block directive, None) for a refused round, (None, round) for a reserved one, (None, None) for any other card."""
    try:
        found = check(args, own=own, board=board, run_id=run_id, directory=directory, runner=runner)
    except Refused as refusal:
        return _block(f"{refusal} Call kanban_complete again after you fix it, or call kanban_block."), None
    except Exception as error:
        return _block(f"conveyor: plan review: could not check the round ({type(error).__name__}), so it did not "
                      "complete the card. Call kanban_complete again with the same metadata."), None
    return None, found


def write_receipt(directory: Path, *, board: str, task: str, run_id: str, profile: str, found: Round,
                  attempts: list) -> None:
    """Write the receipt with an exclusive create. Raises OSError, ValueError or FileExistsError."""
    final = receipt_path(directory, board, task)
    if final is None:
        raise ValueError("unsafe receipt name")
    data = {
        "board": board, "task_id": task, "run_id": int(run_id), "profile": profile,
        "series": found.series, "round": found.number, "verdict": found.verdict,
        "body_sha256": found.body_sha256, "briefs": dict(found.briefs),
        "attempts": [list(item) for item in attempts],
    }
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    partial = directory / f".{final.name}.{os.getpid()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(partial, flags, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
        os.link(partial, final)
    finally:
        _discard(partial)


def _discard(partial: Path) -> None:
    """Remove the temporary file. A failure here never undoes or hides a receipt that was published."""
    try:
        partial.unlink(missing_ok=True)
    except OSError as error:
        log.warning("conveyor: plan review: could not remove a temporary file: %s", type(error).__name__)


# --- The rule for an implementer card: two receipts that approve its exact body ---------------------

PLAN_FIELD = "PLAN REVIEW"
DEFAULT_FAMILIES = {
    "anthropic": {"providers": ["claude-subscription-directsdk-experimental", "anthropic"],
                  "model_prefixes": ["claude-"]},
    "openai": {"providers": ["openai-codex", "openai"], "model_prefixes": ["gpt-", "o1", "o3", "o4"]},
}
FAMILIES = tuple(DEFAULT_FAMILIES)

Show = Callable[[str], Optional[str]]


def _name_list(value: Any) -> Optional[list[str]]:
    if not isinstance(value, list) or not value:
        return None
    names = [item.strip().lower() if isinstance(item, str) else "" for item in value]
    return names if all(names) else None


def _family_map(families: Any = None) -> dict[str, tuple[list[str], list[str]]]:
    """The valid `families` setting as {name: (providers, model prefixes)}, in lowercase. None is the default.

    Raises Refused for any other form. The message never holds a value of the setting.
    """
    if families is None:
        families = DEFAULT_FAMILIES
    invalid = _refuse("the families setting of the implementer profile is not a mapping of names to "
                      "providers and model_prefixes lists.")
    if not isinstance(families, dict) or not families:
        raise invalid
    found: dict[str, tuple[list[str], list[str]]] = {}
    for name, entry in families.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(entry, dict):
            raise invalid
        providers, prefixes = _name_list(entry.get("providers")), _name_list(entry.get("model_prefixes"))
        if providers is None or prefixes is None:
            raise invalid
        found[name] = (providers, prefixes)
    return found


def family(provider: Any, model: Any, families: Any = None) -> str:
    """The model family of an attempt, from the `families` map (None: the default), or "" when it is unknown.

    The provider must be listed (exact, trimmed, lowercase) by exactly one family, the model must start with a
    prefix of exactly one family, and both must be the same family. Raises Refused when the map is invalid.
    """
    mapping = _family_map(families)
    low_provider = provider.strip().lower() if isinstance(provider, str) else ""
    low_model = model.lower() if isinstance(model, str) else ""
    by_provider = {name for name, (providers, _) in mapping.items() if low_provider in providers}
    by_model = {name for name, (_, prefixes) in mapping.items() if any(low_model.startswith(p) for p in prefixes)}
    return next(iter(by_provider)) if len(by_provider) == 1 and by_provider == by_model else ""


def _is_int(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def _check_settings(settings: Any, families: Any = None) -> tuple[str, str]:
    """(reviewer, author family) of a valid `plan_review` setting, with the `families` map. Raises Refused."""
    known = _family_map(families)
    if not isinstance(settings, dict):
        raise _refuse("the plan_review setting of the profile is not a mapping.")
    reviewer = _text(settings.get("reviewer"))
    author = _text(settings.get("author_family"))
    if not reviewer:
        raise _refuse("the plan_review setting has no reviewer.")
    if author not in known:
        raise _refuse("the plan_review setting has no author_family that is a name in the families setting.")
    return reviewer, author


def _plan_ids(body: str, own: str) -> tuple[str, str]:
    found = _fields(body, PLAN_FIELD)
    if len(found) != 1:
        raise _refuse(f"card {own} must have exactly one {PLAN_FIELD} line and has {len(found)}.")
    ids = found[0][1].split()
    if len(ids) != 2 or not all(TASK_ID.fullmatch(item) for item in ids) or ids[0] == ids[1]:
        raise _refuse(f"the {PLAN_FIELD} line of card {own} must hold two different task ids "
                      "(t_ and 8 lowercase hex digits).")
    return ids[0], ids[1]


def _load_receipt(directory: Path, board: str, task: str) -> dict:
    data = read_receipt(directory, board, task)
    if data is None:
        raise _refuse(f"round {task} has no readable receipt.")
    return data


def _check_attempts(receipt: dict, task: str, author: str, families: Any = None) -> None:
    attempts = receipt.get("attempts")
    if not isinstance(attempts, list) or not attempts:
        raise _refuse(f"the receipt of round {task} records no model attempt.")
    for item in attempts:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise _refuse(f"the receipt of round {task} has a malformed model attempt.")
        kind = family(item[0], item[1], families)
        if not kind:
            raise _refuse(f"the receipt of round {task} has a model attempt of an unknown family.")
        if kind == author:
            raise _refuse(f"the receipt of round {task} has a model attempt on the author's family.")


def _round_card(show: Show, task: str) -> dict:
    text = show(task)
    data = _first_object(text) if isinstance(text, str) else None
    card = data.get("task") if isinstance(data, dict) else None
    if not isinstance(card, dict) or _text(card.get("id")) != task or not isinstance(card.get("body"), str):
        raise _refuse(f"could not read round card {task}.")
    if _text(card.get("status")) != "done":
        raise _refuse(f"round card {task} is not done.")
    return data


def _check_round_card(data: dict, receipt: dict, task: str, reviewer: str) -> None:
    run_id = receipt.get("run_id")
    runs = [item for item in data.get("runs") or [] if isinstance(item, dict)]
    run = next((item for item in runs if type(run_id) is int and item.get("id") == run_id), None)
    if run is None or _text(run.get("outcome")) != "completed" or _text(run.get("profile")) != reviewer:
        raise _refuse(f"round card {task} has no completed run of the reviewer that matches its receipt.")
    kinds = {event.get("kind") for event in _events(data) if event.get("run_id") == run_id}
    if not {"claimed", "worker_bound"} <= kinds:
        raise _refuse(f"the run of round {task} was not executed by a dispatched worker.")
    if sha256(data["task"]["body"]) != receipt.get("body_sha256"):
        raise _refuse(f"round card {task} changed after its receipt.")


def refusal(body: Any, *, task_id: str, board: str, show: Show, directory: Path, settings: Any,
            families: Any = None) -> str:
    """Why the card `task_id`, whose body is `body`, has no valid plan review; "" when it has one.

    Any error counts as a refusal. A message names a field and task ids, never text of a card.
    """
    try:
        reviewer, author = _check_settings(settings, families)
        text = body if isinstance(body, str) else ""
        first, second = _plan_ids(text, task_id)
        r1, r2 = _load_receipt(directory, board, first), _load_receipt(directory, board, second)
        if not (_is_int(r1.get("round"), 1) and r1.get("series") == first):
            raise _refuse(f"{first} is not round 1 of its own series.")
        if not (_is_int(r2.get("round"), 2) and r2.get("series") == first and r2.get("verdict") == "approved"):
            raise _refuse(f"{second} is not an approved round 2 of series {first}.")
        for task, receipt in ((first, r1), (second, r2)):
            if _text(receipt.get("profile")) != reviewer:
                raise _refuse(f"round {task} was not reviewed by the reviewer of the plan_review setting.")
            _check_attempts(receipt, task, author, families)
        cards = {first: _round_card(show, first), second: _round_card(show, second)}
        if first not in _parents(cards[second]):
            raise _refuse(f"round {second} does not have round {first} as a parent.")
        for task, receipt in ((first, r1), (second, r2)):
            _check_round_card(cards[task], receipt, task, reviewer)
        briefs = r2.get("briefs")
        if not isinstance(briefs, dict) or task_id not in briefs:
            raise _refuse(f"card {task_id} is not in the briefs of round {second}.")
        if briefs[task_id] != sha256(text):
            raise _refuse(f"card {task_id} changed after round {second} approved it.")
        return ""
    except Refused as refused:
        return str(refused)
    except Exception as error:
        return f"conveyor: plan review: could not check the plan review ({type(error).__name__})."


def card_refusal(*, task_id: str, board: str, show: Show, directory: Path, settings: Any, families: Any = None) -> str:
    """`refusal` for a card that is read through `show`. An unreadable card or an error is a refusal."""
    try:
        if not SAFE_NAME.fullmatch(board or "") or not TASK_ID.fullmatch(task_id or ""):
            return "conveyor: plan review: the board or the card id of this worker is not valid."
        text = show(task_id)
        data = _first_object(text) if isinstance(text, str) else None
        card = data.get("task") if isinstance(data, dict) else None
        if not isinstance(card, dict) or _text(card.get("id")) != task_id or not isinstance(card.get("body"), str):
            return f"conveyor: plan review: could not read card {task_id}."
        return refusal(card["body"], task_id=task_id, board=board, show=show, directory=directory, settings=settings,
                       families=families)
    except Exception as error:
        return f"conveyor: plan review: could not check the plan review ({type(error).__name__})."


def reader(runner: Runner, board: str) -> Show:
    """`show` for `refusal`: the text of `hermes kanban show --json`, or None when the command failed."""
    def show(task: str) -> Optional[str]:
        shown = runner(show_argv(board, task), TIMEOUT_SECONDS)
        return shown.stdout if shown.returncode == 0 else None
    return show


def process_runner(argv: list[str], timeout: int) -> CommandResult:
    """Run a command in a subprocess of this process. For a hook that runs where `ctx.dispatch_tool` has no session."""
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timed out: {argv[0]}")
    except OSError as error:
        return CommandResult(127, "", f"could not run {argv[0]}: {type(error).__name__}")
    return CommandResult(done.returncode, done.stdout, done.stderr)


def with_fallback(first: Runner, second: Runner) -> Runner:
    """A runner that asks `second` when `first` fails."""
    def run(argv: list[str], timeout: int) -> Any:
        found = first(argv, timeout)
        return found if found.returncode == 0 else second(argv, timeout)
    return run
