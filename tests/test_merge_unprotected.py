# Acceptance tests frozen by the Architect for card t_b091af44 on the main of 2026-12-11 (with #12 and #18).
"""Acceptance tests: merge_unprotected_repos lets the merge queue merge, with CI green on the approved
commit, a private repository whose main has no branch protection (free GitHub plan).

Written by the Architect before the code (card "Portão sem proteção 1/2"). The implementer must not
change this file. Every GitHub answer here is a fake shaped like the real REST payloads; the repos
(acme/shop listed, acme/other) are fictional.

`ci_policy: "unprotected"` in done/ records the decision of this pass: the queue took the exception
branch (listed repo, `protected: false`), passed the CI gate, called `gh pr merge` and confirmed
MERGED at the approved head on main. It is not proof of who merged nor of the protection at the
instant of the merge.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from conveyor import merge

SHA = "a" * 40
OTHER_SHA = "b" * 40
COMMIT = "c" * 40
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
REVIEW_RUN = 9
ACTIONS = 15368
NAMES = ("test",)
PATCH = "diff --git a/f b/f\n+hello\n"
MARKER = "MARKER-FROM-GITHUB-88"
VIEW_FIELDS = "state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository"
SHOW = ["hermes", "kanban", "--board", "main", "show", "t_1", "--json"]
GITLEAKS = ["gitleaks", "stdin", "--no-banner", "--redact", "--exit-code", "2"]


class Routes:
    """The exact argv of every command for one `owner/repo` spelling."""

    def __init__(self, repo="acme/shop"):
        self.url = f"https://github.com/{repo}/pull/7"
        self.view = ["gh", "pr", "view", self.url, "--json", VIEW_FIELDS]
        self.branch = ["gh", "api", f"repos/{repo}/branches/main"]
        self.rules = ["gh", "api", f"repos/{repo}/rules/branches/main"]
        self.checks = ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/commits/{SHA}/check-runs?per_page=100"]
        self.status = ["gh", "api", f"repos/{repo}/commits/{SHA}/status"]
        self.diff = ["gh", "pr", "diff", self.url, "--patch"]
        self.merge = ["gh", "pr", "merge", self.url, "--squash", "--match-head-commit", SHA]
        self.delete = ["gh", "api", "-X", "DELETE", f"repos/{repo}/git/refs/heads/feature/x"]
        self.comment = ["hermes", "kanban", "--board", "main", "comment", "t_1",
                        f"MERGE: {COMMIT} (feature/x -> main) {self.url}"]


R = Routes()


def pr(state="OPEN", head=SHA, base="main"):
    commit = {"oid": COMMIT} if state == "MERGED" else None
    return json.dumps({"state": state, "mergeCommit": commit, "headRefName": "feature/x", "headRefOid": head,
                       "baseRefName": base, "isCrossRepository": False})


def protected_policy(level="everyone", checks=(("test", ACTIONS),)):
    return json.dumps({"name": "main", "protected": True, "protection": {
        "enabled": True, "required_status_checks": {
            "enforcement_level": level, "contexts": [name for name, _ in checks],
            "checks": [{"context": name, "app_id": app} for name, app in checks]}}})


# What GitHub returns for main of a private repository on the free plan.
UNPROTECTED = json.dumps({"name": "main", "protected": False, "protection": {
    "enabled": False, "required_status_checks": {"enforcement_level": "off", "contexts": [], "checks": []}}})
UPGRADE = (1, "")  # `gh api` exits 1 on the 403 "Upgrade to GitHub Pro" answer of rules/branches/main


def check(name, conclusion="success", status="completed", *, id=1, suite=100, app=ACTIONS, sha=SHA):
    return {"id": id, "name": name, "head_sha": sha, "status": status, "conclusion": conclusion,
            "app": {"id": app}, "check_suite": {"id": suite}, "output": {"title": MARKER, "summary": MARKER}}


def pages(*runs):
    return json.dumps([{"total_count": len(runs), "check_runs": list(runs)}])


GREEN = pages(check("test", id=1))


def statuses(*items):
    return json.dumps({"state": "pending", "statuses": [{"context": c, "state": s, "description": MARKER}
                                                        for c, s in items]})


def card_json(url):
    handoff = {"pr": url, "head_sha": SHA, "conveyor_required": {"chain": ["rev"], "head_sha": SHA}}
    approval = {"review_outcome": "approved", "approved_head_sha": SHA,
                "conveyor_chain": {"chain": ["rev"], "head_sha": SHA, "approvals": ["rev"]}}
    events = [{"kind": kind, "run_id": REVIEW_RUN} for kind in ("claimed", "spawned", "worker_bound", "completed")]
    return json.dumps({"task": {"id": "t_1", "status": "done"}, "events": events, "runs": [
        {"id": 7, "profile": "impl", "outcome": "review_requested", "metadata": handoff},
        {"id": REVIEW_RUN, "profile": "rev", "outcome": "completed", "metadata": approval}]})


class Fake:
    """Routes each command to a canned answer. `views` answers `gh pr view` in order (before, after the merge)."""

    def __init__(self, *, routes=R, views=(pr(), pr("MERGED")), branch=(0, UNPROTECTED), rules=UPGRADE,
                 checks=(0, GREEN), status=(0, statuses()), merge_result=(0, "")):
        self.r = routes
        self.views = list(views)
        self.branch, self.rules, self.checks, self.status, self.merge_result = branch, rules, checks, status, merge_result
        self.calls = []

    def __call__(self, argv, stdin=None):
        argv = list(argv)
        self.calls.append(argv)
        if argv[0] == "hermes" and argv[4] == "show":
            return merge.CommandResult(0, card_json(self.r.url), "")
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
        r = self.r
        for route, answer in ((r.branch, self.branch), (r.rules, self.rules), (r.checks, self.checks),
                              (r.status, self.status)):
            if argv == route:
                return merge.CommandResult(answer[0], answer[1], f"api stderr {MARKER}" if answer[0] else "")
        if argv[:4] == ["gh", "api", "-X", "DELETE"]:
            return merge.CommandResult(0, "", "")
        raise AssertionError(f"unexpected command: {argv}")

    def policy_reads(self):
        return [call for call in self.calls if call in (self.r.branch, self.r.rules)]

    def ci_reads(self):
        return [call for call in self.calls if call in (self.r.checks, self.r.status)]

    def no_merge(self):
        return all(call[:3] not in (["gh", "pr", "merge"], ["gh", "pr", "diff"]) and call[0] != "gitleaks"
                   for call in self.calls)


@pytest.fixture
def world(home):
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    return home


def queue(root):
    return merge.enqueue(root, board="main", task_id="t_1", run_id=REVIEW_RUN, profile_name="rev", clock=lambda: NOW)


def listed(**extra):
    values = {"enabled": True, "repos": ("acme/shop",), "required_checks": {"acme/shop": NAMES},
              "unprotected_repos": ("acme/shop",)}
    values.update(extra)
    return merge.MergeSettings(**values)


def not_listed(**extra):
    # acme/shop is in merge_repos and has checks, but only acme/other is listed as unprotected.
    return listed(unprotected_repos=("acme/other",), **extra)


def tick(world, fake, settings, at=NOW):
    (outcome,) = merge.run_queue(world.root, settings, runner=fake, clock=lambda: at)
    return outcome


def files(root, state):
    folder = merge.queue_dir(root) / state
    return sorted(p.name for p in folder.glob("*.json")) if folder.is_dir() else []


def saved(root, state):
    return json.loads((merge.queue_dir(root) / state / "main--t_1--9.json").read_text())


def disk(root):
    return "".join(p.read_text() for p in merge.queue_dir(root).rglob("*") if p.is_file())


def config(value=None, *, absent=False):
    settings = {"merge_enabled": True, "merge_repos": ["acme/shop"], "merge_required_checks": {"acme/shop": ["test"]}}
    if not absent:
        settings["merge_unprotected_repos"] = value
    return {"plugins": {"entries": {"conveyor": {"settings": settings}}}}


def assert_retry(world, outcome, fake):
    assert (outcome.action, outcome.detail, outcome.attempts) == ("retry", "ci-query-failed", 1)
    entry = json.loads((merge.queue_dir(world.root) / "pending" / "main--t_1--9.json").read_text())
    assert (entry["attempts"], entry["last_error"]) == (1, "ci-query-failed")
    assert fake.no_merge() and files(world.root, "done") == [] and MARKER not in disk(world.root)


# --- (a) listed + protected false + green Actions run on the sha: merged, marked -----------------------------


def test_a_listed_unprotected_repo_with_green_ci_merges_and_records_the_exception(world):
    queue(world.root)
    fake = Fake()
    outcome = tick(world, fake, listed())
    assert (outcome.decision, outcome.action, outcome.detail) == ("merge", "merged", R.url)
    assert fake.calls == [SHOW, R.view, R.branch, R.checks, R.status, R.diff, GITLEAKS, R.merge, R.view,
                          R.delete, R.comment]
    assert R.rules not in fake.calls and fake.calls.count(R.branch) == 1
    done = saved(world.root, "done")
    assert done["ci_policy"] == "unprotected"
    assert (done["merged_head_sha"], done["merge_commit"]) == (SHA, COMMIT)
    assert "reconciled" not in done
    assert MARKER not in disk(world.root)


def test_a_listed_repo_matches_in_lower_case_from_config_to_the_pull_request_url(world):
    queue(world.root)
    routes = Routes("Acme/Shop")
    settings = merge.settings_from_config({"plugins": {"entries": {"conveyor": {"settings": {
        "merge_enabled": True, "merge_repos": ["acme/shop"], "merge_required_checks": {"acme/shop": ["test"]},
        "merge_unprotected_repos": [" ACME/shop "]}}}}})
    fake = Fake(routes=routes)
    outcome = tick(world, fake, settings)
    assert outcome.action == "merged"
    assert routes.rules not in fake.calls
    assert saved(world.root, "done")["ci_policy"] == "unprotected"


# --- (b) listed + false: only a GitHub Actions check run on the approved sha counts --------------------------


@pytest.mark.parametrize("checks, status", [
    (pages(), statuses(("test", "success"))),
    (pages(check("test", id=1, app=999)), statuses()),
    (pages(check("test", id=1, sha=OTHER_SHA)), statuses()),
    (pages(), statuses()),
], ids=["status-success-only", "run-of-another-app", "green-only-on-another-sha", "no-run-yet"])
def test_a_listed_unprotected_repo_without_an_actions_run_on_the_sha_waits(world, checks, status):
    queue(world.root)
    fake = Fake(checks=(0, checks), status=(0, status))
    outcome = tick(world, fake, listed())
    assert (outcome.action, outcome.detail) == ("waiting", "ci-pending")
    assert fake.no_merge() and files(world.root, "pending") == ["main--t_1--9.json"]
    assert R.rules not in fake.calls


def test_a_listed_unprotected_repo_still_times_out_when_ci_never_turns_green(world):
    queue(world.root)
    settings = listed(ci_wait_minutes=60)
    assert tick(world, Fake(checks=(0, pages())), settings, at=NOW).action == "waiting"
    fake = Fake(checks=(0, pages()))
    outcome = tick(world, fake, settings, at=NOW + timedelta(minutes=61))
    assert outcome.action == "rejected" and fake.no_merge()
    assert saved(world.root, "failed")["code"] == "ci-timeout"


# --- (c) red and not configured -------------------------------------------------------------------------------


def test_a_listed_unprotected_repo_with_a_red_run_fails(world):
    queue(world.root)
    fake = Fake(checks=(0, pages(check("test", "failure", id=1))))
    outcome = tick(world, fake, listed())
    assert (outcome.decision, outcome.action) == ("reject", "rejected")
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("ci-failed", "required checks failed: test")
    assert fake.no_merge() and MARKER not in disk(world.root)


def test_a_listed_repo_without_required_checks_is_not_configured_before_any_policy_read(world):
    queue(world.root)
    fake = Fake()
    tick(world, fake, listed(required_checks={}))
    assert saved(world.root, "failed")["code"] == "ci-not-configured"
    assert fake.policy_reads() == [] and fake.ci_reads() == [] and fake.no_merge()


# --- (d) CI read errors are retries ---------------------------------------------------------------------------


@pytest.mark.parametrize("route", [{"checks": (1, "")}, {"status": (1, "")}, {"checks": (0, "not json")}],
                         ids=["check-runs-exit", "status-exit", "check-runs-json"])
def test_a_listed_unprotected_repo_with_a_failed_ci_read_retries(world, route):
    queue(world.root)
    fake = Fake(**route)
    assert_retry(world, tick(world, fake, listed()), fake)


# --- (e) a branch read that fails or is not understood is never taken as "no protection" ---------------------


@pytest.mark.parametrize("branch", [
    (1, ""), (0, "not json"), (0, "[]"), (0, json.dumps({"name": "main"})),
    (0, json.dumps({"name": "main", "protected": "false"})), (0, json.dumps({"name": "main", "protected": None})),
    (0, json.dumps({"name": "main", "protected": 0})),
], ids=["exit-403", "not-json", "not-a-dict", "protected-missing", "protected-string", "protected-null",
        "protected-zero"])
def test_a_listed_repo_with_a_bad_branch_read_retries_without_reading_rules_or_ci(world, branch):
    queue(world.root)
    fake = Fake(branch=branch, rules=(0, "[]"))
    assert_retry(world, tick(world, fake, listed()), fake)
    assert fake.policy_reads() == [R.branch] and fake.ci_reads() == []


# --- (f) listed + protected true: the full policy of today is still required ---------------------------------


def test_a_listed_repo_that_is_protected_merges_by_the_protected_path_without_the_marker(world):
    queue(world.root)
    fake = Fake(branch=(0, protected_policy()), rules=(0, "[]"))
    outcome = tick(world, fake, listed())
    assert outcome.action == "merged"
    assert fake.calls == [SHOW, R.view, R.branch, R.rules, R.checks, R.status, R.diff, GITLEAKS, R.merge, R.view,
                          R.delete, R.comment]
    assert "ci_policy" not in saved(world.root, "done")


@pytest.mark.parametrize("branch, rules", [
    (protected_policy(level="non_admins"), "[]"),
    (protected_policy(level="off"), "[]"),
    (protected_policy(checks=()), "[]"),
    (protected_policy(checks=(("test", 999),)), "[]"),
    (protected_policy(checks=(("test", None),)), "[]"),
    (json.dumps({"name": "main", "protected": True}), "[]"),
    (protected_policy(), json.dumps([{"type": "merge_queue"}])),
], ids=["admins-exempt", "enforcement-off", "name-missing", "other-app", "any-source", "no-protection-detail",
        "merge-queue"])
def test_a_listed_repo_that_is_protected_but_not_enforcing_fails_closed_before_ci(world, branch, rules):
    queue(world.root)
    fake = Fake(branch=(0, branch), rules=(0, rules))
    outcome = tick(world, fake, listed())
    assert outcome.action == "rejected"
    assert saved(world.root, "failed")["code"] == "ci-not-enforced"
    assert fake.policy_reads() == [R.branch, R.rules] and fake.ci_reads() == [] and fake.no_merge()


@pytest.mark.parametrize("rules", [UPGRADE, (0, "{}"), (0, "not json"), (0, "[null]")],
                         ids=["rules-exit", "rules-object", "rules-json", "rules-item-not-object"])
def test_a_listed_repo_that_is_protected_with_a_bad_rules_read_retries(world, rules):
    queue(world.root)
    fake = Fake(branch=(0, protected_policy()), rules=rules)
    assert_retry(world, tick(world, fake, listed()), fake)
    assert fake.policy_reads() == [R.branch, R.rules] and fake.ci_reads() == []


# --- (g) not listed: nothing changes, an unprotected main is still refused -----------------------------------


def test_a_repo_not_listed_with_an_unprotected_main_is_not_enforced_even_with_green_ci(world):
    queue(world.root)
    fake = Fake(rules=(0, "[]"))
    outcome = tick(world, fake, not_listed())
    assert outcome.action == "rejected"
    assert saved(world.root, "failed")["code"] == "ci-not-enforced"
    assert fake.policy_reads() == [R.branch, R.rules] and fake.ci_reads() == [] and fake.no_merge()


def test_a_repo_not_listed_with_the_private_plan_403_on_rules_retries_as_today(world):
    queue(world.root)
    fake = Fake(rules=UPGRADE)
    assert_retry(world, tick(world, fake, not_listed()), fake)
    assert fake.policy_reads() == [R.branch, R.rules] and fake.ci_reads() == []


def test_a_repo_not_listed_that_is_protected_merges_without_the_marker(world):
    queue(world.root)
    fake = Fake(branch=(0, protected_policy()), rules=(0, "[]"))
    assert tick(world, fake, not_listed()).action == "merged"
    assert "ci_policy" not in saved(world.root, "done")


# --- (h) the list never widens merge_repos --------------------------------------------------------------------


def test_a_listed_repo_outside_merge_repos_is_not_allowed(world):
    queue(world.root)
    fake = Fake()
    outcome = tick(world, fake, listed(repos=("acme/other",)))
    assert outcome.action == "rejected"
    assert saved(world.root, "failed")["code"] == "repo-not-allowed"
    assert fake.calls == [SHOW, ["hermes", "kanban", "--board", "main", "comment", "t_1",
                                 f"merge queue stopped: repo-not-allowed \u2014 {merge.REASONS['repo-not-allowed']}"]]


# --- (i) reconciliation and later passes -----------------------------------------------------------------------


def test_a_listed_pull_request_already_merged_on_the_first_view_is_reconciled_without_the_marker(world):
    queue(world.root)
    fake = Fake(views=(pr("MERGED"),), checks=(1, ""))
    outcome = tick(world, fake, listed())
    assert outcome.action == "merged"
    assert fake.calls == [SHOW, R.view, R.delete, R.comment]
    done = saved(world.root, "done")
    assert done["reconciled"] is True and "ci_policy" not in done


def test_a_listed_merge_whose_head_changed_after_the_call_is_not_done(world):
    queue(world.root)
    fake = Fake(views=(pr(), pr("MERGED", head=OTHER_SHA)))
    tick(world, fake, listed())
    assert files(world.root, "done") == [] and saved(world.root, "failed")["code"] == "head-changed"
    assert "ci_policy" not in saved(world.root, "failed")


def test_the_policy_is_decided_again_on_every_pass_and_never_stored_in_the_entry(world):
    queue(world.root)
    first = tick(world, Fake(checks=(0, pages())), listed(), at=NOW)
    assert first.action == "waiting"
    entry = json.loads((merge.queue_dir(world.root) / "pending" / "main--t_1--9.json").read_text())
    assert not any("polic" in key or "protect" in key for key in entry)
    fake = Fake(branch=(0, protected_policy()), rules=(0, "[]"))
    assert tick(world, fake, listed(), at=NOW + timedelta(minutes=5)).action == "merged"
    assert R.rules in fake.calls and "ci_policy" not in saved(world.root, "done")


# --- (j) settings ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("value, expected", [
    ("Acme/Shop", ("acme/shop",)),
    ([" Acme/Shop ", "ACME/blog"], ("acme/shop", "acme/blog")),
    (["", "   ", 3, None, ["acme/x"], "noslash", "a/b/c", "../x", "acme/..", "acme/shop"], ("acme/shop",)),
    ({"acme/shop": True}, ()),
    (5, ()),
    (True, ()),
    (None, ()),
], ids=["single-string", "trim-and-lower", "bad-items-dropped", "dict", "number", "bool", "null"])
def test_settings_normalize_merge_unprotected_repos(value, expected):
    assert merge.settings_from_config(config(value)).unprotected_repos == expected


def test_settings_without_the_key_grant_no_exception():
    assert merge.settings_from_config(config(absent=True)).unprotected_repos == ()
    assert merge.MergeSettings().unprotected_repos == ()


def test_the_default_empty_list_keeps_an_unprotected_repo_refused(world):
    queue(world.root)
    fake = Fake(rules=(0, "[]"))
    tick(world, fake, merge.settings_from_config(config(absent=True)))
    assert saved(world.root, "failed")["code"] == "ci-not-enforced"
    assert fake.policy_reads() == [R.branch, R.rules] and fake.no_merge()


# --- (k) manifest ----------------------------------------------------------------------------------------------


def test_the_manifest_declares_merge_unprotected_repos_as_a_list_defaulting_to_empty():
    from pathlib import Path

    from ruamel.yaml import YAML

    manifest = Path(__file__).resolve().parent.parent / "plugin.yaml"
    schema = YAML(typ="safe").load(manifest.read_text(encoding="utf-8"))["config_schema"]
    entry = schema["merge_unprotected_repos"]
    assert (entry["type"], entry["default"]) == ("list", [])
    assert entry["description"].strip()
