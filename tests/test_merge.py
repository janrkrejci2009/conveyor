import json
from argparse import ArgumentParser
from datetime import datetime, timezone

import pytest

from conveyor import merge

SHA = "a" * 40
OTHER_SHA = "b" * 40
URL = "https://github.com/acme/shop/pull/7"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
SETTINGS = merge.MergeSettings(enabled=True, repos=("acme/shop",))


def clock():
    return NOW


def card_json(*, pr=URL, head=SHA, approved=SHA, outcome="approved", reviewer="rev", extra_runs=()):
    runs = [
        {"profile": "impl", "outcome": "review_requested", "metadata": {"pr": pr, "head_sha": head} if pr else {}},
        {"profile": reviewer, "outcome": "completed",
         "metadata": {"review_outcome": outcome, "approved_head_sha": approved}},
        *extra_runs,
    ]
    return json.dumps({"task": {"id": "t_1"}, "runs": runs, "events": []})


class FakeRunner:
    def __init__(self, show, gh=(0, "")):
        self.show, self.gh, self.calls = show, gh, []

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[0] == "gh":
            code, err = self.gh
            return merge.CommandResult(code, "", err)
        return merge.CommandResult(0, self.show, "")


@pytest.fixture
def world(home):
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    return home


def pending(root, board="main", task="t_1"):
    return merge.queue_dir(root) / "pending" / f"{board}--{task}.json"


def queue(root, **kwargs):
    return merge.enqueue(root, board="main", task_id="t_1", run_id=9, profile_name="rev", clock=clock, **kwargs)


def run(world, show, settings=SETTINGS, gh=(0, ""), dry_run=False):
    runner = FakeRunner(show, gh)
    outcomes = merge.run_queue(world.root, settings, runner=runner, clock=clock, dry_run=dry_run)
    return outcomes, runner


def files(root, state):
    folder = merge.queue_dir(root) / state
    return sorted(p.name for p in folder.glob("*.json")) if folder.is_dir() else []


def test_merge_runs_the_exact_gh_command_and_moves_file_to_done(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json())
    assert runner.calls == [
        ["hermes", "kanban", "--board", "main", "show", "t_1", "--json"],
        ["gh", "pr", "merge", "https://github.com/acme/shop/pull/7", "--squash", "--match-head-commit", SHA],
    ]
    assert (outcome.decision, outcome.action, outcome.detail) == ("merge", "merged", URL)
    assert files(world.root, "pending") == [] and files(world.root, "done") == ["main--t_1.json"]
    done = json.loads((merge.queue_dir(world.root) / "done" / "main--t_1.json").read_text())
    assert done["merged_at"] == "2026-01-02T03:04:05Z" and done["merged_head_sha"] == SHA


@pytest.mark.parametrize("method", ["merge", "rebase"])
def test_method_setting_picks_the_gh_flag(world, method):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), method=method)
    _, runner = run(world, card_json(), settings)
    assert runner.calls[1][4] == f"--{method}"


def test_card_without_pr_is_skipped_and_file_removed(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(pr=""))
    assert (outcome.decision, outcome.action, outcome.detail) == ("skip", "removed", "the card has no pull request")
    assert files(world.root, "pending") == [] and files(world.root, "done") == [] and files(world.root, "failed") == []
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    "show_kwargs, reason",
    [
        ({"reviewer": "impl"}, "profile `impl` completed the card and does not have review as its one role"),
        ({"outcome": "changes_requested"}, "review_outcome is `changes_requested`, not `approved`"),
        ({"approved": ""}, "approved_head_sha is missing"),
        ({"approved": "abc123", "head": "abc123"}, "approved_head_sha is not a 40-character hex string"),
        ({"approved": OTHER_SHA},
         f"approved_head_sha {OTHER_SHA} differs from the latest handed-off head_sha {SHA}"),
        ({"pr": "https://github.com/acme/shop/issues/7"},
         "`https://github.com/acme/shop/issues/7` is not a https://github.com/<owner>/<repo>/pull/<number> URL"),
        ({"pr": "https://github.com/evil/shop/pull/7"}, "evil/shop is not in merge_repos"),
    ],
)
def test_reject_moves_file_to_failed_with_reason_and_runs_no_gh(world, show_kwargs, reason):
    queue(world.root)
    (outcome,), runner = run(world, card_json(**show_kwargs))
    assert (outcome.decision, outcome.action, outcome.detail) == ("reject", "rejected", reason)
    assert [call[0] for call in runner.calls] == ["hermes"]
    assert files(world.root, "pending") == [] and files(world.root, "failed") == ["main--t_1.json"]
    failed = json.loads((merge.queue_dir(world.root) / "failed" / "main--t_1.json").read_text())
    assert failed["reason"] == reason


def test_card_completed_by_implement_profile_is_rejected(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(reviewer="impl"))
    assert (outcome.action, outcome.detail) == (
        "rejected", "profile `impl` completed the card and does not have review as its one role")


def test_empty_allow_list_rejects(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(), merge.MergeSettings(enabled=True))
    assert outcome.detail == "acme/shop is not in merge_repos"


def test_latest_pr_and_head_sha_come_from_the_newest_runs(world):
    queue(world.root)
    newer = {"profile": "impl", "outcome": "review_requested",
             "metadata": {"pr": "https://github.com/acme/shop/pull/8", "head_sha": OTHER_SHA}}
    card = json.dumps({"runs": [
        {"profile": "impl", "outcome": "review_requested", "metadata": {"pr": URL, "head_sha": SHA}},
        newer,
        {"profile": "rev", "outcome": "completed",
         "metadata": {"review_outcome": "approved", "approved_head_sha": OTHER_SHA}},
    ]})
    _, runner = run(world, card)
    assert runner.calls[1][3:] == ["https://github.com/acme/shop/pull/8", "--squash", "--match-head-commit", OTHER_SHA]


def test_failing_gh_keeps_entry_pending_with_attempts_one(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(), gh=(1, "network down"))
    assert (outcome.action, outcome.attempts, outcome.detail) == ("retry", 1, "network down")
    data = json.loads(pending(world.root).read_text())
    assert (data["attempts"], data["last_error"]) == (1, "network down")


def test_fifth_failure_moves_entry_to_failed(world):
    queue(world.root)
    actions = [run(world, card_json(), gh=(1, f"boom {n}"))[0][0].action for n in range(5)]
    assert actions == ["retry", "retry", "retry", "retry", "failed"]
    assert files(world.root, "pending") == [] and files(world.root, "failed") == ["main--t_1.json"]
    failed = json.loads((merge.queue_dir(world.root) / "failed" / "main--t_1.json").read_text())
    assert (failed["attempts"], failed["reason"]) == (5, "boom 4")


def test_max_attempts_setting_is_honoured(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), max_attempts=2)
    actions = [run(world, card_json(), settings, gh=(1, "x"))[0][0].action for _ in range(2)]
    assert actions == ["retry", "failed"]


def test_error_keeps_last_2000_characters_and_drops_tokens(world):
    queue(world.root)
    token = "ghp_" + "A" * 36
    error = "x" * 5000 + f" token={token} END"
    run(world, card_json(), gh=(1, error))
    saved = json.loads(pending(world.root).read_text())["last_error"]
    assert len(saved) == 2000 and saved.endswith("token=[redacted] END") and token not in saved


def test_unreadable_card_output_is_a_retry(world):
    queue(world.root)
    (outcome,), runner = run(world, "not json")
    assert (outcome.action, outcome.attempts, outcome.detail) == ("retry", 1, "no card with a runs list in the output")
    assert [call[0] for call in runner.calls] == ["hermes"]


def test_card_json_after_log_lines_is_parsed(world):
    queue(world.root)
    (outcome,), _ = run(world, "warning: something\n" + card_json())
    assert outcome.action == "merged"


def test_dry_run_runs_no_gh_and_keeps_the_pending_file(world):
    queue(world.root)
    before = pending(world.root).read_text()
    (outcome,), runner = run(world, card_json(), dry_run=True)
    assert (outcome.decision, outcome.action) == ("merge", "dry-run")
    assert outcome.detail == f"gh pr merge {URL} --squash --match-head-commit {SHA}"
    assert [call[0] for call in runner.calls] == ["hermes"]
    assert pending(world.root).read_text() == before
    assert files(world.root, "done") == []


def test_dry_run_leaves_rejects_and_skips_in_place(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(outcome="changes_requested"), dry_run=True)
    assert outcome.action == "dry-run" and outcome.decision == "reject"
    assert files(world.root, "pending") == ["main--t_1.json"] and files(world.root, "failed") == []


def test_enqueue_writes_one_file_with_the_card_facts(world):
    path = queue(world.root)
    assert path == pending(world.root)
    assert json.loads(path.read_text()) == {
        "attempts": 0, "board": "main", "enqueued_at": "2026-01-02T03:04:05Z",
        "profile_name": "rev", "run_id": 9, "task_id": "t_1",
    }


def test_enqueue_twice_leaves_one_pending_file_and_keeps_attempts(world):
    queue(world.root)
    run(world, card_json(), gh=(1, "x"))
    assert queue(world.root) is None
    assert files(world.root, "pending") == ["main--t_1.json"]
    assert json.loads(pending(world.root).read_text())["attempts"] == 1


@pytest.mark.parametrize("task", ["../evil", "a/b", ""])
def test_enqueue_refuses_names_that_could_leave_the_queue(world, task):
    assert merge.enqueue(world.root, board="main", task_id=task, clock=clock) is None
    assert not merge.queue_dir(world.root).exists()


class Ctx:
    def __init__(self, config):
        self.config, self.hooks = config, {}

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def register_hook(self, name, callback):
        self.hooks[name] = callback


def completed(ctx, **extra):
    ctx.hooks["kanban_task_completed"](
        task_id="t_1", profile_name="rev", board="main", assignee="rev", run_id=9, summary="done", **extra)


def test_register_adds_only_the_completed_hook(monkeypatch, world):
    monkeypatch.setenv("HERMES_HOME", str(world.root))
    ctx = Ctx({"merge_enabled": True})
    merge.register(ctx)
    assert list(ctx.hooks) == ["kanban_task_completed"]


def test_hook_with_merge_enabled_false_writes_nothing(monkeypatch, world):
    monkeypatch.setenv("HERMES_HOME", str(world.root))
    ctx = Ctx({})
    merge.register(ctx)
    completed(ctx)
    assert not merge.queue_dir(world.root).exists()


def test_hook_twice_leaves_one_pending_file_under_the_hermes_root(monkeypatch, world):
    profile_home = world.root / "profiles" / "rev"
    monkeypatch.setenv("HERMES_HOME", str(profile_home))
    ctx = Ctx({"merge_enabled": True})
    merge.register(ctx)
    completed(ctx)
    completed(ctx)
    assert files(world.root, "pending") == ["main--t_1.json"]
    assert json.loads(pending(world.root).read_text())["profile_name"] == "rev"


def test_settings_parse_once_from_config():
    config = {"plugins": {"entries": {"conveyor": {"settings": {
        "merge_enabled": True, "merge_repos": ["acme/shop", " ", 3], "merge_method": "Rebase", "merge_max_attempts": 3}}}}}
    assert merge.settings_from_config(config) == merge.MergeSettings(
        enabled=True, repos=("acme/shop",), method="rebase", max_attempts=3)
    assert merge.settings_from_config({}) == merge.MergeSettings(False, (), "squash", 5)
    bad = {"plugins": {"entries": {"conveyor": {"settings": {"merge_method": "force", "merge_max_attempts": 0}}}}}
    assert merge.settings_from_config(bad) == merge.MergeSettings(False, (), "squash", 5)


def test_load_settings_reads_the_profile_config(tmp_path):
    (tmp_path / "config.yaml").write_text(
        "plugins:\n  entries:\n    conveyor:\n      settings:\n        merge_enabled: true\n"
        "        merge_repos:\n          - acme/shop\n", encoding="utf-8")
    assert merge.load_settings({"HERMES_HOME": str(tmp_path)}) == merge.MergeSettings(True, ("acme/shop",))


def parse(*argv):
    parser = ArgumentParser(prog="conveyor")
    merge.setup_parser(parser.add_subparsers(dest="conveyor_command"))
    return parser.parse_args(list(argv))


def test_parser_accepts_run_and_status_flags():
    args = parse("merge", "run", "--dry-run", "--json")
    assert (args.conveyor_command, args.merge_command, args.dry_run, args.json) == ("merge", "run", True, True)
    args = parse("merge", "status")
    assert (args.merge_command, args.json) == ("status", False)


def test_handle_run_exits_0_when_nothing_failed(world, capsys):
    queue(world.root)
    code = merge.handle(parse("merge", "run"), SETTINGS, root=world.root, runner=FakeRunner(card_json()), clock=clock)
    assert code == 0
    assert capsys.readouterr().out == f"merged   main/t_1 merge: {URL}\n"


def test_handle_run_exits_0_when_queue_is_empty(world, capsys):
    assert merge.handle(parse("merge", "run"), SETTINGS, root=world.root, runner=FakeRunner(""), clock=clock) == 0
    assert capsys.readouterr().out == "Nothing is pending.\n"


def test_handle_run_exits_1_on_a_reject(world, capsys):
    queue(world.root)
    runner = FakeRunner(card_json(outcome="changes_requested"))
    assert merge.handle(parse("merge", "run"), SETTINGS, root=world.root, runner=runner, clock=clock) == 1


def test_handle_run_exits_1_when_an_entry_fails_for_good(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), max_attempts=1)
    runner = FakeRunner(card_json(), gh=(1, "x"))
    assert merge.handle(parse("merge", "run"), settings, root=world.root, runner=runner, clock=clock) == 1


def test_handle_run_exits_0_on_a_retry_that_is_not_final(world):
    queue(world.root)
    runner = FakeRunner(card_json(), gh=(1, "x"))
    assert merge.handle(parse("merge", "run"), SETTINGS, root=world.root, runner=runner, clock=clock) == 0


def test_handle_run_json_output(world, capsys):
    queue(world.root)
    merge.handle(parse("merge", "run", "--json"), SETTINGS, root=world.root, runner=FakeRunner(card_json()), clock=clock)
    assert json.loads(capsys.readouterr().out) == [
        {"board": "main", "task_id": "t_1", "decision": "merge", "action": "merged", "detail": URL, "attempts": 0}]


def test_status_lists_counts_and_entries(world, capsys):
    queue(world.root)
    merge.enqueue(world.root, board="main", task_id="t_2", clock=clock)
    run(world, card_json(), gh=(1, "x"))
    code = merge.handle(parse("merge", "status", "--json"), SETTINGS, root=world.root)
    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["counts"] == {"pending": 2, "done": 0, "failed": 0}
    assert [(e["file"], e["attempts"]) for e in report["pending"]] == [("main--t_1.json", 1), ("main--t_2.json", 1)]


def test_status_text(world, capsys):
    queue(world.root)
    merge.handle(parse("merge", "status"), SETTINGS, root=world.root)
    assert capsys.readouterr().out == "pending: 1\n  main--t_1.json attempts=0\ndone: 0\nfailed: 0\n"


def test_handle_without_subcommand_prints_usage(capsys):
    args = parse("merge")
    assert merge.handle(args, SETTINGS) == 2
    assert capsys.readouterr().out.startswith("Usage: hermes conveyor merge")
