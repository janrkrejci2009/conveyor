"""Entrega sem PR 2/2: failure cases of the notice that tests/test_merge_notice.py does not reach."""

import json
import sys
from pathlib import Path

import pytest

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_notice import (GOOD, INCIDENT, REQUIRED_CHECKS, SETTINGS, SHA, FakeRunner, approved_card,  # noqa: E402
                               comments, failed, files, notice, queue, required, world)  # noqa: E402,F401


class RaisingRunner(FakeRunner):
    """The comment call raises instead of returning a result."""

    def __call__(self, argv, stdin=None):
        if argv[0] == "hermes" and argv[4] == "comment":
            self.calls.append(list(argv))
            raise OSError("hermes is gone")
        return super().__call__(argv, stdin)


def test_a_comment_that_raises_keeps_the_result_and_records_commented_false(world):
    queue(world)
    runner = RaisingRunner(INCIDENT)
    (outcome,) = merge.run_queue(world.root, SETTINGS, runner=runner)
    assert (outcome.decision, outcome.action, outcome.detail) == ("reject", "rejected", merge.REASONS["no-pr"])
    data = failed(world)
    assert (data["code"], data["commented"]) == ("no-pr", False)
    assert "hermes is gone" not in json.dumps(data)
    assert files(world, "pending") == []


def test_a_comment_that_times_out_keeps_the_exhausted_retry_result(world):
    queue(world)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED_CHECKS,
                                   max_attempts=1)
    runner = FakeRunner(GOOD, gh=(1, "network down"), comment=(124, "timed out: hermes"))
    (outcome,) = merge.run_queue(world.root, settings, runner=runner)
    assert (outcome.action, outcome.detail) == ("failed", "gh-failed")
    data = failed(world)
    assert (data["code"], data["commented"]) == ("gh-failed", False)
    assert data["reason"] == "gh pr merge failed with exit code 1"
    assert "timed out" not in json.dumps(data)


def test_the_notice_text_never_carries_the_stderr_of_the_failed_call(world):
    queue(world)
    secret = "ghp_" + "A" * 36
    runner = FakeRunner(GOOD, gh=(1, f"GraphQL: Head branch was modified. {secret}"))
    merge.run_queue(world.root, SETTINGS, runner=runner)
    (posted,) = comments(runner)
    assert posted == notice("head-changed")
    assert secret not in posted[-1]


def test_a_dry_run_of_a_card_that_would_fail_writes_no_file_and_posts_nothing(world):
    queue(world)
    runner = FakeRunner(INCIDENT)
    (outcome,) = merge.run_queue(world.root, SETTINGS, runner=runner, dry_run=True)
    assert outcome.action == "dry-run" and outcome.detail == merge.REASONS["no-pr"]
    assert comments(runner) == [] and files(world, "failed") == []
    assert files(world, "pending") == ["main--t_1--9.json"]


@pytest.mark.parametrize("value", ["", "   ", None, 7, ["x"]])
def test_a_pr_that_is_empty_or_not_a_string_is_no_pr(world, value):
    queue(world)
    runner = FakeRunner(approved_card({"pr": value, "head_sha": SHA, "conveyor_required": required()}))
    merge.run_queue(world.root, SETTINGS, runner=runner)
    assert failed(world)["code"] == "no-pr"
    assert comments(runner) == [notice("no-pr")]
    assert not any(call[0] == "gh" for call in runner.calls)


def test_a_show_that_keeps_failing_comments_once_on_the_last_attempt_only(world):
    queue(world)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED_CHECKS,
                                   max_attempts=2)

    class ShowFails(FakeRunner):
        def __call__(self, argv, stdin=None):
            if argv[0] == "hermes" and argv[4] == "show":
                self.calls.append(list(argv))
                return merge.CommandResult(1, "", "board unreachable")
            return super().__call__(argv, stdin)

    posted = []
    for _ in range(2):
        runner = ShowFails(GOOD)
        merge.run_queue(world.root, settings, runner=runner)
        posted.append(len(comments(runner)))
    assert posted == [0, 1]
    data = failed(world)
    assert (data["code"], data["commented"]) == ("show-failed", True)
    assert "board unreachable" not in json.dumps(data)
