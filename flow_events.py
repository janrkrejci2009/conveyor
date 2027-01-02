"""Classify review returns from recorded Kanban history.

This measures only `changes_requested`, not all rework: the third return
becomes `kanban_block` and is not counted here. The count differs from
`improvement.py` and `escalation.py`, which count `conveyor:` returns whose
text does not start with `conveyor: approved by`. Those counters are unchanged.

`repasse_aprovacao` means only that a reviewer passed the card to the next
reviewer, not that the card was finally approved or integrated. An approval
followed by a new commit before the next handoff is `repasse_nao_confirmado`.
The evidence is the consistency of Kanban records, not a signature.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import NamedTuple, Protocol, TypedDict, TypeVar

from .flow_waits import _parse_event
from .merge import CHANGES_REQUESTED, REVIEW_REQUESTED, Run, relay_reason, required_handoff

_Task = tuple[str, str]
_Outcome = tuple[str, str | None]
_Record = TypeVar("_Record")
_MISSING = object()


class _Return(TypedDict):
    board: str
    task_id: str
    run_id: int | None
    event_id: int | None
    classe: str
    motivo: str | None


class _Result(TypedDict):
    retornos: list[_Return]
    rejeitados: int


class _ReviewEvent(Protocol):
    """The fields used from an event parsed by the wait classifier."""

    @property
    def event_id(self) -> int: ...
    @property
    def kind(self) -> str: ...
    @property
    def payload(self) -> dict[str, object] | None: ...
    @property
    def run_id(self) -> int | None: ...


class _RunRecord(NamedTuple):
    run_id: int
    profile: str | None
    outcome: str | None
    summary: str | None
    metadata: dict[str, object] | None

    def as_run(self) -> Run:
        return Run(self.profile or "", self.outcome or "", self.metadata or {}, self.run_id, self.summary or "")


def _parse_run(record: Mapping[str, object]) -> _RunRecord | None:
    run_id = record.get("run_id")
    profile = record.get("profile", _MISSING)
    outcome = record.get("outcome", _MISSING)
    summary = record.get("summary", _MISSING)
    metadata = record.get("metadata", _MISSING)
    if not (
        isinstance(run_id, int) and not isinstance(run_id, bool) and run_id > 0
        and (profile is None or isinstance(profile, str))
        and (outcome is None or isinstance(outcome, str))
        and (summary is None or isinstance(summary, str))
        and (metadata is None or isinstance(metadata, dict))
    ):
        return None
    return _RunRecord(run_id, profile, outcome, summary, metadata)


def _collect(
    records: Iterable[object],
    parse: Callable[[Mapping[str, object]], _Record | None],
    key: Callable[[_Record], int],
    issues: dict[_Task, str],
) -> tuple[dict[_Task, dict[int, _Record]], int]:
    histories: dict[_Task, dict[int, _Record]] = defaultdict(dict)
    rejected = 0
    for record in records:
        if not isinstance(record, Mapping):
            rejected += 1
            continue
        board, task_id = record.get("board"), record.get("task_id")
        if not (isinstance(board, str) and board and isinstance(task_id, str) and task_id):
            rejected += 1
            continue
        task = (board, task_id)
        parsed = parse(record)
        # Keep validating even after a conflict: invalid records take precedence.
        if parsed is None:
            issues[task] = "registro_invalido"
        elif task not in issues:
            previous = histories[task].setdefault(key(parsed), parsed)
            if not previous == parsed:
                issues[task] = "chave_conflitante"
    return histories, rejected


def _coherent_reason(run: _RunRecord, payload: dict[str, object]) -> str | None:
    reason, reviewer = payload.get("reason"), payload.get("reviewer")
    if (
        run.outcome == CHANGES_REQUESTED
        and isinstance(reason, str) and (text := reason.strip())
        and isinstance(reviewer, str) and reviewer.strip()
        and run.profile is not None and run.profile.casefold() == reviewer.casefold()
        and run.summary is not None and run.summary.strip() == text
    ):
        return text
    return None


def _classify_relay(
    run: _RunRecord, reason: str, bound: bool, next_send: _ReviewEvent | None, runs: Sequence[Run],
) -> _Outcome:
    prior = required_handoff([item for item in runs if item.id < run.run_id])
    if prior is None or not prior.valid:
        return "indeterminado", "retorno_conveyor"

    chain = tuple(name.casefold() for name in prior.chain)
    profile = (run.profile or "").casefold()
    if profile not in chain[:-1]:
        return "indeterminado", "retorno_conveyor"
    index = chain.index(profile)
    following = prior.chain[index + 1]
    expected = relay_reason(prior.chain[index], prior.head_sha, following)
    if reason.casefold() != expected.casefold():
        return "indeterminado", "retorno_conveyor"
    if not bound:
        return "indeterminado", "sem_prova_de_revisao"
    if next_send is None:
        return "indeterminado", "repasse_pendente"

    send_id = next_send.run_id
    reviewer = (next_send.payload or {}).get("reviewer")
    if send_id is not None and send_id > run.run_id and isinstance(reviewer, str):
        through_send = [item for item in runs if item.id <= send_id]
        sent = required_handoff(through_send)
        if (
            sent is not None and through_send[sent.index].id == send_id
            and tuple(name.casefold() for name in sent.chain) == chain
            and sent.head_sha.casefold() == prior.head_sha.casefold()
            and reviewer.casefold() == following.casefold()
        ):
            return "repasse_aprovacao", None
    return "indeterminado", "repasse_nao_confirmado"


def _classify_return(
    event: _ReviewEvent, run: _RunRecord | None, repeated: bool, review_claim: bool, bound: bool,
    next_send: _ReviewEvent | None, runs: Sequence[Run],
) -> _Outcome:
    if run is None:
        return "indeterminado", "sem_par"
    reason = _coherent_reason(run, event.payload or {})
    if repeated or reason is None:
        return "indeterminado", "inconsistente"
    if not review_claim:
        return "indeterminado", "sem_prova_de_revisao"
    if not reason.casefold().startswith("conveyor:"):
        return "devolucao", None
    return _classify_relay(run, reason, bound, next_send, runs)


def _row(task: _Task, run_id: int | None, event_id: int | None, outcome: _Outcome) -> _Return:
    board, task_id = task
    label, reason = outcome
    return _Return(board=board, task_id=task_id, run_id=run_id, event_id=event_id, classe=label, motivo=reason)


def _task_returns(
    task: _Task, events: Iterable[_ReviewEvent], runs: Mapping[int, _RunRecord],
) -> Iterator[_Return]:
    ordered = sorted(events, key=lambda event: event.event_id)
    return_counts = Counter(event.run_id for event in ordered if event.kind == CHANGES_REQUESTED)
    if not return_counts and not any(run.outcome == CHANGES_REQUESTED for run in runs.values()):
        return

    handoff_runs = [runs[run_id].as_run() for run_id in sorted(runs)]
    sends = (event for event in ordered if event.kind == REVIEW_REQUESTED)
    next_send = next(sends, None)
    review_claims: dict[int | None, bool] = {}
    bound_runs: set[int | None] = set()
    for event in ordered:
        run_id = event.run_id
        if event.kind == "claimed":
            review_claims[run_id] = (event.payload or {}).get("source_status") == "review"
        elif event.kind == "worker_bound":
            bound_runs.add(run_id)
        elif event.kind == CHANGES_REQUESTED:
            # Advance by event id, not by the run named in the send. A bad first send still counts.
            while next_send is not None and next_send.event_id < event.event_id:
                next_send = next(sends, None)
            outcome = _classify_return(
                event, runs.get(run_id) if run_id is not None else None, return_counts[run_id] > 1,
                review_claims.get(run_id, False), run_id in bound_runs, next_send, handoff_runs,
            )
            yield _row(task, run_id, event.event_id, outcome)

    for run_id, run in runs.items():
        if run.outcome == CHANGES_REQUESTED and run_id not in return_counts:
            yield _row(task, run_id, None, ("indeterminado", "sem_par"))


def _sort_key(row: _Return) -> tuple[str, str, bool, int, bool, int]:
    run_id, event_id = row["run_id"], row["event_id"]
    return row["board"], row["task_id"], run_id is None, run_id or 0, event_id is None, event_id or 0


def derive_returns(events: Iterable[object], runs: Iterable[object]) -> _Result:
    """Return ordered classifications and a count of records without a task identity."""
    issues: dict[_Task, str] = {}
    by_event, rejected_events = _collect(events, _parse_event, lambda event: event.event_id, issues)
    by_run, rejected_runs = _collect(runs, _parse_run, lambda run: run.run_id, issues)

    returns: list[_Return] = []
    for task in by_event.keys() | by_run.keys() | issues.keys():
        if task in issues:
            returns.append(_row(task, None, None, ("indeterminado", issues[task])))
        else:
            returns.extend(_task_returns(task, by_event.get(task, {}).values(), by_run.get(task, {})))
    return {"retornos": sorted(returns, key=_sort_key), "rejeitados": rejected_events + rejected_runs}
