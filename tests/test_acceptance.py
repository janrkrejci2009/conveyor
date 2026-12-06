"""The acceptance checkers' decisions, run on cards shaped like real `hermes kanban show --json` output.

`return_round_card` and `merged_card` copy the shape of two cards from a live run, with every
personal value replaced. No live card has gone through two reviewers yet, so `chain_card`
follows the hop wording in docs/review-chain.md and has not been compared with a live card.
"""

import importlib.util
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_live", ROOT / "acceptance" / "check_live.py")
live = importlib.util.module_from_spec(spec)
sys.modules["check_live"] = live
spec.loader.exec_module(live)

SHA = "0cc5eb5229fe1e0fe5c45659af0d0dc43b924c1e"
OTHER = "1754e70c265ff1793ead7e46aa542876d10aac38"
PR = "https://github.com/acme/shop/pull/7"
HOME_DB = "/data/hermes/profiles/{}/state.db"


def event(kind, run_id=None, **payload):
    return {"kind": kind, "payload": payload or None, "created_at": 1796587824, "run_id": run_id}


def run(run_id, profile, outcome, **metadata):
    return {"id": run_id, "profile": profile, "step_key": None, "status": "done", "outcome": outcome,
            "summary": "text", "error": None, "metadata": metadata or None}


def admitted(run_id, profile, session):
    return event("owner_admitted", run_id, db=HOME_DB.format(profile), session_id=session, pid=1)


def card_json(runs, events, status="done", task="t_aaaaaaaa", creator=None, assignee="impl"):
    created = event("created", None, assignee=assignee, status="ready", parents=[], creator_task_id=creator)
    noise = [event("claimed", runs[0]["id"], lock="host:1"), event("heartbeat", runs[0]["id"])]
    return {"task": {"id": task, "title": "Add percent_of", "status": status, "assignee": "rev"},
            "runs": runs, "events": [created] + noise + events, "comments": [], "parents": [], "children": []}


def return_round_card():
    """The shape of a live card: a return in round 1, a pass in round 2, haiku implements and sonnet reviews."""
    runs = [run(14, "impl", "review_requested", head_sha=SHA, pr=None),
            run(15, "rev", "changes_requested"),
            run(16, "impl", "review_requested", head_sha=SHA, pr=None),
            run(17, "rev", "completed", review_outcome="approved", approved_head_sha=SHA, head_sha=SHA, pr=None)]
    events = [admitted(14, "impl", "s14"), event("review_requested", 14, implementer="impl", reviewer="rev"),
              admitted(15, "rev", "s15"),
              event("changes_requested", 15, reason="Return-path test", implementer="impl", reviewer="rev", status="ready"),
              admitted(16, "impl", "s16"), event("review_requested", 16, implementer="impl", reviewer="rev"),
              admitted(17, "rev", "s17"), event("completed", 17, summary="approved")]
    return card_json(runs, events)


RETURN_ROUND_MODELS = {14: "haiku", 15: "sonnet", 16: "haiku", 17: "sonnet"}


def hop_reason(reviewer, sha, number, total, following):
    return f"conveyor: approved by {reviewer} at {sha}; the implementer hands the card to {following}"


def chain_card(*, final_profile="sec", final_sha=SHA, hop_sha=SHA, hop_next="sec", hop_implementer="impl",
               extra_runs=(), task="t_bbbbbbbb", creator=None, status="done"):
    runs = [run(1, "impl", "review_requested", head_sha=SHA, pr=PR),
            run(2, "qa", "changes_requested"),
            run(3, final_profile, "completed", review_outcome="approved", approved_head_sha=final_sha, head_sha=SHA, pr=PR,
                conveyor_chain={"chain": ["qa", final_profile], "head_sha": final_sha, "approvals": ["qa", final_profile]}),
            *extra_runs]
    events = [event("changes_requested", 2, reason=hop_reason("qa", hop_sha, 1, 2, hop_next),
                    implementer=hop_implementer, reviewer="qa", status="ready")]
    return card_json(runs, events, status=status, task=task, creator=creator)


CHAIN_MODELS = {1: "haiku", 2: "sonnet", 3: "gpt-x"}


def fact(facts, name_part):
    return next(item for item in facts if name_part in item.name)


def failing(facts):
    found = live.first_failure(facts)
    return found.name if found else None


def test_a_card_with_a_return_and_model_switches_parses_to_its_runs_and_session_ids():
    card = live.parse_card(return_round_card())
    assert [(item.id, item.profile, item.session_id) for item in card.runs] == [
        (14, "impl", "s14"), (15, "rev", "s15"), (16, "impl", "s16"), (17, "rev", "s17")]
    assert live.implementer_of(card) == "impl"
    assert live.reviewers_of(card) == ("rev",)
    assert live.went_through_chain(card) is False


def test_the_live_return_round_card_passes_the_return_and_model_facts_and_fails_the_two_reviewer_fact():
    facts = live.check_chain(live.parse_card(return_round_card()), RETURN_ROUND_MODELS)
    assert failing(facts) == "two or more distinct reviewers approved the same head commit"
    assert fact(facts, "every return went back").ok is True
    assert fact(facts, "session model differs").ok is True
    assert fact(facts, "never completed or approved").ok is True


def test_a_two_reviewer_card_passes_every_fact():
    facts = live.check_chain(live.parse_card(chain_card()), CHAIN_MODELS)
    assert failing(facts) is None
    assert len(facts) == 6


def test_a_card_is_selected_for_the_chain_only_when_two_reviewers_ran():
    assert live.went_through_chain(live.parse_card(chain_card())) is True
    assert live.went_through_chain(live.parse_card(return_round_card())) is False
    assert live.went_through_chain(live.parse_card(chain_card(status="review"))) is False


def test_the_chain_fails_when_the_implementer_completed_the_card():
    card = chain_card(extra_runs=[run(4, "impl", "completed", review_outcome="approved", approved_head_sha=SHA)])
    assert failing(live.check_chain(live.parse_card(card), {**CHAIN_MODELS, 4: "haiku"})) == (
        "the implementer 'impl' never completed or approved the card")


def test_the_chain_fails_when_the_first_reviewer_approved_another_commit():
    card = chain_card(hop_sha=OTHER)
    assert failing(live.check_chain(live.parse_card(card), CHAIN_MODELS)) == (
        "two or more distinct reviewers approved the same head commit")


def test_the_chain_fails_when_the_final_approval_names_no_commit():
    card = chain_card(final_sha="")
    assert failing(live.check_chain(live.parse_card(card), CHAIN_MODELS)) == (
        "two or more distinct reviewers approved the same head commit")


def test_the_chain_fails_when_the_same_reviewer_approved_twice():
    card = chain_card(final_profile="qa")
    assert failing(live.check_chain(live.parse_card(card), CHAIN_MODELS)) == (
        "two or more distinct reviewers approved the same head commit")


def test_the_chain_fails_when_the_card_passed_to_a_reviewer_who_did_not_finish_it():
    card = chain_card(hop_next="audit")
    assert failing(live.check_chain(live.parse_card(card), CHAIN_MODELS)) == (
        "the approvals came in review order, each handing the card to the next reviewer")


def test_the_chain_fails_when_a_hop_recorded_the_reviewer_as_implementer():
    card = chain_card(hop_implementer="qa")
    assert failing(live.check_chain(live.parse_card(card), CHAIN_MODELS)) == "every return went back to the implementer"


def test_a_return_by_the_later_reviewer_passes_when_the_implementer_ran_next():
    returned = event("changes_requested", 3, reason="Fix the edge case", implementer="impl", reviewer="sec", status="ready")
    card = chain_card()
    card["runs"] = [run(1, "impl", "review_requested", head_sha=OTHER, pr=PR),
                    run(2, "qa", "changes_requested"),
                    run(3, "sec", "changes_requested"),
                    run(4, "impl", "review_requested", head_sha=SHA, pr=PR),
                    run(5, "qa", "changes_requested"),
                    run(6, "sec", "completed", review_outcome="approved", approved_head_sha=SHA, pr=PR,
                        conveyor_chain={"chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa", "sec"]})]
    card["events"] = [item for item in card["events"] if item["kind"] != "changes_requested"] + [
        event("changes_requested", 2, reason=hop_reason("qa", OTHER, 1, 2, "sec"), implementer="impl", reviewer="qa"),
        returned,
        event("changes_requested", 5, reason=hop_reason("qa", SHA, 1, 2, "sec"), implementer="impl", reviewer="qa")]
    models = {1: "haiku", 2: "sonnet", 3: "gpt-x", 4: "haiku", 5: "sonnet", 6: "gpt-x"}
    assert failing(live.check_chain(live.parse_card(card), models)) is None


def test_a_return_by_the_later_reviewer_fails_when_the_next_run_is_not_the_implementer():
    card = chain_card()
    card["runs"] = [run(1, "impl", "review_requested", head_sha=SHA, pr=PR),
                    run(2, "sec", "changes_requested"),
                    run(3, "qa", "completed", review_outcome="approved", approved_head_sha=SHA, pr=PR)]
    card["events"] = [item for item in card["events"] if item["kind"] != "changes_requested"] + [
        event("changes_requested", 2, reason="Fix it", implementer="impl", reviewer="sec", status="ready")]
    facts = live.check_chain(live.parse_card(card), CHAIN_MODELS)
    assert fact(facts, "every return went back").detail == (
        "the run after the return of run 2 belongs to 'qa', not 'impl'")
    assert fact(facts, "every return went back").ok is False


def test_the_chain_fails_when_a_reviewer_ran_on_the_implementers_model():
    facts = live.check_chain(live.parse_card(chain_card()), {1: "haiku", 2: "haiku", 3: "gpt-x"})
    assert failing(facts) == "every review run's session model differs from every implementation run's session model"
    assert fact(facts, "session model").detail == "review models ['gpt-x', 'haiku'], implementation models ['haiku']"


def test_the_chain_fails_when_a_session_model_could_not_be_read():
    facts = live.check_chain(live.parse_card(chain_card()), {1: "haiku", 2: None, 3: "gpt-x"})
    assert failing(facts) == "every review run's session model differs from every implementation run's session model"


def merged_card(**changes):
    runs = [run(26, "impl", "review_requested", head_sha=SHA, pr=PR),
            run(27, "rev", "completed", review_outcome="approved", approved_head_sha=SHA, head_sha=SHA, pr=PR)]
    return live.parse_card(card_json(runs, [event("completed", 27, summary="approved")], **changes))


MERGED = live.PrView("MERGED", "a20b14af3666b6805683b9b21539448179ce3e07", SHA)


def test_a_merged_pull_request_at_the_approved_commit_passes_the_merge_check():
    facts = live.check_merge(merged_card(), MERGED)
    assert failing(facts) is None
    assert len(facts) == 5


def test_the_merge_check_fails_when_the_pull_request_is_not_merged():
    facts = live.check_merge(merged_card(), live.PrView("OPEN", "", SHA))
    assert failing(facts) == "the pull request is MERGED on GitHub"
    assert fact(facts, "MERGED").detail == "state is 'OPEN'"


def test_the_merge_check_fails_when_the_merged_head_is_not_the_approved_one():
    facts = live.check_merge(merged_card(), live.PrView("MERGED", MERGED.merge_commit, OTHER))
    assert failing(facts) == "the merged head equals the last reviewer's approved_head_sha"


def test_the_merge_check_fails_when_gh_could_not_read_the_pull_request():
    assert failing(live.check_merge(merged_card(), None)) == "the pull request could be read on GitHub"


def test_the_merge_check_fails_for_a_card_with_no_pull_request():
    card = live.parse_card(card_json([run(1, "impl", "review_requested"), run(2, "rev", "completed")], []))
    assert failing(live.check_merge(card, MERGED)) == "the card records a pull request"


def test_a_refused_card_passes_when_its_pull_request_is_open_and_the_queue_says_head_changed():
    open_view = live.PrView("OPEN", "", OTHER)
    facts = live.check_refused(merged_card(), open_view, [{"code": "head-changed", "task_id": "t_aaaaaaaa"}])
    assert failing(facts) is None


def test_a_refused_card_fails_when_its_pull_request_was_merged():
    facts = live.check_refused(merged_card(), MERGED, [{"code": "head-changed"}])
    assert failing(facts) == "the refused card's pull request is not merged"


def test_a_refused_card_fails_when_the_queue_recorded_another_code():
    facts = live.check_refused(merged_card(), live.PrView("OPEN", "", OTHER), [{"code": "secret-found"}])
    assert failing(facts) == "the merge queue recorded the refused card with code 'head-changed'"
    assert fact(facts, "merge queue").detail == "failed entries carry codes ['secret-found']"


def test_a_card_created_by_another_card_does_not_count_as_created_by_a_person():
    assert live.created_by_person(live.parse_card(chain_card())) is True
    assert failing(live.check_person(live.parse_card(chain_card(creator="t_cccccccc")))) == (
        "a person created the card (event created, no creator_task_id)")


def test_parse_view_reads_gh_output_and_refuses_anything_else():
    text = json.dumps({"headRefOid": SHA, "mergeCommit": {"oid": "abc"}, "state": "MERGED"})
    assert live.parse_view(text) == live.PrView("MERGED", "abc", SHA)
    assert live.parse_view(json.dumps({"headRefOid": OTHER, "mergeCommit": None, "state": "CLOSED"})) == (
        live.PrView("CLOSED", "", OTHER))
    assert live.parse_view("not json") is None


def test_parse_card_refuses_output_that_is_not_a_card():
    with pytest.raises(ValueError):
        live.parse_card({"error": "no such task"})


def test_hermes_root_drops_a_profiles_part():
    assert live.hermes_root({"HERMES_HOME": "/data/hermes/profiles/impl"}) == Path("/data/hermes")
    assert live.hermes_root({"HERMES_HOME": "/data/hermes"}) == Path("/data/hermes")


def test_session_model_reads_the_sessions_table_read_only(tmp_path):
    database = tmp_path / "state.db"
    connection = sqlite3.connect(database)
    connection.execute("create table sessions (id text primary key, model text, started_at real)")
    connection.execute("insert into sessions values ('s1', 'claude-haiku-5-5', 1.0)")
    connection.commit()
    connection.close()
    assert live.session_model(str(database), "s1") == "claude-haiku-5-5"
    assert live.session_model(str(database), "missing") is None
    assert live.session_model(str(tmp_path / "absent.db"), "s1") is None
    assert not (tmp_path / "absent.db").exists()


class FakeHermes:
    """Answers the `hermes kanban` and `gh` calls from dictionaries."""

    def __init__(self, cards, prs=None):
        self.cards = cards
        self.prs = prs or {}
        self.calls = []

    def __call__(self, argv):
        self.calls.append(argv)
        if argv[0] == "gh":
            view = self.prs.get(argv[3])
            return subprocess.CompletedProcess(argv, 0 if view else 1, json.dumps(view) if view else "", "")
        verb = argv[4]
        if verb == "list":
            listed = [{"id": key, "completed_at": value["task"].get("completed_at", 0)} for key, value in self.cards.items()]
            return subprocess.CompletedProcess(argv, 0, json.dumps(listed), "")
        data = self.cards.get(argv[5])
        return subprocess.CompletedProcess(argv, 0 if data else 1, json.dumps(data) if data else "", "")


def with_sessions(tmp_path, data, models):
    """Point each run's owner_admitted event at a real state.db that holds the session."""
    database = tmp_path / "state.db"
    connection = sqlite3.connect(database)
    connection.execute("create table if not exists sessions (id text primary key, model text, started_at real)")
    for item in data["events"]:
        if item["kind"] == "owner_admitted":
            item["payload"]["db"] = str(database)
    for run_id, model in models.items():
        connection.execute("insert or replace into sessions values (?, ?, 1.0)", (f"s{run_id}", model))
    connection.commit()
    connection.close()
    return data


def chain_with_sessions(tmp_path, models=CHAIN_MODELS, **changes):
    data = chain_card(**changes)
    data["events"] += [admitted(1, "impl", "s1"), admitted(2, "qa", "s2"), admitted(3, "sec", "s3")]
    data["task"]["completed_at"] = 100
    return with_sessions(tmp_path, data, models)


def test_the_chain_command_passes_and_prints_each_fact(tmp_path, capsys):
    hermes = FakeHermes({"t_bbbbbbbb": chain_with_sessions(tmp_path)})
    assert live.main(["chain", "--board", "b"], runner=hermes) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "card t_bbbbbbbb on board b"
    assert len(lines) == 7 and all(line.startswith("ok   ") for line in lines[1:])


def test_the_chain_command_exits_1_and_names_the_first_failed_fact(tmp_path, capsys):
    hermes = FakeHermes({"t_bbbbbbbb": chain_with_sessions(tmp_path, models={1: "haiku", 2: "haiku", 3: "gpt-x"})})
    assert live.main(["chain", "--board", "b", "--card", "t_bbbbbbbb"], runner=hermes) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        "FAIL every review run's session model differs from every implementation run's session model: "
        "review models ['gpt-x', 'haiku'], implementation models ['haiku']")


def test_the_chain_command_exits_2_when_no_card_went_through_two_reviewers(capsys):
    hermes = FakeHermes({"t_aaaaaaaa": return_round_card()})
    assert live.main(["chain", "--board", "b"], runner=hermes) == 2
    assert capsys.readouterr().err == "cannot check: no done card on board b that went through two or more reviewers\n"


def test_the_chain_command_takes_the_newest_done_card_that_went_through_two_reviewers(tmp_path, capsys):
    older = chain_with_sessions(tmp_path, task="t_old00000")
    older["task"]["completed_at"] = 50
    newer = chain_with_sessions(tmp_path, task="t_new00000")
    newer["task"]["completed_at"] = 90
    single = return_round_card()
    single["task"]["completed_at"] = 200
    hermes = FakeHermes({"t_old00000": older, "t_aaaaaaaa": single, "t_new00000": newer})
    live.main(["chain", "--board", "b"], runner=hermes)
    assert capsys.readouterr().out.splitlines()[0] == "card t_new00000 on board b"


def test_the_merge_command_checks_a_merged_card_and_a_refused_card(tmp_path, capsys):
    merged = merged_card_data("t_30000000")
    refused = merged_card_data("t_01000000")
    refused_url = "https://github.com/acme/shop/pull/8"
    for item in refused["runs"]:
        item["metadata"]["pr"] = refused_url
    queue = live.hermes_root() / "plugin-data" / "conveyor" / "merge-queue" / "failed"
    queue.mkdir(parents=True)
    (queue / "b--t_01000000--25.json").write_text(json.dumps({"code": "head-changed", "task_id": "t_01000000"}))
    hermes = FakeHermes({"t_30000000": merged, "t_01000000": refused}, {
        PR: {"state": "MERGED", "mergeCommit": {"oid": "abc"}, "headRefOid": SHA},
        refused_url: {"state": "CLOSED", "mergeCommit": None, "headRefOid": OTHER}})
    assert live.main(["merge", "--board", "b", "--card", "t_30000000", "--refused", "t_01000000"], runner=hermes) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "ok   the merge queue recorded the refused card with code 'head-changed'"


def merged_card_data(task):
    runs = [run(26, "impl", "review_requested", head_sha=SHA, pr=PR),
            run(27, "rev", "completed", review_outcome="approved", approved_head_sha=SHA, head_sha=SHA, pr=PR)]
    return card_json(runs, [], task=task)


def test_the_merge_command_exits_1_when_the_pull_request_is_still_open(capsys):
    hermes = FakeHermes({"t_30000000": merged_card_data("t_30000000")},
                        {PR: {"state": "OPEN", "mergeCommit": None, "headRefOid": SHA}})
    assert live.main(["merge", "--board", "b", "--card", "t_30000000"], runner=hermes) == 1
    assert capsys.readouterr().out.splitlines()[-1] == "FAIL the pull request is MERGED on GitHub: state is 'OPEN'"


def test_the_merge_command_exits_1_when_the_refused_card_has_no_queue_entry(capsys):
    hermes = FakeHermes({"t_30000000": merged_card_data("t_30000000"), "t_01000000": merged_card_data("t_01000000")},
                        {PR: {"state": "MERGED", "mergeCommit": {"oid": "abc"}, "headRefOid": SHA}})
    assert live.main(["merge", "--board", "b", "--card", "t_30000000", "--refused", "t_01000000"], runner=hermes) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        "FAIL the refused card's pull request is not merged: state is 'MERGED'")


def test_the_board_command_follows_a_person_created_card_to_main(tmp_path, capsys):
    data = chain_with_sessions(tmp_path)
    hermes = FakeHermes({"t_bbbbbbbb": data}, {PR: {"state": "MERGED", "mergeCommit": {"oid": "abc"}, "headRefOid": SHA}})
    assert live.main(["board", "--board", "b"], runner=hermes) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "newest done card t_bbbbbbbb on board b"
    assert lines[1] == "ok   a person created the card (event created, no creator_task_id)"
    assert lines[-1] == "ok   the merged head equals the last reviewer's approved_head_sha"


def test_the_board_command_fails_when_another_card_created_the_card(tmp_path, capsys):
    data = chain_with_sessions(tmp_path, creator="t_cccccccc")
    hermes = FakeHermes({"t_bbbbbbbb": data}, {PR: {"state": "MERGED", "mergeCommit": {"oid": "abc"}, "headRefOid": SHA}})
    assert live.main(["board", "--board", "b"], runner=hermes) == 1
    assert capsys.readouterr().out.splitlines()[-1] == (
        "FAIL a person created the card (event created, no creator_task_id): "
        "the created event names a creator card, or there is none")


def test_the_board_command_fails_when_the_newest_card_went_through_one_reviewer(capsys):
    hermes = FakeHermes({"t_aaaaaaaa": return_round_card()})
    assert live.main(["board", "--board", "b"], runner=hermes) == 1
    assert capsys.readouterr().out.splitlines()[-1].startswith(
        "FAIL two or more distinct reviewers approved the same head commit")
