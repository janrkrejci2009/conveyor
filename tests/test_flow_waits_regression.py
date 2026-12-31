"""In-memory regression cases; each test takes less than one second."""

from collections import defaultdict

import pytest


def _derive(events, now):
    from conveyor.flow_waits import derive_waits

    return derive_waits(events, now)


def _event(event_id, kind, payload=None):
    return {
        "board": "b-um",
        "task_id": "t_00000001",
        "event_id": event_id,
        "run_id": None,
        "kind": kind,
        "payload": payload,
        "created_at": event_id,
    }


def test_invalid_now_is_rejected_before_the_iterable_is_opened():
    class UnreadableEvents:
        def __iter__(self):
            pytest.fail("events were read before now was validated")

    with pytest.raises(ValueError):
        _derive(UnreadableEvents(), None)


def test_structured_payload_values_do_not_become_labels_or_release_targets():
    blocked = _event(1, "blocked", {"kind": ["dependency"], "source_status": {"status": "review"}})
    not_released = _event(2, "unblocked", {"status": ["ready"]})
    episode, = _derive([blocked, not_released], 5)["episodios"]

    assert (episode["kind"], episode["fase"], episode["liberado_event_id"]) == (None, "desconhecida", None)


def test_iteration_failure_propagates_and_a_retry_uses_only_its_own_events():
    blocked = _event(1, "blocked", {"kind": "dependency"})

    def interrupted_events():
        yield blocked
        raise RuntimeError("interrupted event stream")

    with pytest.raises(RuntimeError, match="^interrupted event stream$"):
        _derive(interrupted_events(), 5)

    episode, = _derive([blocked], 5)["episodios"]
    assert (episode["estado"], episode["kind"], episode["idade_s"]) == ("aberto", "dependency", 4)
    assert blocked == _event(1, "blocked", {"kind": "dependency"})


def test_missing_key_in_defaultdict_stays_missing_and_marks_only_its_task_invalid():
    blocked = _event(1, "blocked")
    partial = defaultdict(lambda: None, _event(2, "unblocked"))
    del partial["payload"]
    other = dict(blocked, board="b-dois")

    first, second = _derive([blocked, partial, other], 5)["episodios"]

    assert first["board"] == "b-dois" and first["estado"] == "aberto"
    assert second["estado"] == "indeterminado" and second["motivo_indeterminado"] == "registro_invalido"
    assert "payload" not in partial


@pytest.mark.parametrize(
    ("start", "now", "other_age"),
    [
        pytest.param(2**53 + 1, float(2**53), 2**53 - 1, id="rounding"),
        pytest.param(10**400, 5.0, 4, id="overflow"),
    ],
)
def test_negative_duration_keeps_other_board_intact(start, now, other_age):
    blocked = dict(_event(1, "blocked"), created_at=start)
    other = dict(_event(1, "blocked"), board="b-dois")

    result = _derive([blocked, other], now)

    assert result["rejeitados"] == 0
    assert [(e["board"], e["estado"], e["idade_s"]) for e in result["episodios"]] == [
        ("b-dois", "aberto", other_age),
        ("b-um", "aberto", None),
    ]


def test_equal_timestamp_duplicates_keep_durations_in_both_orders():
    start = 2**53
    blocked = dict(_event(1, "blocked"), created_at=start)
    released = dict(_event(2, "unblocked"), created_at=start + 1)
    claimed = dict(_event(3, "claimed"), created_at=start + 2)
    events = [blocked, released, claimed]
    duplicates = [dict(blocked, created_at=float(start)), dict(claimed, created_at=float(start + 2))]

    expected = _derive(events, start + 3)
    episode, = expected["episodios"]
    assert (episode["bloqueio_ate_liberacao_s"], episode["liberacao_ate_fim_s"], episode["idade_s"]) == (1, 1, 2)
    assert _derive(events + duplicates, start + 3) == expected
    assert _derive(reversed(events + duplicates), start + 3) == expected


@pytest.mark.parametrize(
    ("start", "now", "expected"),
    [
        pytest.param(float(2**53), 2**53 + 1, 1, id="lost-integer"),
        pytest.param(-(2**53 + 1), -1.5, float(2**53), id="single-rounding"),
        pytest.param(-10**400, 1.75, 10**400 + 2, id="beyond-float-range"),
    ],
)
def test_mixed_timestamp_duration_does_not_convert_absolute_integers_to_float(start, now, expected):
    blocked = dict(_event(1, "blocked"), created_at=start)

    episode, = _derive([blocked], now)["episodios"]

    assert episode["idade_s"] == expected
