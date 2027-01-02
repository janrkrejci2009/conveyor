"""Andon edge cases using invented data; each test takes less than a second."""

from copy import deepcopy

import pytest

from conveyor.flow_waits import derive_waits


def _card(task_id="t_00000001", **fields):
    return {"board": "sample-board", "task_id": task_id, "status": "blocked", **fields}


def _events(*sticky_flags):
    return [
        {
            "board": "sample-board", "task_id": "t_00000001", "kind": "gave_up",
            "event_id": number, "run_id": None, "created_at": number * 10,
            "payload": {"retry_status": "ready", "sticky": sticky},
        }
        for number, sticky in enumerate(sticky_flags, start=1)
    ]


def test_repeated_gave_up_keeps_first_wait_without_duplicating_it():
    from conveyor.flow_andon import classify

    tasks = [_card(assignee="sample-dev")]
    episodes = derive_waits(_events(False, True), 1810)["episodios"]
    team = ["sample-dev"]
    expected = {
        "incidentes": [{
            "board": "sample-board", "task_id": "t_00000001", "inicio_event_id": 1,
            "responsavel": "sample-dev", "evidencia": "gave_up", "faixa": "30m", "idade_s": 1800,
        }],
        "nao_acionavel": [],
        "desconhecido": [],
    }
    assert classify(tasks, episodes, team) == expected
    assert classify(tasks, episodes, team) == expected


def test_missing_assignee_is_reported_as_unknown():
    from conveyor.flow_andon import classify

    episodes = derive_waits(_events(False), 20)["episodios"]
    assert classify([_card()], episodes, ["sample-dev"]) == {
        "incidentes": [],
        "nao_acionavel": [],
        "desconhecido": [{
            "board": "sample-board", "task_id": "t_00000001", "inicio_event_id": 1,
            "motivo": "sem_responsavel", "idade_s": 10,
        }],
    }


def test_malformed_age_fails_visibly_without_changing_good_data():
    from conveyor.flow_andon import classify

    good, = derive_waits(_events(False), 20)["episodios"]
    tasks = [_card(assignee="sample-dev"), _card("t_00000002", assignee="sample-dev")]
    episodes = [good, {**good, "task_id": "t_00000002", "idade_s": "invalid-sample-value"}]
    team = ["sample-dev"]
    before = deepcopy((tasks, episodes, team))

    with pytest.raises(ValueError, match=r"^invalid episode age$") as caught:
        classify(tasks, episodes, team)

    assert caught.value.__suppress_context__
    assert (tasks, episodes, team) == before
