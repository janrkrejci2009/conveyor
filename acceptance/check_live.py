#!/usr/bin/env python3
"""Acceptance checks that read what Hermes and GitHub recorded, never the plugin's code paths.

`chain` checks that a done card went through two or more reviewers. `merge` checks that its
pull request is merged at the approved commit. `board` checks that a card a person created
reached main by itself. Each check is a pure function over parsed data. The `hermes` CLI, `gh`
and the session databases (opened read-only) are read at the edge only.

Exit codes: 0 every fact holds, 1 a fact does not hold, 2 no card to check or data unreadable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

HOP = re.compile(r"^conveyor: approved by (\S+) at ([0-9a-f]{7,40}); the implementer hands the card to (\S+)$")
HOP_PREFIX = "conveyor: approved by"
SHA = re.compile(r"^[0-9a-f]{40}$")
MERGED = "MERGED"
HEAD_CHANGED = "head-changed"
TIMEOUT_SECONDS = 60

NO_CARD, FAILED, PASSED = 2, 1, 0


@dataclass(frozen=True)
class Fact:
    name: str
    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class Run:
    id: int
    profile: str
    outcome: str
    metadata: Mapping[str, Any]
    session_id: str
    db: str


@dataclass(frozen=True)
class Event:
    kind: str
    run_id: Optional[int]
    payload: Mapping[str, Any]


@dataclass(frozen=True)
class Card:
    id: str
    status: str
    runs: tuple[Run, ...]
    events: tuple[Event, ...]

    def events_of(self, kind: str) -> tuple[Event, ...]:
        return tuple(event for event in self.events if event.kind == kind)


@dataclass(frozen=True)
class Hop:
    """A `conveyor: approved by` return: one reviewer's approval that passed the card on."""
    reviewer: str
    head_sha: str
    next_reviewer: str


@dataclass(frozen=True)
class PrView:
    state: str
    merge_commit: str
    head_sha: str


def _dict(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def parse_card(data: Any) -> Card:
    """Raises ValueError for output that is not a `hermes kanban show --json` card."""
    try:
        task, raw_runs, raw_events = data["task"], data["runs"], data["events"]
        events = tuple(Event(_text(item["kind"]), item.get("run_id"), _dict(item.get("payload"))) for item in raw_events)
        sessions = {event.run_id: event.payload for event in events if event.kind == "owner_admitted"}
        runs = tuple(
            Run(int(item["id"]), _text(item["profile"]), _text(item.get("outcome")), _dict(item.get("metadata")),
                _text(_dict(sessions.get(item["id"])).get("session_id")), _text(_dict(sessions.get(item["id"])).get("db")))
            for item in sorted(raw_runs, key=lambda run: run["id"]))
        return Card(_text(task["id"]), _text(task["status"]), runs, events)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError(f"not a card: {error!r}") from error


def implementer_of(card: Card) -> str:
    created = card.events_of("created")
    assignee = _text(created[0].payload.get("assignee")) if created else ""
    return assignee or (card.runs[0].profile if card.runs else "")


def reviewers_of(card: Card) -> tuple[str, ...]:
    """The profiles that ran the card other than its implementer, in order of first run."""
    implementer = implementer_of(card)
    seen: list[str] = []
    for run in card.runs:
        if run.profile != implementer and run.profile not in seen:
            seen.append(run.profile)
    return tuple(seen)


def final_run(card: Card) -> Optional[Run]:
    done = [run for run in card.runs if run.outcome == "completed"]
    return done[-1] if done else None


def hops_of(card: Card) -> tuple[Hop, ...]:
    hops = []
    for event in card.events_of("changes_requested"):
        match = HOP.match(_text(event.payload.get("reason")))
        if match:
            hops.append(Hop(match[1], match[2], match[3]))
    return tuple(hops)


def went_through_chain(card: Card) -> bool:
    return card.status == "done" and len(reviewers_of(card)) >= 2


def created_by_person(card: Card) -> bool:
    created = card.events_of("created")
    return bool(created) and not created[0].payload.get("creator_task_id")


def pull_request_of(card: Card) -> str:
    final = final_run(card)
    if final and _text(final.metadata.get("pr")):
        return _text(final.metadata["pr"])
    for run in reversed(card.runs):
        if _text(run.metadata.get("pr")):
            return _text(run.metadata["pr"])
    return ""


def approved_head_of(card: Card) -> str:
    final = final_run(card)
    return _text(final.metadata.get("approved_head_sha")) if final else ""


def check_chain(card: Card, models: Mapping[int, Optional[str]]) -> list[Fact]:
    """`models` maps a run id to the model of its session, or None when it could not be read."""
    implementer = implementer_of(card)
    final = final_run(card)
    hops = hops_of(card)
    facts = [Fact("card is done", card.status == "done", f"status is {card.status!r}")]

    approved = [run.id for run in card.runs if run.profile == implementer
                and (run.outcome == "completed" or run.metadata.get("review_outcome") == "approved")]
    facts.append(Fact(f"the implementer {implementer!r} never completed or approved the card", not approved,
                      f"implementer run(s) {approved} completed or approved it"))

    final_sha = approved_head_of(card)
    final_ok = (final is not None and final.metadata.get("review_outcome") == "approved"
                and bool(SHA.match(final_sha)) and final.profile != implementer)
    same = tuple(hop for hop in hops if hop.head_sha == final_sha)
    names = [hop.reviewer for hop in same] + ([final.profile] if final else [])
    facts.append(Fact(
        "two or more distinct reviewers approved the same head commit",
        final_ok and len(names) >= 2 and len(set(names)) == len(names) and implementer not in names,
        f"final run approved {final_sha or 'nothing'}; approvals at that commit by {names}"))

    proof = final.metadata.get("conveyor_chain") if final else None
    proof = proof if isinstance(proof, Mapping) else {}
    passed_on = [hop.next_reviewer for hop in same] == names[1:]
    in_order = (list(proof.get("approvals") or []) == names == list(proof.get("chain") or [])
                and proof.get("head_sha") == final_sha)
    facts.append(Fact("the approvals came in review order, each handing the card to the next reviewer",
                      passed_on and in_order,
                      f"hops {[(hop.reviewer, hop.next_reviewer) for hop in same]}, reviewers {names}, "
                      f"completion proof {dict(proof)}"))

    facts.append(_returns_fact(card, implementer))

    review_models = {models.get(run.id) for run in card.runs if run.profile != implementer}
    work_models = {models.get(run.id) for run in card.runs if run.profile == implementer}
    unknown = None in review_models or None in work_models
    facts.append(Fact("every review run's session model differs from every implementation run's session model",
                      not unknown and bool(review_models) and bool(work_models) and not (review_models & work_models),
                      f"review models {sorted(map(str, review_models))}, implementation models {sorted(map(str, work_models))}"))
    return facts


def _returns_fact(card: Card, implementer: str) -> Fact:
    name = "every return went back to the implementer"
    for event in card.events_of("changes_requested"):
        recorded = _text(event.payload.get("implementer"))
        if recorded != implementer:
            return Fact(name, False, f"a return after run {event.run_id} records the implementer {recorded!r}, not {implementer!r}")
        if _text(event.payload.get("reason")).startswith(HOP_PREFIX):
            continue
        following = [run for run in card.runs if event.run_id is not None and run.id > event.run_id]
        if not following or following[0].profile != implementer:
            got = following[0].profile if following else "no run"
            return Fact(name, False, f"the run after the return of run {event.run_id} belongs to {got!r}, not {implementer!r}")
    return Fact(name, True)


def check_merge(card: Card, view: Optional[PrView]) -> list[Fact]:
    url, approved = pull_request_of(card), approved_head_of(card)
    facts = [Fact("the card records a pull request", bool(url), "no run carries metadata.pr"),
             Fact("the last reviewer recorded approved_head_sha", bool(SHA.match(approved)), f"approved_head_sha is {approved!r}")]
    if view is None:
        return facts + [Fact("the pull request could be read on GitHub", False, f"gh pr view {url} failed")]
    return facts + [
        Fact("the pull request is MERGED on GitHub", view.state == MERGED, f"state is {view.state!r}"),
        Fact("GitHub recorded a merge commit", bool(view.merge_commit), "mergeCommit is empty"),
        Fact("the merged head equals the last reviewer's approved_head_sha", view.head_sha == approved,
             f"merged head {view.head_sha!r}, approved {approved!r}")]


def check_refused(card: Card, view: Optional[PrView], failures: Sequence[Mapping[str, Any]]) -> list[Fact]:
    url = pull_request_of(card)
    codes = [_text(entry.get("code")) for entry in failures]
    facts = [Fact("the refused card records a pull request", bool(url), "no run carries metadata.pr")]
    if view is None:
        facts.append(Fact("the refused card's pull request could be read on GitHub", False, f"gh pr view {url} failed"))
    else:
        facts.append(Fact("the refused card's pull request is not merged", view.state != MERGED, f"state is {view.state!r}"))
    facts.append(Fact(f"the merge queue recorded the refused card with code {HEAD_CHANGED!r}", HEAD_CHANGED in codes,
                      f"failed entries carry codes {codes}"))
    return facts


def check_person(card: Card) -> list[Fact]:
    return [Fact("a person created the card (event created, no creator_task_id)", created_by_person(card),
                 "the created event names a creator card, or there is none")]


def first_failure(facts: Sequence[Fact]) -> Optional[Fact]:
    return next((fact for fact in facts if not fact.ok), None)


def parse_view(text: str) -> Optional[PrView]:
    try:
        data = json.loads(text)
        return PrView(_text(data["state"]), _text(_dict(data.get("mergeCommit")).get("oid")), _text(data["headRefOid"]))
    except (ValueError, KeyError, TypeError):
        return None


def hermes_root(env: Optional[Mapping[str, str]] = None) -> Path:
    source = os.environ if env is None else env
    home = Path(source.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    return home.parent.parent if home.parent.name == "profiles" else home


def read_failures(root: Path, board: str, task: str) -> list[Mapping[str, Any]]:
    directory = root / "plugin-data" / "conveyor" / "merge-queue" / "failed"
    entries = []
    for path in sorted(directory.glob(f"{board}--{task}*.json")):
        try:
            entries.append(_dict(json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    return entries


def session_model(db: str, session_id: str) -> Optional[str]:
    if not db or not session_id:
        return None
    try:
        connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            row = connection.execute("select model from sessions where id = ?", (session_id,)).fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return None
    return _text(row[0]) or None if row else None


Runner = Callable[[list[str]], "subprocess.CompletedProcess[str]"]


def run_command(argv: list[str]) -> "subprocess.CompletedProcess[str]":
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(argv, 127, "", str(error))


class Unreadable(Exception):
    pass


def kanban(runner: Runner, board: str, *args: str) -> Any:
    result = runner(["hermes", "kanban", "--board", board, *args, "--json"])
    try:
        return json.loads(result.stdout)
    except ValueError as error:
        raise Unreadable(f"hermes kanban --board {board} {' '.join(args)} gave no JSON (exit {result.returncode})") from error


def load_card(runner: Runner, board: str, task: str) -> Card:
    try:
        return parse_card(kanban(runner, board, "show", task))
    except ValueError as error:
        raise Unreadable(f"card {task} on board {board}: {error}") from error


def done_cards(runner: Runner, board: str) -> list[str]:
    listed = kanban(runner, board, "list", "--status", "done")
    if not isinstance(listed, list):
        raise Unreadable(f"board {board}: the list is not a JSON array")
    listed = [item for item in listed if isinstance(item, dict) and item.get("id")]
    listed.sort(key=lambda item: item.get("completed_at") or 0, reverse=True)
    return [item["id"] for item in listed]


def newest(runner: Runner, board: str, wanted: Callable[[Card], bool]) -> Optional[Card]:
    for task in done_cards(runner, board):
        card = load_card(runner, board, task)
        if wanted(card):
            return card
    return None


def models_of(card: Card, reader: Callable[[str, str], Optional[str]] = session_model) -> dict[int, Optional[str]]:
    return {run.id: reader(run.db, run.session_id) for run in card.runs}


def view_of(runner: Runner, url: str) -> Optional[PrView]:
    if not url:
        return None
    result = runner(["gh", "pr", "view", url, "--json", "state,mergeCommit,headRefOid"])
    return parse_view(result.stdout) if result.returncode == 0 else None


def pick(runner: Runner, board: str, task: Optional[str], wanted: Callable[[Card], bool], what: str) -> Card:
    card = load_card(runner, board, task) if task else newest(runner, board, wanted)
    if card is None:
        raise Unreadable(f"no done card on board {board} {what}")
    return card


Stage = Callable[[], list[Fact]]


def evaluate(stages: Sequence[Stage], out: Callable[[str], None] = print) -> int:
    """Run the stages in order and print each fact. Stop at the first fact that does not hold."""
    for stage in stages:
        for fact in stage():
            if not fact.ok:
                out(f"FAIL {fact.name}: {fact.detail}")
                return FAILED
            out(f"ok   {fact.name}")
    return PASSED


def run_chain(runner: Runner, board: str, task: Optional[str], out: Callable[[str], None] = print) -> int:
    card = pick(runner, board, task, went_through_chain, "that went through two or more reviewers")
    out(f"card {card.id} on board {board}")
    return evaluate([lambda: check_chain(card, models_of(card))], out)


def merge_stages(runner: Runner, board: str, card: Card, refused: Optional[str], root: Path) -> list[Stage]:
    stages: list[Stage] = [lambda: check_merge(card, view_of(runner, pull_request_of(card)))]
    if refused:
        other = load_card(runner, board, refused)
        stages.append(lambda: check_refused(other, view_of(runner, pull_request_of(other)),
                                            read_failures(root, board, other.id)))
    return stages


def run_merge(runner: Runner, board: str, task: Optional[str], refused: Optional[str], root: Path,
              out: Callable[[str], None] = print) -> int:
    card = pick(runner, board, task, lambda candidate: bool(pull_request_of(candidate)), "with a pull request")
    out(f"card {card.id} on board {board}")
    return evaluate(merge_stages(runner, board, card, refused, root), out)


def run_board(runner: Runner, board: str, root: Path, out: Callable[[str], None] = print) -> int:
    card = pick(runner, board, None, lambda _: True, "")
    out(f"newest done card {card.id} on board {board}")
    stages: list[Stage] = [lambda: check_person(card), lambda: check_chain(card, models_of(card))]
    return evaluate(stages + merge_stages(runner, board, card, None, root), out)


def main(argv: Optional[Sequence[str]] = None, runner: Runner = run_command) -> int:
    parser = argparse.ArgumentParser(prog="check_live.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("chain", "merge", "board"):
        command = commands.add_parser(name)
        command.add_argument("--board", required=True)
        if name != "board":
            command.add_argument("--card")
        if name == "merge":
            command.add_argument("--refused", metavar="ID")
    args = parser.parse_args(argv)
    try:
        if args.command == "chain":
            return run_chain(runner, args.board, args.card)
        if args.command == "merge":
            return run_merge(runner, args.board, args.card, args.refused, hermes_root())
        return run_board(runner, args.board, hermes_root())
    except Unreadable as error:
        print(f"cannot check: {error}", file=sys.stderr)
        return NO_CARD


if __name__ == "__main__":
    sys.exit(main())
