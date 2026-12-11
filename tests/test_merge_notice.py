"""Entrega sem PR 2/2: the merge queue never drops an approved code card in silence.

A card whose implementer's handoff carries `conveyor_required` but no pull request fails with `no-pr`, and
every request that ends in `failed/` posts one comment on the card with a fixed text:
`merge queue stopped: <code> — <REASONS[code]>`. The text holds no URL, no sha, no repository and no stderr.
"""

import json
import re
from pathlib import Path

import pytest

from conveyor import merge

ROOT = Path(__file__).resolve().parent.parent
SHA = "a" * 40
OTHER_SHA = "b" * 40
URL = "https://github.com/acme/shop/pull/7"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
REQUIRED_CHECKS = {"acme/shop": ("test", "validate")}
SETTINGS = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED_CHECKS)
ACTIONS = 15368
REVIEW_RUN = 9
SHOW = ["hermes", "kanban", "--board", "main", "show", "t_1", "--json"]
OPEN = json.dumps({"state": "OPEN", "mergeCommit": None, "headRefName": "feature/x", "headRefOid": SHA,
                   "baseRefName": "main", "isCrossRepository": False})
MERGED = json.dumps({"state": "MERGED", "mergeCommit": {"oid": "c" * 40}, "headRefName": "feature/x",
                     "headRefOid": SHA, "baseRefName": "main", "isCrossRepository": False})
PROTECTION = json.dumps({"name": "main", "protected": True, "protection": {"required_status_checks": {
    "enforcement_level": "everyone", "checks": [{"context": "test", "app_id": ACTIONS},
                                                {"context": "validate", "app_id": ACTIONS}]}}})

# The fixed text of every code `decide` emits. The runner codes keep the texts they have today.
DECIDE_TEXTS = {
    "card-mismatch": "the card Kanban showed is not the queued card",
    "not-done": "the card is not done",
    "no-completed-run": "the card has no completed run",
    "run-mismatch": "the queued run is not the last completed run of the card",
    "no-worker-evidence": "the last completed run was not executed by a dispatched worker",
    "not-reviewer": "the profile that completed the card does not have review as its one role",
    "not-approved": "the last completion is not an approval",
    "approved-sha-missing": "the approval has no approved_head_sha",
    "approved-sha-malformed": "the approved_head_sha of the approval is not a 40-character hex string",
    "no-handoff": "no implementer handoff carries conveyor_required",
    "handoff-after-approval": "the implementer's handoff came after the approval",
    "chain-incomplete": ("the approvals do not show every reviewer of the required chain approving the handed-off "
                         "commit in order"),
    "head-sha-malformed": "the head_sha of the implementer's handoff is not a 40-character hex string",
    "sha-mismatch": "the approved commit differs from the handed-off commit",
    "no-pr": "the implementer's handoff has no pull request in metadata.pr",
    "bad-pr-url": "the pull request of the implementer's handoff is not a GitHub pull request URL",
    "repo-not-allowed": "the repository of the pull request is not in merge_repos",
    "plan-review": "the card has no valid plan review",
}
RUNNER_TEXTS = {
    "gh-failed": "gh pr merge failed",
    "gh-timeout": "gh pr merge timed out",
    "view-failed": "gh pr view failed after the merge call",
    "not-merged": "not merged directly",
    "show-failed": "hermes kanban show failed",
    "head-changed": "the pull request head changed after approval",
    "secret-found": "the secret scan found a secret in the pull request diff",
    "scan-failed": "the secret scan could not run",
    "unreadable-entry": "unreadable queue file",
    "ci-not-configured": "no required checks are listed for this repository in merge_required_checks",
    "ci-not-enforced": "the protection of main on GitHub does not require the listed checks from everyone",
    "ci-failed": "required checks failed",
    "ci-timeout": "the required checks did not finish within merge_ci_wait_minutes",
    "ci-query-failed": "a GitHub read of the pull request, the protection or the checks failed",
    "wrong-base": "the pull request does not target main",
    "pr-closed": "the pull request was closed without a merge",
}


def notice(code):
    text = {**DECIDE_TEXTS, **RUNNER_TEXTS}[code]
    return ["hermes", "kanban", "--board", "main", "comment", "t_1", f"merge queue stopped: {code} \u2014 {text}"]


def green(conclusion="success"):
    return json.dumps([{"total_count": 2, "check_runs": [
        {"id": index, "name": name, "head_sha": SHA, "status": "completed", "conclusion": conclusion,
         "app": {"id": ACTIONS}, "check_suite": {"id": 100}} for index, name in ((1, "test"), (2, "validate"))]}])


def worker_events(run_id):
    return [{"kind": "claimed", "run_id": run_id}, {"kind": "worker_bound", "run_id": run_id},
            {"kind": "completed", "run_id": run_id}]


def required(head=SHA, chain=("rev",)):
    return {"chain": list(chain), "head_sha": head}


def show(runs, events, status="done"):
    return json.dumps({"task": {"id": "t_1", "status": status}, "runs": runs, "events": events})


def approval(run_id=REVIEW_RUN, profile="rev"):
    return {"id": run_id, "profile": profile, "outcome": "completed",
            "metadata": {"review_outcome": "approved", "approved_head_sha": SHA,
                         "conveyor_chain": {"chain": ["rev"], "head_sha": SHA, "approvals": ["rev"]}}}


def approved_card(handoff_metadata):
    """An implementer handoff with `handoff_metadata`, then the approval of `rev`, done by a dispatched worker."""
    runs = [{"id": 7, "profile": "impl", "outcome": "review_requested", "metadata": handoff_metadata}, approval()]
    return show(runs, worker_events(REVIEW_RUN))


INCIDENT = approved_card({"head_sha": SHA, "conveyor_required": required()})
GOOD = approved_card({"pr": URL, "head_sha": SHA, "conveyor_required": required()})


class FakeRunner:
    """`gh`, `gitleaks` and `hermes` as the queue calls them. `comment` answers every `hermes kanban comment`."""

    def __init__(self, card, *, gh=(0, ""), checks=None, comment=(0, ""), on_call=None):
        self.card, self.gh, self.comment, self.on_call = card, gh, comment, on_call
        self.checks = checks if checks is not None else green()
        self.calls, self.views = [], 0

    def __call__(self, argv, stdin=None):
        argv = list(argv)
        self.calls.append(argv)
        if self.on_call:
            self.on_call(argv)
        if argv[0] == "gitleaks":
            return merge.CommandResult(0, "", "")
        if argv[0] == "hermes" and argv[4] == "comment":
            return merge.CommandResult(self.comment[0], "", self.comment[1])
        if argv[0] == "hermes":
            return merge.CommandResult(0, self.card, "")
        if argv[:3] == ["gh", "pr", "diff"]:
            return merge.CommandResult(0, "diff --git a/f b/f\n+hello\n", "")
        if argv[:3] == ["gh", "pr", "view"]:
            self.views += 1
            return merge.CommandResult(0, OPEN if self.views == 1 else MERGED, "")
        if argv[0] == "gh" and argv[1] == "api" and "DELETE" not in argv:
            path = argv[-1]
            if "/rules/" in path:
                return merge.CommandResult(0, "[]", "")
            if path.endswith("/branches/main"):
                return merge.CommandResult(0, PROTECTION, "")
            if "/check-runs" in path:
                return merge.CommandResult(0, self.checks, "")
            return merge.CommandResult(0, json.dumps({"state": "pending", "statuses": []}), "")
        if argv[0] == "gh" and argv[1] == "api":
            return merge.CommandResult(0, "", "")
        return merge.CommandResult(self.gh[0], "", self.gh[1])


@pytest.fixture
def world(home):
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    return home


def queue(world, run_id=REVIEW_RUN):
    return merge.enqueue(world.root, board="main", task_id="t_1", run_id=run_id, profile_name="rev")


def run(world, card, settings=SETTINGS, dry_run=False, **fake):
    runner = FakeRunner(card, **fake)
    return merge.run_queue(world.root, settings, runner=runner, dry_run=dry_run), runner


def files(world, state):
    folder = merge.queue_dir(world.root) / state
    return sorted(path.name for path in folder.glob("*.json")) if folder.is_dir() else []


def failed(world, name="main--t_1--9.json"):
    return json.loads((merge.queue_dir(world.root) / "failed" / name).read_text())


def comments(runner):
    return [call for call in runner.calls if call[:2] == ["hermes", "kanban"] and call[4] == "comment"]


# 1. The fixed texts.

def test_every_code_has_its_fixed_text():
    for code, text in {**DECIDE_TEXTS, **RUNNER_TEXTS}.items():
        assert merge.REASONS.get(code) == text, code


@pytest.mark.parametrize("code", sorted({**DECIDE_TEXTS, **RUNNER_TEXTS}))
def test_no_fixed_text_holds_a_url_a_sha_or_a_repository(code):
    text = notice(code)[-1]
    assert "https://" not in text and "http://" not in text
    assert not re.search(r"[0-9a-f]{7,40}", text)
    assert "acme" not in text and "/" not in text


# 2. The incident: a handoff conveyor required, approved, with no pull request.

def test_incident_card_without_pr_fails_with_no_pr_and_one_notice(world):
    queue(world)
    (outcome,), runner = run(world, INCIDENT)
    assert (outcome.decision, outcome.action) == ("reject", "rejected")
    assert outcome.detail == DECIDE_TEXTS["no-pr"]
    assert runner.calls == [SHOW, notice("no-pr")]
    assert files(world, "pending") == [] and files(world, "failed") == ["main--t_1--9.json"]
    data = failed(world)
    assert (data["code"], data["reason"], data["commented"]) == ("no-pr", DECIDE_TEXTS["no-pr"], True)


def test_notice_is_posted_before_the_failed_file_is_written(world):
    queue(world)
    seen = []

    def on_call(argv):
        if argv[:2] == ["hermes", "kanban"] and argv[4] == "comment":
            seen.append(files(world, "failed"))
    run(world, INCIDENT, on_call=on_call)
    assert seen == [[]]


def test_failed_notice_keeps_the_no_pr_result_with_commented_false(world):
    queue(world)
    (outcome,), runner = run(world, INCIDENT, comment=(1, "comment failed"))
    assert outcome.action == "rejected" and len(comments(runner)) == 1
    data = failed(world)
    assert (data["code"], data["commented"]) == ("no-pr", False)
    assert "comment failed" not in json.dumps(data)


def test_document_card_without_required_handoff_is_removed_with_no_notice(world):
    queue(world)
    (outcome,), runner = run(world, approved_card({}))
    assert (outcome.decision, outcome.action) == ("skip", "removed")
    assert comments(runner) == [] and runner.calls == [SHOW]
    assert files(world, "pending") == [] and files(world, "failed") == [] and files(world, "done") == []


def test_hand_closed_card_with_a_required_handoff_and_no_pr_fails_with_notice(world):
    runs = [{"id": 7, "profile": "impl", "outcome": "review_requested",
             "metadata": {"head_sha": SHA, "conveyor_required": required()}},
            {"id": REVIEW_RUN, "profile": "impl", "outcome": "completed", "metadata": {}}]
    queue(world)
    (outcome,), runner = run(world, show(runs, worker_events(REVIEW_RUN)))
    assert outcome.action == "rejected"
    assert failed(world)["code"] == "not-reviewer"
    assert comments(runner) == [notice("not-reviewer")]


def test_invalid_pr_with_required_handoff_is_bad_pr_url_not_no_pr(world):
    queue(world)
    (outcome,), runner = run(world, approved_card({"pr": "#7", "head_sha": SHA, "conveyor_required": required()}))
    assert failed(world)["code"] == "bad-pr-url"
    assert comments(runner) == [notice("bad-pr-url")]
    assert "#7" not in comments(runner)[0][-1]


@pytest.mark.parametrize("metadata, code", [
    ({"pr": URL, "head_sha": OTHER_SHA, "conveyor_required": required(OTHER_SHA)}, "sha-mismatch"),
    ({"pr": "https://github.com/evil/shop/pull/7", "head_sha": SHA, "conveyor_required": required()},
     "repo-not-allowed"),
])
def test_a_rejection_that_carries_a_value_today_notices_without_it(world, metadata, code):
    queue(world)
    _, runner = run(world, approved_card(metadata))
    assert failed(world)["code"] == code
    (posted,) = comments(runner)
    assert posted == notice(code)
    assert OTHER_SHA not in posted[-1] and "evil" not in posted[-1]


# 3. Every write to failed/ notices, the runner codes and an exhausted retry included.

def test_head_changed_after_approval_notices(world):
    queue(world)
    (outcome,), runner = run(world, GOOD, gh=(1, "GraphQL: Head branch was modified. Review and try again."))
    assert failed(world)["code"] == "head-changed" and failed(world)["commented"] is True
    assert comments(runner) == [notice("head-changed")]


def test_red_checks_notice_without_the_check_names(world):
    queue(world)
    _, runner = run(world, GOOD, checks=green("failure"))
    assert failed(world)["code"] == "ci-failed"
    assert comments(runner) == [notice("ci-failed")]


def test_an_exhausted_retry_notices_once_and_the_retries_before_do_not(world):
    queue(world)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED_CHECKS,
                                   max_attempts=3)
    posted = []
    for _ in range(3):
        (outcome,), runner = run(world, GOOD, settings, gh=(1, "network down"))
        posted.append(len(comments(runner)))
    assert outcome.action == "failed" and posted == [0, 0, 1]
    data = failed(world)
    assert (data["code"], data["commented"]) == ("gh-failed", True)


def test_waiting_for_pending_checks_posts_no_notice(world):
    queue(world)
    pending = json.dumps([{"total_count": 0, "check_runs": []}])
    (outcome,), runner = run(world, GOOD, checks=pending)
    assert outcome.action == "waiting" and comments(runner) == []


def test_a_merge_posts_only_the_merge_comment(world):
    queue(world)
    (outcome,), runner = run(world, GOOD)
    assert outcome.action == "merged"
    assert [call[-1].split(" ")[0] for call in comments(runner)] == ["MERGE:"]


def test_an_unreadable_entry_and_a_dry_run_post_no_notice(world):
    path = merge.queue_dir(world.root) / "pending" / "main--t_1--9.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    (outcome,), runner = run(world, INCIDENT)
    assert outcome.action == "rejected" and comments(runner) == []
    path.unlink(missing_ok=True)
    (merge.queue_dir(world.root) / "failed" / "main--t_1--9.json").unlink()
    queue(world)
    (outcome,), runner = run(world, INCIDENT, dry_run=True)
    assert outcome.action == "dry-run" and comments(runner) == []
    assert files(world, "pending") == ["main--t_1--9.json"]


# 4. One notice per completion: the same run is never queued again, another run of the card may notice.

def test_the_same_completion_is_not_queued_again_and_another_run_may_notice(world):
    queue(world)
    _, first = run(world, INCIDENT)
    assert len(comments(first)) == 1
    assert queue(world) is None
    outcomes, again = run(world, INCIDENT)
    assert outcomes == [] and comments(again) == []
    assert queue(world, run_id=10) is not None
    _, other = run(world, INCIDENT)
    assert comments(other) == [notice("run-mismatch")]


# 5. The docs say it.

def test_docs_merge_lists_no_pr_and_the_notice():
    doc = (ROOT / "docs" / "merge.md").read_text(encoding="utf-8")
    assert any(line.startswith("| `no-pr` |") for line in doc.splitlines())
    assert "no review handoff required by conveyor" in doc
    assert "It is not a pull-request card" not in doc
    assert "merge queue stopped:" in doc
    assert "deletes no branch and posts no comment" not in doc
    assert "`commented`" in doc


def test_changelog_names_no_pr():
    assert "no-pr" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
