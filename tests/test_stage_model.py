import json
import subprocess

import pytest

from conveyor import stage_model
from conveyor.stage_model import Action, Decision, Override, Settings

OK = json.dumps({"ok": True, "task_id": "t_1", "status": "review"})
FAILED = json.dumps({"error": "could not request review for t_1"})
ENV = {"HERMES_KANBAN_TASK": "t_1", "HERMES_KANBAN_BOARD": "shop"}
SWITCH = ["hermes", "kanban", "--board", "shop", "set-model", "t_1", "gpt-x", "--provider", "openai-codex"]
SHOW = ["hermes", "kanban", "--board", "shop", "show", "t_1", "--json"]


def shown(model=None, provider=None):
    return json.dumps({"task": {"id": "t_1", "model_override": model, "provider_override": provider}})


class FakeContext:
    def __init__(self, settings=None, source="kanban"):
        self.settings = {"review_model": "gpt-x", "review_provider": "openai-codex"} if settings is None else settings
        self.source = source
        self.hooks, self.dispatched = {}, []
        self.comment_fails = False

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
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


@pytest.fixture
def ctx():
    return FakeContext()


@pytest.fixture
def cards(tmp_path):
    return tmp_path / "cards"


def hooks(ctx, cards, runner, env=ENV):
    stage_model.register(ctx, env=env, directory=cards, runner=runner)
    return ctx.hooks["post_tool_call"], ctx.hooks["kanban_task_completed"]


def state_file(cards):
    return cards / "shop--t_1.json"


def test_register_adds_the_two_hooks(ctx, cards):
    stage_model.register(ctx, env=ENV, directory=cards, runner=FakeRunner())
    assert sorted(ctx.hooks) == ["kanban_task_completed", "post_tool_call"]


def test_first_review_stores_the_implementer_override_then_switches(ctx, cards):
    runner = FakeRunner(current=shown("sonnet", "anthropic"))
    after, _ = hooks(ctx, cards, runner)
    after(tool_name="kanban_request_review", args={"summary": "done"}, result=OK)
    assert json.loads(state_file(cards).read_text()) == {"model": "sonnet", "provider": "anthropic"}
    assert runner.calls == [(SHOW, 20), (SWITCH, 20)]


def test_first_review_of_a_card_without_override_stores_an_empty_record(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner)
    after(tool_name="kanban_request_review", args={}, result=OK)
    assert json.loads(state_file(cards).read_text()) == {"model": "", "provider": ""}
    assert runner.calls[-1][0] == SWITCH


def test_second_review_keeps_the_state_and_switches_again(ctx, cards):
    runner = FakeRunner(current=shown("gpt-x", "openai-codex"))
    after, _ = hooks(ctx, cards, runner)
    cards.mkdir()
    state_file(cards).write_text(json.dumps({"model": "sonnet", "provider": "anthropic"}))
    after(tool_name="kanban_request_review", args={}, result=OK)
    assert json.loads(state_file(cards).read_text()) == {"model": "sonnet", "provider": "anthropic"}
    assert runner.calls == [(SWITCH, 20)]


def test_return_restores_the_recorded_override_and_keeps_the_state(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner)
    cards.mkdir()
    state_file(cards).write_text(json.dumps({"model": "sonnet", "provider": "anthropic"}))
    after(tool_name="kanban_request_changes", args={"reason": "fix"}, result=OK)
    assert runner.calls == [(["hermes", "kanban", "--board", "shop", "set-model", "t_1", "sonnet",
                              "--provider", "anthropic"], 20)]
    assert state_file(cards).exists()


def test_return_of_a_card_that_had_no_override_clears_it(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner)
    cards.mkdir()
    state_file(cards).write_text(json.dumps({"model": "", "provider": ""}))
    after(tool_name="kanban_request_changes", args={"reason": "fix"}, result=OK)
    assert runner.calls == [(["hermes", "kanban", "--board", "shop", "set-model", "t_1", "none"], 20)]


def test_return_with_no_state_does_nothing(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner)
    after(tool_name="kanban_request_changes", args={"reason": "fix"}, result=OK)
    assert runner.calls == []


def test_completion_deletes_the_state(ctx, cards):
    runner = FakeRunner()
    _, completed = hooks(ctx, cards, runner)
    cards.mkdir()
    state_file(cards).write_text("{}")
    completed(task_id="t_1", board="shop", summary="ok")
    assert not state_file(cards).exists()
    assert runner.calls == []


def test_completion_without_state_is_quiet(ctx, cards):
    _, completed = hooks(ctx, cards, FakeRunner())
    assert completed(task_id="t_1", board="shop") is None


@pytest.mark.parametrize("setup", ["off", "outside_worker", "other_card", "failed_result", "unrelated_tool"])
def test_no_model_change(ctx, cards, setup):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner)
    tool, args, result = "kanban_request_review", {}, OK
    if setup == "off":
        ctx.settings = {"review_model": "", "review_provider": "openai-codex"}
    elif setup == "outside_worker":
        ctx.source = "cli"
    elif setup == "other_card":
        args = {"task_id": "t_2"}
    elif setup == "failed_result":
        result = FAILED
    else:
        tool = "kanban_complete"
    after(tool_name=tool, args=args, result=result)
    assert runner.calls == []
    assert not state_file(cards).exists()


def test_review_call_naming_the_own_card_is_handled(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner)
    after(tool_name="kanban_request_review", args={"task_id": "t_1"}, result=OK)
    assert runner.calls[-1][0] == SWITCH


def test_failing_set_model_posts_one_comment_and_raises_nothing(ctx, cards):
    runner = FakeRunner(fail=("set-model",))
    after, _ = hooks(ctx, cards, runner)
    after(tool_name="kanban_request_review", args={}, result=OK)
    assert len(ctx.dispatched) == 1
    name, args = ctx.dispatched[0]
    assert (name, args["task_id"]) == ("kanban_comment", "t_1")
    assert args["body"].startswith("conveyor could not switch the card to the review model.")


def test_failing_show_posts_one_comment_and_does_not_switch(ctx, cards):
    runner = FakeRunner(fail=("show",))
    after, _ = hooks(ctx, cards, runner)
    after(tool_name="kanban_request_review", args={}, result=OK)
    assert [call[0] for call in runner.calls] == [SHOW]
    assert [name for name, _ in ctx.dispatched] == ["kanban_comment"]
    assert not state_file(cards).exists()


def test_failing_restore_posts_a_comment(ctx, cards):
    runner = FakeRunner(fail=("set-model",))
    after, _ = hooks(ctx, cards, runner)
    cards.mkdir()
    state_file(cards).write_text(json.dumps({"model": "sonnet", "provider": ""}))
    after(tool_name="kanban_request_changes", args={}, result=OK)
    assert ctx.dispatched[0][1]["body"].startswith("conveyor could not restore the implementer's model.")


def test_failing_set_model_and_failing_comment_stay_silent(ctx, cards):
    ctx.comment_fails = True
    after, _ = hooks(ctx, cards, FakeRunner(fail=("set-model",)))
    assert after(tool_name="kanban_request_review", args={}, result=OK) is None


def test_a_runner_that_raises_does_not_escape(ctx, cards):
    def broken(argv, timeout):
        raise RuntimeError("x")
    after, _ = hooks(ctx, cards, broken)
    assert after(tool_name="kanban_request_review", args={}, result=OK) is None


def test_missing_board_in_the_environment_does_nothing(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner, env={"HERMES_KANBAN_TASK": "t_1"})
    after(tool_name="kanban_request_review", args={}, result=OK)
    assert runner.calls == []


def test_unsafe_card_id_never_reaches_a_path(ctx, cards):
    runner = FakeRunner()
    after, _ = hooks(ctx, cards, runner, env={"HERMES_KANBAN_TASK": "../x", "HERMES_KANBAN_BOARD": "shop"})
    after(tool_name="kanban_request_review", args={}, result=OK)
    assert runner.calls == []


def test_decide_names_the_actions():
    on = Settings("gpt-x", "openai-codex")
    review = lambda **kw: stage_model.decide(**{
        "tool_name": "kanban_request_review", "args": {}, "result": OK, "settings": on, "own_task": "t_1",
        "session_source": "kanban", "state": None, "current": Override("a", "b"), **kw})
    assert review() == Decision(Action.SWITCH, Override("gpt-x", "openai-codex"), record=Override("a", "b"))
    assert review(state=Override("a", "b")) == Decision(Action.SWITCH, Override("gpt-x", "openai-codex"))
    assert review(tool_name="kanban_request_changes", state=Override("a", "")) == Decision(Action.RESTORE, Override("a", ""))
    assert review(settings=Settings()) == Decision(Action.NOTHING)


def test_set_model_argv_without_provider():
    assert stage_model.set_model_argv("shop", "t_1", Override("gpt-x")) == [
        "hermes", "kanban", "--board", "shop", "set-model", "t_1", "gpt-x"]


def test_result_that_is_not_json_counts_as_failed():
    assert stage_model.tool_succeeded("Error: nope") is False
    assert stage_model.tool_succeeded('{"ok": true}') is True


def test_state_dir_sits_under_the_hermes_home(tmp_path):
    assert stage_model.state_dir(tmp_path) == tmp_path / "plugin-data" / "conveyor" / "cards"


def test_default_runner_turns_a_missing_binary_into_a_failure():
    outcome = stage_model.run_subprocess(["conveyor-no-such-binary"], 5)
    assert outcome.returncode == 124
