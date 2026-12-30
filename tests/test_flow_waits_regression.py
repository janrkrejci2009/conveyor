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
