"""Derive wait episodes from Kanban events without IO or a wall clock."""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from math import isfinite
from typing import TypeGuard

PREFIX = "conveyor: repeated block: "

_OPENERS = {"blocked": "bloqueio", "block_loop_detected": "triage", "gave_up": "gave_up"}
_RELEASES = ("unblocked", "promoted", "promoted_manual")
_PHASES = ("ready", "review")
_TERMINAL = ("completed", "archived")
_KINDS = ("dependency", "needs_input", "capability", "transient")
_MISSING = object()

_Time = int | float
_Task = tuple[str, str]
_Payload = dict[str, object]
_Episode = dict[str, str | int | float | bool | None]


@dataclass(frozen=True)
class _Event:
    event_id: int
    kind: str
    payload: _Payload | None
    run_id: int | None
    created_at: _Time

    @property
    def classified_in_place(self) -> bool:
        return self.kind == "blocked" and (self.payload or {}).get("classified_in_place") is True

    @property
    def sticky(self) -> bool:
        return self.kind == "gave_up" and (self.payload or {}).get("sticky") is True

    def matches_duplicate(self, other: "_Event") -> bool:
        # Payload equality treats True and 1 as equal, but these flags do not.
        return (
            self == other
            and self.classified_in_place == other.classified_in_place
            and self.sticky == other.sticky
        )


@dataclass
class _History:
    events: dict[int, _Event] = field(default_factory=dict)
    issue: str | None = None

    def add(self, record: Mapping[str, object]) -> None:
        # A malformed record takes precedence over any conflicting key.
        event = _parse_event(record)
        if event is None:
            self.issue = "registro_invalido"
        elif self.issue is None:
            previous = self.events.setdefault(event.event_id, event)
            if previous is not event and not previous.matches_duplicate(event):
                self.issue = "chave_conflitante"


class _Idle(Enum):
    """States with no active episode."""

    EMPTY = auto()
    INITIAL = auto()
    PARKED = auto()
    IGNORE = auto()


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_time(value: object) -> TypeGuard[_Time]:
    # Integers are always finite; converting an arbitrary integer to float may overflow.
    return _is_int(value) or (isinstance(value, float) and isfinite(value))


def _parse_event(record: Mapping[str, object]) -> _Event | None:
    event_id = record.get("event_id")
    kind = record.get("kind")
    payload = record.get("payload", _MISSING)
    run_id = record.get("run_id", _MISSING)
    created_at = record.get("created_at")
    if not (
        _is_int(event_id)
        and event_id > 0
        and isinstance(kind, str)
        and (payload is None or isinstance(payload, dict))
        and (run_id is None or _is_int(run_id))
        and _is_time(created_at)
    ):
        return None
    return _Event(event_id, kind, payload, run_id, created_at)


def _label(value: object, allowed: tuple[str, ...]) -> str | None:
    """Return a known literal, never the value taken from the payload."""
    if isinstance(value, str):
        return next((label for label in allowed if value == label), None)
    return None


def _rewritten(payload: _Payload) -> bool:
    reason = payload.get("reason")
    return (isinstance(reason, str) and reason.startswith(PREFIX)) or payload.get("rekind_reason") is not None


def _elapsed(end: _Time, start: _Time) -> _Time | None:
    if end < start:
        return None
    if isinstance(end, int) and isinstance(start, int):
        return end - start

    # Subtract exact values before rounding. Equal int/float timestamps must
    # produce the same duration whichever copy survives deduplication.
    end_num, end_den = end.as_integer_ratio()
    start_num, start_den = start.as_integer_ratio()
    numerator = end_num * start_den - start_num * end_den
    denominator = end_den * start_den
    whole, remainder = divmod(numerator, denominator)
    if not remainder:
        return whole
    try:
        return numerator / denominator
    except OverflowError:
        # Beyond the float range, keep the nearest representable integer.
        twice = 2 * remainder
        return whole + (twice > denominator or (twice == denominator and whole % 2 == 1))


def _episode(task: _Task, event_id: int | None = None, issue: str | None = None) -> _Episode:
    board, task_id = task
    return {
        "board": board,
        "task_id": task_id,
        "inicio_event_id": event_id,
        "fim_event_id": None,
        "estado": "indeterminado" if issue is not None else "aberto",
        "tipo": None,
        "kind": None,
        "kind_reescrito": False,
        "fase": "desconhecida",
        "sticky": False,
        "liberado_event_id": None,
        "liberado_para": None,
        "fim": None,
        "motivo_indeterminado": issue,
        "bloqueio_ate_liberacao_s": None,
        "liberacao_ate_fim_s": None,
        "idade_s": None,
    }


@dataclass
class _Wait:
    episode: _Episode
    started_at: _Time
    released_at: _Time | None = None

    def release(self, event: _Event, target: str) -> None:
        self.released_at = event.created_at
        self.episode.update(
            liberado_event_id=event.event_id,
            liberado_para=target,
            bloqueio_ate_liberacao_s=_elapsed(event.created_at, self.started_at),
        )

    def close(self, event: _Event, ending: str) -> _Episode:
        self.episode.update(
            estado="fechado",
            fim_event_id=event.event_id,
            fim=ending,
            idade_s=_elapsed(event.created_at, self.started_at),
        )
        if ending == "claimed" and self.released_at is not None:
            self.episode["liberacao_ate_fim_s"] = _elapsed(event.created_at, self.released_at)
        return self.episode

    def indeterminate(self, issue: str) -> _Episode:
        self.episode.update(estado="indeterminado", motivo_indeterminado=issue)
        return self.episode

    def measure_open(self, now: _Time) -> _Episode:
        self.episode["idade_s"] = _elapsed(now, self.started_at)
        if self.released_at is not None:
            self.episode["liberacao_ate_fim_s"] = _elapsed(now, self.released_at)
        return self.episode


def _open_wait(task: _Task, event: _Event, payload: _Payload) -> _Wait:
    gave_up = event.kind == "gave_up"
    status_key = "retry_status" if gave_up else "source_status"
    episode = _episode(task, event.event_id)
    episode.update(
        tipo=_OPENERS[event.kind],
        kind=None if gave_up else _label(payload.get("kind"), _KINDS),
        kind_reescrito=_rewritten(payload),
        fase=_label(payload.get(status_key), _PHASES) or "desconhecida",
        sticky=event.sticky,
    )
    return _Wait(episode, event.created_at)


def _task_episodes(task: _Task, events: Iterable[_Event], now: _Time) -> Iterator[_Episode]:
    idle = _Idle.EMPTY
    wait: _Wait | None = None
    for event in events:
        kind = event.kind
        payload = event.payload or {}
        target = payload.get("status")
        phase = _label(target, _PHASES)
        status_changed_to_runnable = kind == "status" and phase is not None
        terminal = _label(kind, _TERMINAL)
        classified = event.classified_in_place

        if wait is not None:
            if terminal is not None:
                yield wait.close(event, terminal)
                wait = None
                continue
            if wait.released_at is not None:
                if kind == "claimed":
                    yield wait.close(event, "claimed")
                    wait = None
                    continue
                if kind not in _OPENERS:
                    continue  # In particular, keep the first release.
                yield wait.close(event, "rebloqueado")
                wait = None
                # Reprocess the same event below, as if the task were empty.
            else:
                if classified:
                    wait.episode["kind"] = _label(payload.get("kind"), _KINDS)
                    if _rewritten(payload):
                        wait.episode["kind_reescrito"] = True
                elif kind in ("blocked", "block_loop_detected"):
                    yield wait.indeterminate("bloqueio_duplicado")
                    wait = None
                    idle = _Idle.IGNORE
                elif kind == "claimed":
                    yield wait.indeterminate("claim_sem_liberacao")
                    wait = None
                elif kind in _RELEASES or kind == "status":
                    if kind in _RELEASES and target is None:
                        phase = "ready"
                    if phase is not None:
                        wait.release(event, phase)
                continue

        if idle is _Idle.IGNORE:
            if terminal is not None or kind == "claimed":
                idle = _Idle.EMPTY
        elif idle is _Idle.INITIAL:
            if classified:
                idle = _Idle.EMPTY
                wait = _open_wait(task, event, payload)
            elif kind in _RELEASES or kind == "specified" or terminal is not None or status_changed_to_runnable:
                idle = _Idle.EMPTY
        elif idle is _Idle.PARKED:
            if kind in _RELEASES or kind == "claimed" or terminal is not None or status_changed_to_runnable:
                idle = _Idle.EMPTY
        elif kind == "blocked" and "actor" in payload and "kind" not in payload:
            idle = _Idle.INITIAL
        elif kind in _OPENERS:
            wait = _open_wait(task, event, payload)
        elif kind == "unblocked":
            yield _episode(task, event.event_id, "liberacao_sem_bloqueio")
        elif kind == "scheduled":
            idle = _Idle.PARKED

    if wait is not None:
        yield wait.measure_open(now)


def derive_waits(events: Iterable[object], now: _Time) -> dict[str, list[_Episode] | int]:
    """Return ordered wait episodes and a count of records lacking a task identity.

    An identified task with malformed or conflicting events gets a single
    indeterminate episode instead of a partial history. Payload text is never
    returned, and durations use timestamps only, not the order of arrival.
    """
    if not _is_time(now):
        raise ValueError("now must be a finite int or float")

    histories: dict[_Task, _History] = {}
    rejected = 0
    for record in events:
        if not isinstance(record, Mapping):
            rejected += 1
            continue
        board, task_id = record.get("board"), record.get("task_id")
        if not (isinstance(board, str) and board and isinstance(task_id, str) and task_id):
            rejected += 1
            continue
        task = (board, task_id)
        if task not in histories:
            histories[task] = _History()
        histories[task].add(record)

    episodes: list[_Episode] = []
    for task in sorted(histories):
        history = histories[task]
        if history.issue is not None:
            episodes.append(_episode(task, issue=history.issue))
        else:
            ordered_events = (history.events[event_id] for event_id in sorted(history.events))
            episodes.extend(_task_episodes(task, ordered_events, now))
    return {"episodios": episodes, "rejeitados": rejected}
