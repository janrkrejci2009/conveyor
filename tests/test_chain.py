import json
import subprocess

import pytest

from conftest import terminal_result
from conveyor import chain, doctor, merge

SHA = "a" * 40
NEW_SHA = "b" * 40
URL = "https://github.com/acme/shop/pull/7"
RUN = "42"
SHOW = ["hermes", "kanban", "--board", "shop", "show", "t_1", "--json"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]


def required(chain=("qa", "sec"), sha=SHA):
    return {"chain": list(chain), "head_sha": sha}


def card(*runs, live=True):
    """`hermes kanban show --json` with the implementer's handoff run 41, then `runs`, then run 42."""
    current = {"id": 42, "profile": "qa", "ended_at": None if live else 1700000100}
    return json.dumps({"task": {"id": "t_1", "status": "running" if live else "ready"}, "runs": [*runs, current]})


def handoff_run(chain=("qa", "sec"), sha=SHA, run_id=41, profile="impl"):
    return {"id": run_id, "profile": profile, "outcome": "review_requested", "ended_at": 1700000000,
            "metadata": {"pr": URL, "head_sha": sha, "conveyor_required": required(chain, sha)}}


LIVE = card(handoff_run())
ENDED = card(handoff_run(), live=False)
NO_CHAIN = card({"id": 41, "profile": "impl", "outcome": "review_requested", "ended_at": 1700000000,
                 "metadata": {"pr": URL, "head_sha": SHA}})
OK = '{"ok": true, "task_id": "t_1", "status": "ready"}'
REASON = f"conveyor: approved by qa at {SHA}; the implementer hands the card to sec"
RELAYED = {
    "action": "block",
    "message": f"conveyor recorded your approval at {SHA} and returned the card to the implementer, "
               "who hands it to sec. Your run is over: call no other Kanban tool and stop.",
}
RETRY = {
    "action": "block",
    "message": f"conveyor recorded your approval at {SHA} but could not return the card to the implementer "
               "for the hand-off to sec. Call kanban_complete again with the same metadata.",
}
MISSING = {
    "action": "block",
    "message": f"conveyor has no record of the review chain this card was handed over with (qa, sec at {SHA}), "
               "so it did not complete the card. Call kanban_request_changes with the reason \"conveyor: the chain "
               "record is missing; the implementer hands the card over again\".",
}
FRESH = {"implementer": "impl", "chain": ["qa", "sec"], "head_sha": SHA, "approvals": [], "pr": URL}
AFTER_QA = {"implementer": "impl", "chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa"], "pr": URL}
APPROVED = {"review_outcome": "approved", "approved_head_sha": SHA}
HANDOFF = {"pr": URL, "head_sha": SHA, "conveyor_required": required()}


def fill(reviewer, chain=("qa", "sec"), sha=SHA):
    """The implementer's handoff directive: the next reviewer, and the required chain added to its metadata."""
    return {"action": "modify", "args": {"reviewer": reviewer, "metadata": {
        "pr": URL, "head_sha": sha, "conveyor_required": required(chain, sha)}}}


class FakeContext:
    def __init__(self, profile_name, runner, settings=None, source="kanban", dispatch_result=OK):
        self.profile_name, self.settings, self.source = profile_name, settings or {}, source
        self.hooks, self.dispatched, self.dispatch_result = {}, [], dispatch_result
        self.state_at_dispatch, self.runner, self.terminal = [], runner, []

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source

    def read(self, argv, timeout):
        return self.runner(argv, timeout)

    def dispatch_tool(self, name, args):
        if name == "terminal":
            self.terminal.append(args)
            return terminal_result(self.runner, args)
        self.dispatched.append((name, args))
        self.state_at_dispatch.append(stored() if state_file().exists() else None)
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
def runner():
    return FakeRunner()


@pytest.fixture(autouse=True)
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=IMPLEMENT)
    for name in ("qa", "sec", "lead"):
        home.add(name, auto_load=REVIEW)


@pytest.fixture(autouse=True)
def worker(monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", RUN)


@pytest.fixture(autouse=True)
def gates_pass(plugin, monkeypatch):
    """The handoff gates have their own tests; here the chain is under test."""
    monkeypatch.setattr(plugin.gates, "handoff_refusal", lambda *a, **k: "")


@pytest.fixture
def make(plugin, runner):
    def build(profile, review_chain=("qa", "sec"), source="kanban", dispatch_result=OK):
        ctx = FakeContext(profile, runner, {"review_chain": list(review_chain)}, source, dispatch_result)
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
    """The implementer's kanban_request_review through both hooks."""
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

    assert hand_over(impl) == fill("qa")
    assert stored() == FRESH
    assert runner.argvs == []

    assert complete(qa) == RELAYED
    assert qa.dispatched == [("kanban_request_changes", {"task_id": "t_1", "reason": REASON})]
    assert runner.argvs == [SHOW]
    assert stored() == AFTER_QA

    assert hand_over(impl) == fill("sec")
    assert stored() == AFTER_QA
    assert runner.argvs == [SHOW]

    final = complete(sec)
    assert final == {"action": "modify", "args": {"metadata": {
        "review_outcome": "approved", "approved_head_sha": SHA,
        "conveyor_chain": {"chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa", "sec"]}}}}
    assert sec.dispatched == []
    assert runner.argvs == [SHOW, SHOW]

    shown = merge.parse_card(json.dumps({
        "task": {"id": "t_1", "status": "done"},
        "runs": [{"id": 7, "profile": "impl", "outcome": "review_requested", "metadata": HANDOFF},
                 {"id": 8, "profile": "qa", "outcome": "changes_requested", "summary": REASON, "metadata": None},
                 {"id": 9, "profile": "impl", "outcome": "review_requested", "metadata": HANDOFF},
                 {"id": 10, "profile": "sec", "outcome": "completed", "metadata": final["args"]["metadata"]}],
        "events": [{"kind": kind, "run_id": run} for run in (8, 10) for kind in ("claimed", "worker_bound")],
    }))
    decision = merge.decide(shown, merge.MergeSettings(enabled=True, repos=("acme/shop",)), roles,
                            task_id="t_1", run_id=10)
    assert (decision.outcome, decision.url, decision.sha) == ("merge", URL, SHA)


def roles(profile):
    return [doctor.Role.IMPLEMENT] if profile == "impl" else [doctor.Role.REVIEW]


def test_the_handoff_writes_the_state_only_after_hermes_accepted_it(make):
    impl = make("impl")
    assert impl.hooks["pre_tool_call"](tool_name="kanban_request_review",
                                       args={"summary": "s", "metadata": {"head_sha": SHA}}) == \
        {"action": "modify", "args": {"reviewer": "qa", "metadata": {"head_sha": SHA, "conveyor_required": required()}}}
    assert not state_file().exists()
    hand_over(impl, result='{"error": "could not request review for t_1: run 41 is not current"}')
    assert not state_file().exists()


def test_a_failing_previous_handoff_does_not_overwrite_the_state(make):
    write_state(AFTER_QA)
    hand_over(make("impl"), sha=NEW_SHA, result='{"error": "stale run"}')
    assert stored() == AFTER_QA


def test_the_approval_is_recorded_before_the_card_is_returned(make, runner):
    write_state(FRESH)
    qa = make("qa")
    assert complete(qa) == RELAYED
    assert qa.state_at_dispatch == [AFTER_QA]


@pytest.mark.parametrize("result", ['{"error": "the run ended"}', "not json", RuntimeError("tool crashed")])
def test_a_failed_dispatch_keeps_the_approval_and_the_retry_returns_the_card_again(make, runner, result):
    write_state(FRESH)
    qa = make("qa", dispatch_result=result)
    assert complete(qa) == RETRY
    assert stored() == AFTER_QA
    qa.dispatch_result = OK
    assert complete(qa) == RELAYED
    assert qa.dispatched == [("kanban_request_changes", {"task_id": "t_1", "reason": REASON})] * 2
    assert stored() == AFTER_QA


def test_an_approval_that_cannot_be_recorded_returns_nothing(make, runner, monkeypatch):
    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(chain, "write_chain", broken)
    write_state(FRESH)
    qa = make("qa")
    assert complete(qa) == {"action": "block", "message": "conveyor could not record your approval, so it did not "
                            "return the card. Call kanban_complete again with the same metadata."}
    assert qa.dispatched == []
    assert stored() == FRESH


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
    assert hand_over(make("impl"), sha=NEW_SHA) == fill("qa", sha=NEW_SHA)
    assert stored() == {**FRESH, "head_sha": NEW_SHA}


def test_the_same_head_keeps_the_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl")) == fill("sec")
    assert stored() == AFTER_QA


def test_a_changed_chain_resets_the_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl", ["qa", "ops"])) == fill("qa", chain=("qa", "ops"))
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
    assert hand_over(make("impl"), reviewer="SEC") == fill("sec")


def test_with_no_chain_an_explicit_reviewer_is_a_chain_of_one(make, runner):
    assert hand_over(make("impl", []), reviewer="lead") == fill("lead", chain=("lead",))
    assert stored() == {"implementer": "impl", "chain": ["lead"], "head_sha": SHA, "approvals": [], "pr": URL}
    runner.stdout = card(handoff_run(chain=("lead",)))
    assert complete(make("lead", [])) == {"action": "modify", "args": {"metadata": {
        **APPROVED, "conveyor_chain": {"chain": ["lead"], "head_sha": SHA, "approvals": ["lead"]}}}}


def test_a_reviewer_out_of_turn_is_blocked_and_told_to_return_the_card(make, runner):
    write_state(FRESH)
    sec = make("sec")
    assert complete(sec) == {
        "action": "block",
        "message": "conveyor: qa reviews this card next, not sec, so it did not complete the card. Call "
                   "kanban_request_changes with the reason \"conveyor: qa reviews this card next; the implementer "
                   "hands the card over again\".",
    }
    assert runner.argvs == [SHOW] and sec.dispatched == []
    assert stored() == FRESH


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


@pytest.mark.parametrize("profile", ["other"])
def test_a_completion_by_a_profile_outside_the_required_chain_is_blocked(make, runner, profile):
    write_state(FRESH)
    ctx = make(profile)
    assert complete(ctx) == {
        "action": "block",
        "message": f"conveyor: the implementer handed this card to the review chain qa, sec, and {profile} is not "
                   "in it, so it did not complete the card. To hand the card over again, call kanban_request_review. "
                   "To stop for a human, call kanban_block.",
    }
    assert ctx.dispatched == []
    assert stored() == FRESH


IMPLEMENTER_COMPLETE = {
    "action": "block",
    "message": "conveyor: the implementer never completes a card; call kanban_request_review with metadata.head_sha, "
               "metadata.pr and metadata.acceptance (the last reviewer completes it)",
}


def test_a_completion_by_the_implementer_of_a_card_with_a_chain_is_blocked_with_the_handoff_instruction(make, runner):
    write_state(FRESH)
    ctx = make("impl")
    assert complete(ctx) == IMPLEMENTER_COMPLETE
    assert ctx.dispatched == []
    assert stored() == FRESH


@pytest.mark.parametrize("extra, source", [({"task_id": "t_2"}, "kanban"), ({}, "cli"), ({}, "")])
def test_a_completion_outside_the_worker_card_passes_through(make, runner, extra, source):
    write_state(FRESH)
    assert complete(make("qa", source=source), **extra) is None
    assert runner.calls == []


def test_a_completion_with_no_state_file_on_a_card_whose_handoff_requires_a_chain_is_blocked(make, runner):
    qa = make("qa")
    assert complete(qa) == MISSING
    assert runner.argvs == [SHOW] and qa.dispatched == []
    assert not state_file().exists()


@pytest.mark.parametrize("data", [
    {**FRESH, "approvals": ["qa", "sec"]},
    {**FRESH, "approvals": ["sec"]},
    {**FRESH, "head_sha": ""},
    {**FRESH, "position": 0, "approvals": [{"reviewer": "qa", "head_sha": SHA}]},
    {**FRESH, "head_sha": NEW_SHA},
    {**FRESH, "chain": ["qa", "ops"]},
    {**FRESH, "chain": ["sec"]},
])
def test_a_state_file_that_does_not_match_the_required_chain_blocks_the_completion(make, runner, data):
    write_state(data)
    qa = make("qa")
    assert complete(qa) == MISSING
    assert qa.dispatched == []


def test_a_handoff_by_a_profile_inside_the_chain_it_pins_is_not_the_required_chain(make, runner):
    runner.stdout = card(handoff_run(), handoff_run(chain=("sec",), run_id=43, profile="sec"))
    write_state({"implementer": "sec", "chain": ["sec"], "head_sha": SHA, "approvals": []})
    sec = make("sec")
    assert complete(sec) == MISSING
    assert sec.dispatched == []


def test_a_completion_on_a_card_whose_handoff_requires_no_chain_passes_through(make, runner):
    runner.stdout = NO_CHAIN
    assert complete(make("qa")) is None
    assert runner.argvs == [SHOW]


def test_a_return_leaves_the_chain_state_unchanged(make, runner):
    write_state(AFTER_QA)
    before = state_file().read_bytes()
    ctx = make("sec")
    args = {"summary": "s", "reason": "nope"}
    assert ctx.hooks["pre_tool_call"](tool_name="kanban_request_changes", args=args) is None
    ctx.hooks["post_tool_call"](tool_name="kanban_request_changes", args=args, result=OK)
    assert state_file().read_bytes() == before
    assert runner.argvs == [SHOW]


def test_completing_the_card_deletes_the_chain_file(make):
    write_state(AFTER_QA)
    make("sec").hooks["kanban_task_completed"](task_id="t_1", board="shop", run_id=3)
    assert not state_file().exists()


def test_a_failing_chain_cleanup_logs_one_warning(make, monkeypatch, caplog):
    def broken(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(chain, "forget_card", broken)
    with caplog.at_level("WARNING", logger="conveyor"):
        make("sec").hooks["kanban_task_completed"](task_id="t_1", board="shop", run_id=3)
    assert [r.getMessage() for r in caplog.records] == [
        "conveyor: review-chain cleanup failed for board=shop card=t_1 run=3: OSError"]


def test_a_chain_that_starts_with_the_workers_own_profile_is_refused(make):
    result = hand_over(make("impl", ["impl", "qa"]))
    assert result["action"] == "block"
    assert "review_chain starts with this same profile" in result["message"]
    assert not state_file().exists()


def test_a_profile_with_no_chain_is_left_alone_until_it_completes(make, runner):
    runner.stdout = NO_CHAIN
    ctx = make("impl", [])
    assert hand_over(ctx) is None
    assert complete(ctx) == IMPLEMENTER_COMPLETE
    assert not state_file().exists()
    assert ctx.dispatched == []
    assert runner.calls == []  # D1: the role gate refuses before any card read
    assert ctx.terminal == []


@pytest.mark.parametrize("extra", [{}, {"reviewer": "sec"}])
def test_a_reviewer_that_requests_review_is_blocked(make, runner, extra):
    write_state(FRESH)
    qa = make("qa", [])
    assert hand_over(qa, **extra) == {
        "action": "block",
        "message": "conveyor: qa reviews cards and never requests review. To approve, call kanban_complete with "
                   "metadata.review_outcome \"approved\" and approved_head_sha. To return the card to the "
                   "implementer, call kanban_request_changes.",
    }
    assert stored() == FRESH
    assert runner.calls == []


def test_an_implementer_cannot_write_the_required_chain_itself(make):
    args = {"summary": "s", "metadata": {"head_sha": SHA, "conveyor_required": required(("sec",))}}
    assert make("impl", []).hooks["pre_tool_call"](tool_name="kanban_request_review", args=args) == {
        "action": "block",
        "message": "conveyor writes metadata.conveyor_required itself. Call kanban_request_review again without it.",
    }


def test_the_required_chain_replaces_one_the_implementer_wrote(make):
    args = {"summary": "s", "metadata": {"pr": URL, "head_sha": SHA, "conveyor_required": required(("sec",))}}
    assert make("impl").hooks["pre_tool_call"](tool_name="kanban_request_review", args=args) == fill("qa")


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


def relay(ctx, metadata):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_request_review", args={"summary": "s", "metadata": metadata})


def test_a_same_head_relay_without_a_pr_carries_the_pinned_pr_forward(make, runner):
    impl = make("impl")
    hand_over(impl)
    assert complete(make("qa")) == RELAYED
    assert relay(impl, {"head_sha": SHA}) == {"action": "modify", "args": {"reviewer": "sec", "metadata": {
        "head_sha": SHA, "pr": URL, "conveyor_required": required()}}}


def test_a_same_head_relay_with_another_pr_is_refused(make):
    write_state(AFTER_QA)
    other = "https://github.com/acme/shop/pull/8"
    assert relay(make("impl"), {"head_sha": SHA, "pr": other}) == {
        "action": "block",
        "message": f"conveyor: the card was handed over at {SHA} with the pull request {URL}, not {other}. "
                   f"Call kanban_request_review again with metadata.pr {URL}, or push a new commit and hand "
                   "that over.",
    }
    assert stored() == AFTER_QA


@pytest.mark.parametrize("review_chain, message", [
    (["qa", "impl"], "conveyor: review_chain lists impl, the profile that hands this card over, so the card would "
                     "be reviewed by its own implementer. The operator must remove impl from "
                     "plugins.entries.conveyor.settings.review_chain."),
    (["qa", "qa"], "conveyor: review_chain lists qa more than once, so one profile would review this card twice. "
                   "The operator must list each reviewer once in plugins.entries.conveyor.settings.review_chain."),
])
def test_a_chain_that_lists_the_implementer_or_repeats_a_reviewer_is_refused(make, review_chain, message):
    assert hand_over(make("impl", review_chain)) == {"action": "block", "message": message}
    assert not state_file().exists()


def test_the_required_chain_holds_after_the_implementer_profile_loses_its_role(make, runner, home):
    home.add("impl", auto_load=REVIEW)
    write_state(FRESH)
    assert complete(make("qa")) == RELAYED


def test_a_profile_in_the_pinned_chain_cannot_request_review_even_without_the_review_role(make, runner, home):
    home.add("qa", auto_load=IMPLEMENT)
    write_state(FRESH)
    assert hand_over(make("qa", [])) == {
        "action": "block",
        "message": "conveyor: qa reviews cards and never requests review. To approve, call kanban_complete with "
                   "metadata.review_outcome \"approved\" and approved_head_sha. To return the card to the "
                   "implementer, call kanban_request_changes.",
    }
    assert stored() == FRESH
    assert runner.calls == []


@pytest.mark.parametrize("broken", ["missing", "unreadable"])
def test_a_profile_whose_role_cannot_be_read_cannot_request_review(make, runner, home, broken):
    directory = home.root / "profiles" / "impl"
    if broken == "missing":
        (directory / "config.yaml").unlink()
    else:
        (directory / "config.yaml").write_text("skills: [unclosed\n", encoding="utf-8")
    assert hand_over(make("impl")) == {
        "action": "block",
        "message": "conveyor could not read the role of impl from its config.yaml, so it did not hand the card "
                   "over. Call kanban_block and ask the operator to run `hermes conveyor doctor impl`.",
    }
    assert not state_file().exists()
    assert runner.calls == []


def test_the_hooks_read_the_card_through_the_db_runner(make, runner):
    write_state(FRESH)
    qa = make("qa")
    assert complete(qa) == RELAYED
    assert runner.calls == [(SHOW, 12)]
    assert qa.terminal == []


def test_with_no_chain_naming_the_own_profile_as_reviewer_is_refused(make):
    assert hand_over(make("impl", []), reviewer="IMPL") == {
        "action": "block",
        "message": "conveyor: impl handed this card over and cannot review it. Call kanban_request_review again "
                   "with another reviewer.",
    }
    assert not state_file().exists()
