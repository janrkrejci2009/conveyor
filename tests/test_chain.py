import json
import subprocess

import pytest

from conveyor import chain, doctor, merge, stage_model

SHA = "a" * 40
NEW_SHA = "b" * 40
URL = "https://github.com/acme/shop/pull/7"
RUN = "42"
SHOW = ["hermes", "kanban", "--board", "shop", "show", "t_1", "--json"]
LIVE = json.dumps({"task": {"id": "t_1", "status": "running"},
                   "runs": [{"id": 41, "profile": "impl", "ended_at": 1700000000},
                            {"id": 42, "profile": "qa", "ended_at": None}]})
ENDED = json.dumps({"task": {"id": "t_1", "status": "ready"},
                    "runs": [{"id": 41, "profile": "impl", "ended_at": 1700000000},
                             {"id": 42, "profile": "qa", "ended_at": 1700000100}]})
OK = '{"ok": true, "task_id": "t_1", "status": "ready"}'
REASON = f"conveyor: approved by qa at {SHA}; the implementer hands the card to sec"
RELAYED = {
    "action": "block",
    "message": f"conveyor recorded your approval at {SHA} and returned the card to the implementer, "
               "who hands it to sec. Your run is over: call no other Kanban tool and stop.",
}
RETRY = {
    "action": "block",
    "message": "conveyor could not return the card to the implementer for the hand-off to sec, "
               "so it recorded nothing. Call kanban_complete again with the same metadata.",
}
FRESH = {"implementer": "impl", "chain": ["qa", "sec"], "head_sha": SHA, "approvals": []}
AFTER_QA = {"implementer": "impl", "chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa"]}
APPROVED = {"review_outcome": "approved", "approved_head_sha": SHA}
HANDOFF = {"pr": URL, "head_sha": SHA}


class FakeContext:
    def __init__(self, profile_name, settings=None, source="kanban", dispatch_result=OK):
        self.profile_name, self.settings, self.source = profile_name, settings or {}, source
        self.hooks, self.dispatched, self.dispatch_result = {}, [], dispatch_result

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        self.dispatched.append((name, args))
        if isinstance(self.dispatch_result, Exception):
            raise self.dispatch_result
        return self.dispatch_result


class FakeRunner:
    def __init__(self):
        self.calls, self.stdout, self.returncode = [], LIVE, 0

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, "boom" if self.returncode else "")

    @property
    def argvs(self):
        return [argv for argv, _ in self.calls]


@pytest.fixture
def runner(monkeypatch):
    fake = FakeRunner()
    monkeypatch.setattr(stage_model, "run_subprocess", fake)
    return fake


@pytest.fixture(autouse=True)
def worker(monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", RUN)


@pytest.fixture
def make(plugin, runner):
    def build(profile, review_chain=("qa", "sec"), source="kanban", dispatch_result=OK):
        ctx = FakeContext(profile, {"review_chain": list(review_chain)}, source, dispatch_result)
        plugin.register(ctx)
        return ctx
    return build


def state_file():
    return chain.chains_dir() / "shop--t_1.json"


def write_state(data):
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(data))


def stored():
    return json.loads(state_file().read_text())


def hand_over(ctx, sha=SHA, result=OK, **extra):
    """The implementer's kanban_request_review through both hooks, as Hermes runs them."""
    args = {"summary": "s", "metadata": {"pr": URL, "head_sha": sha}, **extra}
    directive = ctx.hooks["pre_tool_call"](tool_name="kanban_request_review", args=args)
    if directive and directive["action"] == "block":
        ctx.hooks["post_tool_call"](tool_name="kanban_request_review", args=args,
                                    result=json.dumps({"error": directive["message"]}))
        return directive
    final = {**args, **(directive["args"] if directive else {})}
    ctx.hooks["post_tool_call"](tool_name="kanban_request_review", args=final, result=result)
    return directive


def complete(ctx, metadata=None, **extra):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_complete",
                                      args={"summary": "s", "metadata": APPROVED if metadata is None else metadata, **extra})


def test_a_two_reviewer_card_relays_through_the_implementer_and_merges(make, runner):
    impl, qa, sec = make("impl"), make("qa"), make("sec")

    assert hand_over(impl) == {"action": "modify", "args": {"reviewer": "qa"}}
    assert stored() == FRESH
    assert runner.argvs == [SHOW]

    assert complete(qa) == RELAYED
    assert qa.dispatched == [("kanban_request_changes", {"task_id": "t_1", "reason": REASON})]
    assert runner.argvs == [SHOW, SHOW]
    assert stored() == AFTER_QA

    assert hand_over(impl) == {"action": "modify", "args": {"reviewer": "sec"}}
    assert stored() == AFTER_QA
    assert runner.argvs == [SHOW, SHOW, SHOW]

    final = complete(sec)
    assert final == {"action": "modify", "args": {"metadata": {
        "review_outcome": "approved", "approved_head_sha": SHA,
        "conveyor_chain": {"chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa", "sec"]}}}}
    assert sec.dispatched == []
    assert runner.argvs == [SHOW, SHOW, SHOW, SHOW]

    card = merge.parse_card(json.dumps({
        "task": {"id": "t_1", "status": "done"},
        "runs": [{"id": 7, "profile": "impl", "outcome": "review_requested", "metadata": HANDOFF},
                 {"id": 8, "profile": "qa", "outcome": "changes_requested", "metadata": {}},
                 {"id": 9, "profile": "impl", "outcome": "review_requested", "metadata": HANDOFF},
                 {"id": 10, "profile": "sec", "outcome": "completed", "metadata": final["args"]["metadata"]}],
        "events": [{"kind": "claimed", "run_id": 10}, {"kind": "worker_bound", "run_id": 10}],
    }))
    decision = merge.decide(card, merge.MergeSettings(enabled=True, repos=("acme/shop",)),
                            lambda profile: [doctor.Role.REVIEW], task_id="t_1", run_id=10)
    assert (decision.outcome, decision.url, decision.sha) == ("merge", URL, SHA)


def test_the_handoff_writes_the_state_only_after_hermes_accepted_it(make):
    impl = make("impl")
    assert impl.hooks["pre_tool_call"](tool_name="kanban_request_review",
                                       args={"summary": "s", "metadata": {"head_sha": SHA}}) == \
        {"action": "modify", "args": {"reviewer": "qa"}}
    assert not state_file().exists()
    hand_over(impl, result='{"error": "could not request review for t_1: run 41 is not current"}')
    assert not state_file().exists()


def test_a_failing_previous_handoff_does_not_overwrite_the_state(make):
    write_state(AFTER_QA)
    hand_over(make("impl"), sha=NEW_SHA, result='{"error": "stale run"}')
    assert stored() == AFTER_QA


@pytest.mark.parametrize("result", ['{"error": "the run ended"}', "not json", RuntimeError("tool crashed")])
def test_a_failed_dispatch_records_nothing_and_the_retry_works(make, runner, result):
    write_state(FRESH)
    qa = make("qa", dispatch_result=result)
    assert complete(qa) == RETRY
    assert qa.dispatched == [("kanban_request_changes", {"task_id": "t_1", "reason": REASON})]
    assert stored() == FRESH
    qa.dispatch_result = OK
    assert complete(qa) == RELAYED
    assert len(qa.dispatched) == 2
    assert stored() == AFTER_QA


@pytest.mark.parametrize("show, run_id", [(ENDED, RUN), (LIVE, "41"), (LIVE, "99"), (LIVE, "")])
@pytest.mark.parametrize("state, profile", [(FRESH, "qa"), (AFTER_QA, "sec")])
def test_a_stale_run_causes_no_side_effect(make, runner, monkeypatch, show, run_id, state, profile):
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", run_id)
    runner.stdout = show
    write_state(state)
    ctx = make(profile)
    assert complete(ctx) is None
    assert ctx.dispatched == []
    assert stored() == state


def test_a_stale_run_is_checked_before_the_metadata(make, runner):
    runner.stdout = ENDED
    write_state(FRESH)
    assert complete(make("qa"), {"review_outcome": "approved"}) is None


@pytest.mark.parametrize("returncode, stdout", [(1, ""), (0, "no card here")])
def test_an_unreadable_card_blocks_and_changes_nothing(make, runner, returncode, stdout):
    runner.returncode, runner.stdout = returncode, stdout
    write_state(FRESH)
    qa = make("qa")
    assert complete(qa) == {
        "action": "block",
        "message": "conveyor could not read the card to check that this run still owns it, so it did not "
                   "complete the card. Call kanban_complete again with the same metadata.",
    }
    assert qa.dispatched == []
    assert stored() == FRESH


def test_a_new_head_resets_the_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl"), sha=NEW_SHA) == {"action": "modify", "args": {"reviewer": "qa"}}
    assert stored() == {**FRESH, "head_sha": NEW_SHA}


def test_the_same_head_keeps_the_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl")) == {"action": "modify", "args": {"reviewer": "sec"}}
    assert stored() == AFTER_QA


def test_a_changed_chain_resets_the_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl", ["qa", "ops"])) == {"action": "modify", "args": {"reviewer": "qa"}}
    assert stored() == {**FRESH, "chain": ["qa", "ops"]}


def test_a_handoff_with_no_head_sha_is_blocked(make):
    write_state(AFTER_QA)
    directive = make("impl").hooks["pre_tool_call"](tool_name="kanban_request_review", args={"summary": "s"})
    assert directive == {
        "action": "block",
        "message": "conveyor needs metadata.head_sha on kanban_request_review: the commit you hand over, "
                   "from `git rev-parse HEAD`. Call kanban_request_review again with it.",
    }
    assert stored() == AFTER_QA


def test_an_explicit_reviewer_that_is_not_next_is_blocked(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl"), reviewer="qa") == {
        "action": "block",
        "message": "conveyor sends this card to sec, the next reviewer in review_chain, not to qa. "
                   "Call kanban_request_review again with no reviewer.",
    }
    assert stored() == AFTER_QA


def test_an_explicit_reviewer_that_is_next_goes_through(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl"), reviewer="SEC") == {"action": "modify", "args": {"reviewer": "sec"}}


def test_with_no_chain_an_explicit_reviewer_is_a_chain_of_one(make, runner):
    assert hand_over(make("impl", []), reviewer="lead") == {"action": "modify", "args": {"reviewer": "lead"}}
    assert stored() == {"implementer": "impl", "chain": ["lead"], "head_sha": SHA, "approvals": []}
    assert complete(make("lead", [])) == {"action": "modify", "args": {"metadata": {
        **APPROVED, "conveyor_chain": {"chain": ["lead"], "head_sha": SHA, "approvals": ["lead"]}}}}


@pytest.mark.parametrize("state, profile, expected", [(FRESH, "sec", "qa"), (AFTER_QA, "qa", "sec")])
def test_a_reviewer_out_of_turn_is_blocked_before_anything_runs(make, runner, state, profile, expected):
    write_state(state)
    ctx = make(profile)
    assert complete(ctx) == {
        "action": "block",
        "message": f"conveyor: {expected} reviews this card next, not {profile}, so it did not complete the card. "
                   "Your run is over: call no other Kanban tool and stop.",
    }
    assert runner.calls == [] and ctx.dispatched == []
    assert stored() == state


@pytest.mark.parametrize("metadata, message", [
    ({"review_outcome": "changes_requested", "approved_head_sha": SHA},
     "conveyor: this card is in a review chain, so kanban_complete must carry metadata.review_outcome \"approved\". "
     "To return the card, call kanban_request_changes. To stop for a human, call kanban_block."),
    ("not a mapping",
     "conveyor: this card is in a review chain, so kanban_complete must carry metadata.review_outcome \"approved\". "
     "To return the card, call kanban_request_changes. To stop for a human, call kanban_block."),
    ({"review_outcome": "approved"},
     f"conveyor needs metadata.approved_head_sha on an approval. The card was handed over at {SHA}: "
     "review that commit and call kanban_complete again with it."),
    ({"review_outcome": "approved", "approved_head_sha": NEW_SHA},
     f"conveyor: the card was handed over at {SHA}, not {NEW_SHA}. Review {SHA} and call kanban_complete again "
     "with it as approved_head_sha, or return the card with kanban_request_changes."),
])
@pytest.mark.parametrize("state, profile", [(FRESH, "qa"), (AFTER_QA, "sec")])
def test_a_completion_that_is_not_an_approval_of_the_pinned_head_is_blocked(make, runner, metadata, message,
                                                                           state, profile):
    write_state(state)
    ctx = make(profile)
    assert complete(ctx, metadata) == {"action": "block", "message": message}
    assert ctx.dispatched == []
    assert stored() == state


def test_profile_match_ignores_case(make, runner):
    write_state(FRESH)
    assert complete(make("QA")) == RELAYED


@pytest.mark.parametrize("profile", ["impl", "other"])
def test_a_completion_by_a_profile_outside_the_chain_passes_through(make, runner, profile):
    write_state(FRESH)
    assert complete(make(profile)) is None
    assert runner.calls == []
    assert stored() == FRESH


@pytest.mark.parametrize("extra, source", [({"task_id": "t_2"}, "kanban"), ({}, "cli"), ({}, "")])
def test_a_completion_outside_the_worker_card_passes_through(make, runner, extra, source):
    write_state(FRESH)
    assert complete(make("qa", source=source), **extra) is None
    assert runner.calls == []


def test_a_completion_on_a_card_with_no_chain_file_passes_through(make, runner):
    assert complete(make("qa")) is None
    assert runner.calls == []


@pytest.mark.parametrize("data", [
    {**FRESH, "approvals": ["qa", "sec"]},
    {**FRESH, "approvals": ["sec"]},
    {**FRESH, "head_sha": ""},
    {**FRESH, "position": 0, "approvals": [{"reviewer": "qa", "head_sha": SHA}]},
])
def test_a_chain_file_in_another_shape_counts_as_missing(make, runner, data):
    write_state(data)
    assert complete(make("qa")) is None
    assert runner.calls == []


def test_a_return_leaves_the_chain_state_unchanged(make, runner):
    write_state(AFTER_QA)
    before = state_file().read_bytes()
    ctx = make("sec")
    args = {"summary": "s", "reason": "nope"}
    assert ctx.hooks["pre_tool_call"](tool_name="kanban_request_changes", args=args) is None
    ctx.hooks["post_tool_call"](tool_name="kanban_request_changes", args=args, result=OK)
    assert state_file().read_bytes() == before
    assert runner.calls == []


def test_completing_the_card_deletes_the_chain_file_even_when_the_model_cleanup_fails(make, monkeypatch):
    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(stage_model, "forget_card", broken)
    write_state(AFTER_QA)
    make("sec").hooks["kanban_task_completed"](task_id="t_1", board="shop", run_id=3)
    assert not state_file().exists()


def test_the_model_cleanup_still_runs_when_the_chain_cleanup_fails(make, monkeypatch, caplog):
    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(chain, "forget_card", broken)
    cards = stage_model.state_dir()
    cards.mkdir(parents=True)
    (cards / "shop--t_1.json").write_text("{}")
    with caplog.at_level("WARNING", logger="conveyor"):
        make("sec").hooks["kanban_task_completed"](task_id="t_1", board="shop", run_id=3)
    assert not (cards / "shop--t_1.json").exists()
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: review-chain cleanup failed for board=shop card=t_1 run=3: OSError"]


def test_a_chain_that_starts_with_the_workers_own_profile_is_refused(make):
    result = hand_over(make("impl", ["impl", "qa"]))
    assert result["action"] == "block"
    assert "review_chain starts with this same profile" in result["message"]
    assert not state_file().exists()


def test_a_profile_with_no_chain_is_left_alone(make, runner):
    ctx = make("impl", [])
    assert hand_over(ctx) is None
    assert complete(ctx) is None
    assert not state_file().exists()
    assert ctx.dispatched == []
    assert runner.calls == [(SHOW, 12)]


@pytest.mark.parametrize("value, expected", [
    (["qa", " sec ", "", 3], ("qa", "sec")),
    ("qa", ()),
    (None, ()),
])
def test_review_chain_setting_is_read_as_a_list_of_names(value, expected):
    assert chain.read_setting(lambda key, default=None: value) == expected


def test_the_state_file_is_written_whole(make):
    hand_over(make("impl"))
    assert sorted(path.name for path in state_file().parent.iterdir()) == ["shop--t_1.json"]
