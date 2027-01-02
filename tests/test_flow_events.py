"""Acceptance tests for flow_events.derive_returns (written by the Architect; frozen TESTS commit).

Pure function: Kanban events and runs in, one class per review return out. No IO, no clock, no raw text
in the result. Every board, card, profile, commit and text here is invented.
"""

import ast
import copy
import itertools
import json
import random
from pathlib import Path

import pytest

B = "demo"
T = "t_demo"
SHA = "a" * 40
OTHER_SHA = "b" * 40
CHAIN = ("qa", "sec")
FIELDS = {"board", "task_id", "run_id", "event_id", "classe", "motivo"}
RELAY = "repasse_aprovacao"
RETURN = "devolucao"
MISSING = object()


def mod():
    from conveyor import flow_events

    return flow_events


def relay(reviewer="qa", sha=SHA, following="sec"):
    from conveyor import merge

    return merge.relay_reason(reviewer, sha, following)


def required(chain=CHAIN, sha=SHA):
    return {"conveyor_required": {"chain": list(chain), "head_sha": sha}}


class Story:
    """The history of one card, written the way Hermes stores it. Event and run ids only grow."""

    def __init__(self, board=B, task=T, first_event=1, first_run=1):
        self.board, self.task = board, task
        self.events, self.runs = [], []
        self._event_ids, self._run_ids = itertools.count(first_event), itertools.count(first_run)

    def event(self, kind, payload=None, run_id=None):
        event_id = next(self._event_ids)
        self.events.append({
            "board": self.board, "task_id": self.task, "event_id": event_id, "kind": kind,
            "payload": payload, "run_id": run_id, "created_at": event_id * 10,
        })
        return event_id

    def run(self, profile, outcome, summary=None, metadata=None):
        run_id = next(self._run_ids)
        self.runs.append({
            "board": self.board, "task_id": self.task, "run_id": run_id, "profile": profile,
            "outcome": outcome, "summary": summary, "metadata": metadata,
        })
        return run_id

    def send(self, to="qa", metadata=MISSING, profile="dev"):
        """The implementer hands the card to `to`. Returns (run_id, event_id)."""
        metadata = required() if metadata is MISSING else metadata
        run_id = self.run(profile, "review_requested", "handoff", metadata)
        self.event("claimed", {"source_status": "ready"}, run_id)
        self.event("worker_bound", {"pid": 1}, run_id)
        payload = {"summary": "handoff", "implementer": "dev", "reviewer": to}
        return run_id, self.event("review_requested", payload, run_id)

    def give_back(self, reason, profile="qa", claim=MISSING, bound=True):
        """A reviewer returns the card. Returns (run_id, event_id)."""
        run_id = self.run(profile, "changes_requested", reason)
        self.event("claimed", {"source_status": "review"} if claim is MISSING else claim, run_id)
        if bound:
            self.event("worker_bound", {"pid": 1}, run_id)
        return run_id, self.event("changes_requested", {"reason": reason, "reviewer": profile}, run_id)

    def record(self, event_id):
        return next(event for event in self.events if event["event_id"] == event_id)

    def drop(self, event_id):
        self.events.remove(self.record(event_id))

    def derive(self):
        return mod().derive_returns(self.events, self.runs)

    def rows(self):
        result = self.derive()
        assert result["rejeitados"] == 0
        return result["retornos"]


def row(ids, classe, motivo=None, board=B, task=T):
    return {"board": board, "task_id": task, "run_id": ids[0], "event_id": ids[1], "classe": classe, "motivo": motivo}


def unknown(ids, motivo, **where):
    return row(ids, "indeterminado", motivo, **where)


def card_line(motivo, **where):
    return unknown((None, None), motivo, **where)


def relayed(**kw):
    """A handoff to qa and qa's return with the relay text, not yet followed by a handoff to sec."""
    story = Story()
    story.send()
    return story, story.give_back(relay(), **kw)


def returned(reason="fix the parser"):
    story = Story()
    story.send()
    return story, story.give_back(reason)


# ---------------------------------------------------------------- module and contract of the result


def _docstrings(tree):
    holders = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(node.body[0].value) for node in ast.walk(tree)
        if isinstance(node, holders) and node.body and isinstance(node.body[0], ast.Expr)
    }


def test_module_imports_only_pure_names_and_reuses_the_rules_of_merge_and_flow_waits():
    tree = ast.parse(Path(mod().__file__).read_text(encoding="utf-8"))
    pure = {"__future__", "collections", "collections.abc", "dataclasses", "enum", "functools", "itertools",
            "operator", "typing"}
    relative = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name in pure, alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            assert node.module in pure, node.module
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 1
            relative.setdefault(node.module, set()).update(alias.name for alias in node.names)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"open", "print", "input", "exec", "eval", "compile", "__import__"}
    assert relative == {
        "merge": {"Run", "required_handoff", "relay_reason", "CHANGES_REQUESTED", "REVIEW_REQUESTED"},
        "flow_waits": {"_parse_event"},
    }


def test_module_does_not_copy_the_relay_text():
    tree = ast.parse(Path(mod().__file__).read_text(encoding="utf-8"))
    docs = _docstrings(tree)
    texts = [node.value for node in ast.walk(tree)
             if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs]
    assert not [text for text in texts if "approved by" in text.lower() or "hands the card" in text.lower()]


def test_module_docstring_states_the_limits():
    doc = mod().__doc__
    for term in ("changes_requested", "kanban_block", "improvement.py", "escalation.py", "conveyor: approved by",
                 "repasse_aprovacao", "repasse_nao_confirmado"):
        assert term in doc, term


def test_empty_inputs():
    assert mod().derive_returns([], []) == {"retornos": [], "rejeitados": 0}


def test_history_without_returns_has_no_lines():
    story = Story()
    story.send()
    assert story.derive() == {"retornos": [], "rejeitados": 0}


def test_inputs_may_be_one_shot_iterables():
    story, ids = returned()
    result = mod().derive_returns(iter(story.events), iter(story.runs))
    assert result == {"retornos": [row(ids, RETURN)], "rejeitados": 0}


def test_inputs_are_not_changed():
    story, _ = relayed()
    story.send(to="sec")
    story.runs.reverse()
    before = copy.deepcopy((story.events, story.runs))
    story.derive()
    assert (story.events, story.runs) == before


# ---------------------------------------------------------------- the two certain classes


def test_native_relay():
    story, ids = relayed()
    story.send(to="sec")
    assert story.rows() == [row(ids, RELAY)]


def test_native_relay_ignores_case_everywhere():
    story = Story()
    story.send(metadata=required(("QA", "Sec"), "A" * 40))
    ids = story.give_back(relay().upper(), profile="Qa")
    story.record(ids[1])["payload"]["reviewer"] = "qA"
    story.send(to="SEC", metadata=required(("qa", "sEC")))
    assert story.rows() == [row(ids, RELAY)]


@pytest.mark.parametrize("sent_again", [False, True])
def test_return_for_changes(sent_again):
    story, ids = returned()
    if sent_again:
        story.send()
    assert story.rows() == [row(ids, RETURN)]


@pytest.mark.parametrize("reason", ["conveyor is slow here", "see conveyor: approved by qa", "Conveyor - fix it"])
def test_only_the_conveyor_prefix_at_the_start_leaves_the_return_class(reason):
    story, ids = returned(reason)
    assert story.rows() == [row(ids, RETURN)]


def test_return_does_not_need_worker_bound_or_a_handoff_record():
    story = Story()
    ids = story.give_back("fix the parser", bound=False)
    assert story.rows() == [row(ids, RETURN)]


def test_relay_survives_a_crashed_run_before_the_next_handoff():
    story, ids = relayed()
    crashed = story.run("dev", "crashed")
    story.event("claimed", {"source_status": "ready"}, crashed)
    story.send(to="sec")
    assert story.rows() == [row(ids, RELAY)]


def test_null_profile_and_metadata_in_an_older_handoff_run_are_skipped():
    story = Story()
    story.send()
    story.run(None, "review_requested", None, None)
    story.run(None, None, None, None)
    story.run(None, "review_requested", None, required())
    ids = story.give_back(relay())
    story.send(to="sec")
    assert story.rows() == [row(ids, RELAY)]


def test_chain_of_three_with_two_relays_and_one_return():
    chain = ("qa", "sec", "ops")
    story = Story()
    story.send(metadata=required(chain))
    first = story.give_back(relay())
    story.send(to="sec", metadata=required(chain))
    second = story.give_back(relay("sec", SHA, "ops"), profile="sec")
    story.send(to="ops", metadata=required(chain))
    third = story.give_back("fix the parser", profile="ops")
    story.send(metadata=required(chain, OTHER_SHA))
    assert story.rows() == [row(first, RELAY), row(second, RELAY), row(third, RETURN)]


# ---------------------------------------------------------------- rule 1: event and run must meet


def test_event_whose_run_is_absent():
    story, ids = returned()
    story.runs = [run for run in story.runs if run["run_id"] != ids[0]]
    assert story.rows() == [unknown(ids, "sem_par")]


def test_event_without_run_id_and_its_lonely_run():
    story, (run_id, event_id) = returned()
    story.record(event_id)["run_id"] = None
    assert story.rows() == [unknown((run_id, None), "sem_par"), unknown((None, event_id), "sem_par")]


def test_run_without_event():
    story, (run_id, event_id) = returned()
    story.drop(event_id)
    assert story.rows() == [unknown((run_id, None), "sem_par")]


def test_run_of_another_card_is_not_a_pair():
    story, ids = returned()
    story.runs[-1]["task_id"] = "t_other"
    assert story.rows() == [unknown(ids, "sem_par"), unknown((ids[0], None), "sem_par", task="t_other")]


# ---------------------------------------------------------------- rule 2: the two records must agree


@pytest.mark.parametrize("field", ["reason", "reviewer"])
@pytest.mark.parametrize("value", [MISSING, None, "", "  \n", 7, ["qa"]])
def test_reason_and_reviewer_must_be_text(field, value):
    story, ids = returned()
    payload = story.record(ids[1])["payload"]
    if value is MISSING:
        del payload[field]
    else:
        payload[field] = value
    assert story.rows() == [unknown(ids, "inconsistente")]


@pytest.mark.parametrize("payload", [None, {}])
def test_return_without_payload(payload):
    story, ids = returned()
    story.record(ids[1])["payload"] = payload
    assert story.rows() == [unknown(ids, "inconsistente")]


@pytest.mark.parametrize("field, value", [
    ("outcome", "completed"), ("outcome", None), ("outcome", "Changes_Requested"),
    ("profile", "sec"), ("profile", None), ("profile", ""),
    ("summary", "another text"), ("summary", None), ("summary", ""),
])
def test_run_that_disagrees_with_the_event(field, value):
    story, ids = returned()
    story.runs[-1][field] = value
    assert story.rows() == [unknown(ids, "inconsistente")]


def test_reason_blank_on_both_sides():
    story, ids = returned("   ")
    assert story.rows() == [unknown(ids, "inconsistente")]


def test_outer_spaces_and_the_case_of_the_profile_do_not_matter():
    story, ids = returned()
    story.record(ids[1])["payload"]["reason"] = "  fix the parser\n"
    story.runs[-1].update(summary="\tfix the parser ", profile="QA")
    assert story.rows() == [row(ids, RETURN)]


def test_two_returns_in_the_same_run_are_both_inconsistent():
    story, (run_id, event_id) = returned()
    again = story.event("changes_requested", {"reason": "fix the parser", "reviewer": "qa"}, run_id)
    assert story.rows() == [unknown((run_id, event_id), "inconsistente"), unknown((run_id, again), "inconsistente")]


# ---------------------------------------------------------------- rule 3: proof that the run was a review


@pytest.mark.parametrize("claim", [None, {}, {"source_status": "ready"}, {"source_status": None}])
@pytest.mark.parametrize("reason", ["fix the parser", "relay"])
def test_claim_that_does_not_say_review(claim, reason):
    story = Story()
    story.send()
    ids = story.give_back(relay() if reason == "relay" else reason, claim=claim)
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "sem_prova_de_revisao")]


def _claim(story, ids):
    return next(e for e in story.events if e["kind"] == "claimed" and e["run_id"] == ids[0])


def test_claim_absent():
    story, ids = returned()
    story.events.remove(_claim(story, ids))
    assert story.rows() == [unknown(ids, "sem_prova_de_revisao")]


def test_claim_of_another_run_is_not_proof():
    story, ids = returned()
    _claim(story, ids)["run_id"] = 99
    assert story.rows() == [unknown(ids, "sem_prova_de_revisao")]


def test_claim_after_the_return_is_not_proof():
    story, ids = returned()
    story.events.remove(_claim(story, ids))
    story.event("claimed", {"source_status": "review"}, ids[0])
    assert story.rows() == [unknown(ids, "sem_prova_de_revisao")]


@pytest.mark.parametrize("first, last, proved", [("review", "ready", False), ("ready", "review", True)])
def test_the_last_claim_before_the_return_decides(first, last, proved):
    story = Story()
    run_id = story.run("qa", "changes_requested", "fix the parser")
    story.event("claimed", {"source_status": first}, run_id)
    story.event("claimed", {"source_status": last}, run_id)
    ids = run_id, story.event("changes_requested", {"reason": "fix the parser", "reviewer": "qa"}, run_id)
    story.event("claimed", {"source_status": first}, run_id)
    assert story.rows() == [row(ids, RETURN) if proved else unknown(ids, "sem_prova_de_revisao")]


# ---------------------------------------------------------------- rule 5: conveyor text that is not this relay


@pytest.mark.parametrize("reason", [
    "conveyor: chain record is missing",
    "  CONVEYOR: chain record is missing",
    relay(sha=OTHER_SHA),
    relay(following="ops"),
    relay(reviewer="sec"),
    relay() + " now",
])
@pytest.mark.parametrize("bound", [True, False])
def test_conveyor_text_that_is_not_the_expected_relay(reason, bound):
    story = Story()
    story.send()
    ids = story.give_back(reason, bound=bound)
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "retorno_conveyor")]


@pytest.mark.parametrize("metadata", [
    None, {}, {"conveyor_required": None}, {"conveyor_required": {"chain": [], "head_sha": SHA}},
    {"conveyor_required": {"chain": "qa", "head_sha": SHA}}, {"conveyor_required": {"chain": ["qa", "sec"]}},
    {"conveyor_required": {"chain": ["qa", 7], "head_sha": SHA}},
])
def test_relay_text_without_a_valid_handoff_record(metadata):
    story = Story()
    story.send(metadata=metadata)
    ids = story.give_back(relay())
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "retorno_conveyor")]


@pytest.mark.parametrize("chain, sha", [(["qa", "sec"], ""), (["qa", "sec", 7], SHA), (["qa", "sec", " "], SHA)])
def test_relay_text_that_matches_an_invalid_handoff_record(chain, sha):
    story = Story()
    story.send(metadata=required(chain, sha))
    ids = story.give_back(relay(sha=sha))
    story.send(to="sec", metadata=required(chain, sha))
    assert story.rows() == [unknown(ids, "retorno_conveyor")]


def test_a_later_handoff_record_does_not_prove_an_earlier_relay():
    story = Story()
    ids = story.give_back(relay())
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "retorno_conveyor")]


@pytest.mark.parametrize("profile", ["sec", "ops"])
def test_relay_text_by_the_last_reviewer_or_by_one_outside_the_chain(profile):
    story = Story()
    story.send()
    ids = story.give_back(relay(profile, SHA, "sec"), profile=profile)
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "retorno_conveyor")]


# ---------------------------------------------------------------- rule 6: a worker ran the relay


@pytest.mark.parametrize("sent", [True, False])
def test_relay_without_worker_bound(sent):
    story, ids = relayed(bound=False)
    if sent:
        story.send(to="sec")
    assert story.rows() == [unknown(ids, "sem_prova_de_revisao")]


def test_worker_bound_after_the_return_is_not_proof():
    story, ids = relayed(bound=False)
    story.event("worker_bound", {"pid": 1}, ids[0])
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "sem_prova_de_revisao")]


# ---------------------------------------------------------------- rules 7 and 8: the next handoff confirms the relay


def test_relay_still_waiting_for_the_handoff():
    story, ids = relayed()
    assert story.rows() == [unknown(ids, "repasse_pendente")]


def test_relay_text_written_by_hand_goes_back_to_the_same_reviewer():
    story, ids = relayed()
    story.send(to="qa")
    assert story.rows() == [unknown(ids, "repasse_nao_confirmado")]


@pytest.mark.parametrize("metadata", [
    None, {}, required(sha=OTHER_SHA), required(("qa", "sec", "ops")), required(("qa", "ops")),
], ids=["null", "no_record", "new_commit", "longer_chain", "other_chain"])
def test_next_handoff_with_another_record(metadata):
    story, ids = relayed()
    story.send(to="sec", metadata=metadata)
    assert story.rows() == [unknown(ids, "repasse_nao_confirmado")]


@pytest.mark.parametrize("payload", [None, {}, {"reviewer": None}, {"reviewer": 7}, {"reviewer": ["sec"]}, {"reviewer": ""}])
def test_next_handoff_without_a_readable_reviewer(payload):
    story, ids = relayed()
    _, event_id = story.send(to="sec")
    story.record(event_id)["payload"] = payload
    assert story.rows() == [unknown(ids, "repasse_nao_confirmado")]


@pytest.mark.parametrize("run_id", [None, 1, 2, 99], ids=["null", "older_handoff", "the_return", "absent"])
def test_next_handoff_with_the_wrong_run_is_not_replaced_by_a_later_one(run_id):
    story, ids = relayed()
    assert ids[0] == 2
    _, event_id = story.send(to="sec")
    story.record(event_id)["run_id"] = run_id
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "repasse_nao_confirmado")]


def test_next_handoff_written_by_a_profile_of_the_chain():
    story, ids = relayed()
    story.send(to="sec", profile="sec")
    assert story.rows() == [unknown(ids, "repasse_nao_confirmado")]


def test_only_the_first_later_handoff_counts():
    story, ids = relayed()
    story.send(to="qa")
    story.send(to="sec")
    assert story.rows() == [unknown(ids, "repasse_nao_confirmado")]


# ---------------------------------------------------------------- duplicates, conflicts and malformed records


def test_equal_duplicates_count_once():
    story, ids = relayed()
    story.send(to="sec")
    story.events += copy.deepcopy(story.events)
    story.runs += copy.deepcopy(story.runs)
    assert story.rows() == [row(ids, RELAY)]


def test_fields_outside_the_contract_are_ignored():
    story, ids = returned()
    story.events.append({**copy.deepcopy(story.events[-1]), "extra": 1})
    story.runs.append({**copy.deepcopy(story.runs[-1]), "extra": 1})
    assert story.rows() == [row(ids, RETURN)]


def _add_conflict(story, where, field, value):
    records = getattr(story, where)
    records.append({**copy.deepcopy(records[-1]), field: value})


CONFLICTS = [
    ("events", "kind", "heartbeat"), ("events", "payload", None), ("events", "run_id", None), ("events", "created_at", 1),
    ("runs", "profile", "sec"), ("runs", "outcome", None), ("runs", "summary", "x"), ("runs", "metadata", {"x": 1}),
]


@pytest.mark.parametrize("where, field, value", CONFLICTS)
@pytest.mark.parametrize("backwards", [False, True])
def test_conflicting_key_makes_the_whole_card_one_line(where, field, value, backwards):
    story, _ = returned()
    _add_conflict(story, where, field, value)
    if backwards:
        getattr(story, where).reverse()
    assert story.rows() == [card_line("chave_conflitante")]


BAD_EVENTS = [
    ("event_id", MISSING), ("event_id", 0), ("event_id", True), ("event_id", "9"), ("kind", MISSING), ("kind", None),
    ("payload", MISSING), ("payload", "?"), ("run_id", MISSING), ("run_id", "1"), ("created_at", MISSING),
    ("created_at", float("nan")),
]
BAD_RUNS = [
    ("run_id", MISSING), ("run_id", None), ("run_id", 0), ("run_id", -1), ("run_id", True), ("run_id", "1"), ("run_id", 1.0),
    ("profile", MISSING), ("profile", 7), ("outcome", MISSING), ("outcome", 7), ("summary", MISSING), ("summary", 7),
    ("metadata", MISSING), ("metadata", "{}"), ("metadata", []),
]


def _break(record, field, value):
    record = copy.deepcopy(record)
    if value is MISSING:
        del record[field]
    else:
        record[field] = value
    return record


@pytest.mark.parametrize("where, field, value", [("events", *bad) for bad in BAD_EVENTS] + [("runs", *bad) for bad in BAD_RUNS])
@pytest.mark.parametrize("with_return", [True, False])
def test_malformed_record_makes_the_whole_card_one_line(where, field, value, with_return):
    story = Story()
    story.send()
    if with_return:
        story.give_back("fix the parser")
    records = getattr(story, where)
    records[0] = _break(records[0], field, value)
    assert story.rows() == [card_line("registro_invalido")]


@pytest.mark.parametrize("bad_in", ["events", "runs"])
@pytest.mark.parametrize("conflict_in", ["events", "runs"])
@pytest.mark.parametrize("bad_first", [True, False])
def test_malformed_beats_conflicting_in_any_order(bad_in, conflict_in, bad_first):
    story, _ = returned()
    _add_conflict(story, conflict_in, "run_id" if conflict_in == "events" else "summary",
                  None if conflict_in == "events" else "x")
    records = getattr(story, bad_in)
    bad = _break(records[0], "run_id", "1")
    records.insert(0 if bad_first else len(records), bad)
    assert story.rows() == [card_line("registro_invalido")]


def test_a_broken_card_does_not_change_the_others():
    good, ids = returned()
    bad = Story(task="t_bad")
    bad.send()
    bad.runs[0]["metadata"] = "{}"
    result = mod().derive_returns(bad.events + good.events, bad.runs + good.runs)
    assert result == {"retornos": [card_line("registro_invalido", task="t_bad"), row(ids, RETURN)], "rejeitados": 0}


def test_records_without_an_identity_are_counted_in_both_inputs():
    story, ids = returned()
    nobody = [None, 5, "demo", [], {}, {"board": B}, {"task_id": T}, {"board": "", "task_id": T},
              {"board": B, "task_id": ""}, {"board": B, "task_id": 7}, {"board": None, "task_id": T}]
    result = mod().derive_returns(nobody + story.events, story.runs + nobody[:4])
    assert result == {"retornos": [row(ids, RETURN)], "rejeitados": len(nobody) + 4}


# ---------------------------------------------------------------- order, isolation and secrecy


def test_same_card_id_in_two_boards():
    demo, demo_ids = relayed()
    demo.send(to="sec")
    other = Story(board="outro")
    other.send()
    other_ids = other.give_back(relay())
    result = mod().derive_returns(other.events + demo.events, other.runs + demo.runs)
    assert result["retornos"] == [row(demo_ids, RELAY), unknown(other_ids, "repasse_pendente", board="outro")]


def _mixed():
    """Four cards in two boards, with every kind of line."""
    first, _ = relayed()
    first.send(to="sec")
    first.give_back("fix the parser", profile="sec")
    first.send(metadata=required(sha=OTHER_SHA))
    first.give_back(relay(sha=OTHER_SHA))
    lonely = first.give_back("no run id", profile="sec")
    first.record(lonely[1])["run_id"] = None
    second = Story(board="outro")
    second.send()
    second.give_back("conveyor: chain record is missing")
    broken = Story(task="t_bad")
    broken.send()
    _add_conflict(broken, "runs", "summary", "x")
    high = Story(task="t_high", first_event=100, first_run=10)
    high.give_back("one")
    high.give_back("two")
    stories = (first, second, broken, high)
    return [e for s in stories for e in s.events], [r for s in stories for r in s.runs]


def test_lines_are_sorted_by_board_card_run_and_event_with_nulls_last():
    events, runs = _mixed()
    lines = mod().derive_returns(events, runs)["retornos"]
    keys = [(l["board"], l["task_id"], l["run_id"], l["event_id"]) for l in lines]
    assert keys == [
        (B, "t_bad", None, None),
        (B, T, 2, 6), (B, T, 4, 12), (B, T, 6, 18), (B, T, 7, None), (B, T, None, 21),
        (B, "t_high", 10, 102), (B, "t_high", 11, 105),
        ("outro", T, 2, 6),
    ]


def test_numeric_ids_are_sorted_as_numbers():
    story = Story(first_event=8, first_run=9)
    first, second = story.give_back("one"), story.give_back("two")
    assert (first, second) == ((9, 10), (10, 13))
    assert story.rows() == [row(first, RETURN), row(second, RETURN)]


@pytest.mark.parametrize("seed", range(20))
def test_order_of_arrival_does_not_matter(seed):
    events, runs = _mixed()
    expected = mod().derive_returns(events, runs)
    shuffler = random.Random(seed)
    shuffler.shuffle(events)
    shuffler.shuffle(runs)
    assert mod().derive_returns(events, runs) == expected


def test_time_does_not_matter():
    events, runs = _mixed()
    expected = mod().derive_returns(events, runs)
    for event in events:
        event["created_at"] = -event["created_at"]
    assert mod().derive_returns(events, runs) == expected


def test_lines_have_only_the_six_fields_and_known_labels():
    events, runs = _mixed()
    result = mod().derive_returns(events, runs)
    assert set(result) == {"retornos", "rejeitados"}
    for line in result["retornos"]:
        assert set(line) == FIELDS
        assert line["classe"] in {RETURN, RELAY, "indeterminado"}
        assert (line["motivo"] is None) == (line["classe"] != "indeterminado")


@pytest.mark.parametrize("prefix", ["", "conveyor: "])
def test_no_text_of_the_inputs_reaches_the_result(prefix):
    mark = "SENTINEL"
    story = Story()
    story.send(to=mark, profile=mark, metadata={**required((mark, "sec")), "note": mark})
    story.give_back(f"{prefix}{mark}", profile=mark)
    story.give_back(relay(mark), profile=mark)
    story.send(to="sec", metadata={**required((mark, "sec")), "note": mark})
    story.run(mark, mark, mark, {mark: mark})
    story.event(mark, {mark: mark})
    result = story.derive()
    assert len(result["retornos"]) == 2
    assert mark.lower() not in json.dumps(result).lower()
