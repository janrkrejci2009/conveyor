"""Acceptance tests for flow_andon (written by the Architect; frozen TESTS commit).

Pure functions: blocked cards plus the episodes of flow_waits.derive_waits in, incidents out.
Every history goes through the real derive_waits. Every id, board and profile here is invented.
"""

import ast
import copy
import itertools
from pathlib import Path

import pytest

from conveyor.flow_waits import PREFIX, derive_waits

B = "b-um"
T = "t_00000001"
DEV = "dev-a"
TEAM = [DEV, "qa-a"]
INITIAL = {"reason": "initial_status", "status": "blocked", "actor": "planner-a"}
LISTS = {"incidentes", "nao_acionavel", "desconhecido"}


def mod():
    from conveyor import flow_andon

    return flow_andon


def ev(event_id, kind, payload=None, t=None, board=B, task=T):
    return {
        "board": board, "task_id": task, "event_id": event_id, "run_id": None, "kind": kind,
        "payload": payload, "created_at": event_id * 10 if t is None else t,
    }


def gave_up(event_id, t=None, board=B, task=T, **payload):
    return ev(event_id, "gave_up", {"retry_status": "ready", **payload}, t, board, task)


def blk(event_id, kind="needs_input", **payload):
    return ev(event_id, "blocked", {"kind": kind, "source_status": "ready", **payload})


def card(task=T, assignee=DEV, status="blocked", board=B):
    return {"board": board, "task_id": task, "status": status, "assignee": assignee}


def classify(events, tasks=None, now=1000, team=TEAM):
    episodes = derive_waits(events, now)["episodios"]
    return mod().classify([card()] if tasks is None else tasks, episodes, team)


def incident(start, age, band="inicial", board=B, task=T, owner=DEV):
    return {
        "board": board, "task_id": task, "inicio_event_id": start, "responsavel": owner,
        "evidencia": "gave_up", "faixa": band, "idade_s": age,
    }


def other(reason, start, age, board=B, task=T):
    return {"board": board, "task_id": task, "inicio_event_id": start, "motivo": reason, "idade_s": age}


def only(**lists):
    return {"incidentes": [], "nao_acionavel": [], "desconhecido": [], **lists}


# ---------------------------------------------------------------- module


def test_module_has_no_io_clock_or_forbidden_import():
    tree = ast.parse(Path(mod().__file__).read_text(encoding="utf-8"))
    allowed = {"__future__", "typing", "collections", "dataclasses", "enum", "functools", "itertools", "operator"}
    banned_calls = {"open", "print", "input", "exec", "eval", "compile", "__import__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed, alias.name
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and (node.module or "").split(".")[0] in allowed, node.module
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in banned_calls, node.func.id


def test_no_cards_gives_the_three_empty_lists():
    assert classify([], tasks=[]) == only()
    assert set(classify([gave_up(1)])) == LISTS


# ---------------------------------------------------------------- the nine rules


def test_rule_9_open_gave_up_of_the_team_is_an_incident():
    assert classify([gave_up(1)]) == only(incidentes=[incident(1, 990)])


@pytest.mark.parametrize(
    "events, start",
    [
        ([gave_up(1), ev(2, "unblocked", "not a dict")], None),
        ([gave_up(1), ev(2, "claimed")], 1),
        ([blk(1), blk(2)], 1),
        ([ev(1, "unblocked")], 1),
    ],
    ids=["registro_invalido", "claim_sem_liberacao", "bloqueio_duplicado", "liberacao_sem_bloqueio"],
)
def test_rule_1_last_episode_indeterminate_is_unknown(events, start):
    assert classify(events) == only(desconhecido=[other("historico_indeterminado", start, None)])


def test_rule_2_card_without_an_episode_has_no_open_wait():
    expected = only(nao_acionavel=[other("sem_espera_aberta", None, None)])
    assert classify([]) == expected
    assert classify([ev(1, "blocked", INITIAL)]) == expected


def test_rule_2_closed_or_released_episode_has_no_open_wait_and_keeps_its_own_age():
    released = [gave_up(1, t=10), ev(2, "unblocked", {"status": "ready"}, t=30)]
    assert classify(released) == only(nao_acionavel=[other("sem_espera_aberta", 1, 990)])
    # Closed: the age is the duration up to the end, not up to now.
    closed = released + [ev(3, "claimed", None, t=70)]
    assert classify(closed) == only(nao_acionavel=[other("sem_espera_aberta", 1, 60)])


@pytest.mark.parametrize("kind", ["needs_input", "capability", "dependency", "transient", None])
def test_rule_3_a_block_is_not_a_technical_wait(kind):
    assert classify([blk(1, kind)]) == only(nao_acionavel=[other("espera_nao_tecnica", 1, 990)])


def test_rule_3_block_loop_is_not_a_technical_wait():
    events = [ev(1, "block_loop_detected", {"kind": "capability"})]
    assert classify(events) == only(nao_acionavel=[other("espera_nao_tecnica", 1, 990)])


def test_rule_3_initial_block_classified_as_capability_is_not_eligible():
    events = [ev(1, "blocked", INITIAL), blk(2, "capability", classified_in_place=True)]
    assert classify(events) == only(nao_acionavel=[other("espera_nao_tecnica", 2, 980)])


def test_rule_4_sticky_gave_up_is_held_for_the_operator():
    assert classify([gave_up(1, sticky=True)]) == only(nao_acionavel=[other("retido_para_operador", 1, 990)])


@pytest.mark.parametrize("kind", ["needs_input", "capability", "dependency", "transient"])
def test_rule_5_gave_up_classified_later_is_not_eligible(kind):
    events = [gave_up(1), blk(2, kind, classified_in_place=True)]
    assert classify(events) == only(nao_acionavel=[other("classificado", 1, 990)])


def test_rule_5_rewritten_kind_counts_as_classified_even_without_a_known_kind():
    expected = only(nao_acionavel=[other("classificado", 1, 990)])
    assert classify([gave_up(1, reason=PREFIX + "x")]) == expected
    events = [gave_up(1), blk(2, "unknown-kind", classified_in_place=True, rekind_reason="x")]
    assert classify(events) == expected


@pytest.mark.parametrize("assignee", [None, "", "  \t"])
def test_rule_6_no_assignee_is_unknown(assignee):
    result = classify([gave_up(1)], tasks=[card(assignee=assignee)])
    assert result == only(desconhecido=[other("sem_responsavel", 1, 990)])


@pytest.mark.parametrize("assignee", ["someone-else", "DEV-A", " dev-a", "dev"])
def test_rule_7_assignee_outside_the_list_is_not_actionable_and_the_match_is_exact(assignee):
    result = classify([gave_up(1)], tasks=[card(assignee=assignee)])
    assert result == only(nao_acionavel=[other("fora_da_lista", 1, 990)])


def test_rule_7_an_empty_list_accepts_nobody():
    assert classify([gave_up(1)], team=[]) == only(nao_acionavel=[other("fora_da_lista", 1, 990)])


def test_rule_8_start_after_now_is_an_invalid_age():
    assert classify([gave_up(1, t=2000)]) == only(desconhecido=[other("idade_invalida", 1, None)])


# ---------------------------------------------------------------- order of the rules


CLASSIFIED = blk(2, "needs_input", classified_in_place=True)
RELEASED = ev(3, "unblocked", {"status": "ready"})


@pytest.mark.parametrize(
    "events, assignee, where, expected",
    [
        ([gave_up(1, sticky=True), ev(2, "claimed")], None, "desconhecido", other("historico_indeterminado", 1, None)),
        ([blk(1), RELEASED], None, "nao_acionavel", other("sem_espera_aberta", 1, 990)),
        ([gave_up(1, sticky=True), RELEASED], DEV, "nao_acionavel", other("sem_espera_aberta", 1, 990)),
        ([blk(1)], None, "nao_acionavel", other("espera_nao_tecnica", 1, 990)),
        ([gave_up(1, sticky=True), CLASSIFIED], DEV, "nao_acionavel", other("retido_para_operador", 1, 990)),
        ([gave_up(1, sticky=True)], None, "nao_acionavel", other("retido_para_operador", 1, 990)),
        ([gave_up(1, sticky=True)], "someone-else", "nao_acionavel", other("retido_para_operador", 1, 990)),
        ([gave_up(1), CLASSIFIED], None, "nao_acionavel", other("classificado", 1, 990)),
        ([gave_up(1, t=2000)], None, "desconhecido", other("sem_responsavel", 1, None)),
        ([gave_up(1, t=2000)], "someone-else", "nao_acionavel", other("fora_da_lista", 1, None)),
    ],
    ids=["1-before-4", "2-before-3", "2-before-4", "3-before-6", "4-before-5", "4-before-6", "4-before-7",
         "5-before-6", "6-before-8", "7-before-8"],
)
def test_the_first_matching_rule_decides(events, assignee, where, expected):
    assert classify(events, tasks=[card(assignee=assignee)]) == only(**{where: [expected]})


# ---------------------------------------------------------------- only the last episode counts


def test_old_human_wait_does_not_hide_a_new_technical_one():
    events = [blk(1), ev(2, "unblocked", {"status": "ready"}), ev(3, "claimed"), gave_up(4)]
    assert classify(events) == only(incidentes=[incident(4, 960)])


def test_old_indeterminate_episode_does_not_contaminate_the_current_one():
    events = [blk(1), blk(2), ev(3, "claimed"), gave_up(4)]
    assert [e["estado"] for e in derive_waits(events, 1000)["episodios"]] == ["indeterminado", "aberto"]
    assert classify(events) == only(incidentes=[incident(4, 960)])


def test_old_technical_wait_does_not_make_a_human_one_eligible():
    events = [gave_up(1), ev(2, "unblocked", {"status": "ready"}), blk(3)]
    assert classify(events) == only(nao_acionavel=[other("espera_nao_tecnica", 3, 970)])


# ---------------------------------------------------------------- which cards are read


@pytest.mark.parametrize("status", ["triage", "todo", "ready", "running", "review", "done", "archived", None])
def test_only_blocked_cards_are_evaluated(status):
    assert classify([gave_up(1)], tasks=[card(status=status)]) == only()


def test_an_episode_without_its_card_is_ignored():
    assert classify([gave_up(1), gave_up(2, task="t_00000002")]) == only(incidentes=[incident(1, 990)])


def test_two_boards_with_the_same_task_id_do_not_mix():
    events = [gave_up(1, board="b-um"), gave_up(7, board="b-dois", sticky=True)]
    result = classify(events, tasks=[card(board="b-um"), card(board="b-dois")])
    assert result == only(
        incidentes=[incident(1, 990, board="b-um")],
        nao_acionavel=[other("retido_para_operador", 7, 930, board="b-dois")],
    )


# ---------------------------------------------------------------- bands and ages


@pytest.mark.parametrize(
    "age, band",
    [(0, "inicial"), (1799, "inicial"), (1800, "30m"), (7199, "30m"), (7200, "2h"), (21599, "2h"), (21600, "6h"),
     (900000, "6h")],
)
def test_band_limits(age, band):
    assert classify([gave_up(1, t=50)], now=50 + age) == only(incidentes=[incident(1, age, band)])


def test_age_is_an_integer_in_the_three_lists():
    events = [
        gave_up(1, t=0.5),
        gave_up(2, t=0.5, task="t_00000002", sticky=True),
        gave_up(3, t=0.5, task="t_00000003"),
    ]
    tasks = [card(), card("t_00000002"), card("t_00000003", assignee=None)]
    result = classify(events, tasks=tasks, now=1800)
    assert result == only(
        incidentes=[incident(1, 1799)],
        nao_acionavel=[other("retido_para_operador", 2, 1799, task="t_00000002")],
        desconhecido=[other("sem_responsavel", 3, 1799, task="t_00000003")],
    )
    assert all(type(row["idade_s"]) is int for rows in result.values() for row in rows)


# ---------------------------------------------------------------- order, privacy, purity


def test_each_list_is_ordered_by_board_and_task_whatever_the_order_of_the_cards():
    places = [("b-dois", "t_00000002"), ("b-um", "t_00000001"), ("b-um", "t_00000003")]
    events, tasks = [], []
    for number, (board, task) in enumerate(places):
        # The smallest event ids go to the last places, so ordering by event id alone fails.
        events.append(gave_up(30 - number, t=10, board=board, task=task))
        tasks.append(card(task, board=board))
        for suffix, assignee, sticky in (("a", DEV, True), ("b", None, False)):
            events.append(gave_up(60 - number, t=10, board=board, task=task + suffix, sticky=sticky))
            tasks.append(card(task + suffix, assignee=assignee, board=board))
    expected = classify(events, tasks=tasks)
    assert [(r["board"], r["task_id"]) for r in expected["incidentes"]] == places
    assert [(r["board"], r["task_id"]) for r in expected["nao_acionavel"]] == [(b, t + "a") for b, t in places]
    assert [(r["board"], r["task_id"]) for r in expected["desconhecido"]] == [(b, t + "b") for b, t in places]
    for shuffled in itertools.islice(itertools.permutations(tasks), 0, None, 5040):
        assert classify(events, tasks=list(shuffled)) == expected


def test_no_raw_text_and_no_owner_outside_the_incidents():
    raw = "SENTINEL-raw-9f3a"
    owner = "SENTINEL-owner-51c2"
    events = [
        gave_up(1, reason=raw, error=raw),
        gave_up(2, task="t_00000002", sticky=True, reason=raw),
        gave_up(3, task="t_00000003", reason=raw),
        ev(4, "blocked", {"kind": "needs_input", "reason": raw}, task="t_00000004"),
    ]
    tasks = [
        {**card(), "title": raw, "body": raw},
        card("t_00000002", assignee=owner), card("t_00000003", assignee=owner), card("t_00000004", assignee=owner),
    ]
    result = classify(events, tasks=tasks)
    assert [len(result[name]) for name in ("incidentes", "nao_acionavel", "desconhecido")] == [1, 3, 0]
    assert raw not in repr(result)
    assert owner not in repr(result)


def test_inputs_are_not_changed():
    tasks = [card("t_00000002"), card()]
    episodes = derive_waits([gave_up(1), gave_up(2, task="t_00000002", sticky=True)], 1000)["episodios"]
    team = list(TEAM)
    before = copy.deepcopy((tasks, episodes, team))
    mod().classify(tasks, episodes, team)
    assert (tasks, episodes, team) == before


# ---------------------------------------------------------------- project


def test_project_keeps_only_the_incidents_without_the_age():
    events = [gave_up(1), gave_up(2, task="t_00000002", sticky=True), gave_up(3, task="t_00000003")]
    result = classify(events, tasks=[card(), card("t_00000002"), card("t_00000003", assignee=None)])
    assert all(len(result[name]) == 1 for name in LISTS)
    before = copy.deepcopy(result)
    expected = incident(1, 990)
    del expected["idade_s"]
    assert mod().project(result) == {"incidentes": [expected]}
    assert result == before


def test_project_of_no_incident_is_an_empty_list():
    assert mod().project(only()) == {"incidentes": []}


def test_project_changes_only_when_the_band_changes():
    def at(age):
        return mod().project(classify([gave_up(1, t=50)], now=50 + age))

    assert at(1800) == at(7199)
    assert at(1799) != at(1800)
    assert at(7199) != at(7200)
