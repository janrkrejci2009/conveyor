"""Acceptance tests for flow_waits.derive_waits (written by the Architect; frozen TESTS commit).

Pure function: Kanban events in, wait episodes out. No IO, no clock, no raw text in the result.
Every ids and board here is invented; times are small integers.
"""

import ast
import copy
import random
import types
from pathlib import Path

import pytest

B = "b-um"
T = "t_00000001"
INITIAL = {"reason": "initial_status", "status": "blocked", "actor": "architect"}
KINDS = ("dependency", "needs_input", "capability", "transient")
FIELDS = (
    "board", "task_id", "inicio_event_id", "fim_event_id", "estado", "tipo", "kind", "kind_reescrito",
    "fase", "sticky", "liberado_event_id", "liberado_para", "fim", "motivo_indeterminado",
    "bloqueio_ate_liberacao_s", "liberacao_ate_fim_s", "idade_s",
)
REASONS = ("bloqueio_duplicado", "claim_sem_liberacao", "liberacao_sem_bloqueio", "chave_conflitante", "registro_invalido")


def mod():
    from conveyor import flow_waits

    return flow_waits


def ev(event_id, kind, payload=None, t=None, board=B, task=T, run_id=None):
    return {
        "board": board, "task_id": task, "event_id": event_id, "run_id": run_id, "kind": kind,
        "payload": payload, "created_at": event_id * 10 if t is None else t,
    }


def derive(events, now=1000):
    return mod().derive_waits(events, now)


def eps(events, now=1000):
    return derive(events, now)["episodios"]


def exp(board=B, task_id=T, **kw):
    base = {
        "board": board, "task_id": task_id, "inicio_event_id": None, "fim_event_id": None, "estado": None,
        "tipo": None, "kind": None, "kind_reescrito": False, "fase": "desconhecida", "sticky": False,
        "liberado_event_id": None, "liberado_para": None, "fim": None, "motivo_indeterminado": None,
        "bloqueio_ate_liberacao_s": None, "liberacao_ate_fim_s": None, "idade_s": None,
    }
    assert set(kw) <= set(base), set(kw) - set(base)
    base.update(kw)
    return base


def blk(event_id, kind="needs_input", source="ready", t=None, **extra):
    payload = {"kind": kind, "source_status": source, "reason": "raw text"}
    payload.update(extra)
    return ev(event_id, "blocked", payload, t)


# ---------------------------------------------------------------- module and contract of the result


def test_prefix_equals_the_triage_guard_prefix():
    from conveyor import triage_guard

    assert mod().PREFIX == triage_guard.PREFIX == "conveyor: repeated block: "


def test_module_has_no_io_clock_or_forbidden_import():
    path = Path(mod().__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    allowed = {"__future__", "math", "typing", "collections", "dataclasses", "enum", "functools", "itertools"}
    banned_calls = {"open", "print", "input", "exec", "eval", "compile", "__import__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed, alias.name
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and (node.module or "").split(".")[0] in allowed, node.module
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in banned_calls, node.func.id


def test_result_has_exactly_two_keys_and_episodes_exactly_the_seventeen_fields():
    result = derive([blk(1)])
    assert set(result) == {"episodios", "rejeitados"}
    assert result["rejeitados"] == 0
    assert isinstance(result["episodios"], list) and len(result["episodios"]) == 1
    episode = result["episodios"][0]
    assert isinstance(episode, dict) and set(episode) == set(FIELDS) and len(FIELDS) == 17
    assert type(episode["kind_reescrito"]) is bool and type(episode["sticky"]) is bool


def test_no_raw_text_in_the_result_and_free_strings_are_only_board_and_task():
    raw = "SENTINELA-reason-9f3a"
    events = [
        ev(1, "blocked", {"kind": "needs_input", "source_status": "ready", "reason": raw, "summary": raw, "extra": raw}),
        ev(2, "unblocked", {"status": "ready", "note": raw}),
        ev(3, "claimed", {"lock": raw}),
        ev(4, "blocked", {"kind": "capability", "reason": "conveyor: repeated block: " + raw, "rekind_reason": raw}),
        ev(5, "gave_up", {"reason": raw, "sticky": True, "retry_status": "ready"}),
        ev(6, "commented", {"author": raw}),
    ]
    result = derive(events)
    assert raw not in repr(result)
    allowed = set(KINDS) | set(REASONS) | {
        B, T, "aberto", "fechado", "indeterminado", "bloqueio", "triage", "gave_up", "ready", "review",
        "desconhecida", "claimed", "completed", "archived", "rebloqueado",
    }
    for episode in result["episodios"]:
        for value in episode.values():
            if isinstance(value, str):
                assert value in allowed, value
            else:
                assert value is None or type(value) in (bool, int, float)


def test_events_are_not_mutated():
    events = [blk(1, classified_in_place=False), ev(2, "unblocked", {"status": "review"}), ev(3, "claimed", None)]
    before = copy.deepcopy(events)
    derive(events)
    assert events == before


def test_same_input_same_now_gives_the_same_output():
    events = [blk(1), ev(2, "unblocked", {"status": "ready"}), blk(3, "capability")]
    assert derive(copy.deepcopy(events), 500) == derive(events, 500)


# ---------------------------------------------------------------- input contract


@pytest.mark.parametrize("now", [True, False, float("nan"), float("inf"), float("-inf"), "10", None, [1]])
def test_invalid_now_raises_value_error_even_with_no_events(now):
    with pytest.raises(ValueError):
        derive([], now)
    with pytest.raises(ValueError):
        derive([blk(1)], now)


def test_now_may_be_int_or_float_and_events_may_be_tuple_or_generator():
    assert derive([], 5) == {"episodios": [], "rejeitados": 0}
    assert derive((), 5.5) == {"episodios": [], "rejeitados": 0}
    assert eps(iter([blk(1, t=10)]), 12.5)[0]["idade_s"] == 2.5
    assert eps((blk(1, t=10),), 20)[0]["idade_s"] == 10
    assert mod().derive_waits(events=[blk(1, t=10)], now=30)["episodios"][0]["idade_s"] == 20


def test_a_read_only_mapping_is_a_valid_record():
    record = types.MappingProxyType(blk(1, t=10))
    assert eps([record], 40) == [exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", idade_s=30)]


def test_records_without_usable_board_or_task_only_count_as_rejected():
    bad = [
        5, None, "x", [1, 2], {},
        ev(1, "blocked", {"kind": "needs_input"}, board=""),
        ev(1, "blocked", {"kind": "needs_input"}, task=None),
        ev(1, "blocked", {"kind": "needs_input"}, board=3),
        ev(1, "blocked", {"kind": "needs_input"}, task=""),
    ]
    result = derive(bad + [blk(1, t=10)], 40)
    assert result["rejeitados"] == len(bad)
    assert result["episodios"] == [exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", idade_s=30)]


def _drop(key):
    def build(record):
        del record[key]
        return record

    return build


def _set(key, value):
    def build(record):
        record[key] = value
        return record

    return build


INVALID_RECORDS = (
    [("drop-" + k, _drop(k)) for k in ("event_id", "run_id", "kind", "payload", "created_at")]
    + [("event_id=%r" % v, _set("event_id", v)) for v in (0, -3, True, "7", 1.5, None)]
    + [("run_id=%r" % v, _set("run_id", v)) for v in ("x", True, 1.5)]
    + [("kind=%r" % v, _set("kind", v)) for v in (None, 5)]
    + [("payload=%r" % (v,), _set("payload", v)) for v in ([], "x", 3)]
    + [("created_at=%r" % (v,), _set("created_at", v)) for v in (True, float("nan"), float("inf"), "5", None)]
)


@pytest.mark.parametrize("build", [b for _, b in INVALID_RECORDS], ids=[n for n, _ in INVALID_RECORDS])
def test_a_malformed_record_makes_only_its_task_indeterminate_with_registro_invalido(build):
    other = "t_00000002"
    events = [blk(1, t=10), build(ev(2, "unblocked", {"status": "ready"})), ev(5, "blocked", {"kind": "capability"}, task=other, t=50)]
    result = derive(events, 100)
    assert result["rejeitados"] == 0
    assert result["episodios"] == [
        exp(estado="indeterminado", motivo_indeterminado="registro_invalido"),
        exp(task_id=other, inicio_event_id=5, estado="aberto", tipo="bloqueio", kind="capability", idade_s=50),
    ]


def test_run_id_may_be_an_int_or_none():
    assert len(eps([ev(1, "blocked", {"kind": "needs_input"}, run_id=7), ev(2, "unblocked", None, run_id=None)])) == 1
    assert eps([ev(1, "blocked", {"kind": "needs_input"}, run_id=7)])[0]["motivo_indeterminado"] is None


def test_identical_repeated_record_counts_once_and_gives_the_same_output():
    events = [blk(1, t=10), ev(2, "unblocked", {"status": "ready"}, t=25), ev(3, "claimed", None, t=40)]
    repeated = events + [copy.deepcopy(events[0]), copy.deepcopy(events[2]), copy.deepcopy(events[1])]
    assert derive(repeated, 100) == derive(events, 100)
    assert derive(events, 100)["rejeitados"] == 0


@pytest.mark.parametrize(
    "changed",
    [{"kind": "commented"}, {"payload": {"kind": "capability", "source_status": "ready"}}, {"run_id": 9}, {"created_at": 11}],
    ids=["kind", "payload", "run_id", "created_at"],
)
def test_same_key_with_a_different_record_makes_the_task_chave_conflitante(changed):
    first = ev(1, "blocked", {"kind": "needs_input", "source_status": "ready"}, t=10)
    second = dict(first)
    second.update(changed)
    events = [first, ev(2, "unblocked", None, t=20), second]
    assert eps(events, 100) == [exp(estado="indeterminado", motivo_indeterminado="chave_conflitante")]


def _assert_flag_conflict(prefix, kind, flag):
    expected = [exp(estado="indeterminado", motivo_indeterminado="chave_conflitante")]
    for number in (1, 1.0):
        for left, right in ((True, number), (number, True)):
            pair = [ev(2, kind, {flag: value}) for value in (left, right)]
            assert derive(prefix + pair) == {"episodios": expected, "rejeitados": 0}


def test_same_key_classified_in_place_true_and_one_conflict_in_both_orders():
    _assert_flag_conflict([blk(1)], "blocked", "classified_in_place")


def test_same_key_sticky_true_and_one_conflict_in_both_orders():
    _assert_flag_conflict([], "gave_up", "sticky")


def test_registro_invalido_wins_over_chave_conflitante():
    first = ev(1, "blocked", {"kind": "needs_input"})
    events = [first, dict(first, kind="commented"), dict(ev(3, "unblocked", None), created_at="x")]
    assert eps(events) == [exp(estado="indeterminado", motivo_indeterminado="registro_invalido")]


def test_boards_with_the_same_ids_are_isolated_and_ordered_by_board():
    events = [
        ev(1, "blocked", {"kind": "needs_input", "source_status": "ready"}, t=10, board="b-um"),
        ev(1, "blocked", {"kind": "capability", "source_status": "review"}, t=15, board="b-dois"),
        ev(2, "unblocked", {"status": "ready"}, t=30, board="b-um"),
    ]
    got = eps(events, 100)
    assert [e["board"] for e in got] == ["b-dois", "b-um"]
    assert got[0] == exp(board="b-dois", inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="capability", fase="review", idade_s=85)
    assert got[1] == exp(board="b-um", inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready",
                         liberado_event_id=2, liberado_para="ready", bloqueio_ate_liberacao_s=20, liberacao_ate_fim_s=70, idade_s=90)


def test_other_kinds_are_ignored_anywhere_in_the_sequence():
    plain = [blk(1, t=10), ev(5, "unblocked", {"status": "ready"}, t=25), ev(9, "claimed", None, t=40)]
    noise = [
        ev(2, "commented", {"author": "x"}), ev(3, "heartbeat"), ev(4, "spawned"), ev(6, "review_requested"),
        ev(7, "changes_requested"), ev(8, "edited"), ev(10, "claim_rejected"), ev(11, "reclaimed"), ev(12, "whatever"),
    ]
    assert derive(plain + noise, 100) == derive(plain, 100)


def test_arrival_order_does_not_matter_and_episodes_are_ordered():
    events = [
        blk(1, t=10, board="b-um"), ev(2, "unblocked", {"status": "ready"}, t=20), ev(3, "claimed", None, t=30),
        blk(4, "capability", t=40), ev(7, "blocked", {"kind": "transient"}, task="t_00000002", t=70),
        ev(8, "blocked", {"kind": "transient"}, task="t_00000001", t=80, board="b-dois"),
        ev(9, "blocked", {"kind": "transient"}, task="t_00000001", t=90, board="b-dois"),
    ]
    events[1]["board"] = events[2]["board"] = events[3]["board"] = "b-um"
    events[4]["board"] = "b-um"
    expected = derive(events, 500)
    keys = [(e["board"], e["task_id"], e["inicio_event_id"]) for e in expected["episodios"]]
    assert keys == sorted(keys)
    rng = random.Random(7)
    for _ in range(25):
        shuffled = events[:]
        rng.shuffle(shuffled)
        assert derive(shuffled, 500) == expected


# ---------------------------------------------------------------- state machine, one test per row


def test_row01_initial_status_block_has_no_episode_and_a_block_with_kind_key_is_a_real_block():
    assert eps([ev(1, "blocked", INITIAL)]) == []
    assert eps([ev(1, "blocked", {"reason": "initial_status", "actor": "architect", "kind": None}, t=10)], 40) == [
        exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind=None, idade_s=30)
    ]
    assert eps([ev(1, "blocked", {"actor": "architect", "kind": "needs_input"}, t=10)], 40)[0]["kind"] == "needs_input"


@pytest.mark.parametrize(
    "event",
    [
        ev(2, "unblocked", None), ev(2, "unblocked", {"status": "ready"}), ev(2, "promoted", None), ev(2, "promoted_manual", None),
        ev(2, "specified", None), ev(2, "status", {"status": "ready"}), ev(2, "status", {"status": "review"}),
        ev(2, "completed", None), ev(2, "archived", None),
    ],
    ids=lambda e: e["kind"] + str((e["payload"] or {}).get("status", "")),
)
def test_row02_initial_state_leaves_without_episode_and_returns_to_sem(event):
    assert eps([ev(1, "blocked", INITIAL), event]) == []
    # back in SEM: a later unblocked is a release without a block
    assert eps([ev(1, "blocked", INITIAL), event, ev(3, "unblocked", None, t=30)], 100) == [
        exp(inicio_event_id=3, estado="indeterminado", motivo_indeterminado="liberacao_sem_bloqueio")
    ]


@pytest.mark.parametrize(
    "event",
    [ev(2, "status", {"status": "todo"}), ev(2, "status", {"status": "triage"}), ev(2, "status", None), ev(2, "claimed", None),
     ev(2, "scheduled", None), ev(2, "commented", None)],
    ids=lambda e: e["kind"] + str((e["payload"] or {}).get("status", "")),
)
def test_row02_other_pairs_of_initial_change_nothing(event):
    # still INICIAL: the unblocked that follows leaves silently
    assert eps([ev(1, "blocked", INITIAL), event, ev(3, "unblocked", None)]) == []


def test_row02_classified_in_place_from_initial_opens_the_episode_at_that_event():
    events = [ev(1, "blocked", INITIAL, t=10), ev(2, "blocked", {"kind": "capability", "classified_in_place": True, "source_status": "review"}, t=25)]
    assert eps(events, 100) == [exp(inicio_event_id=2, estado="aberto", tipo="bloqueio", kind="capability", fase="review", idade_s=75)]
    plain = [ev(1, "blocked", INITIAL, t=10), ev(2, "blocked", {"kind": "capability"}, t=25), ev(3, "unblocked", None)]
    assert eps(plain, 100) == []


@pytest.mark.parametrize("kind", KINDS)
def test_row03_block_with_each_kind_opens_a_bloqueio_episode(kind):
    assert eps([blk(5, kind, "ready", t=50)], 80) == [
        exp(inicio_event_id=5, estado="aberto", tipo="bloqueio", kind=kind, fase="ready", idade_s=30)
    ]


@pytest.mark.parametrize("payload", [None, {}, {"kind": None}, {"kind": "bogus"}, {"kind": 7}, {"reason": "x"}])
def test_row03_block_without_a_valid_kind_keeps_kind_none(payload):
    assert eps([ev(5, "blocked", payload, t=50)], 80) == [exp(inicio_event_id=5, estado="aberto", tipo="bloqueio", kind=None, idade_s=30)]


@pytest.mark.parametrize(
    "source,fase", [("ready", "ready"), ("review", "review"), ("running", "desconhecida"), (None, "desconhecida"), (3, "desconhecida")]
)
def test_row03_phase_comes_from_source_status_of_the_block(source, fase):
    assert eps([ev(5, "blocked", {"kind": "needs_input", "source_status": source}, t=50)], 80)[0]["fase"] == fase
    assert eps([ev(5, "blocked", {"kind": "needs_input"}, t=50)], 80)[0]["fase"] == "desconhecida"


def test_row03_the_recorded_kind_is_reported_and_the_rewrite_is_flagged_without_text():
    prefix = "conveyor: repeated block: "
    raw = "SENTINELA-texto-1"
    flagged = [
        {"kind": "needs_input", "reason": prefix + raw},
        {"kind": "needs_input", "reason": "x", "rekind_reason": raw, "requested_kind": "dependency"},
        {"kind": "needs_input", "rekind_reason": 0},
    ]
    clean = [
        {"kind": "needs_input", "reason": "conveyor: repeated block"},
        {"kind": "needs_input", "reason": " " + prefix + raw},
        {"kind": "needs_input", "reason": 5},
        {"kind": "needs_input", "rekind_reason": None},
        {"kind": "needs_input", "requested_kind": "dependency"},
    ]
    for payload in flagged:
        got = derive([ev(1, "blocked", payload)])
        assert got["episodios"][0]["kind"] == "needs_input" and got["episodios"][0]["kind_reescrito"] is True
        assert raw not in repr(got)
    for payload in clean:
        assert derive([ev(1, "blocked", payload)])["episodios"][0]["kind_reescrito"] is False


def test_row04_block_loop_detected_opens_a_triage_episode():
    events = [ev(2, "block_loop_detected", {"kind": "capability", "source_status": "review", "reason": "x"}, t=20)]
    assert eps(events, 50) == [exp(inicio_event_id=2, estado="aberto", tipo="triage", kind="capability", fase="review", idade_s=30)]
    assert eps([ev(2, "block_loop_detected", {"kind": "bogus"}, t=20)], 50)[0]["kind"] is None
    assert eps([ev(2, "block_loop_detected", None, t=20)], 50)[0]["fase"] == "desconhecida"


def test_row05_gave_up_opens_a_gave_up_episode_with_no_kind_and_phase_from_retry_status():
    events = [ev(3, "gave_up", {"sticky": True, "retry_status": "review", "kind": "transient", "source_status": "ready"}, t=30)]
    assert eps(events, 100) == [exp(inicio_event_id=3, estado="aberto", tipo="gave_up", kind=None, sticky=True, fase="review", idade_s=70)]
    assert eps([ev(3, "gave_up", {"retry_status": "ready"}, t=30)], 100)[0]["fase"] == "ready"
    assert eps([ev(3, "gave_up", {"source_status": "review"}, t=30)], 100)[0]["fase"] == "desconhecida"
    for sticky in (False, None, "yes", 1, "True"):
        assert eps([ev(3, "gave_up", {"sticky": sticky}, t=30)], 100)[0]["sticky"] is False
    assert eps([ev(3, "gave_up", None, t=30)], 100)[0]["sticky"] is False
    assert eps([blk(3, t=30, sticky=True)], 100)[0]["sticky"] is False


def test_row06_dependency_wait_is_ignored_in_every_state():
    assert eps([ev(1, "dependency_wait", {"parent": "t_00000002"})]) == []
    plain = [blk(1, t=10), ev(3, "unblocked", {"status": "ready"}, t=30), ev(5, "claimed", None, t=50)]
    waits = [ev(2, "dependency_wait", None), ev(4, "dependency_wait", None), ev(6, "dependency_wait", None)]
    assert derive(plain + waits, 100) == derive(plain, 100)
    assert eps([ev(1, "scheduled", None), ev(2, "dependency_wait", None), ev(3, "unblocked", None)]) == []
    assert eps([ev(1, "blocked", INITIAL), ev(2, "dependency_wait", None), ev(3, "unblocked", None)]) == []


def test_row07_classified_in_place_updates_the_same_episode():
    events = [blk(1, "dependency", "review", t=10), ev(2, "blocked", {"kind": "needs_input", "classified_in_place": True, "reason": "conveyor: repeated block: x"}, t=20)]
    assert eps(events, 50) == [
        exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", kind_reescrito=True, fase="review", idade_s=40)
    ]
    first_flagged = [blk(1, "needs_input", t=10, rekind_reason="y"), ev(2, "blocked", {"kind": "capability", "classified_in_place": True}, t=20)]
    got = eps(first_flagged, 50)
    assert len(got) == 1 and got[0]["kind"] == "capability" and got[0]["kind_reescrito"] is True
    invalid_kind = [blk(1, "needs_input", t=10), ev(2, "blocked", {"kind": "bogus", "classified_in_place": True}, t=20)]
    assert eps(invalid_kind, 50)[0]["kind"] is None


@pytest.mark.parametrize("second", [
    ev(2, "blocked", {"kind": "needs_input"}), ev(2, "blocked", {"kind": "needs_input", "classified_in_place": False}),
    ev(2, "blocked", {"kind": "needs_input", "classified_in_place": "True"}), ev(2, "blocked", {"kind": "needs_input", "classified_in_place": 1}),
    ev(2, "blocked", None), ev(2, "block_loop_detected", {"kind": "needs_input"}), ev(2, "blocked", INITIAL),
], ids=range(7))
def test_row08_a_second_block_turns_the_episode_indeterminate_as_bloqueio_duplicado(second):
    expected = [exp(inicio_event_id=1, estado="indeterminado", tipo="bloqueio", kind="needs_input", kind_reescrito=True, fase="review",
                    motivo_indeterminado="bloqueio_duplicado")]
    first = blk(1, "needs_input", "review", t=10, rekind_reason="r")
    assert eps([first, second], 100) == expected
    assert eps([first, second, ev(3, "unblocked", {"status": "ready"}), ev(4, "blocked", {"kind": "capability"})][:3], 100) == expected


@pytest.mark.parametrize("closer", ["claimed", "completed", "archived"])
def test_row08_everything_is_ignored_until_claimed_completed_or_archived_which_return_to_sem(closer):
    base = [blk(1, "needs_input", "review", t=10), blk(2, "needs_input", "ready", t=20)]
    ignored = [ev(3, "unblocked", {"status": "ready"}, t=30), ev(4, "promoted", None, t=40), ev(5, "status", {"status": "review"}, t=50),
               ev(6, "blocked", {"kind": "capability"}, t=60), ev(7, "gave_up", None, t=70)]
    first = exp(inicio_event_id=1, estado="indeterminado", tipo="bloqueio", kind="needs_input", fase="review", motivo_indeterminado="bloqueio_duplicado")
    assert eps(base + ignored + [ev(8, closer, None, t=80)], 200) == [first]
    again = eps(base + ignored + [ev(8, closer, None, t=80), blk(9, "capability", "ready", t=90)], 200)
    assert again == [first, exp(inicio_event_id=9, estado="aberto", tipo="bloqueio", kind="capability", fase="ready", idade_s=110)]


def test_row08_gave_up_on_a_blocked_episode_changes_nothing():
    got = eps([blk(1, t=10), ev(2, "gave_up", {"sticky": True}, t=20)], 50)
    assert got == [exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", idade_s=40)]


@pytest.mark.parametrize("kind", ["unblocked", "promoted", "promoted_manual"])
@pytest.mark.parametrize("payload,target", [
    (None, "ready"), ({}, "ready"), ({"status": None}, "ready"), ({"status": "ready"}, "ready"), ({"status": "review"}, "review"),
    ({"status": "ready", "reason": "x"}, "ready"),
])
def test_row09_and_12_release_by_unblocked_or_promoted_gives_the_target_and_the_release_times(kind, payload, target):
    got = eps([blk(1, t=10), ev(2, kind, payload, t=25)], 100)
    assert got == [exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
                       liberado_para=target, bloqueio_ate_liberacao_s=15, liberacao_ate_fim_s=75, idade_s=90)]


@pytest.mark.parametrize("kind", ["unblocked", "promoted", "promoted_manual"])
@pytest.mark.parametrize("status", ["todo", "triage", "running", "blocked", 5])
def test_row09_any_other_target_does_not_release(kind, status):
    got = eps([blk(1, t=10), ev(2, kind, {"status": status}, t=25)], 100)
    assert got == [exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", idade_s=90)]


def test_row09_a_todo_unblock_then_a_ready_one_releases_at_the_second():
    got = eps([blk(1, t=10), ev(2, "unblocked", {"status": "todo"}, t=20), ev(3, "unblocked", {"status": "ready"}, t=45)], 100)
    assert got[0]["liberado_event_id"] == 3 and got[0]["liberado_para"] == "ready" and got[0]["bloqueio_ate_liberacao_s"] == 35


@pytest.mark.parametrize("status", ["ready", "review"])
def test_row10_a_status_event_to_ready_or_review_releases(status):
    got = eps([blk(1, t=10), ev(2, "status", {"status": status}, t=25)], 100)
    assert got == [exp(inicio_event_id=1, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
                       liberado_para=status, bloqueio_ate_liberacao_s=15, liberacao_ate_fim_s=75, idade_s=90)]


@pytest.mark.parametrize("payload", [None, {}, {"status": None}, {"status": "todo"}, {"status": "triage"}, {"status": "running"}])
def test_row10_a_status_event_without_ready_or_review_changes_nothing(payload):
    got = eps([blk(1, t=10), ev(2, "status", payload, t=25)], 100)
    assert got[0]["liberado_event_id"] is None and got[0]["estado"] == "aberto" and got[0]["idade_s"] == 90


def test_row11_specified_does_not_release_and_the_promoted_after_it_does():
    loop = ev(1, "block_loop_detected", {"kind": "needs_input", "source_status": "ready"}, t=10)
    assert eps([loop, ev(2, "specified", None, t=20)], 100) == [
        exp(inicio_event_id=1, estado="aberto", tipo="triage", kind="needs_input", fase="ready", idade_s=90)
    ]
    got = eps([loop, ev(2, "specified", None, t=20), ev(3, "promoted", None, t=35)], 100)
    assert got[0]["liberado_event_id"] == 3 and got[0]["bloqueio_ate_liberacao_s"] == 25


def test_row13_claim_after_release_closes_the_episode():
    events = [blk(1, t=10), ev(2, "unblocked", {"status": "ready"}, t=25), ev(3, "claimed", None, t=40)]
    assert eps(events, 100) == [exp(
        inicio_event_id=1, fim_event_id=3, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
        liberado_para="ready", fim="claimed", bloqueio_ate_liberacao_s=15, liberacao_ate_fim_s=15, idade_s=30)]


@pytest.mark.parametrize("closer", ["completed", "archived"])
def test_row14_completed_or_archived_closes_a_blocked_episode(closer):
    got = eps([blk(1, t=10), ev(2, closer, None, t=60)], 100)
    assert got == [exp(inicio_event_id=1, fim_event_id=2, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", fim=closer, idade_s=50)]


@pytest.mark.parametrize("closer", ["completed", "archived"])
def test_row14_completed_or_archived_closes_a_released_episode_without_a_queue_time(closer):
    got = eps([blk(1, t=10), ev(2, "unblocked", None, t=25), ev(3, closer, None, t=40)], 100)
    assert got == [exp(inicio_event_id=1, fim_event_id=3, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
                       liberado_para="ready", fim=closer, bloqueio_ate_liberacao_s=15, liberacao_ate_fim_s=None, idade_s=30)]


@pytest.mark.parametrize("again", [ev(3, "unblocked", {"status": "review"}), ev(3, "promoted", None), ev(3, "promoted_manual", None), ev(3, "status", {"status": "review"})],
                         ids=lambda e: e["kind"])
def test_row14_a_second_release_does_not_change_the_first(again):
    got = eps([blk(1, t=10), ev(2, "unblocked", {"status": "ready"}, t=25), again, ev(4, "claimed", None, t=50)], 100)
    assert got == [exp(inicio_event_id=1, fim_event_id=4, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
                       liberado_para="ready", fim="claimed", bloqueio_ate_liberacao_s=15, liberacao_ate_fim_s=25, idade_s=40)]


def test_row15_a_new_block_after_release_closes_as_rebloqueado_and_opens_another():
    events = [blk(1, t=10), ev(2, "unblocked", {"status": "ready"}, t=25), blk(3, "capability", "review", t=40)]
    assert eps(events, 100) == [
        exp(inicio_event_id=1, fim_event_id=3, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
            liberado_para="ready", fim="rebloqueado", bloqueio_ate_liberacao_s=15, idade_s=30),
        exp(inicio_event_id=3, estado="aberto", tipo="bloqueio", kind="capability", fase="review", idade_s=60),
    ]


def test_row15_the_new_block_may_be_a_triage_or_a_gave_up_and_follows_the_sem_rules():
    base = [blk(1, t=10), ev(2, "unblocked", None, t=25)]
    triage = eps(base + [ev(3, "block_loop_detected", {"kind": "capability", "source_status": "ready"}, t=40)], 100)
    assert triage[0]["fim"] == "rebloqueado" and triage[0]["fim_event_id"] == 3
    assert triage[1] == exp(inicio_event_id=3, estado="aberto", tipo="triage", kind="capability", fase="ready", idade_s=60)
    gave = eps(base + [ev(3, "gave_up", {"sticky": True, "retry_status": "review"}, t=40)], 100)
    assert gave[0]["fim"] == "rebloqueado"
    assert gave[1] == exp(inicio_event_id=3, estado="aberto", tipo="gave_up", sticky=True, fase="review", idade_s=60)
    initial = eps(base + [ev(3, "blocked", INITIAL, t=40)], 100)
    assert len(initial) == 1 and initial[0]["fim"] == "rebloqueado" and initial[0]["fim_event_id"] == 3


def test_row16_claim_without_release_is_indeterminate_and_returns_to_sem():
    events = [blk(1, "dependency", "review", t=10), ev(2, "claimed", None, t=30)]
    first = exp(inicio_event_id=1, estado="indeterminado", tipo="bloqueio", kind="dependency", fase="review", motivo_indeterminado="claim_sem_liberacao")
    assert eps(events, 100) == [first]
    assert eps(events + [blk(3, "capability", t=50)], 100) == [first, exp(inicio_event_id=3, estado="aberto", tipo="bloqueio", kind="capability", fase="ready", idade_s=50)]


def test_row17_release_without_a_block_is_indeterminate_and_returns_to_sem():
    first = exp(inicio_event_id=1, estado="indeterminado", motivo_indeterminado="liberacao_sem_bloqueio")
    assert eps([ev(1, "unblocked", {"status": "ready"}, t=10)], 100) == [first]
    assert eps([ev(1, "unblocked", None, t=10), blk(2, "capability", t=20)], 100) == [
        first, exp(inicio_event_id=2, estado="aberto", tipo="bloqueio", kind="capability", fase="ready", idade_s=80)]


def test_row18_an_open_episode_ages_only_with_the_injected_now():
    events = [blk(1, t=10)]
    assert eps(events, 100)[0]["idade_s"] == 90
    assert eps(events, 400)[0]["idade_s"] == 390
    assert derive(events, 400) == derive(events, 400)
    released = [blk(1, t=10), ev(2, "unblocked", None, t=25)]
    a, b = eps(released, 100)[0], eps(released, 400)[0]
    assert (a["liberacao_ate_fim_s"], a["idade_s"], a["bloqueio_ate_liberacao_s"]) == (75, 90, 15)
    assert (b["liberacao_ate_fim_s"], b["idade_s"], b["bloqueio_ate_liberacao_s"]) == (375, 390, 15)


def test_row19_two_episodes_on_one_task_first_closed_then_open_in_order():
    events = [blk(1, t=10), ev(2, "unblocked", None, t=20), ev(3, "claimed", None, t=30), blk(4, "capability", "review", t=50)]
    assert eps(events, 100) == [
        exp(inicio_event_id=1, fim_event_id=3, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
            liberado_para="ready", fim="claimed", bloqueio_ate_liberacao_s=10, liberacao_ate_fim_s=10, idade_s=20),
        exp(inicio_event_id=4, estado="aberto", tipo="bloqueio", kind="capability", fase="review", idade_s=50),
    ]


def test_row20_equal_created_at_is_ordered_by_event_id_and_zero_is_kept():
    events = [ev(2, "unblocked", None, t=5), blk(1, t=5)]
    got = eps(events, 5)
    assert got[0]["liberado_event_id"] == 2 and got[0]["bloqueio_ate_liberacao_s"] == 0
    assert got[0]["liberacao_ate_fim_s"] == 0 and got[0]["idade_s"] == 0


def test_negative_durations_are_none_never_zero():
    events = [blk(1, t=100), ev(2, "unblocked", None, t=50), ev(3, "claimed", None, t=40)]
    got = eps(events, 10)
    assert got == [exp(inicio_event_id=1, fim_event_id=3, estado="fechado", tipo="bloqueio", kind="needs_input", fase="ready", liberado_event_id=2,
                       liberado_para="ready", fim="claimed")]
    assert eps([blk(1, t=100)], 50)[0]["idade_s"] is None
    open_released = eps([blk(1, t=10), ev(2, "unblocked", None, t=80)], 50)[0]
    assert open_released["liberacao_ate_fim_s"] is None and open_released["bloqueio_ate_liberacao_s"] == 70 and open_released["idade_s"] == 40


def test_durations_accept_float_timestamps():
    got = eps([blk(1, t=10.5), ev(2, "unblocked", None, t=12.0), ev(3, "claimed", None, t=14.25)], 99)[0]
    assert (got["bloqueio_ate_liberacao_s"], got["liberacao_ate_fim_s"], got["idade_s"]) == (1.5, 2.25, 3.75)


def test_row21_scheduled_parks_the_task_without_an_episode_and_unblocked_returns_to_sem():
    assert eps([ev(1, "scheduled", None), ev(2, "unblocked", None)]) == []
    assert eps([ev(1, "scheduled", {"until": 5}), ev(2, "unblocked", {"status": "ready"}), ev(3, "claimed", None)]) == []


@pytest.mark.parametrize("leave", [
    ev(2, "unblocked", None), ev(2, "promoted", None), ev(2, "promoted_manual", None), ev(2, "claimed", None), ev(2, "completed", None),
    ev(2, "archived", None), ev(2, "status", {"status": "ready"}), ev(2, "status", {"status": "review"}),
], ids=lambda e: e["kind"] + str((e["payload"] or {}).get("status", "")))
def test_row22_parked_leaves_to_sem_and_the_next_block_opens(leave):
    got = eps([ev(1, "scheduled", None, t=5), leave, blk(3, t=30)], 100)
    assert got == [exp(inicio_event_id=3, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", idade_s=70)]


@pytest.mark.parametrize("stay", [ev(2, "status", {"status": "todo"}), ev(2, "status", {"status": "triage"}), ev(2, "commented", None)],
                         ids=lambda e: e["kind"] + str((e["payload"] or {}).get("status", "")))
def test_row22_parked_stays_parked_and_the_unblocked_after_it_makes_no_episode(stay):
    assert eps([ev(1, "scheduled", None), stay, ev(3, "unblocked", None)]) == []


@pytest.mark.parametrize("state", ["blocked", "released"])
def test_row23_scheduled_changes_nothing_in_blocked_or_released(state):
    plain = [blk(1, t=10)] + ([ev(2, "unblocked", None, t=25)] if state == "released" else [])
    with_sched = plain + [ev(9, "scheduled", None, t=26)]
    assert derive(with_sched, 100) == derive(plain, 100)


@pytest.mark.parametrize("event", [
    ev(1, "claimed", None), ev(1, "completed", None), ev(1, "archived", None), ev(1, "promoted", None), ev(1, "promoted_manual", None),
    ev(1, "status", {"status": "ready"}), ev(1, "specified", None),
], ids=lambda e: e["kind"])
def test_row24_unlisted_events_in_sem_change_nothing(event):
    assert eps([event]) == []
    assert eps([event, blk(2, t=20)], 100) == [exp(inicio_event_id=2, estado="aberto", tipo="bloqueio", kind="needs_input", fase="ready", idade_s=80)]
