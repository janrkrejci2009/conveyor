import json
import logging
import subprocess

import pytest

from conftest import terminal_result
from conveyor import stage_model
from conveyor.stage_model import Action, Decision, Override, Settings, State

OK = json.dumps({"ok": True, "task_id": "t_1", "status": "review"})
FAILED = json.dumps({"error": "could not request review for t_1"})
BASE = ["hermes", "kanban", "--board", "shop"]
SHOW = BASE + ["show", "t_1", "--json"]
TO_REVIEW = BASE + ["set-model", "t_1", "gpt-x", "--provider", "openai-codex"]
TO_SONNET = BASE + ["set-model", "t_1", "sonnet", "--provider", "anthropic"]
TO_NONE = BASE + ["set-model", "t_1", "none"]
STATE = {"implementer": {"model": "sonnet", "provider": "anthropic"},
         "review": {"model": "gpt-x", "provider": "openai-codex"}}


def shown(model=None, provider=None, run_ended=None):
    return json.dumps({"task": {"id": "t_1", "model_override": model, "provider_override": provider},
                       "runs": [{"id": 41, "ended_at": 1700000000}, {"id": 42, "ended_at": run_ended}]})


@pytest.fixture(autouse=True)
def gates_pass(monkeypatch):
    """The handoff gates have their own tests; here the model switch is under test."""
    import conveyor
    monkeypatch.setattr(conveyor.gates, "handoff_refusal", lambda *a, **k: "")


class FakeContext:
    def __init__(self, runner, settings=None, source="kanban", profile_name="impl"):
        self.settings = {"review_model": "gpt-x", "review_provider": "openai-codex"} if settings is None else settings
        self.source, self.profile_name, self.runner = source, profile_name, runner
        self.hooks, self.cli, self.dispatched = {}, {}, []
        self.comment_fails = False

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        if name == "terminal":
            return terminal_result(self.runner, args)
        if self.comment_fails:
            raise RuntimeError("no comment")
        self.dispatched.append((name, args))
        return "{}"


class FakeRunner:
    def __init__(self, current=None, fail=()):
        self.current, self.fail, self.calls = current or shown(), fail, []

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        if "set-model" in argv and "set-model" in self.fail or "show" in argv and "show" in self.fail:
            return subprocess.CompletedProcess(argv, 2, "", "boom")
        return subprocess.CompletedProcess(argv, 0, self.current if "show" in argv else "", "")

    @property
    def argvs(self):
        return [argv for argv, _ in self.calls]


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def worker(monkeypatch, tmp_path):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", "42")


@pytest.fixture
def ctx(plugin, runner, worker, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])
    context = FakeContext(runner)
    plugin.register(context)
    return context


def state_file():
    return stage_model.state_dir() / "shop--t_1.json"


def write_state(data=STATE):
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(data))


def pre(ctx, tool="kanban_request_review", args=None):
    return ctx.hooks["pre_tool_call"](tool_name=tool, args={} if args is None else args)


def post(ctx, result, tool="kanban_request_review", args=None):
    return ctx.hooks["post_tool_call"](tool_name=tool, args={} if args is None else args, result=result)


def test_first_review_reads_and_switches_inside_pre_tool_call(ctx, runner):
    runner.current = shown("sonnet", "anthropic")
    assert pre(ctx) is None
    assert runner.calls == [(SHOW, 12), (TO_REVIEW, 12)]
    assert json.loads(state_file().read_text()) == STATE


def test_first_review_of_a_card_without_override_stores_empty_implementer(ctx, runner):
    pre(ctx)
    assert json.loads(state_file().read_text())["implementer"] == {"model": "", "provider": ""}
    assert runner.argvs == [SHOW, TO_REVIEW]


def test_second_review_switches_to_the_stored_review_override_after_one_liveness_read(ctx, runner):
    write_state({**STATE, "review": {"model": "stored-model", "provider": ""}})
    pre(ctx)
    assert runner.argvs == [SHOW, BASE + ["set-model", "t_1", "stored-model"]]
    assert json.loads(state_file().read_text())["review"]["model"] == "stored-model"


def test_review_that_names_a_reviewer_still_switches_and_passes_unchanged(ctx, runner):
    assert pre(ctx, args={"reviewer": "qa", "task_id": "t_1", "metadata": {"head_sha": "abc"}}) == \
        {"action": "modify", "args": {"reviewer": "qa", "metadata": {
            "head_sha": "abc", "conveyor_required": {"chain": ["qa"], "head_sha": "abc"}}}}
    assert runner.argvs == [SHOW, TO_REVIEW]


def test_review_chain_directive_is_returned_after_the_switch(ctx, runner):
    ctx.settings["review_chain"] = ["rev"]
    assert pre(ctx, args={"summary": "s", "metadata": {"head_sha": "abc"}}) == {"action": "modify", "args": {
        "reviewer": "rev", "metadata": {"head_sha": "abc", "conveyor_required": {"chain": ["rev"], "head_sha": "abc"}}}}
    assert runner.argvs == [SHOW, TO_REVIEW]


def test_blocked_self_review_runs_no_subprocess_and_writes_no_state(ctx, runner):
    ctx.settings["review_chain"] = ["rev"]
    result = pre(ctx, args={"reviewer": "impl"})
    assert result["action"] == "block"
    assert runner.calls == []
    assert not state_file().exists()


def test_blocked_self_review_with_state_from_an_earlier_round_runs_no_subprocess_in_either_hook(ctx, runner):
    ctx.settings["review_chain"] = ["rev"]
    write_state()
    result = pre(ctx, args={"reviewer": "impl"})
    assert result["action"] == "block"
    post(ctx, json.dumps({"error": "blocked"}))
    assert runner.calls == []
    assert json.loads(state_file().read_text()) == STATE


def test_failed_review_after_a_switch_in_the_same_call_rolls_back(ctx, runner):
    write_state()
    pre(ctx)
    post(ctx, FAILED)
    assert runner.argvs == [SHOW, TO_REVIEW, SHOW, TO_SONNET]
    post(ctx, FAILED)
    assert runner.argvs == [SHOW, TO_REVIEW, SHOW, TO_SONNET]


def test_failed_changes_after_a_restore_in_the_same_call_switches_back(ctx, runner):
    ctx.settings = {}
    write_state()
    pre(ctx, tool="kanban_request_changes")
    post(ctx, FAILED, tool="kanban_request_changes")
    assert runner.argvs == [SHOW, TO_SONNET, SHOW, TO_REVIEW]


def test_changes_in_a_reviewer_session_without_review_model_restores_the_implementer(ctx, runner):
    ctx.settings = {}
    write_state()
    assert pre(ctx, tool="kanban_request_changes", args={"reason": "fix"}) is None
    assert runner.calls == [(SHOW, 12), (TO_SONNET, 12)]
    assert state_file().exists()


def test_changes_of_a_card_that_had_no_override_clears_it(ctx, runner):
    ctx.settings = {}
    write_state({**STATE, "implementer": {"model": "", "provider": ""}})
    pre(ctx, tool="kanban_request_changes")
    assert runner.argvs == [SHOW, TO_NONE]


def test_changes_with_no_state_does_nothing(ctx, runner):
    pre(ctx, tool="kanban_request_changes")
    assert runner.calls == []


def test_state_in_the_old_shape_counts_as_missing(ctx, runner):
    write_state({"model": "sonnet", "provider": "anthropic"})
    pre(ctx, tool="kanban_request_changes")
    assert runner.calls == []
    pre(ctx)
    assert runner.argvs == [SHOW, TO_REVIEW]
    assert json.loads(state_file().read_text()) == {
        "implementer": {"model": "", "provider": ""}, "review": {"model": "gpt-x", "provider": "openai-codex"}}


def test_failed_review_puts_the_implementer_override_back(ctx, runner):
    write_state()
    pre(ctx)
    runner.calls.clear()
    post(ctx, FAILED)
    assert runner.argvs == [SHOW, TO_SONNET]


def test_failed_changes_puts_the_review_override_back(ctx, runner):
    ctx.settings = {}
    write_state()
    pre(ctx, tool="kanban_request_changes")
    runner.calls.clear()
    post(ctx, FAILED, tool="kanban_request_changes")
    assert runner.argvs == [SHOW, TO_REVIEW]


@pytest.mark.parametrize("tool", ["kanban_request_review", "kanban_request_changes"])
def test_successful_call_changes_nothing_after_the_fact(ctx, runner, tool):
    write_state()
    assert post(ctx, OK, tool=tool) is None
    assert runner.calls == []


def test_result_that_is_not_json_counts_as_failed(ctx, runner):
    write_state()
    pre(ctx)
    runner.calls.clear()
    post(ctx, "Error: nope")
    assert runner.argvs == [SHOW, TO_SONNET]


def test_failing_set_model_lets_the_call_through_and_posts_one_comment(ctx, runner):
    runner.fail = ("set-model",)
    assert pre(ctx) is None
    assert len(ctx.dispatched) == 1
    name, args = ctx.dispatched[0]
    assert (name, args["task_id"]) == ("kanban_comment", "t_1")
    assert args["body"].startswith("conveyor could not switch the card to the review model.")


def test_failing_set_model_keeps_the_route_review_directive(ctx, runner):
    runner.fail = ("set-model",)
    ctx.settings["review_chain"] = ["rev"]
    assert pre(ctx, args={"metadata": {"head_sha": "abc"}}) == {"action": "modify", "args": {
        "reviewer": "rev", "metadata": {"head_sha": "abc", "conveyor_required": {"chain": ["rev"], "head_sha": "abc"}}}}
    assert len(ctx.dispatched) == 1


def test_failing_show_changes_nothing_and_posts_nothing(ctx, runner):
    runner.fail = ("show",)
    assert pre(ctx) is None
    assert runner.argvs == [SHOW]
    assert ctx.dispatched == []
    assert not state_file().exists()


@pytest.mark.parametrize("tool, state", [("kanban_request_review", True), ("kanban_request_review", False),
                                          ("kanban_request_changes", True)])
@pytest.mark.parametrize("current, run_id", [(shown(run_ended=1700000100), "42"), (shown(), "41"),
                                              (shown(), "99"), (shown(), "")])
def test_a_stale_run_changes_nothing_and_posts_nothing(ctx, runner, monkeypatch, tool, state, current, run_id):
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", run_id)
    runner.current = current
    ctx.settings = {} if tool == "kanban_request_changes" else ctx.settings
    if state:
        write_state()
    assert pre(ctx, tool=tool) is None
    assert runner.argvs == [SHOW]
    assert ctx.dispatched == []
    assert json.loads(state_file().read_text()) == STATE if state else not state_file().exists()
    assert post(ctx, FAILED, tool=tool) is None
    assert runner.argvs == [SHOW]


def test_a_run_that_went_stale_before_the_undo_does_not_undo(ctx, runner):
    write_state()
    pre(ctx)
    runner.current = shown(run_ended=1700000100)
    runner.calls.clear()
    post(ctx, FAILED)
    assert runner.argvs == [SHOW]


def test_failing_restore_posts_a_comment(ctx, runner):
    write_state()
    runner.fail = ("set-model",)
    pre(ctx, tool="kanban_request_changes")
    assert ctx.dispatched[0][1]["body"].startswith("conveyor could not restore the implementer's model.")


def test_failing_set_model_and_failing_comment_stay_silent(ctx, runner):
    ctx.comment_fails = True
    runner.fail = ("set-model",)
    assert pre(ctx) is None


def test_a_terminal_tool_that_raises_does_not_escape(ctx):
    def broken(argv, timeout):
        raise RuntimeError("x")
    ctx.runner = broken
    assert pre(ctx) is None
    assert post(ctx, FAILED) is None


@pytest.mark.parametrize("setup", ["outside_worker", "other_card", "unrelated_tool"])
def test_no_model_change(ctx, runner, setup):
    tool, args = "kanban_request_review", {}
    if setup == "outside_worker":
        ctx.source = "cli"
    elif setup == "other_card":
        args = {"task_id": "t_2"}
    else:
        tool = "kanban_complete"
    pre(ctx, tool=tool, args=args)
    assert [argv for argv in runner.argvs if "set-model" in argv] == []
    assert not state_file().exists()


def test_review_call_naming_the_own_card_is_handled(ctx, runner):
    pre(ctx, args={"task_id": "t_1"})
    assert runner.argvs == [SHOW, TO_REVIEW]


def test_missing_board_in_the_environment_does_nothing(ctx, runner, monkeypatch):
    monkeypatch.delenv("HERMES_KANBAN_BOARD")
    pre(ctx)
    assert runner.calls == []


def test_unsafe_card_id_never_reaches_a_path(ctx, runner, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "../x")
    pre(ctx)
    assert runner.calls == []


def test_completion_deletes_the_state_and_runs_no_subprocess(ctx, runner):
    write_state()
    assert ctx.hooks["kanban_task_completed"](task_id="t_1", board="shop", summary="ok") is None
    assert not state_file().exists()
    assert runner.calls == []


def test_completion_without_state_is_quiet(ctx):
    assert ctx.hooks["kanban_task_completed"](task_id="t_1", board="shop") is None


def test_empty_review_model_clears_the_pinned_override_and_records_it(ctx, runner):
    ctx.settings = {"review_model": "", "review_provider": "openai-codex"}
    runner.current = shown("sonnet", "anthropic")
    assert pre(ctx) is None
    assert runner.calls == [(SHOW, 12), (TO_NONE, 12)]
    assert json.loads(state_file().read_text()) == {
        "implementer": {"model": "sonnet", "provider": "anthropic"},
        "review": {"model": "", "provider": ""}}


def test_return_after_a_cleared_review_restores_the_pinned_override(ctx, runner):
    ctx.settings = {}
    write_state({**STATE, "review": {"model": "", "provider": ""}})
    pre(ctx, tool="kanban_request_changes")
    assert runner.argvs == [SHOW, TO_SONNET]


def test_second_review_with_empty_review_model_clears_again_without_storing_the_override(ctx, runner):
    ctx.settings = {}
    write_state({**STATE, "review": {"model": "", "provider": ""}})
    pre(ctx)
    assert runner.argvs == [SHOW, TO_NONE]


def test_empty_review_model_and_unpinned_card_runs_show_only_and_writes_no_state(ctx, runner):
    ctx.settings = {}
    assert pre(ctx) is None
    assert runner.argvs == [SHOW]
    assert not state_file().exists()
    assert ctx.dispatched == []


def test_failed_review_after_a_cleared_override_puts_the_pinned_one_back(ctx, runner):
    ctx.settings = {}
    runner.current = shown("sonnet", "anthropic")
    pre(ctx)
    runner.calls.clear()
    post(ctx, FAILED)
    assert runner.argvs == [SHOW, TO_SONNET]


def test_review_model_set_still_moves_a_pinned_card_to_it(ctx, runner):
    runner.current = shown("sonnet", "anthropic")
    pre(ctx)
    assert runner.argvs == [SHOW, TO_REVIEW]


def test_decide_before_names_the_actions():
    on = Settings("gpt-x", "openai-codex")
    state = State(Override("a", "b"), Override("c", ""))
    call = lambda **kw: stage_model.decide_before(**{
        "tool_name": "kanban_request_review", "args": {}, "settings": on, "own_task": "t_1",
        "session_source": "kanban", "state": None, **kw})
    assert call() == Decision(Action.SWITCH, Override("gpt-x", "openai-codex"), record=True)
    assert call(state=state) == Decision(Action.SWITCH, Override("c", ""))
    assert call(tool_name="kanban_request_changes", state=state, settings=Settings()) == Decision(
        Action.RESTORE, Override("a", "b"))
    assert call(settings=Settings()) == Decision(Action.SWITCH, Override(), record=True)


def test_decide_after_undoes_only_a_failure():
    state = State(Override("a", "b"), Override("c", ""))
    call = lambda **kw: stage_model.decide_after(**{
        "tool_name": "kanban_request_review", "args": {}, "result": FAILED, "settings": Settings("c"),
        "own_task": "t_1", "session_source": "kanban", "state": state, **kw})
    assert call() == Decision(Action.RESTORE, Override("a", "b"))
    assert call(tool_name="kanban_request_changes", settings=Settings()) == Decision(Action.SWITCH, Override("c", ""))
    assert call(settings=Settings()) == Decision(Action.RESTORE, Override("a", "b"))
    assert call(result=OK) == Decision(Action.NOTHING)


def test_set_model_argv_without_provider():
    assert stage_model.set_model_argv("shop", "t_1", Override("gpt-x")) == BASE + ["set-model", "t_1", "gpt-x"]


def test_state_dir_sits_under_the_hermes_home(tmp_path):
    assert stage_model.state_dir(tmp_path) == tmp_path / "plugin-data" / "conveyor" / "cards"


class Terminal:
    """`ctx.dispatch_tool` for the terminal tool: records each call and returns `result`."""

    def __init__(self, result):
        self.result, self.calls = result, []

    def __call__(self, name, args):
        self.calls.append((name, args))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_the_terminal_runner_quotes_each_argument_and_passes_the_timeout():
    terminal = Terminal(json.dumps({"output": "done", "exit_code": 0, "error": None}))
    done = stage_model.terminal_runner(terminal)(["hermes", "kanban", "--board", "my board", "set-model", "t_1", "it's"], 12)
    assert terminal.calls == [("terminal", {
        "command": "hermes kanban --board 'my board' set-model t_1 'it'\"'\"'s'", "timeout": 12})]
    assert (done.returncode, done.stdout) == (0, "done")


def test_the_terminal_runner_reads_the_exit_code_of_the_result():
    done = stage_model.terminal_runner(Terminal(json.dumps({"output": "boom", "exit_code": 3, "error": None})))(
        ["hermes"], 12)
    assert (done.returncode, done.stdout) == (3, "boom")


@pytest.mark.parametrize("result", [
    "not json",
    json.dumps(["a list"]),
    json.dumps({"output": "", "exit_code": None, "error": "Command timed out after 12 seconds"}),
    json.dumps({"output": "", "exit_code": True, "error": None}),
    json.dumps({"error": "terminal tool is disabled"}),
    RuntimeError("no terminal tool"),
])
def test_a_terminal_result_without_an_exit_code_is_a_failure(result):
    done = stage_model.terminal_runner(Terminal(result))(["hermes"], 12)
    assert done.returncode == 124
    assert done.stdout == ""


def test_a_truncated_terminal_result_is_read_whole_from_the_spill_file(tmp_path):
    spill = tmp_path / "spill.txt"
    spill.write_text('{"task": {"id": "t_1"}, "runs": []}', encoding="utf-8")
    result = json.dumps({"output": '{"task": ... [OUTPUT TRUNCATED] ...', "exit_code": 0, "error": None,
                         "full_output_path": str(spill)})
    done = stage_model.terminal_runner(Terminal(result))(["hermes"], 12)
    assert (done.returncode, done.stdout) == (0, '{"task": {"id": "t_1"}, "runs": []}')


def test_a_truncated_terminal_result_whose_spill_file_is_gone_is_a_failure(tmp_path):
    result = json.dumps({"output": "{", "exit_code": 0, "error": None, "full_output_path": str(tmp_path / "gone")})
    assert stage_model.terminal_runner(Terminal(result))(["hermes"], 12).returncode == 124
