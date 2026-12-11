import fcntl
import json
from argparse import ArgumentParser
from datetime import datetime, timezone

import pytest

import conveyor
from conveyor import merge

SHA = "a" * 40
OTHER_SHA = "b" * 40
COMMIT = "c" * 40
URL = "https://github.com/acme/shop/pull/7"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
REQUIRED = {"acme/shop": ("test", "validate")}
SETTINGS = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED)
ACTIONS = 15368
OPEN = json.dumps({"state": "OPEN", "mergeCommit": None, "headRefName": "feature/x", "headRefOid": SHA,
                   "baseRefName": "main", "isCrossRepository": False})
PROTECTION = json.dumps({"name": "main", "protected": True, "protection": {"required_status_checks": {
    "enforcement_level": "everyone", "checks": [{"context": "test", "app_id": ACTIONS},
                                                {"context": "validate", "app_id": ACTIONS}]}}})


def green(sha=SHA):
    """Both required checks green on `sha`, as `gh api --paginate --slurp` prints them."""
    return json.dumps([{"total_count": 2, "check_runs": [
        {"id": index, "name": name, "head_sha": sha, "status": "completed", "conclusion": "success",
         "app": {"id": ACTIONS}, "check_suite": {"id": 100}} for index, name in ((1, "test"), (2, "validate"))]}])


def opened(head=SHA):
    return json.dumps({**json.loads(OPEN), "headRefOid": head})


MERGED = json.dumps({"state": "MERGED", "mergeCommit": {"oid": COMMIT}, "headRefName": "feature/x",
                     "headRefOid": SHA, "baseRefName": "main", "isCrossRepository": False})
REVIEW_RUN = 9
PATCH = "diff --git a/f b/f\n+hello\n"


def clock():
    return NOW


def worker_events(run_id):
    """What a dispatched worker leaves in `kanban show` for its run (shape taken from a real review run)."""
    return [{"kind": "claimed", "run_id": run_id}, {"kind": "spawned", "run_id": run_id},
            {"kind": "worker_bound", "run_id": run_id}, {"kind": "completed", "run_id": run_id}]


def handoff(pr=URL, head=SHA, chain=("rev",)):
    """The implementer's review request as Hermes stores it, after conveyor added `conveyor_required`."""
    return {"pr": pr, "head_sha": head, "conveyor_required": {"chain": list(chain), "head_sha": head}}


def card_json(*, pr=URL, head=SHA, approved=SHA, outcome="approved", reviewer="rev", extra_runs=(),
              task="t_1", status="done", review_run=REVIEW_RUN, evidence=True, proof="default", required=None):
    if proof == "default":
        proof = {"chain": [reviewer], "head_sha": approved, "approvals": [reviewer]}
    approval = {"review_outcome": outcome, "approved_head_sha": approved}
    if proof is not None:
        approval["conveyor_chain"] = proof
    runs = [
        {"id": 7, "profile": "impl", "status": "review", "outcome": "review_requested", "worker_pid": None,
         "metadata": handoff(pr, head, required or (reviewer,)) if pr else {}},
        {"id": review_run, "profile": reviewer, "status": "done", "outcome": "completed", "worker_pid": None,
         "metadata": approval},
        *extra_runs,
    ]
    events = worker_events(review_run) if evidence else [{"kind": "completed", "run_id": review_run}]
    return json.dumps({"task": {"id": task, "status": status}, "runs": runs, "events": events})


class FakeRunner:
    def __init__(self, show, gh=(0, ""), view=(0, MERGED), disable=(0, ""), show_code=0, show_err="", on_call=None,
                 diff=(0, PATCH, ""), leaks=(0, "", ""), api=(0, ""), comment=(0, ""), before=(0, OPEN),
                 reads=None):
        """`before` answers the first `gh pr view` (ahead of the merge), `view` every later one.
        `reads` overrides the four CI reads: keys `branch`, `rules`, `checks`, `status`."""
        self.show, self.gh, self.view, self.disable, self.before = show, gh, view, disable, before
        self.reads = {"branch": (0, PROTECTION), "rules": (0, "[]"), "checks": (0, green()),
                      "status": (0, json.dumps({"state": "pending", "statuses": []})), **(reads or {})}
        self.views = 0
        self.show_code, self.show_err, self.on_call, self.calls = show_code, show_err, on_call, []
        self.diff, self.leaks, self.api, self.comment, self.stdin = diff, leaks, api, comment, []

    def __call__(self, argv, stdin=None):
        self.calls.append(list(argv))
        if stdin is not None:
            self.stdin.append(stdin)
        if self.on_call:
            self.on_call(list(argv))
        if argv[0] == "gitleaks":
            return merge.CommandResult(self.leaks[0], self.leaks[1], self.leaks[2])
        if argv[0] == "gh" and argv[2] == "diff":
            return merge.CommandResult(self.diff[0], self.diff[1], self.diff[2])
        if argv[0] == "gh" and argv[1] == "api" and "DELETE" not in argv:
            path = argv[-1]
            kind = ("rules" if "/rules/" in path else "branch" if path.endswith("/branches/main")
                    else "checks" if "/check-runs" in path else "status")
            code, out = self.reads[kind]
            return merge.CommandResult(code, out, "api read stderr" if code else "")
        if argv[0] == "gh" and argv[1] == "api":
            return merge.CommandResult(self.api[0], "", self.api[1])
        if argv[0] == "hermes" and argv[4] == "comment":
            return merge.CommandResult(self.comment[0], "", self.comment[1])
        if argv[0] == "gh" and argv[2] == "view":
            self.views += 1
            answer = self.before if self.views == 1 else self.view
            return merge.CommandResult(answer[0], answer[1], "view stderr" if answer[0] else "")
        if argv[0] == "gh" and "--disable-auto" in argv:
            return merge.CommandResult(self.disable[0], "", self.disable[1])
        if argv[0] == "gh":
            return merge.CommandResult(self.gh[0], "", self.gh[1])
        return merge.CommandResult(self.show_code, self.show, self.show_err)


@pytest.fixture
def world(home):
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    return home


def pending(root, board="main", task="t_1", run=REVIEW_RUN):
    return merge.queue_dir(root) / "pending" / f"{board}--{task}--{run}.json"


def queue(root, **kwargs):
    return merge.enqueue(root, board="main", task_id="t_1", run_id=REVIEW_RUN, profile_name="rev", clock=clock, **kwargs)


def run(world, show, settings=SETTINGS, dry_run=False, **fake):
    runner = FakeRunner(show, **fake)
    outcomes = merge.run_queue(world.root, settings, runner=runner, clock=clock, dry_run=dry_run)
    return outcomes, runner


def files(root, state):
    folder = merge.queue_dir(root) / state
    return sorted(p.name for p in folder.glob("*.json")) if folder.is_dir() else []


def saved(root, state, name="main--t_1--9.json"):
    return json.loads((merge.queue_dir(root) / state / name).read_text())


def everything_on_disk(root):
    return "".join(p.read_text() for p in merge.queue_dir(root).rglob("*") if p.is_file())


GH_MERGE = ["gh", "pr", "merge", URL, "--squash", "--match-head-commit", SHA]
GH_VIEW = ["gh", "pr", "view", URL, "--json", "state,mergeCommit,headRefName,headRefOid,baseRefName,isCrossRepository"]
GH_DIFF = ["gh", "pr", "diff", URL, "--patch"]
GITLEAKS = ["gitleaks", "stdin", "--no-banner", "--redact", "--exit-code", "2"]
GH_DELETE = ["gh", "api", "-X", "DELETE", "repos/acme/shop/git/refs/heads/feature/x"]


def notice(code):
    """The comment the queue posts on the card before it writes a failed/ file."""
    return ["hermes", "kanban", "--board", "main", "comment", "t_1", f"merge queue stopped: {code} \u2014 {merge.REASONS[code]}"]
COMMENT = ["hermes", "kanban", "--board", "main", "comment", "t_1", f"MERGE: {COMMIT} (feature/x -> main) {URL}"]
GH_DISABLE = ["gh", "pr", "merge", URL, "--disable-auto"]
SHOW = ["hermes", "kanban", "--board", "main", "show", "t_1", "--json"]
BRANCH = ["gh", "api", "repos/acme/shop/branches/main"]
RULES = ["gh", "api", "repos/acme/shop/rules/branches/main"]
CHECKS = ["gh", "api", "--paginate", "--slurp", f"repos/acme/shop/commits/{SHA}/check-runs?per_page=100"]
STATUS = ["gh", "api", f"repos/acme/shop/commits/{SHA}/status"]
CI_READS = [GH_VIEW, BRANCH, RULES, CHECKS, STATUS]  # the reads that now come between `show` and the scan


def test_merge_runs_the_exact_gh_commands_and_moves_file_to_done(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json())
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW, GH_DELETE, COMMENT]
    assert runner.stdin == [PATCH]
    assert (outcome.decision, outcome.action, outcome.detail) == ("merge", "merged", URL)
    assert files(world.root, "pending") == [] and files(world.root, "done") == ["main--t_1--9.json"]
    done = saved(world.root, "done")
    assert (done["merged_at"], done["merged_head_sha"], done["merge_commit"]) == ("2026-01-02T03:04:05Z", SHA, COMMIT)
    assert (done["branch_deleted"], done["commented"]) == (True, True)


@pytest.mark.parametrize("method", ["merge", "rebase"])
def test_method_setting_picks_the_gh_flag(world, method):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), method=method, required_checks=REQUIRED)
    _, runner = run(world, card_json(), settings)
    assert GH_MERGE[:4] + [f"--{method}"] + GH_MERGE[5:] in runner.calls


def test_card_without_pr_is_skipped_and_file_removed(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(pr=""))
    assert (outcome.decision, outcome.action, outcome.detail) == ("skip", "removed", "the card has no pull request")
    assert files(world.root, "pending") == [] and files(world.root, "done") == [] and files(world.root, "failed") == []
    assert len(runner.calls) == 1


LATER_HANDOFF = {"id": 12, "profile": "impl", "outcome": "review_requested",
                 "metadata": handoff("https://github.com/acme/shop/pull/8")}


@pytest.mark.parametrize(
    "show_kwargs, code, reason",
    [
        ({"reviewer": "impl"}, "not-reviewer", "the profile that completed the card does not have review as its one role"),
        ({"outcome": "changes_requested"}, "not-approved", "review_outcome is not `approved`"),
        ({"approved": ""}, "approved-sha-missing", "approved_head_sha is missing"),
        ({"approved": "abc123", "head": "abc123"}, "approved-sha-malformed",
         "approved_head_sha is not a 40-character hex string"),
        ({"approved": OTHER_SHA}, "sha-mismatch",
         f"approved_head_sha {OTHER_SHA} differs from the handed-off head_sha {SHA}"),
        ({"head": "abc123"}, "head-sha-malformed", "head_sha is not a 40-character hex string"),
        ({"pr": "https://github.com/acme/shop/issues/7"}, "bad-pr-url",
         "pr is not a https://github.com/<owner>/<repo>/pull/<number> URL"),
        ({"pr": "https://github.com/evil/shop/pull/7"}, "repo-not-allowed", "evil/shop is not in merge_repos"),
        ({"task": "t_2"}, "card-mismatch", "task.id differs from the queued task id"),
        ({"status": "ready"}, "not-done", "task.status is not `done`"),
        ({"status": "review"}, "not-done", "task.status is not `done`"),
        ({"review_run": 11}, "run-mismatch", "run_id differs from the id of the last completed run"),
        ({"evidence": False}, "no-worker-evidence", "the last completed run has no claimed and worker_bound events"),
        ({"extra_runs": [LATER_HANDOFF]}, "handoff-after-approval", "the implementer's handoff came after the approval"),
    ],
)
def test_reject_moves_file_to_failed_with_code_and_reason_and_runs_no_gh(world, show_kwargs, code, reason):
    queue(world.root)
    (outcome,), runner = run(world, card_json(**show_kwargs))
    assert (outcome.decision, outcome.action, outcome.detail) == ("reject", "rejected", reason)
    assert [call[0] for call in runner.calls] == ["hermes", "hermes"]
    assert runner.calls[1] == notice(code)
    assert files(world.root, "pending") == [] and files(world.root, "failed") == ["main--t_1--9.json"]
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == (code, reason)


CHAIN_INCOMPLETE = ("conveyor_chain does not show every reviewer of the chain the implementer's handoff requires "
                    "approving the handed-off head in order, the last one being the completing profile")


@pytest.mark.parametrize(
    "proof",
    [
        None,
        "qa,rev",
        {"chain": ["qa", "rev"], "head_sha": SHA, "approvals": ["rev"]},
        {"chain": ["qa", "rev"], "head_sha": SHA, "approvals": ["rev", "qa"]},
        {"chain": ["qa", "rev"], "head_sha": OTHER_SHA, "approvals": ["qa", "rev"]},
        {"chain": ["rev", "qa"], "head_sha": SHA, "approvals": ["rev", "qa"]},
        {"chain": [], "head_sha": SHA, "approvals": []},
    ],
    ids=["missing", "not-a-mapping", "partial", "out-of-order", "head-mismatch", "last-is-not-the-completer", "empty"],
)
def test_completion_without_the_full_ordered_chain_proof_is_rejected(world, proof):
    queue(world.root)
    (outcome,), runner = run(world, card_json(proof=proof))
    assert (outcome.decision, outcome.action, outcome.detail) == ("reject", "rejected", CHAIN_INCOMPLETE)
    assert saved(world.root, "failed")["code"] == "chain-incomplete"
    assert runner.calls == [SHOW, notice("chain-incomplete")]


def relay_run(profile="qa", reason=f"conveyor: approved by qa at {SHA}; the implementer hands the card to rev", run_id=8):
    """A reviewer's return of the card after an approval that is not the last, as Hermes stores it."""
    return {"id": run_id, "profile": profile, "outcome": "changes_requested", "summary": reason, "metadata": None}


def test_a_two_reviewer_chain_proof_at_the_handed_off_head_merges(world):
    world.add("qa", auto_load=REVIEW)
    queue(world.root)
    card = json.loads(card_json(required=("qa", "rev"), proof={
        "chain": ["qa", "rev"], "head_sha": SHA, "approvals": ["qa", "rev"]}, extra_runs=()))
    card["runs"].insert(1, relay_run())
    card["events"] += worker_events(8)
    (outcome,), runner = run(world, json.dumps(card))
    assert (outcome.decision, outcome.action) == ("merge", "merged")
    assert GH_MERGE in runner.calls


def chain_card(*runs, completer="sec", proof, completion=None, workers=()):
    """A done card: the given runs, then a completion by `completer` with `proof` and worker evidence.

    `workers` lists the other run ids that a dispatched worker executed."""
    approval = {"review_outcome": "approved", "approved_head_sha": SHA, "conveyor_chain": proof, **(completion or {})}
    events = [event for run_id in (*workers, REVIEW_RUN) for event in worker_events(run_id)]
    return json.dumps({"task": {"id": "t_1", "status": "done"}, "events": events, "runs": [
        *runs, {"id": REVIEW_RUN, "profile": completer, "outcome": "completed", "metadata": approval}]})


IMPL_HANDOFF = {"id": 5, "profile": "impl", "outcome": "review_requested", "metadata": handoff(chain=("qa", "sec"))}
QA_RELAY = f"conveyor: approved by qa at {SHA}; the implementer hands the card to sec"
FULL_PROOF = {"chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa", "sec"]}


@pytest.mark.parametrize("runs, workers", [
    ((), ()),
    ((relay_run(reason=QA_RELAY),), ()),
    ((relay_run(reason=f"conveyor: approved by qa at {OTHER_SHA}; the implementer hands the card to sec"),), (8,)),
    ((relay_run(reason="Looks fine to me"),), (8,)),
    ((relay_run(profile="lead", reason=QA_RELAY),), (8,)),
    (({**relay_run(reason=QA_RELAY), "outcome": "completed"},), (8,)),
], ids=["no-run", "no-worker-evidence", "other-head", "other-reason", "other-profile", "not-a-return"])
def test_a_chain_proof_without_a_relay_run_of_each_earlier_reviewer_is_rejected(world, runs, workers):
    world.add("qa", auto_load=REVIEW)
    world.add("sec", auto_load=REVIEW)
    world.add("lead", auto_load=REVIEW)
    queue(world.root)
    (outcome,), runner = run(world, chain_card(IMPL_HANDOFF, *runs, proof=FULL_PROOF, workers=workers))
    assert (outcome.action, outcome.detail) == ("rejected", CHAIN_INCOMPLETE)
    assert saved(world.root, "failed")["code"] == "chain-incomplete"
    assert runner.calls == [SHOW, notice("chain-incomplete")]


def test_a_chain_proof_with_the_relay_run_of_the_first_reviewer_merges(world):
    world.add("qa", auto_load=REVIEW)
    world.add("sec", auto_load=REVIEW)
    queue(world.root)
    card = chain_card(IMPL_HANDOFF, relay_run(reason=QA_RELAY), {**IMPL_HANDOFF, "id": 7}, proof=FULL_PROOF,
                      workers=(8,))
    (outcome,), runner = run(world, card)
    assert (outcome.action, outcome.detail) == ("merged", URL)
    assert merge_calls(runner) == [GH_MERGE]


def test_the_required_chain_does_not_depend_on_the_implementers_current_role(world):
    world.add("impl", auto_load=REVIEW)
    queue(world.root)
    (outcome,), runner = run(world, card_json())
    assert (outcome.action, outcome.detail) == ("merged", URL)


def test_a_qa_only_proof_on_a_card_that_requires_qa_and_sec_is_rejected(world):
    world.add("qa", auto_load=REVIEW)
    queue(world.root)
    card = chain_card(IMPL_HANDOFF, completer="qa", proof={"chain": ["qa"], "head_sha": SHA, "approvals": ["qa"]})
    (outcome,), runner = run(world, card)
    assert (outcome.action, outcome.detail) == ("rejected", CHAIN_INCOMPLETE)
    assert saved(world.root, "failed")["code"] == "chain-incomplete"
    assert runner.calls == [SHOW, notice("chain-incomplete")]


def test_a_handoff_by_a_profile_inside_the_chain_it_pins_does_not_replace_the_required_one(world):
    world.add("qa", auto_load=REVIEW)
    world.add("sec", auto_load=REVIEW)
    queue(world.root)
    takeover = {"id": 6, "profile": "sec", "outcome": "review_requested", "metadata": handoff(chain=("sec",))}
    card = chain_card(IMPL_HANDOFF, takeover, proof={"chain": ["sec"], "head_sha": SHA, "approvals": ["sec"]})
    (outcome,), _ = run(world, card)
    assert (outcome.action, outcome.detail) == ("rejected", CHAIN_INCOMPLETE)


def test_the_handoff_pr_and_head_are_merged_even_when_the_completion_carries_others(world):
    world.add("qa", auto_load=REVIEW)
    world.add("sec", auto_load=REVIEW)
    queue(world.root)
    card = chain_card(IMPL_HANDOFF, relay_run(reason=QA_RELAY), workers=(8,),
                      proof={"chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa", "sec"]},
                      completion={"pr": "https://github.com/acme/shop/pull/8", "head_sha": OTHER_SHA})
    (outcome,), runner = run(world, card)
    assert (outcome.action, outcome.detail) == ("merged", URL)
    assert merge_calls(runner) == [GH_MERGE]


def test_a_review_request_without_conveyor_required_is_not_a_handoff(world):
    queue(world.root)
    card = json.loads(card_json())
    card["runs"][0]["metadata"] = {"pr": URL, "head_sha": SHA}
    (outcome,), _ = run(world, json.dumps(card))
    assert (outcome.action, outcome.detail) == (
        "rejected", "no review request by a profile outside its own chain carries conveyor_required")
    assert saved(world.root, "failed")["code"] == "no-handoff"


def test_handoff_run_after_approval_with_same_pr_is_rejected(world):
    queue(world.root)
    card = json.loads(card_json())
    card["runs"].append({"id": 12, "profile": "impl", "outcome": "review_requested", "metadata": handoff()})
    (outcome,), _ = run(world, json.dumps(card))
    assert (outcome.action, outcome.detail) == ("rejected", "the implementer's handoff came after the approval")


def test_pr_and_head_sha_come_from_the_newest_handoff(world):
    queue(world.root)
    card = json.dumps({"task": {"id": "t_1", "status": "done"}, "events": worker_events(REVIEW_RUN), "runs": [
        {"id": 5, "profile": "impl", "outcome": "review_requested", "metadata": handoff()},
        {"id": 6, "profile": "impl", "outcome": "review_requested",
         "metadata": handoff("https://github.com/acme/shop/pull/8", OTHER_SHA)},
        {"id": REVIEW_RUN, "profile": "rev", "outcome": "completed",
         "metadata": {"review_outcome": "approved", "approved_head_sha": OTHER_SHA,
                      "conveyor_chain": {"chain": ["rev"], "head_sha": OTHER_SHA, "approvals": ["rev"]}}},
    ]})
    _, runner = run(world, card, before=(0, opened(OTHER_SHA)), reads={"checks": (0, green(OTHER_SHA))})
    assert ["gh", "pr", "merge", "https://github.com/acme/shop/pull/8", "--squash", "--match-head-commit", OTHER_SHA] in runner.calls


def test_approval_of_the_older_commit_does_not_merge_the_newer_handoff(world):
    queue(world.root)
    card = json.dumps({"task": {"id": "t_1", "status": "done"}, "events": worker_events(REVIEW_RUN), "runs": [
        {"id": 5, "profile": "impl", "outcome": "review_requested", "metadata": handoff()},
        {"id": 6, "profile": "impl", "outcome": "review_requested", "metadata": handoff(head=OTHER_SHA)},
        {"id": REVIEW_RUN, "profile": "rev", "outcome": "completed",
         "metadata": {"review_outcome": "approved", "approved_head_sha": SHA}},
    ]})
    (outcome,), runner = run(world, card)
    assert outcome.detail == f"approved_head_sha {SHA} differs from the handed-off head_sha {OTHER_SHA}"
    assert [call[0] for call in runner.calls] == ["hermes", "hermes"]


def test_entry_without_a_run_id_skips_only_the_run_id_check(world):
    merge.enqueue(world.root, board="main", task_id="t_1", clock=clock)
    (outcome,), _ = run(world, card_json(review_run=31))
    assert outcome.action == "merged"


def test_completion_from_the_cli_leaves_no_worker_events_and_is_rejected(world):
    queue(world.root)
    card = json.loads(card_json())
    card["events"] = [{"kind": "created", "run_id": None}, {"kind": "review_requested", "run_id": 7},
                      {"kind": "completed", "run_id": REVIEW_RUN}]
    (outcome,), runner = run(world, json.dumps(card))
    assert (outcome.action, outcome.detail) == (
        "rejected", "the last completed run has no claimed and worker_bound events")
    assert saved(world.root, "failed")["code"] == "no-worker-evidence"
    assert [call[0] for call in runner.calls] == ["hermes", "hermes"]


def test_claim_events_of_another_run_are_not_evidence(world):
    queue(world.root)
    card = json.loads(card_json())
    card["events"] = worker_events(7) + [{"kind": "completed", "run_id": REVIEW_RUN}]
    (outcome,), _ = run(world, json.dumps(card))
    assert saved(world.root, "failed")["code"] == "no-worker-evidence"


def test_empty_allow_list_rejects(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(), merge.MergeSettings(enabled=True))
    assert outcome.detail == "acme/shop is not in merge_repos"


SECRET_URL = "https://github.com/acme/shop/pull/7?token=SECRETVALUE"


@pytest.mark.parametrize("show_kwargs", [{"pr": SECRET_URL}, {"outcome": "SECRETVALUE"}, {"task": "SECRETVALUE"},
                                         {"head": "SECRETVALUE"}])
def test_reject_reason_and_file_never_hold_a_rejected_value(world, show_kwargs):
    queue(world.root)
    (outcome,), _ = run(world, card_json(**show_kwargs))
    assert outcome.action == "rejected"
    assert "SECRETVALUE" not in outcome.detail and "SECRETVALUE" not in everything_on_disk(world.root)


def test_failing_gh_keeps_entry_pending_with_a_code_and_the_exit_code_only(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(), gh=(1, "network down for private-marker-7"))
    assert (outcome.action, outcome.attempts, outcome.detail) == ("retry", 1, "gh-failed")
    assert outcome.stderr == "network down for private-marker-7"
    data = json.loads(pending(world.root).read_text())
    assert (data["attempts"], data["last_error"], data["last_exit_code"]) == (1, "gh-failed", 1)
    assert "private-marker-7" not in everything_on_disk(world.root)


def test_gh_timeout_retries_with_its_own_code(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(), gh=(124, "timed out: gh"))
    assert (outcome.action, outcome.detail) == ("retry", "gh-timeout")
    data = json.loads(pending(world.root).read_text())
    assert (data["last_error"], data["last_exit_code"]) == ("gh-timeout", 124)


def test_fifth_failure_moves_entry_to_failed_with_code_and_exit_code(world):
    queue(world.root)
    actions = [run(world, card_json(), gh=(1, f"boom {n}"))[0][0].action for n in range(5)]
    assert actions == ["retry", "retry", "retry", "retry", "failed"]
    assert files(world.root, "pending") == [] and files(world.root, "failed") == ["main--t_1--9.json"]
    failed = saved(world.root, "failed")
    assert (failed["attempts"], failed["code"], failed["reason"]) == (5, "gh-failed", "gh pr merge failed with exit code 1")
    assert "boom" not in everything_on_disk(world.root)


def test_max_attempts_setting_is_honoured(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), max_attempts=2, required_checks=REQUIRED)
    actions = [run(world, card_json(), settings, gh=(1, "x"))[0][0].action for _ in range(2)]
    assert actions == ["retry", "failed"]


def test_head_changed_at_github_is_a_reject_at_once_not_a_retry(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), gh=(1, "GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)"))
    assert (outcome.decision, outcome.action, outcome.detail) == ("reject", "rejected", "the pull request head changed after approval")
    assert files(world.root, "pending") == [] and saved(world.root, "failed")["code"] == "head-changed"
    assert saved(world.root, "failed")["attempts"] == 0
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, notice("head-changed")]


def test_a_pull_request_merged_at_another_head_is_a_head_changed_failure_with_no_cleanup(world):
    queue(world.root)
    view = json.dumps({**json.loads(MERGED), "headRefOid": OTHER_SHA})
    (outcome,), runner = run(world, card_json(), view=(0, view))
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW, notice("head-changed")]
    assert (outcome.decision, outcome.action, outcome.detail) == (
        "reject", "rejected", "the pull request head changed after approval")
    assert files(world.root, "done") == [] and files(world.root, "pending") == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("head-changed", "the pull request head changed after approval")


def test_a_pull_request_already_merged_at_the_approved_head_is_a_success(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), gh=(0, "! Pull request acme/shop#7 was already merged"))
    assert (outcome.action, outcome.detail) == ("merged", URL)
    assert saved(world.root, "done")["merged_head_sha"] == SHA
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW, GH_DELETE, COMMENT]


def test_not_merged_state_disables_auto_merge_and_fails_the_entry(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), view=(0, json.dumps({"state": "OPEN", "mergeCommit": None})),
                             disable=(1, "cannot disable"))
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW, GH_DISABLE, notice("not-merged")]
    assert (outcome.action, outcome.detail) == ("rejected", "not merged directly")
    assert files(world.root, "done") == [] and files(world.root, "pending") == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("not-merged", "not merged directly")


def test_view_failure_after_the_merge_call_fails_the_entry_and_does_not_retry_the_merge(world, capsys):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), view=(1, ""))
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW, notice("view-failed")]
    assert (outcome.action, outcome.stderr) == ("rejected", "view stderr")
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("view-failed", "gh pr view failed after the merge call")
    assert "view stderr" not in everything_on_disk(world.root)


def test_unreadable_view_output_fails_the_entry(world):
    queue(world.root)
    run(world, card_json(), view=(0, "not json"))
    assert saved(world.root, "failed")["code"] == "view-failed"


def test_show_failure_is_a_retry_with_a_code_and_stderr_goes_to_the_operator(world):
    queue(world.root)
    (outcome,), runner = run(world, "", show_code=1, show_err="boom with token ghp_" + "A" * 36)
    assert (outcome.action, outcome.attempts, outcome.detail) == ("retry", 1, "show-failed")
    assert outcome.stderr == "boom with token [redacted]"
    assert json.loads(pending(world.root).read_text())["last_error"] == "show-failed"
    assert "boom" not in everything_on_disk(world.root)
    assert [call[0] for call in runner.calls] == ["hermes"]


def test_unreadable_card_output_is_a_show_failed_retry(world):
    queue(world.root)
    (outcome,), _ = run(world, "not json")
    assert (outcome.action, outcome.attempts, outcome.detail) == ("retry", 1, "show-failed")


def test_card_json_after_log_lines_is_parsed(world):
    queue(world.root)
    (outcome,), _ = run(world, "warning: something\n" + card_json())
    assert outcome.action == "merged"


def test_unreadable_queue_file_fails_with_a_fixed_reason(world):
    path = pending(world.root)
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    (outcome,), _ = run(world, card_json())
    assert (outcome.action, outcome.detail) == ("rejected", "unreadable queue file")
    assert saved(world.root, "failed")["code"] == "unreadable-entry"


def test_dry_run_runs_no_gh_and_keeps_the_pending_file(world):
    queue(world.root)
    before = pending(world.root).read_text()
    (outcome,), runner = run(world, card_json(), dry_run=True)
    assert (outcome.decision, outcome.action) == ("merge", "dry-run")
    assert outcome.detail == f"gh pr merge {URL} --squash --match-head-commit {SHA}; ci: not checked (dry-run)"
    assert [call[0] for call in runner.calls] == ["hermes"]
    assert pending(world.root).read_text() == before
    assert files(world.root, "done") == []


def test_dry_run_leaves_rejects_and_skips_in_place(world):
    queue(world.root)
    (outcome,), _ = run(world, card_json(outcome="changes_requested"), dry_run=True)
    assert outcome.action == "dry-run" and outcome.decision == "reject"
    assert files(world.root, "pending") == ["main--t_1--9.json"] and files(world.root, "failed") == []


def test_enqueue_writes_one_file_named_with_the_run_id(world):
    path = queue(world.root)
    assert path == pending(world.root) and path.name == "main--t_1--9.json"
    assert json.loads(path.read_text()) == {
        "attempts": 0, "board": "main", "enqueued_at": "2026-01-02T03:04:05Z",
        "profile_name": "rev", "run_id": 9, "task_id": "t_1",
    }


def test_enqueue_without_a_run_id_has_the_short_name(world):
    path = merge.enqueue(world.root, board="main", task_id="t_1", clock=clock)
    assert path.name == "main--t_1.json"


def test_two_completions_of_one_task_get_two_entries(world):
    queue(world.root)
    second = merge.enqueue(world.root, board="main", task_id="t_1", run_id=12, clock=clock)
    assert second.name == "main--t_1--12.json"
    assert files(world.root, "pending") == ["main--t_1--12.json", "main--t_1--9.json"]


def test_enqueue_twice_leaves_one_pending_file_and_keeps_attempts(world):
    queue(world.root)
    run(world, card_json(), gh=(1, "x"))
    assert queue(world.root) is None
    assert files(world.root, "pending") == ["main--t_1--9.json"]
    assert json.loads(pending(world.root).read_text())["attempts"] == 1


@pytest.mark.parametrize("state", ["done", "failed"])
def test_enqueue_never_requeues_a_completion_that_already_finished(world, state):
    queue(world.root)
    (merge.queue_dir(world.root) / state).mkdir()
    pending(world.root).rename(merge.queue_dir(world.root) / state / "main--t_1--9.json")
    assert queue(world.root) is None
    assert files(world.root, "pending") == []


@pytest.mark.parametrize("task", ["../evil", "a/b", ""])
def test_enqueue_refuses_names_that_could_leave_the_queue(world, task):
    assert merge.enqueue(world.root, board="main", task_id=task, clock=clock) is None
    assert not merge.queue_dir(world.root).exists()


def test_enqueue_refuses_a_run_id_that_could_leave_the_queue(world):
    assert merge.enqueue(world.root, board="main", task_id="t_1", run_id="../x", clock=clock) is None
    assert not merge.queue_dir(world.root).exists()


def hold_lock(root):
    folder = merge.queue_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    handle = open(folder / ".lock", "a")
    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return handle


def test_second_runner_prints_in_progress_exits_0_and_touches_nothing(world, capsys):
    queue(world.root)
    before = pending(world.root).read_text()
    holder = hold_lock(world.root)
    try:
        runner = FakeRunner(card_json())
        code = merge.handle(parse("merge", "dry-run"), SETTINGS, root=world.root, runner=runner, clock=clock)
    finally:
        holder.close()
    assert code == 0
    assert capsys.readouterr().out == "Another merge run is in progress. Nothing was read or changed.\n"
    assert runner.calls == [] and pending(world.root).read_text() == before
    assert files(world.root, "done") == [] and files(world.root, "failed") == []


def test_run_queue_raises_busy_when_the_lock_is_held(world):
    holder = hold_lock(world.root)
    try:
        with pytest.raises(merge.Busy):
            merge.run_queue(world.root, SETTINGS, runner=FakeRunner(""), clock=clock)
    finally:
        holder.close()


def test_the_lock_is_held_while_an_entry_is_processed_and_released_after(world):
    queue(world.root)
    seen = []

    def probe(argv):
        if argv[0] == "gh" and argv[2] == "merge" and "--match-head-commit" in argv:
            other = open(merge.queue_dir(world.root) / ".lock", "a")
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append("free")
            except OSError:
                seen.append("held")
            finally:
                other.close()

    run(world, card_json(), on_call=probe)
    assert seen == ["held"]
    hold_lock(world.root).close()


def test_disabled_merging_prints_and_touches_nothing_with_a_nonempty_queue(world, capsys):
    queue(world.root)
    before = pending(world.root).read_text()
    runner = FakeRunner(card_json())
    disabled = merge.MergeSettings(enabled=False, repos=("acme/shop",))
    code = merge.handle(parse("merge", "dry-run"), disabled, root=world.root, runner=runner, clock=clock)
    assert code == 0
    assert capsys.readouterr().out == "Merging is disabled: set merge_enabled to true to turn it on. Nothing was read or changed.\n"
    assert runner.calls == []
    assert files(world.root, "pending") == ["main--t_1--9.json"] and pending(world.root).read_text() == before
    assert not (merge.queue_dir(world.root) / ".lock").exists()


def test_run_queue_with_merging_disabled_returns_nothing(world):
    queue(world.root)
    runner = FakeRunner(card_json())
    assert merge.run_queue(world.root, merge.MergeSettings(), runner=runner, clock=clock) == []
    assert runner.calls == []


class Ctx:
    def __init__(self, config):
        self.config, self.hooks = config, {}
        self.profile_name = "impl"

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_skill(self, name, path):
        pass

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def session_source(self):
        return "kanban"

    def dispatch_tool(self, name, args):
        return "{}"


def completed(ctx, **extra):
    ctx.hooks["kanban_task_completed"](
        task_id="t_1", profile_name="rev", board="main", assignee="rev", run_id=9, summary="done", **extra)


def test_register_installs_the_completed_hook(monkeypatch, world):
    monkeypatch.setenv("HERMES_HOME", str(world.root))
    ctx = Ctx({"merge_enabled": True})
    conveyor.register(ctx)
    assert "kanban_task_completed" in ctx.hooks


def test_hook_with_merge_enabled_false_writes_nothing(monkeypatch, world):
    monkeypatch.setenv("HERMES_HOME", str(world.root))
    ctx = Ctx({})
    conveyor.register(ctx)
    completed(ctx)
    assert not merge.queue_dir(world.root).exists()


def test_hook_twice_leaves_one_pending_file_under_the_hermes_root(monkeypatch, world):
    profile_home = world.root / "profiles" / "rev"
    monkeypatch.setenv("HERMES_HOME", str(profile_home))
    ctx = Ctx({"merge_enabled": True})
    conveyor.register(ctx)
    completed(ctx)
    completed(ctx)
    assert files(world.root, "pending") == ["main--t_1--9.json"]
    assert json.loads(pending(world.root).read_text())["profile_name"] == "rev"


def test_settings_parse_once_from_config():
    config = {"plugins": {"entries": {"conveyor": {"settings": {
        "merge_enabled": True, "merge_repos": ["acme/shop", " ", 3], "merge_method": "Rebase", "merge_max_attempts": 3,
        "merge_secret_scan": False, "merge_delete_branch": "false"}}}}}
    assert merge.settings_from_config(config) == merge.MergeSettings(
        enabled=True, repos=("acme/shop",), method="rebase", max_attempts=3, secret_scan=False, delete_branch=False)
    assert merge.settings_from_config({}) == merge.MergeSettings(False, (), "squash", 5, True, True)
    garbage = {"plugins": {"entries": {"conveyor": {"settings": {"merge_secret_scan": [], "merge_delete_branch": 7}}}}}
    assert merge.settings_from_config(garbage) == merge.MergeSettings(False, (), "squash", 5, True, True)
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


def test_parser_accepts_dry_run_and_status_and_no_run():
    args = parse("merge", "dry-run", "--json")
    assert (args.conveyor_command, args.merge_command, args.json) == ("merge", "dry-run", True)
    args = parse("merge", "status")
    assert (args.merge_command, args.json) == ("status", False)
    with pytest.raises(SystemExit):
        parse("merge", "ru" + "n")


def test_handle_dry_run_exits_0_when_nothing_failed(world, capsys):
    queue(world.root)
    code = merge.handle(parse("merge", "dry-run"), SETTINGS, root=world.root, runner=FakeRunner(card_json()), clock=clock)
    assert code == 0
    assert capsys.readouterr().out == f"dry-run  main/t_1 merge: {' '.join(GH_MERGE)}; ci: not checked (dry-run)\n"
    assert files(world.root, "pending") == ["main--t_1--9.json"]


def test_handle_dry_run_prints_nothing_when_queue_is_empty(world, capsys):
    assert merge.handle(parse("merge", "dry-run"), SETTINGS, root=world.root, runner=FakeRunner(""), clock=clock) == 0
    assert capsys.readouterr().out == ""


def test_handle_dry_run_json_on_an_empty_queue_still_prints_an_empty_list(world, capsys):
    merge.handle(parse("merge", "dry-run", "--json"), SETTINGS, root=world.root, runner=FakeRunner(""), clock=clock)
    assert capsys.readouterr().out == "[]\n"


def test_handle_dry_run_prints_nothing_for_a_dry_run_of_an_empty_queue(world, capsys):
    merge.handle(parse("merge", "dry-run"), SETTINGS, root=world.root, runner=FakeRunner(""), clock=clock)
    assert capsys.readouterr().out == ""


def test_handle_dry_run_json_output(world, capsys):
    queue(world.root)
    merge.handle(parse("merge", "dry-run", "--json"), SETTINGS, root=world.root, runner=FakeRunner(card_json()), clock=clock)
    assert json.loads(capsys.readouterr().out) == [
        {"board": "main", "task_id": "t_1", "decision": "merge", "action": "dry-run", "detail": " ".join(GH_MERGE) + "; ci: not checked (dry-run)",
         "attempts": 0}]


def test_status_lists_counts_and_entries(world, capsys):
    queue(world.root)
    run(world, card_json(), gh=(1, "x"))
    merge.enqueue(world.root, board="main", task_id="t_2", clock=clock)
    code = merge.handle(parse("merge", "status", "--json"), SETTINGS, root=world.root)
    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["counts"] == {"pending": 2, "done": 0, "failed": 0}
    assert [(e["file"], e["attempts"]) for e in report["pending"]] == [("main--t_1--9.json", 1), ("main--t_2.json", 0)]


def test_status_text(world, capsys):
    queue(world.root)
    merge.handle(parse("merge", "status"), SETTINGS, root=world.root)
    assert capsys.readouterr().out == "pending: 1\n  main--t_1--9.json attempts=0\ndone: 0\nfailed: 0\n"


def test_handle_without_subcommand_prints_usage(capsys):
    args = parse("merge")
    assert merge.handle(args, SETTINGS) == 2
    assert capsys.readouterr().out.startswith("Usage: hermes conveyor merge")


def merge_calls(runner):
    return [call for call in runner.calls if call[:3] == ["gh", "pr", "merge"]]


def test_a_clean_scan_lets_the_merge_run_with_the_patch_on_stdin_only(world):
    queue(world.root)
    patch = "diff --git a/f b/f\n+value\n"
    (outcome,), runner = run(world, card_json(), diff=(0, patch, ""))
    assert outcome.action == "merged"
    assert runner.calls[6:8] == [GH_DIFF, GITLEAKS]
    assert runner.stdin == [patch]
    assert patch not in everything_on_disk(world.root)


def test_a_leak_rejects_at_once_runs_no_merge_and_keeps_the_leak_off_disk(world):
    queue(world.root)
    redacted = "WRN leaks found: 1"
    (outcome,), runner = run(world, card_json(), diff=(0, "+key AKIASECRETVALUE0000\n", ""),
                             leaks=(2, "", redacted + " ghp_" + "A" * 36))
    assert (outcome.decision, outcome.action, outcome.detail) == (
        "reject", "rejected", "the secret scan found a secret in the pull request diff")
    assert outcome.stderr == redacted + " [redacted]"
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, notice("secret-found")]
    assert files(world.root, "pending") == [] and files(world.root, "done") == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["attempts"]) == ("secret-found", 0)
    disk = everything_on_disk(world.root)
    assert "AKIASECRETVALUE0000" not in disk and "leaks found" not in disk


def test_a_gitleaks_error_is_a_retry_not_a_leak(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), leaks=(1, "", "fatal: bad config"))
    assert (outcome.action, outcome.detail, outcome.attempts, outcome.stderr) == ("retry", "scan-failed", 1, "fatal: bad config")
    assert merge_calls(runner) == []
    data = json.loads(pending(world.root).read_text())
    assert (data["last_error"], data["last_exit_code"]) == ("scan-failed", 1)
    assert "fatal" not in everything_on_disk(world.root)


def test_a_missing_gitleaks_binary_is_a_retry_with_exit_code_127(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), leaks=(127, "", "command not found: gitleaks"))
    assert (outcome.action, outcome.detail) == ("retry", "scan-failed")
    assert json.loads(pending(world.root).read_text())["last_exit_code"] == 127
    assert merge_calls(runner) == []


def test_a_failing_gh_pr_diff_is_a_retry_and_gitleaks_never_runs(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), diff=(1, "", "HTTP 502"))
    assert (outcome.action, outcome.detail, outcome.stderr) == ("retry", "scan-failed", "HTTP 502")
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF]


def test_scan_failures_end_in_failed_with_the_scan_code_after_max_attempts(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), max_attempts=2, required_checks=REQUIRED)
    actions = [run(world, card_json(), settings, leaks=(1, "", "x"))[0][0].action for _ in range(2)]
    assert actions == ["retry", "failed"]
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("scan-failed", "the secret scan could not run with exit code 1")


def test_scan_off_runs_no_diff_and_no_gitleaks(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), secret_scan=False, required_checks=REQUIRED)
    (outcome,), runner = run(world, card_json(), settings, leaks=(2, "", "leak"))
    assert outcome.action == "merged"
    assert runner.calls == [SHOW, *CI_READS, GH_MERGE, GH_VIEW, GH_DELETE, COMMENT]


def test_dry_run_runs_no_scan(world):
    queue(world.root)
    _, runner = run(world, card_json(), dry_run=True)
    assert runner.calls == [SHOW]


def test_branch_delete_off_runs_no_delete_and_records_false(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), delete_branch=False, required_checks=REQUIRED)
    (outcome,), runner = run(world, card_json(), settings)
    assert runner.calls == [SHOW, *CI_READS, GH_DIFF, GITLEAKS, GH_MERGE, GH_VIEW, COMMENT]
    assert (outcome.action, saved(world.root, "done")["branch_deleted"]) == ("merged", False)


def test_a_failed_branch_delete_keeps_the_entry_done_with_branch_deleted_false(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), api=(1, "HTTP 422"))
    assert (outcome.action, outcome.attempts) == ("merged", 0)
    assert runner.calls[-2:] == [GH_DELETE, COMMENT]
    done = saved(world.root, "done")
    assert (done["branch_deleted"], done["commented"]) == (False, True)
    assert "422" not in everything_on_disk(world.root)


@pytest.mark.parametrize("view", [
    {"headRefName": "feature/x", "baseRefName": "main", "isCrossRepository": True},
    {"headRefName": "feature/x", "baseRefName": "main"},
    {"headRefName": "main", "baseRefName": "main", "isCrossRepository": False},
    {"headRefName": "a/../b", "baseRefName": "main", "isCrossRepository": False},
    {"headRefName": "", "baseRefName": "main", "isCrossRepository": False},
])
def test_the_branch_is_not_deleted_for_a_fork_an_unknown_origin_or_the_base_branch(world, view):
    queue(world.root)
    body = json.dumps({"state": "MERGED", "mergeCommit": {"oid": COMMIT}, "headRefOid": SHA, **view})
    (outcome,), runner = run(world, card_json(), view=(0, body))
    assert outcome.action == "merged"
    assert [call for call in runner.calls if call[:2] == ["gh", "api"] and "-X" in call] == []
    assert saved(world.root, "done")["branch_deleted"] is False


def test_a_branch_name_is_percent_encoded_in_the_delete_path(world):
    queue(world.root)
    body = json.dumps({"state": "MERGED", "mergeCommit": {"oid": COMMIT}, "headRefName": "fix/a#1 b", "headRefOid": SHA,
                       "baseRefName": "main", "isCrossRepository": False})
    _, runner = run(world, card_json(), view=(0, body))
    assert ["gh", "api", "-X", "DELETE", "repos/acme/shop/git/refs/heads/fix/a%231%20b"] in runner.calls


def test_a_failed_comment_keeps_the_entry_done_with_commented_false(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), comment=(1, "no such task"))
    assert outcome.action == "merged"
    assert runner.calls[-1] == COMMENT
    done = saved(world.root, "done")
    assert (done["commented"], done["branch_deleted"]) == (False, True)
    assert "no such task" not in everything_on_disk(world.root)


def test_no_comment_when_the_view_has_no_merge_commit(world):
    queue(world.root)
    body = json.dumps({"state": "MERGED", "mergeCommit": None, "headRefName": "feature/x", "headRefOid": SHA,
                       "baseRefName": "main", "isCrossRepository": False})
    (outcome,), runner = run(world, card_json(), view=(0, body))
    assert outcome.action == "merged"
    assert runner.calls[-1] == GH_DELETE
    assert saved(world.root, "done")["commented"] is False


def test_the_comment_goes_to_the_board_and_task_of_the_entry(world):
    merge.enqueue(world.root, board="ops", task_id="t_9", run_id=4, clock=clock)
    card = json.loads(card_json(task="t_9", review_run=4))
    runner = FakeRunner(json.dumps(card))
    merge.run_queue(world.root, SETTINGS, runner=runner, clock=clock)
    assert runner.calls[-1] == ["hermes", "kanban", "--board", "ops", "comment", "t_9",
                                f"MERGE: {COMMIT} (feature/x -> main) {URL}"]


def test_a_not_merged_pull_request_gets_no_delete_and_no_comment(world):
    queue(world.root)
    _, runner = run(world, card_json(), view=(0, json.dumps({"state": "OPEN", "mergeCommit": None})))
    assert runner.calls[-2:] == [GH_DISABLE, notice("not-merged")]
    assert [call for call in runner.calls if call[:2] == ["gh", "api"] and "-X" in call or "comment" in call] == [
        notice("not-merged")]


def test_run_command_passes_stdin_to_the_process():
    assert merge.run_command(["cat"], stdin="patch text") == merge.CommandResult(0, "patch text", "")


def test_run_command_reports_a_missing_binary_as_exit_127():
    result = merge.run_command(["conveyor-no-such-binary-xyz"])
    assert (result.returncode, result.stderr) == (127, "command not found: conveyor-no-such-binary-xyz")


def sync_card(workspace="/work/shop/.worktrees/t_1"):
    data = json.loads(card_json())
    data["task"]["workspace_path"] = workspace
    return json.dumps(data)


class SyncProbe:
    def __init__(self, result):
        self.result, self.calls, self.roots, self.runs = result, [], [], []

    def __call__(self, workspace, repo, base, *, root, run=None):
        self.calls.append((workspace, repo, base))
        self.roots.append(root)
        self.runs.append(run)
        return self.result


def comments(runner):
    return [call for call in runner.calls if call[0] == "hermes" and call[4] == "comment"]


def test_a_merge_updates_the_local_checkout_of_the_cards_workspace(world, monkeypatch):
    probe = SyncProbe(merge.checkout.Sync("updated", "conveyor moved the local main to x."))
    monkeypatch.setattr(merge.checkout, "sync", probe)
    queue(world.root)
    (outcome,), runner = run(world, sync_card())
    assert outcome.action == "merged"
    assert probe.calls == [("/work/shop/.worktrees/t_1", "acme/shop", "main")]
    assert probe.roots == [world.root]
    assert probe.runs == [None], "the queue's runner is not handed to the sync: it uses safegit.run"
    assert comments(runner) == [COMMENT]
    assert saved(world.root, "done")["local_checkout"] == "updated"


def test_a_checkout_that_could_not_move_gets_one_comment_on_the_card_and_the_merge_stays_done(world, monkeypatch):
    monkeypatch.setattr(merge.checkout, "sync", SyncProbe(merge.checkout.Sync("dirty", "the main checkout is dirty")))
    queue(world.root)
    (outcome,), runner = run(world, sync_card())
    assert outcome.action == "merged" and files(world.root, "done") == ["main--t_1--9.json"]
    assert comments(runner) == [COMMENT, ["hermes", "kanban", "--board", "main", "comment", "t_1", "the main checkout is dirty"]]
    assert saved(world.root, "done")["local_checkout"] == "dirty"


def test_a_sync_that_raises_never_changes_the_merge(world, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(merge.checkout, "sync", broken)
    queue(world.root)
    (outcome,), _ = run(world, sync_card())
    assert outcome.action == "merged"
    assert saved(world.root, "done")["local_checkout"] == "error"


def test_a_card_with_no_workspace_path_is_not_synced(world, monkeypatch):
    probe = SyncProbe(merge.checkout.Sync("updated"))
    monkeypatch.setattr(merge.checkout, "sync", probe)
    queue(world.root)
    run(world, card_json())
    assert probe.calls == []


def test_a_dry_run_and_a_failed_merge_sync_nothing(world, monkeypatch):
    probe = SyncProbe(merge.checkout.Sync("updated"))
    monkeypatch.setattr(merge.checkout, "sync", probe)
    queue(world.root)
    run(world, sync_card(), dry_run=True)
    run(world, sync_card(), gh=(1, "boom"))
    assert probe.calls == []


def test_a_github_failure_is_retried_by_the_next_pass_and_the_card_merges_in_two(world):
    queue(world.root)
    runner = FakeRunner(card_json(), gh=(1, "HTTP 502"))
    first = merge.run_queue(world.root, SETTINGS, runner=runner, clock=clock)
    assert [o.action for o in first] == ["retry"] and files(world.root, "pending") == ["main--t_1--9.json"]
    runner.gh = (0, "")
    second = merge.run_queue(world.root, SETTINGS, runner=runner, clock=clock)
    assert [o.action for o in second] == ["merged"] and files(world.root, "done") == ["main--t_1--9.json"]


# --- CI gate: cases the acceptance file leaves out ----------------------------------------------------------------


def protection(*checks):
    return json.dumps({"name": "main", "protected": True, "protection": {"required_status_checks": {
        "enforcement_level": "everyone", "checks": [{"context": c, "app_id": a} for c, a in checks]}}})


def test_a_name_that_is_also_pinned_to_any_source_is_not_enforced(world):
    queue(world.root)
    both = protection(("test", ACTIONS), ("test", None), ("validate", ACTIONS))
    (outcome,), runner = run(world, card_json(), reads={"branch": (0, both)})
    assert (outcome.action, saved(world.root, "failed")["code"]) == ("rejected", "ci-not-enforced")
    assert merge_calls(runner) == [] and CHECKS not in runner.calls


def test_a_required_run_with_no_usable_id_is_a_ci_query_failed_retry(world):
    queue(world.root)
    broken = json.dumps([{"total_count": 1, "check_runs": [
        {"id": "x", "name": "test", "head_sha": SHA, "status": "completed", "conclusion": "success",
         "app": {"id": ACTIONS}, "check_suite": {"id": 1}}]}])
    (outcome,), runner = run(world, card_json(), reads={"checks": (0, broken)})
    assert (outcome.action, outcome.detail, outcome.attempts) == ("retry", "ci-query-failed", 1)
    assert merge_calls(runner) == []


def test_a_ci_read_that_keeps_failing_ends_in_failed_with_the_fixed_reason_and_no_github_text(world):
    queue(world.root)
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED, max_attempts=2)
    actions = [run(world, card_json(), settings, reads={"status": (1, "")})[0][0].action for _ in range(2)]
    assert actions == ["retry", "failed"]
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == (
        "ci-query-failed", "a GitHub read of the pull request, the protection or the checks failed with exit code 1")
    assert "api read stderr" not in everything_on_disk(world.root)


def waiting(world, since, at, minutes=60):
    path = pending(world.root)
    data = json.loads(path.read_text())
    data["ci_waiting_since"] = since
    path.write_text(json.dumps(data))
    settings = merge.MergeSettings(enabled=True, repos=("acme/shop",), required_checks=REQUIRED, ci_wait_minutes=minutes)
    runner = FakeRunner(card_json(), reads={"checks": (0, json.dumps([{"total_count": 0, "check_runs": []}]))})
    (outcome,) = merge.run_queue(world.root, settings, runner=runner, clock=lambda: at)
    return outcome, runner


def test_the_wait_ends_exactly_when_the_minutes_have_passed(world):
    queue(world.root)
    since = "2026-01-02T03:04:05Z"
    just_before, _ = waiting(world, since, NOW.replace(minute=4) + merge.timedelta(minutes=59, seconds=59))
    assert just_before.action == "waiting"
    exactly, runner = waiting(world, since, NOW + merge.timedelta(minutes=60))
    assert (exactly.action, saved(world.root, "failed")["code"]) == ("rejected", "ci-timeout")
    assert merge_calls(runner) == []


def test_an_unreadable_waiting_time_starts_the_wait_again_instead_of_failing(world):
    queue(world.root)
    outcome, _ = waiting(world, "not a time", NOW)
    assert outcome.action == "waiting"
    assert json.loads(pending(world.root).read_text())["ci_waiting_since"] == "2026-01-02T03:04:05Z"


@pytest.mark.parametrize("state, expected", [("success", "merged"), ("something-new", "waiting")])
def test_a_commit_status_only_blocks_the_merge_when_it_is_not_success(world, state, expected):
    queue(world.root)
    body = json.dumps({"state": "pending", "statuses": [{"context": "test", "state": state}]})
    (outcome,), _ = run(world, card_json(), reads={"status": (0, body)})
    assert outcome.action == expected


def test_a_pull_request_found_merged_is_marked_reconciled_and_runs_no_merge(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), before=(0, MERGED))
    assert (outcome.action, saved(world.root, "done")["reconciled"]) == ("merged", True)
    assert runner.calls == [SHOW, GH_VIEW, GH_DELETE, COMMENT]
    queue_again = saved(world.root, "done")
    assert "reconciled" not in json.loads(MERGED) and queue_again["merged_head_sha"] == SHA


def test_a_pull_request_in_an_unknown_state_is_a_ci_query_failed_retry(world):
    queue(world.root)
    (outcome,), runner = run(world, card_json(), before=(0, json.dumps({**json.loads(OPEN), "state": "WEIRD"})))
    assert (outcome.action, outcome.detail) == ("retry", "ci-query-failed")
    assert merge_calls(runner) == [] and BRANCH not in runner.calls


def test_the_repo_is_looked_up_in_lower_case_for_the_checks_but_read_as_the_url_spells_it(world):
    url = "https://github.com/Acme/Shop/pull/7"
    queue(world.root)
    card = json.loads(card_json())
    card["runs"][0]["metadata"]["pr"] = url
    (outcome,), runner = run(world, json.dumps(card), merge.MergeSettings(
        enabled=True, repos=("acme/shop",), required_checks=REQUIRED))
    assert outcome.action == "merged"
    assert ["gh", "api", "repos/Acme/Shop/branches/main"] in runner.calls


@pytest.mark.parametrize("repo, sha, names", [("../x", SHA, ("test",)), ("acme/shop", "abc", ("test",)),
                                              ("acme/shop", SHA, ()), ("acme/shop", SHA, ("",))])
def test_ci_probe_refuses_input_that_is_not_a_repo_a_sha_and_names(repo, sha, names):
    runner = FakeRunner("")
    with pytest.raises(ValueError):
        merge.ci_probe(repo, sha, names, runner=runner)
    assert runner.calls == []


def test_ci_probe_reports_a_failed_read_per_part_and_still_makes_all_four_reads():
    runner = FakeRunner("", reads={"branch": (1, ""), "checks": (0, "not json")})
    assert merge.ci_probe("acme/shop", SHA, ("test", "validate"), runner=runner) == {
        "policy": "ci-query-failed", "ci": "ci-query-failed"}
    assert runner.calls == [BRANCH, RULES, CHECKS, STATUS]
