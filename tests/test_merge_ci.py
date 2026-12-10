"""Acceptance tests: the merge queue merges only with the required CI green on the approved commit.

Written by the Architect before the code (card "Merge com CI verde 1/1"). The implementer must
not change this file. Every GitHub answer here is a fake shaped like the real REST payloads.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from conveyor import merge

SHA = "a" * 40
OTHER_SHA = "b" * 40
COMMIT = "c" * 40
URL = "https://github.com/acme/shop/pull/7"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
REVIEW_RUN = 9
ACTIONS = 15368
NAMES = ("test", "validate")
PATCH = "diff --git a/f b/f\n+hello\n"
MARKER = "MARKER-FROM-GITHUB-77"

VIEW_FIELDS = "state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository"
GH_VIEW = ["gh", "pr", "view", URL, "--json", VIEW_FIELDS]
BRANCH = ["gh", "api", "repos/acme/shop/branches/main"]
RULES = ["gh", "api", "repos/acme/shop/rules/branches/main"]
CHECKS = ["gh", "api", "--paginate", "--slurp", f"repos/acme/shop/commits/{SHA}/check-runs?per_page=100"]
STATUS = ["gh", "api", f"repos/acme/shop/commits/{SHA}/status"]
GH_DIFF = ["gh", "pr", "diff", URL, "--patch"]
GITLEAKS = ["gitleaks", "stdin", "--no-banner", "--redact", "--exit-code", "2"]
GH_MERGE = ["gh", "pr", "merge", URL, "--squash", "--match-head-commit", SHA]
GH_DELETE = ["gh", "api", "-X", "DELETE", "repos/acme/shop/git/refs/heads/feature/x"]
SHOW = ["hermes", "kanban", "--board", "main", "show", "t_1", "--json"]
COMMENT = ["hermes", "kanban", "--board", "main", "comment", "t_1", f"MERGE: {COMMIT} (feature/x -> main) {URL}"]


def pr(state="OPEN", head=SHA, base="main"):
    commit = {"oid": COMMIT} if state == "MERGED" else None
    return json.dumps({"state": state, "mergeCommit": commit, "headRefName": "feature/x", "headRefOid": head,
                       "baseRefName": base, "isCrossRepository": False})


def policy(protected=True, level="everyone", checks=(("test", ACTIONS), ("validate", ACTIONS))):
    return json.dumps({"name": "main", "protected": protected, "protection": {
        "enabled": protected, "required_status_checks": {
            "enforcement_level": level, "contexts": [name for name, _ in checks],
            "checks": [{"context": name, "app_id": app} for name, app in checks]}}})


def check(name, conclusion="success", status="completed", *, id=1, suite=100, app=ACTIONS, sha=SHA):
    return {"id": id, "name": name, "head_sha": sha, "status": status, "conclusion": conclusion,
            "app": {"id": app}, "check_suite": {"id": suite}, "output": {"title": MARKER, "summary": MARKER}}


def pages(*runs):
    """`gh api --paginate --slurp` output: a list of pages."""
    return json.dumps([{"total_count": len(runs), "check_runs": list(runs)}])


GREEN = pages(check("test", id=1), check("validate", id=2))


def statuses(*items):
    # The combined state is "pending" when there are no statuses at all: only the list counts.
    return json.dumps({"state": "pending", "statuses": [{"context": c, "state": s, "description": MARKER}
                                                        for c, s in items]})


def worker_events(run_id):
    return [{"kind": "claimed", "run_id": run_id}, {"kind": "spawned", "run_id": run_id},
            {"kind": "worker_bound", "run_id": run_id}, {"kind": "completed", "run_id": run_id}]


def card_json():
    handoff = {"pr": URL, "head_sha": SHA, "conveyor_required": {"chain": ["rev"], "head_sha": SHA}}
    approval = {"review_outcome": "approved", "approved_head_sha": SHA,
                "conveyor_chain": {"chain": ["rev"], "head_sha": SHA, "approvals": ["rev"]}}
    return json.dumps({"task": {"id": "t_1", "status": "done"}, "events": worker_events(REVIEW_RUN), "runs": [
        {"id": 7, "profile": "impl", "outcome": "review_requested", "metadata": handoff},
        {"id": REVIEW_RUN, "profile": "rev", "outcome": "completed", "metadata": approval}]})


class Fake:
    """Routes each command to a canned answer. `views` answers `gh pr view` in order (before, after the merge)."""

    def __init__(self, *, views=(pr(), pr("MERGED")), branch=(0, policy()), rules=(0, "[]"), checks=(0, GREEN),
                 status=(0, statuses()), merge_result=(0, "")):
        self.views = list(views)
        self.branch, self.rules, self.checks, self.status, self.merge_result = branch, rules, checks, status, merge_result
        self.calls = []

    def __call__(self, argv, stdin=None):
        argv = list(argv)
        self.calls.append(argv)
        if argv[0] == "hermes" and argv[4] == "show":
            return merge.CommandResult(0, card_json(), "")
        if argv[0] == "hermes":
            return merge.CommandResult(0, "", "")
        if argv[0] == "gitleaks":
            return merge.CommandResult(0, "", "")
        if argv[:3] == ["gh", "pr", "diff"]:
            return merge.CommandResult(0, PATCH, "")
        if argv[:3] == ["gh", "pr", "view"]:
            answer = self.views.pop(0) if len(self.views) > 1 else self.views[0]
            code, out = answer if isinstance(answer, tuple) else (0, answer)
            return merge.CommandResult(code, out, f"view stderr {MARKER}" if code else "")
        if argv[:3] == ["gh", "pr", "merge"]:
            return merge.CommandResult(self.merge_result[0], "", self.merge_result[1])
        for route, answer in ((BRANCH, self.branch), (RULES, self.rules), (CHECKS, self.checks), (STATUS, self.status)):
            if argv == route:
                return merge.CommandResult(answer[0], answer[1], f"api stderr {MARKER}" if answer[0] else "")
        if argv[:4] == ["gh", "api", "-X", "DELETE"]:
            return merge.CommandResult(0, "", "")
        raise AssertionError(f"unexpected command: {argv}")


@pytest.fixture
def world(home):
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    return home


def queue(root):
    return merge.enqueue(root, board="main", task_id="t_1", run_id=REVIEW_RUN, profile_name="rev", clock=lambda: NOW)


def ci_settings():
    return merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks={"acme/shop": NAMES})


def tick(world, fake, settings=None, at=NOW, dry_run=False):
    settings = ci_settings() if settings is None else settings
    (outcome,) = merge.run_queue(world.root, settings, runner=fake, clock=lambda: at, dry_run=dry_run)
    return outcome


def files(root, state):
    folder = merge.queue_dir(root) / state
    return sorted(p.name for p in folder.glob("*.json")) if folder.is_dir() else []


def saved(root, state):
    return json.loads((merge.queue_dir(root) / state / "main--t_1--9.json").read_text())


def disk(root):
    return "".join(p.read_text() for p in merge.queue_dir(root).rglob("*") if p.is_file())


def no_merge(fake):
    return all(call[:3] not in (["gh", "pr", "merge"], ["gh", "pr", "diff"]) and call[0] != "gitleaks"
               for call in fake.calls)


# --- settings -------------------------------------------------------------------------------------------------


def test_settings_read_the_required_checks_per_repo_and_the_wait():
    config = {"plugins": {"entries": {"conveyor": {"settings": {
        "merge_enabled": True, "merge_repos": ["acme/shop", "acme/blog", "acme/docs"],
        "merge_required_checks": {"Acme/Shop": [" test ", "validate", "", 3], "acme/blog": "test", "acme/docs": []},
        "merge_ci_wait_minutes": 30}}}}}
    settings = merge.settings_from_config(config)
    assert settings.required_checks == {"acme/shop": ("test", "validate")}
    assert settings.ci_wait_minutes == 30


@pytest.mark.parametrize("wait", [0, -5, "30", True, None])
def test_a_missing_or_bad_wait_falls_back_to_60_and_no_checks_is_an_empty_map(wait):
    values = {} if wait is None else {"merge_ci_wait_minutes": wait}
    settings = merge.settings_from_config({"plugins": {"entries": {"conveyor": {"settings": values}}}})
    assert (settings.required_checks, settings.ci_wait_minutes) == ({}, 60)


# --- green path -----------------------------------------------------------------------------------------------


def test_required_green_on_the_approved_sha_merges_after_policy_and_ci_reads_in_order(world):
    queue(world.root)
    optional_red = check("lint", "failure", id=3)
    fake = Fake(checks=(0, json.dumps([{"total_count": 2, "check_runs": [check("test", id=1), optional_red]},
                                       {"total_count": 1, "check_runs": [check("validate", id=2)]}])))
    outcome = tick(world, fake)
    assert (outcome.decision, outcome.action, outcome.detail) == ("merge", "merged", URL)
    assert fake.calls == [SHOW, GH_VIEW, BRANCH, RULES, CHECKS, STATUS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW,
                          GH_DELETE, COMMENT]
    assert saved(world.root, "done")["merged_head_sha"] == SHA


def test_a_push_suite_and_a_pull_request_suite_both_green_merge(world):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("test", id=1, suite=100), check("validate", id=2, suite=100),
                                 check("test", id=3, suite=200), check("validate", id=4, suite=200))))
    assert tick(world, fake).action == "merged"


# --- waiting without spending attempts ------------------------------------------------------------------------


def test_zero_checks_waits_without_attempts_then_times_out(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks={"acme/shop": NAMES},
                                   max_attempts=2, ci_wait_minutes=60)
    first = tick(world, Fake(checks=(0, pages())), settings, at=NOW)
    assert (first.decision, first.action, first.detail) == ("merge", "waiting", "ci-pending")
    entry = json.loads((merge.queue_dir(world.root) / "pending" / "main--t_1--9.json").read_text())
    assert (entry["attempts"], entry["ci_waiting_since"]) == (0, "2026-01-02T03:04:05Z")

    fake = Fake(checks=(0, pages()))
    second = tick(world, fake, settings, at=NOW + timedelta(minutes=30))
    assert second.action == "waiting" and no_merge(fake)
    entry = json.loads((merge.queue_dir(world.root) / "pending" / "main--t_1--9.json").read_text())
    assert (entry["attempts"], entry["ci_waiting_since"]) == (0, "2026-01-02T03:04:05Z")

    fake = Fake(checks=(0, pages()))
    third = tick(world, fake, settings, at=NOW + timedelta(minutes=61))
    assert third.action == "rejected" and no_merge(fake)
    assert files(world.root, "pending") == [] and saved(world.root, "failed")["code"] == "ci-timeout"


@pytest.mark.parametrize("runs", [
    (check("validate", id=2),),
    (check("test", status="in_progress", conclusion=None, id=1), check("validate", id=2)),
    (check("test", status="queued", conclusion=None, id=1), check("validate", id=2)),
    (check("test", id=1, app=999), check("validate", id=2)),
    (check("test", id=1, sha=OTHER_SHA), check("validate", id=2)),
    (check("test", "success", id=1, suite=100), check("test", status="in_progress", conclusion=None, id=5, suite=100),
     check("validate", id=2)),
], ids=["required-missing", "in-progress", "queued", "green-from-another-app", "green-only-on-another-sha",
        "rerun-in-progress-replaces-green"])
def test_a_required_check_not_yet_green_on_the_approved_sha_waits(world, runs):
    queue(world.root)
    fake = Fake(checks=(0, pages(*runs)))
    outcome = tick(world, fake)
    assert (outcome.action, outcome.detail) == ("waiting", "ci-pending")
    assert no_merge(fake) and files(world.root, "pending") == ["main--t_1--9.json"]


def test_a_pending_commit_status_with_a_required_name_waits(world):
    queue(world.root)
    fake = Fake(status=(0, statuses(("test", "pending"))))
    assert tick(world, fake).action == "waiting" and no_merge(fake)


# --- red ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "timed_out", "skipped", "neutral", "action_required",
                                        "stale", "something-new"])
def test_a_required_check_that_completed_without_success_fails_at_once(world, conclusion):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("test", conclusion, id=1), check("validate", id=2))))
    outcome = tick(world, fake)
    assert (outcome.decision, outcome.action) == ("reject", "rejected")
    assert no_merge(fake)
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"], failed["attempts"]) == ("ci-failed", "required checks failed: test", 0)
    assert outcome.detail == "required checks failed: test"
    assert MARKER not in disk(world.root)


def test_failure_wins_over_pending_and_the_reason_lists_only_configured_names(world):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("validate", "failure", id=2), check("test", status="queued", conclusion=None, id=1),
                                 check("lint", "failure", id=3))))
    tick(world, fake)
    assert saved(world.root, "failed")["reason"] == "required checks failed: validate"


def test_a_rerun_in_the_same_suite_replaces_the_earlier_failure(world):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("test", "failure", id=1, suite=100), check("test", "success", id=5, suite=100),
                                 check("validate", id=2))))
    assert tick(world, fake).action == "merged"


def test_a_red_suite_is_not_hidden_by_a_green_suite_with_the_same_name(world):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("test", "success", id=1, suite=100), check("test", "failure", id=3, suite=200),
                                 check("validate", id=2))))
    tick(world, fake)
    assert saved(world.root, "failed")["code"] == "ci-failed" and no_merge(fake)


def test_a_red_actions_run_is_not_hidden_by_a_green_run_of_another_app(world):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("test", "failure", id=1), check("test", "success", id=9, app=999, suite=300),
                                 check("validate", id=2))))
    tick(world, fake)
    assert saved(world.root, "failed")["code"] == "ci-failed"


@pytest.mark.parametrize("state", ["failure", "error"])
def test_a_red_commit_status_with_a_required_name_fails_even_with_green_check_runs(world, state):
    queue(world.root)
    fake = Fake(status=(0, statuses(("test", state))))
    tick(world, fake)
    assert saved(world.root, "failed")["code"] == "ci-failed" and no_merge(fake)
    assert MARKER not in disk(world.root)


# --- policy: fail closed --------------------------------------------------------------------------------------


@pytest.mark.parametrize("branch, rules", [
    (policy(protected=False, level="off", checks=()), "[]"),
    (policy(level="non_admins"), "[]"),
    (policy(level="off"), "[]"),
    (policy(checks=(("test", ACTIONS),)), "[]"),
    (policy(checks=(("test", ACTIONS), ("validate", None))), "[]"),
    (policy(checks=(("test", ACTIONS), ("validate", 999))), "[]"),
    (json.dumps({"name": "main", "protected": True}), "[]"),
    (policy(), json.dumps([{"type": "merge_queue", "parameters": {}}])),
], ids=["unprotected", "admins-exempt", "enforcement-off", "name-missing", "any-source", "other-app",
        "no-protection-detail", "merge-queue"])
def test_a_policy_that_github_would_not_enforce_fails_closed_before_ci_and_merge(world, branch, rules):
    queue(world.root)
    fake = Fake(branch=(0, branch), rules=(0, rules))
    outcome = tick(world, fake)
    assert outcome.action == "rejected"
    assert saved(world.root, "failed")["code"] == "ci-not-enforced"
    assert CHECKS not in fake.calls and no_merge(fake)


def test_a_repo_without_required_checks_is_not_configured_and_never_merges(world):
    queue(world.root)
    fake = Fake()
    tick(world, fake, merge.MergeSettings(enabled=True, repos=("acme/shop",)))
    assert saved(world.root, "failed")["code"] == "ci-not-configured"
    assert BRANCH not in fake.calls and CHECKS not in fake.calls and no_merge(fake)


# --- read errors are retries, kept apart from waiting ---------------------------------------------------------


@pytest.mark.parametrize("route", [
    {"views": ((1, ""),)}, {"views": ("not json",)},
    {"branch": (1, "")}, {"branch": (0, "not json")},
    {"rules": (1, "")}, {"rules": (0, "{}")},
    {"checks": (1, "")}, {"checks": (0, "not json")}, {"checks": (0, json.dumps({"check_runs": []}))},
    {"checks": (0, json.dumps([{"total_count": 1}]))},
    {"status": (1, "")}, {"status": (0, json.dumps({"state": "success"}))},
], ids=["view-exit", "view-json", "branch-exit", "branch-json", "rules-exit", "rules-shape", "checks-exit",
        "checks-json", "checks-not-slurped", "checks-page-shape", "status-exit", "status-shape"])
def test_a_failed_or_malformed_read_is_a_ci_query_failed_retry(world, route):
    queue(world.root)
    fake = Fake(**route)
    outcome = tick(world, fake)
    assert (outcome.action, outcome.detail, outcome.attempts) == ("retry", "ci-query-failed", 1)
    entry = json.loads((merge.queue_dir(world.root) / "pending" / "main--t_1--9.json").read_text())
    assert (entry["attempts"], entry["last_error"]) == (1, "ci-query-failed")
    assert no_merge(fake) and MARKER not in disk(world.root)


def test_a_read_error_while_waiting_keeps_the_first_waiting_time(world):
    queue(world.root)
    tick(world, Fake(checks=(0, pages())), at=NOW)
    tick(world, Fake(checks=(1, "")), at=NOW + timedelta(minutes=5))
    entry = json.loads((merge.queue_dir(world.root) / "pending" / "main--t_1--9.json").read_text())
    assert (entry["attempts"], entry["ci_waiting_since"]) == (1, "2026-01-02T03:04:05Z")


# --- base and already-merged reconciliation ------------------------------------------------------------------


def test_an_open_pull_request_on_another_base_is_wrong_base_before_any_ci_read(world):
    queue(world.root)
    fake = Fake(views=(pr(base="release"),))
    tick(world, fake)
    assert saved(world.root, "failed")["code"] == "wrong-base"
    assert BRANCH not in fake.calls and no_merge(fake)


def test_an_open_pull_request_with_another_head_is_head_changed_before_any_ci_read(world):
    queue(world.root)
    fake = Fake(views=(pr(head=OTHER_SHA),))
    tick(world, fake)
    assert saved(world.root, "failed")["code"] == "head-changed"
    assert BRANCH not in fake.calls and no_merge(fake)


def test_a_pull_request_already_merged_at_the_approved_sha_on_main_is_done_without_reading_ci(world):
    queue(world.root)
    fake = Fake(views=(pr("MERGED"),), branch=(0, policy(protected=False, level="off", checks=())), checks=(1, ""))
    outcome = tick(world, fake)
    assert (outcome.action, outcome.detail) == ("merged", URL)
    assert fake.calls == [SHOW, GH_VIEW, GH_DELETE, COMMENT]
    done = saved(world.root, "done")
    assert (done["merged_head_sha"], done["merge_commit"]) == (SHA, COMMIT)


@pytest.mark.parametrize("view, code", [(pr("MERGED", base="release"), "wrong-base"),
                                        (pr("MERGED", head=OTHER_SHA), "head-changed")])
def test_a_pull_request_merged_elsewhere_is_never_recorded_as_success(world, view, code):
    queue(world.root)
    fake = Fake(views=(view,))
    tick(world, fake)
    assert files(world.root, "done") == [] and saved(world.root, "failed")["code"] == code
    assert GH_DELETE not in fake.calls and no_merge(fake)


def test_a_closed_pull_request_fails_without_a_merge_call(world):
    queue(world.root)
    fake = Fake(views=(pr("CLOSED"),))
    tick(world, fake)
    assert saved(world.root, "failed")["code"] == "pr-closed" and no_merge(fake)


def test_a_base_changed_between_the_read_and_the_merge_is_detected_and_not_done(world):
    queue(world.root)
    fake = Fake(views=(pr(), pr("MERGED", base="release")))
    tick(world, fake)
    assert files(world.root, "done") == [] and saved(world.root, "failed")["code"] == "wrong-base"
    assert GH_DELETE not in fake.calls


# --- dry-run stays offline ------------------------------------------------------------------------------------


def test_dry_run_reads_no_github_and_says_ci_was_not_checked(world):
    queue(world.root)
    fake = Fake()
    outcome = tick(world, fake, dry_run=True)
    assert fake.calls == [SHOW]
    assert (outcome.action, outcome.detail) == ("dry-run", " ".join(GH_MERGE) + "; ci: not checked (dry-run)")
    assert files(world.root, "pending") == ["main--t_1--9.json"]


# --- read-only probe for the smoke test -----------------------------------------------------------------------


def test_ci_probe_reports_policy_and_ci_with_read_only_calls():
    fake = Fake(branch=(0, policy(protected=False, level="off", checks=())))
    assert merge.ci_probe("acme/shop", SHA, NAMES, runner=fake) == {"policy": "ci-not-enforced", "ci": "pass"}
    assert all(call[:2] == ["gh", "api"] and "-X" not in call for call in fake.calls)
    assert fake.calls == [BRANCH, RULES, CHECKS, STATUS]


def test_ci_probe_with_an_enforced_policy_and_a_red_check():
    fake = Fake(checks=(0, pages(check("test", "failure", id=1), check("validate", id=2))))
    assert merge.ci_probe("acme/shop", SHA, NAMES, runner=fake) == {"policy": "ok", "ci": "fail"}
