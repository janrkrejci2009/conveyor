import json
import subprocess

import pytest

from conveyor import chain, stage_model

BASE = ["hermes", "kanban", "--board", "shop"]
SHA = "abc123"
CHANGES = BASE + ["request-changes", "t_1", "conveyor: approved by qa at abc123; review 1 of 2 passes to sec"]
REVIEW = BASE + [
    "request-review", "t_1", "--reviewer", "sec",
    "--summary", "conveyor: review 2 of 2, approved so far by qa",
    "--metadata",
    '{"head_sha":"abc123","conveyor_chain":{"chain":["qa","sec"],"position":1,'
    '"approvals":[{"reviewer":"qa","head_sha":"abc123"}]}}',
]
HANDED = {
    "action": "block",
    "message": "conveyor recorded your approval at abc123 and handed the card to sec, review 2 of 2. "
               "Your run is finished: call no other Kanban tool and stop.",
}
UNFINISHED = {
    "action": "block",
    "message": "conveyor recorded your approval but could not finish the hand-off to sec. "
               "It posted a comment on the card with the commands that finish it. "
               "Your run is finished: call no other Kanban tool and stop.",
}
FRESH = {"implementer": "impl", "chain": ["qa", "sec"], "position": 0, "approvals": []}
AFTER_QA = {"implementer": "impl", "chain": ["qa", "sec"], "position": 1,
            "approvals": [{"reviewer": "qa", "head_sha": SHA}]}
APPROVED = {"review_outcome": "approved", "approved_head_sha": SHA}


class FakeContext:
    def __init__(self, profile_name, settings=None, source="kanban"):
        self.profile_name, self.settings, self.source = profile_name, settings or {}, source
        self.hooks, self.dispatched = {}, []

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
        return "{}"


class FakeRunner:
    def __init__(self):
        self.calls, self.fail = [], ()

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        failed = any(word in argv for word in self.fail)
        return subprocess.CompletedProcess(argv, 2 if failed else 0, "", "boom" if failed else "")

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


@pytest.fixture
def make(plugin, runner):
    def build(profile, review_chain=("qa", "sec"), source="kanban"):
        ctx = FakeContext(profile, {"review_chain": list(review_chain)}, source)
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


def hand_over(ctx, sha=SHA, **extra):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_request_review",
                                      args={"summary": "s", "metadata": {"head_sha": sha}, **extra})


def complete(ctx, metadata=None, **extra):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_complete",
                                      args={"summary": "s", "metadata": APPROVED if metadata is None else metadata, **extra})


def test_first_handoff_goes_to_the_first_reviewer_and_stores_the_chain(make):
    assert hand_over(make("impl")) == {"action": "modify", "args": {"reviewer": "qa"}}
    assert stored() == FRESH


def test_approval_by_the_first_of_two_reviewers_runs_the_two_commands_and_blocks(make, runner):
    write_state(FRESH)
    assert complete(make("qa")) == HANDED
    assert runner.argvs == [CHANGES, REVIEW]
    assert [timeout for _, timeout in runner.calls] == [12, 12]
    assert stored() == AFTER_QA


def test_approval_by_the_last_reviewer_passes_through_and_is_recorded(make, runner):
    write_state(AFTER_QA)
    assert complete(make("sec"), {"review_outcome": "approved", "approved_head_sha": "def456"}) is None
    assert runner.calls == []
    assert stored()["approvals"] == [{"reviewer": "qa", "head_sha": SHA}, {"reviewer": "sec", "head_sha": "def456"}]
    assert stored()["position"] == 1


def test_a_single_entry_chain_passes_its_approval_through(make, runner):
    assert hand_over(make("impl", ["qa"])) == {"action": "modify", "args": {"reviewer": "qa"}}
    assert complete(make("qa", ["qa"])) is None
    assert [argv[4:] for argv, _ in runner.calls] == [["show", "t_1", "--json"]]


def test_new_head_sha_resets_position_and_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl"), sha="fed987") == {"action": "modify", "args": {"reviewer": "qa"}}
    assert stored() == FRESH


def test_same_head_sha_keeps_position_and_approvals(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl")) == {"action": "modify", "args": {"reviewer": "sec"}}
    assert stored() == AFTER_QA


def test_handoff_with_no_head_sha_resets(make):
    write_state(AFTER_QA)
    directive = make("impl").hooks["pre_tool_call"](tool_name="kanban_request_review", args={"summary": "s"})
    assert directive == {"action": "modify", "args": {"reviewer": "qa"}}
    assert stored() == FRESH


def test_named_reviewer_is_a_chain_of_one_and_passes_unchanged(make):
    write_state(AFTER_QA)
    assert hand_over(make("impl"), reviewer="lead") is None
    assert stored() == {"implementer": "impl", "chain": ["lead"], "position": 0, "approvals": []}


def test_a_return_leaves_the_chain_state_unchanged(make, runner):
    write_state(AFTER_QA)
    before = state_file().read_bytes()
    ctx = make("sec")
    args = {"summary": "s", "reason": "nope"}
    assert ctx.hooks["pre_tool_call"](tool_name="kanban_request_changes", args=args) is None
    ctx.hooks["post_tool_call"](tool_name="kanban_request_changes", args=args, result='{"ok": true}')
    assert state_file().read_bytes() == before
    assert runner.calls == []


def test_a_failing_second_command_posts_one_comment_and_still_blocks(make, runner):
    write_state(FRESH)
    runner.fail = ("request-review",)
    ctx = make("qa")
    assert complete(ctx) == UNFINISHED
    assert runner.argvs == [CHANGES, REVIEW]
    assert ctx.dispatched == [("kanban_comment", {
        "task_id": "t_1",
        "body": "conveyor recorded the approval by qa at abc123 but could not send the card to sec for review. "
                "Run `hermes kanban --board shop request-review t_1 --reviewer sec "
                "--summary 'conveyor: review 2 of 2, approved so far by qa' "
                "--metadata '{\"head_sha\":\"abc123\",\"conveyor_chain\":{\"chain\":[\"qa\",\"sec\"],\"position\":1,"
                "\"approvals\":[{\"reviewer\":\"qa\",\"head_sha\":\"abc123\"}]}}'` to finish the hand-off.",
    })]
    assert stored() == AFTER_QA


def test_a_failing_first_command_stops_there_and_names_both_commands(make, runner):
    write_state(FRESH)
    runner.fail = ("request-changes",)
    ctx = make("qa")
    assert complete(ctx) == UNFINISHED
    assert runner.argvs == [CHANGES]
    (name, args), = ctx.dispatched
    assert name == "kanban_comment"
    assert args["body"].startswith("conveyor recorded the approval by qa at abc123 but could not return the card to its implementer. Run `hermes kanban --board shop request-changes t_1 'conveyor: approved by qa at abc123; review 1 of 2 passes to sec'`; then `hermes kanban --board shop request-review t_1 --reviewer sec ")
    assert args["body"].endswith("` to finish the hand-off.")
    assert stored() == AFTER_QA


def test_a_failing_comment_does_not_unblock_the_completion(make, runner):
    write_state(FRESH)
    runner.fail = ("request-changes",)
    ctx = make("qa")
    ctx.dispatch_tool = lambda name, args: (_ for _ in ()).throw(RuntimeError("no comment"))
    assert complete(ctx) == UNFINISHED


@pytest.mark.parametrize(
    "metadata",
    [
        {"review_outcome": "changes_requested", "approved_head_sha": SHA},
        {"approved_head_sha": SHA},
        {},
        "not a mapping",
    ],
)
def test_a_completion_that_is_not_an_approval_passes_through(make, runner, metadata):
    write_state(FRESH)
    assert complete(make("qa"), metadata) is None
    assert runner.calls == []
    assert stored() == FRESH


@pytest.mark.parametrize("profile", ["sec", "impl", "other"])
def test_a_completion_by_a_profile_that_is_not_next_in_the_chain_passes_through(make, runner, profile):
    write_state(FRESH)
    assert complete(make(profile)) is None
    assert runner.calls == []
    assert stored() == FRESH


def test_profile_match_ignores_case(make, runner):
    write_state(FRESH)
    assert complete(make("QA")) == HANDED


def test_approval_with_no_approved_head_sha_is_blocked_and_runs_nothing(make, runner):
    write_state(FRESH)
    result = complete(make("qa"), {"review_outcome": "approved"})
    assert result == {
        "action": "block",
        "message": "conveyor needs metadata.approved_head_sha on an approval, because the next reviewer "
                   "and the merge queue check it. Call kanban_complete again with it.",
    }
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


def test_a_chain_file_in_another_shape_counts_as_missing(make, runner):
    write_state({"chain": ["qa", "sec"], "position": 7, "approvals": [], "implementer": "impl"})
    assert complete(make("qa")) is None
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
