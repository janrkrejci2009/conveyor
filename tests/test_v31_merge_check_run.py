"""Acceptance tests for Guardas v31 9/11: every check the CI verdict accepts has to be a job of a pull_request run.

Written by the Architect before the code. The implementer must not change this file.

The piece is `merge_check_run` of the `v31` setting. With it on, a pull request of a repository listed in
`merge_unprotected_repos` (same repository, not a fork) is refused by the merge queue when a check that the CI verdict
accepts was not made by the workflow of the base: a check created by hand through the Checks API, or inside the suite of
a run that is not the honest one.

Decisions the card body repeats (the tests rely on them):
  * The reads come after the CI verdict says `pass` (a red or pending verdict is today's `ci-failed` / `ci-pending`, and
    reads no run), and before the secret scan and the merge. Two GitHub reads, both `gh api --paginate --slurp` and
    both answered as a list of pages:
      `repos/<owner>/<repo>/actions/runs?head_sha=<approved head>&per_page=100`   -> pages with `workflow_runs`
      `repos/<owner>/<repo>/actions/runs/<run id>/jobs?per_page=100`              -> pages with `jobs`
    The commit message and the workflow files come from the queue's mirror (`safegit`, as the guard of 7/11), never
    from GitHub and never through the queue's runner. The tip of main comes from `merge._github_main`.
  * An ACCEPTED run is a run of the list with `event == "pull_request"`, `head_sha` equal to the approved head,
    `status == "completed"`, `conclusion == "success"` and a valid `path`. A valid `path` exists at the tip of main with
    the same blob as at the head. A pull_request run of the head, with a successful conclusion, whose `path` is not
    valid is `workflow-diferente`. Runs of other events (push, schedule...) and of another head_sha are ignored.
  * The refusal `check-sem-run-do-workflow` happens when there is no accepted run, or when, for some name of
    `merge_required_checks`, no check that the verdict accepted for that name has an `id` equal to the `id` of a job of
    an accepted run. (A push run beside an honest pull_request run is no problem: the name only needs one such check.)
  * A run whose jobs read answers 404 is the refusal `check-sem-run-do-workflow` (no retry). A 5xx, a 429 and a timeout
    (exit code 124) of either read are the retry `ci-query-failed` with `merge_max_attempts`. An answer that is not JSON,
    is cut short, is not a list of pages, has a page without `workflow_runs` / `jobs`, an entry that is not an object,
    an accepted run without an integer `id` or a job without an integer `id` is `leitura-falhou` (terminal).
  * A failed fetch of the mirror is the retry `mirror-failed`, a failed read of main is `main-read-failed` (as today).
  * The message of the approved head commit (only that commit) with `[skip ci]`, `[ci skip]`, `[no ci]`,
    `[skip actions]`, `[actions skip]` or `skip-checks: true` (case does not matter) is refused with the code
    `commit-pula-ci`.
  * Shadow: nothing is refused and nothing is retried; a line (peca `merge_check_run`, card, code, sha) for each refusal
    that would have happened, and the line `leitura-falhou` when a read fails (also a failed mirror or main read).
"""

import json
import re
import sys
import urllib.parse
from pathlib import Path

import pytest

from conveyor import merge, safegit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (ACTIONS, F, MAIN_READ, REVIEW_RUN, Fake, Repo, card_json, git, is_fetch,  # noqa: E402,F401
                             saved, sha_read, world)

PIECE = "merge_check_run"
WF = ".github/workflows/verify.yml"
OTHER_WF = ".github/workflows/other.yml"
WF_V1 = "name: verify\n"
OTHER = "b" * 40
NO_RUN, SKIP = "check-sem-run-do-workflow", "commit-pula-ci"
CODES = (NO_RUN, "workflow-diferente", SKIP, "leitura-falhou")
RUNS_PATH = re.compile(r"repos/o/r/actions/runs(\?.*)?")
JOBS_PATH = re.compile(r"repos/o/r/actions/runs/(\d+)/jobs(\?.*)?")
NOT_FOUND = merge.CommandResult(1, "", "gh: Not Found (HTTP 404)")
RETRYABLE = [merge.CommandResult(1, "", "HTTP 502"), merge.CommandResult(1, "", "HTTP 429"),
             merge.CommandResult(124, "", "timed out")]
MARKERS = ["[skip ci]", "[ci skip]", "[no ci]", "[skip actions]", "[actions skip]", "skip-checks: true"]


def settings(mode="on", unprotected=("o/r",), attempts=merge.DEFAULT_MAX_ATTEMPTS):
    return merge.MergeSettings(enabled=True, repos=("o/r",), required_checks={"o/r": ("test",)},
                               unprotected_repos=tuple(unprotected), max_attempts=attempts,
                               v31={PIECE: mode} if mode else None)


def check(id, *, head=None, suite=100, status="completed", conclusion="success"):
    return {"id": id, "name": "test", "head_sha": head, "status": status, "conclusion": conclusion,
            "app": {"id": ACTIONS}, "check_suite": {"id": suite}}


def run(id, head, *, event="pull_request", path=WF, status="completed", conclusion="success"):
    return {"id": id, "name": "verify", "event": event, "head_sha": head, "path": path, "status": status,
            "conclusion": conclusion}


def job(id, run_id, name="test"):
    return {"id": id, "run_id": run_id, "name": name, "status": "completed", "conclusion": "success",
            "check_run_url": f"https://api.github.com/repos/o/r/check-runs/{id}"}


def pages(key, items):
    """`gh api --paginate --slurp` output: a list of pages."""
    return json.dumps([{"total_count": len(items), key: list(items)}])


class CFake(Fake):
    """The fake of tests/test_merge_main.py, with the runs and the jobs of GitHub Actions and a few switches.

    `checks`, `runs` and `jobs` (run id -> list of jobs) are what GitHub answers; a `CommandResult` in place of any of
    them is the answer as it is. `runs_raw` and `jobs_raw` give the text of the answer of the read. `always_open` keeps the
    pull request open between passes and `cross` makes it a pull request of a fork.
    """

    def __init__(self, card, head, bare, main_read, *, checks=None, runs=None, jobs=None, runs_raw=None, jobs_raw=None,
                 always_open=False, cross=False):
        super().__init__(card, head, bare, main_read)
        self.checks = [check(1, head=head)] if checks is None else checks
        self.runs = [run(11, head)] if runs is None else runs
        self.jobs = {11: [job(1, 11)]} if jobs is None else jobs
        self.runs_raw, self.jobs_raw = runs_raw, jobs_raw
        self.always_open, self.cross = always_open, cross

    def note(self, argv):
        self.calls.append(argv)
        self.spy.log.append(("run", argv, None))

    def __call__(self, argv, stdin=None):
        argv = list(argv)
        if argv[:2] == ["gh", "api"] and (RUNS_PATH.fullmatch(argv[-1]) or JOBS_PATH.fullmatch(argv[-1])):
            self.note(argv)
            return self.actions(argv)
        if argv[:2] == ["gh", "api"] and "/check-runs" in argv[-1]:
            self.note(argv)
            return merge.CommandResult(0, pages("check_runs", self.checks), "")
        done = super().__call__(argv, stdin)
        if argv[:3] == ["gh", "pr", "view"] and (self.always_open or self.cross):
            data = json.loads(done.stdout)
            if self.cross:
                data["isCrossRepository"] = True
            if self.always_open:
                data["state"], data["mergeCommit"] = "OPEN", None
            return merge.CommandResult(0, json.dumps(data), "")
        return done

    def actions(self, argv):
        if "--paginate" not in argv or "--slurp" not in argv:
            return merge.CommandResult(1, "", "the read is not paginated and slurped")
        found = JOBS_PATH.fullmatch(argv[-1])
        if found:
            answer = self.jobs_raw if self.jobs_raw is not None else self.jobs.get(int(found.group(1)), NOT_FOUND)
            key = "jobs"
        else:
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(argv[-1]).query)
            if query.get("head_sha") != [self.head]:
                return merge.CommandResult(1, "", "the runs are read for the approved head")
            answer, key = (self.runs_raw if self.runs_raw is not None else self.runs), "workflow_runs"
        if isinstance(answer, merge.CommandResult):
            return answer
        return merge.CommandResult(0, answer if isinstance(answer, str) else pages(key, answer), "")

    def runs_reads(self):
        return [a for a in self.calls if a[:2] == ["gh", "api"] and RUNS_PATH.fullmatch(a[-1])]

    def jobs_reads(self):
        return [a for a in self.calls if a[:2] == ["gh", "api"] and JOBS_PATH.fullmatch(a[-1])]


def sub(argv):
    rest = [part for part in argv[1:] if not part.startswith("--git-dir=")]
    return rest[0] if rest else ""


def build(tmp_path, extra=None):
    """main M0 holds the workflow (and `extra`). The head is built on branch `card`."""
    repo = Repo(tmp_path)
    m0 = repo.on_branch("main", repo.base, {WF: WF_V1, **(extra or {})})
    return repo, m0


def edit(repo, start, files=None, message="work"):
    git(repo.ws, "checkout", "-q", "-B", "card", start)
    for path, text in (files or {}).items():
        repo.write(path, text)
    return repo.commit_all(message)


def publish(repo, main):
    repo.push_github(main)
    return sha_read(main)


def scene(tmp_path, message="work", extra=None):
    repo, m0 = build(tmp_path, extra)
    head = edit(repo, m0, {"src/a.py": "a = 1\\n"}, message)
    return repo, head, publish(repo, m0)


def cfake(repo, head, main_read, **options):
    return CFake(card_json(head, repo.ws, ""), head, repo.bare, main_read, **options)


def go(world, fake, cfg, tasks=("t_1",)):
    for task in tasks:
        merge.enqueue(world.root, board="main", task_id=task, run_id=REVIEW_RUN, profile_name="rev")
    return merge.run_queue(world.root, cfg, runner=fake)


def one(world, fake, cfg=None):
    (outcome,) = go(world, fake, cfg or settings())
    return outcome


def failed_code(world):
    return saved(world.root, "failed")["code"]


def shadow_lines(world):
    path = world.root / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def refused(world, fake, code, cfg=None):
    outcome = one(world, fake, cfg or settings())
    assert outcome.action == "rejected"
    assert fake.merges() == []
    assert failed_code(world) == code
    assert saved(world.root, "failed")["reason"] == merge.REASONS[code]
    assert fake.git() == []  # no git through the queue's runner: the mirror is read through safegit
    notices = [a[-1] for a in fake.calls if a[0] == "hermes" and "comment" in a]
    assert any(code in text and merge.REASONS[code] in text for text in notices)
    return outcome


# 1. An honest pull request: the verdict, then the runs of the head, then the jobs, then the merge.

def test_1_an_honest_pull_request_reads_the_runs_and_the_jobs_after_the_verdict_and_merges(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read)
    outcome = one(world, fake)
    assert (outcome.action, outcome.detail) == ("merged", "https://github.com/o/r/pull/7")
    assert fake.merges() and fake.git() == []
    assert len(fake.runs_reads()) == 1
    assert all(read[:4] == ["gh", "api", "--paginate", "--slurp"] for read in fake.runs_reads() + fake.jobs_reads())
    assert any(JOBS_PATH.fullmatch(read[-1]).group(1) == "11" for read in fake.jobs_reads())
    verdict = fake.tindex(lambda a: a[:2] == ["gh", "api"] and "/check-runs" in a[-1])
    runs = fake.tindex(lambda a: a[:2] == ["gh", "api"] and RUNS_PATH.fullmatch(a[-1]))
    jobs = fake.tindex(lambda a: a[:2] == ["gh", "api"] and JOBS_PATH.fullmatch(a[-1]))
    done = fake.tindex(lambda a: a[:3] == ["gh", "pr", "merge"])
    scan = fake.tindex(lambda a: a[0] == "gitleaks")
    assert None not in (verdict, runs, jobs, done, scan) and verdict < runs < jobs < scan < done
    reads = [argv for argv in world.spy.calls() if sub(argv) in ("cat-file", "ls-tree", "log", "show", "rev-parse")]
    assert reads  # the mirror was read
    assert shadow_lines(world) == []


def test_1_a_push_run_beside_the_honest_pull_request_run_passes(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, checks=[check(1, head=head, suite=100), check(2, head=head, suite=200)],
                 runs=[run(10, head, event="push"), run(11, head)],
                 jobs={10: [job(1, 10)], 11: [job(2, 11)]})
    assert one(world, fake).action == "merged" and fake.merges()


def test_1_runs_that_are_ignored_do_not_hide_the_honest_one(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read,
                 runs=[run(9, OTHER), run(10, head, event="schedule"), run(11, head)],
                 jobs={9: [job(7, 9)], 10: [job(8, 10)], 11: [job(1, 11)]})
    assert one(world, fake).action == "merged"


# 2. A check that no accepted run made.

def forged_cases():
    return {
        "no-run-at-all": dict(runs=[], jobs={}),
        "checks-api-on-a-branch-without-a-pull-request": dict(runs=[run(11, "c" * 40)], jobs={11: [job(1, 11)]}),
        "inside-an-honest-run": dict(checks="forged"),
        "only-a-push-run": dict(runs=[run(10, "HEAD", event="push")], jobs={10: [job(1, 10)]}),
        "run-of-another-head": dict(runs=[run(11, OTHER)], jobs={11: [job(1, 11)]}),
        "other-event": dict(runs=[run(11, "HEAD", event="workflow_dispatch")], jobs={11: [job(1, 11)]}),
        "run-not-successful": dict(runs=[run(11, "HEAD", conclusion="failure")], jobs={11: [job(1, 11)]}),
        "run-of-another-workflow": dict(runs=[run(11, "HEAD", path=OTHER_WF)], jobs={11: [job(5, 11, "lint")]}),
        "run-not-completed": dict(runs=[run(11, "HEAD", status="in_progress", conclusion=None)],
                                  jobs={11: [job(1, 11)]}),
    }


def realize(options, head):
    options = dict(options)
    if options.get("checks") == "forged":
        options["checks"] = [check(99, head=head)]
    if "runs" in options:
        options["runs"] = [{**item, "head_sha": head if item["head_sha"] == "HEAD" else item["head_sha"]}
                            for item in options["runs"]]
    return options


@pytest.mark.parametrize("case", list(forged_cases()))
def test_2_a_check_that_no_accepted_run_made_is_check_sem_run_do_workflow(world, tmp_path, case):
    repo, head, main_read = scene(tmp_path, extra={OTHER_WF: "name: other\\n"})
    fake = cfake(repo, head, main_read, **realize(forged_cases()[case], head))
    refused(world, fake, NO_RUN)


# 3. A pull_request run whose workflow is not the one of main.

def test_3_a_head_that_edits_the_workflow_of_the_run_is_workflow_diferente(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, {WF: "name: verify\\non: push\\n"})
    refused(world, cfake(repo, head, publish(repo, m0)), "workflow-diferente")


def test_3_a_run_of_a_workflow_that_main_does_not_have_is_workflow_diferente(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, {OTHER_WF: "name: other\\n"})
    fake = cfake(repo, head, publish(repo, m0), runs=[run(11, head, path=OTHER_WF)])
    refused(world, fake, "workflow-diferente")


def test_3_a_head_that_did_not_take_the_new_workflow_of_main_is_workflow_diferente(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, {"src/a.py": "a = 1\\n"})
    m1 = repo.on_branch("main", m0, {WF: "name: verify\\non: push\\n"})
    refused(world, cfake(repo, head, publish(repo, m1)), "workflow-diferente")


def test_3_a_head_that_merged_the_new_workflow_of_main_passes(world, tmp_path):
    repo, m0 = build(tmp_path)
    work = edit(repo, m0, {"src/a.py": "a = 1\\n"})
    m1 = repo.on_branch("main", m0, {WF: "name: verify\\non: push\\n"})
    git(repo.ws, "checkout", "-q", "-B", "card", work)
    head = repo.merge(m1)
    assert one(world, cfake(repo, head, publish(repo, m1))).action == "merged"


# 4. The message of the approved commit.

@pytest.mark.parametrize("marker", MARKERS)
def test_4_each_skip_marker_in_the_message_of_the_approved_commit_is_refused(world, tmp_path, marker):
    repo, head, main_read = scene(tmp_path, message=f"work\\n\\n{marker}")
    refused(world, cfake(repo, head, main_read), SKIP)


@pytest.mark.parametrize("marker", ["[SKIP CI]", "Skip-Checks: True"])
def test_4_the_case_of_the_marker_does_not_matter(world, tmp_path, marker):
    repo, head, main_read = scene(tmp_path, message=f"work {marker}")
    refused(world, cfake(repo, head, main_read), SKIP)


def test_4_a_marker_in_an_earlier_commit_only_is_not_a_marker_of_the_head(world, tmp_path):
    repo, m0 = build(tmp_path)
    middle = edit(repo, m0, {"src/a.py": "a = 1\\n"}, message="work [skip ci]")
    head = edit(repo, middle, {"src/b.py": "b = 1\\n"}, message="more work")
    assert one(world, cfake(repo, head, publish(repo, m0))).action == "merged"


@pytest.mark.parametrize("message", ["work: skip ci", "work skip-checks: false", "we do not skip checks"])
def test_4_text_that_is_not_one_of_the_six_markers_is_not_a_marker(world, tmp_path, message):
    repo, head, main_read = scene(tmp_path, message=message)
    assert one(world, cfake(repo, head, main_read)).action == "merged"


# 5. Reads that fail: 404 is a refusal, 5xx, 429 and timeout are retries, a strange answer is terminal.

def test_5_a_run_whose_jobs_answer_404_is_refused_and_not_retried(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, jobs={11: NOT_FOUND})
    outcome = refused(world, fake, NO_RUN)
    assert outcome.attempts == 0 and len(fake.jobs_reads()) == 1


@pytest.mark.parametrize("answer", RETRYABLE, ids=["5xx", "429", "timeout"])
@pytest.mark.parametrize("where", ["runs", "jobs"])
def test_5_a_transient_failure_is_the_retry_ci_query_failed_with_the_attempts_of_the_queue(world, tmp_path, where, answer):
    repo, head, main_read = scene(tmp_path)
    options = {"runs_raw": answer} if where == "runs" else {"jobs": {11: answer}}
    fake = cfake(repo, head, main_read, always_open=True, **options)
    cfg = settings(attempts=2)
    first = one(world, fake, cfg)
    assert (first.action, first.detail, first.attempts) == ("retry", "ci-query-failed", 1)
    pending = saved(world.root, "pending")
    assert (pending["attempts"], pending["last_error"], pending["last_exit_code"]) == (1, "ci-query-failed",
                                                                                      answer.returncode)
    assert fake.merges() == []
    (second,) = merge.run_queue(world.root, cfg, runner=fake)
    assert (second.action, second.detail) == ("failed", "ci-query-failed")
    assert failed_code(world) == "ci-query-failed" and fake.merges() == []


def malformed(kind, head):
    good = [run(11, head)]
    return {
        "runs-not-json": dict(runs_raw="not json"),
        "runs-cut-short": dict(runs_raw=pages("workflow_runs", good)[:-4]),
        "runs-not-slurped": dict(runs_raw=json.dumps({"total_count": 1, "workflow_runs": good})),
        "runs-page-without-the-list": dict(runs_raw=json.dumps([{"total_count": 1}])),
        "runs-entry-not-an-object": dict(runs_raw=json.dumps([{"total_count": 1, "workflow_runs": ["x"]}])),
        "accepted-run-without-an-id": dict(runs=[{k: v for k, v in good[0].items() if k != "id"}]),
        "jobs-not-json": dict(jobs_raw="not json"),
        "jobs-cut-short": dict(jobs_raw=pages("jobs", [job(1, 11)])[:-4]),
        "jobs-not-slurped": dict(jobs_raw=json.dumps({"total_count": 1, "jobs": [job(1, 11)]})),
        "jobs-page-without-the-list": dict(jobs_raw=json.dumps([{"total_count": 1}])),
        "job-without-an-id": dict(jobs_raw=json.dumps([{"total_count": 1, "jobs": [{"name": "test"}]}])),
    }[kind]


KINDS = ["runs-not-json", "runs-cut-short", "runs-not-slurped", "runs-page-without-the-list",
         "runs-entry-not-an-object", "accepted-run-without-an-id", "jobs-not-json", "jobs-cut-short",
         "jobs-not-slurped", "jobs-page-without-the-list", "job-without-an-id"]


@pytest.mark.parametrize("kind", KINDS)
def test_5_an_answer_that_cannot_be_trusted_is_leitura_falhou_and_terminal(world, tmp_path, kind):
    repo, head, main_read = scene(tmp_path)
    outcome = refused(world, cfake(repo, head, main_read, **malformed(kind, head)), "leitura-falhou")
    assert outcome.attempts == 0


def test_5_a_transient_failure_of_the_mirror_is_a_retry_and_a_failed_read_of_main_too(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, always_open=True)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    first = one(world, fake)
    assert (first.action, first.detail) == ("retry", "mirror-failed") and fake.merges() == []
    repo2 = cfake(repo, head, merge.CommandResult(1, "", "HTTP 502"), always_open=True)
    world.spy.hook = None
    second = one(world, repo2)
    assert (second.action, second.detail) == ("retry", "main-read-failed") and repo2.merges() == []


# 6. Where it runs and when: only with the CI verdict at pass, only a same-repository pull request of a listed repository.

def test_6_a_red_check_is_ci_failed_and_no_run_is_read(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, checks=[check(1, head=head, conclusion="failure")])
    assert one(world, fake).action == "rejected" and failed_code(world) == "ci-failed"
    assert fake.runs_reads() == [] and fake.jobs_reads() == []


def test_6_a_pending_check_waits_and_no_run_is_read(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, checks=[check(1, head=head, status="in_progress", conclusion=None)])
    outcome = one(world, fake)
    assert (outcome.action, outcome.detail) == ("waiting", "ci-pending")
    assert fake.runs_reads() == [] and fake.jobs_reads() == [] and fake.merges() == []


def test_6_a_repository_that_is_not_listed_is_not_checked(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, runs=[], jobs={})
    assert one(world, fake, settings(unprotected=())).action == "merged"
    assert fake.runs_reads() == [] and world.spy.calls() == [] and shadow_lines(world) == []


def test_6_a_pull_request_of_a_fork_is_out(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, runs=[], jobs={}, cross=True)
    assert one(world, fake).action == "merged"
    assert fake.runs_reads() == [] and world.spy.calls() == []


@pytest.mark.parametrize("mode", [None, "off"])
def test_6_off_is_today(world, tmp_path, mode):
    repo, head, main_read = scene(tmp_path, message="work [skip ci]")
    fake = cfake(repo, head, main_read, runs=[], jobs={})
    assert one(world, fake, settings(mode)).action == "merged"
    assert fake.runs_reads() == [] and fake.jobs_reads() == [] and world.spy.calls() == [] and shadow_lines(world) == []


# 7. Shadow: a line for the refusal that would have happened, and the merge goes on.

def lines_of(world):
    return [(line["peca"], line["card"], line["codigo"], line["sha"]) for line in shadow_lines(world)]


def test_7_shadow_writes_nothing_for_an_honest_pull_request(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    assert one(world, cfake(repo, head, main_read), settings("shadow")).action == "merged"
    assert shadow_lines(world) == []


def test_7_shadow_writes_a_line_for_a_forged_check(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, checks=[check(99, head=head)])
    assert one(world, fake, settings("shadow")).action == "merged" and fake.merges()
    assert lines_of(world) == [(PIECE, "t_1", NO_RUN, head)]


def test_7_shadow_writes_a_line_for_a_workflow_that_is_not_the_one_of_main(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, {WF: "name: verify\\non: push\\n"})
    fake = cfake(repo, head, publish(repo, m0))
    assert one(world, fake, settings("shadow")).action == "merged"
    assert lines_of(world) == [(PIECE, "t_1", "workflow-diferente", head)]


def test_7_shadow_writes_a_line_for_a_skip_marker(world, tmp_path):
    repo, head, main_read = scene(tmp_path, message="work [skip ci]")
    assert one(world, cfake(repo, head, main_read), settings("shadow")).action == "merged"
    assert lines_of(world) == [(PIECE, "t_1", SKIP, head)]


def test_7_shadow_writes_a_line_for_a_404(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, jobs={11: NOT_FOUND})
    assert one(world, fake, settings("shadow")).action == "merged"
    assert lines_of(world) == [(PIECE, "t_1", NO_RUN, head)]


@pytest.mark.parametrize("answer", RETRYABLE + ["not json"], ids=["5xx", "429", "timeout", "not-json"])
def test_7_in_shadow_a_read_that_fails_is_a_line_and_no_retry(world, tmp_path, answer):
    repo, head, main_read = scene(tmp_path)
    fake = cfake(repo, head, main_read, jobs={11: answer} if not isinstance(answer, str) else None,
                 jobs_raw=answer if isinstance(answer, str) else None)
    assert one(world, fake, settings("shadow")).action == "merged" and fake.merges()
    assert lines_of(world) == [(PIECE, "t_1", "leitura-falhou", head)]


def test_7_in_shadow_a_failed_fetch_and_a_failed_read_of_main_are_a_line_and_no_retry(world, tmp_path):
    repo, head, main_read = scene(tmp_path)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    assert one(world, cfake(repo, head, main_read), settings("shadow")).action == "merged"
    assert lines_of(world) == [(PIECE, "t_1", "leitura-falhou", head)]


def test_7_in_shadow_a_failed_read_of_main_is_a_line_and_no_retry(world, tmp_path):
    repo, head, _ = scene(tmp_path)
    fake = cfake(repo, head, merge.CommandResult(1, "", "HTTP 502"))
    assert one(world, fake, settings("shadow")).action == "merged"
    assert lines_of(world) == [(PIECE, "t_1", "leitura-falhou", head)]


# 8. The fixed texts and the descriptions.

@pytest.mark.parametrize("code", CODES)
def test_8_the_text_of_a_code_holds_no_path_sha_or_repository(code):
    text = merge.REASONS[code]
    assert text and "/" not in text and not re.search(r"[0-9a-fA-F]{7,}", text)
    assert "https://" not in text and "o/r" not in text and "acme" not in text and ".github" not in text


def test_8_the_codes_are_kebab_lowercase():
    assert all(re.fullmatch(r"[a-z]+(-[a-z]+)*", code) for code in CODES)


def test_8_the_description_lists_the_new_reads_and_the_catalog_entry_is_equal():
    from ruamel.yaml import YAML
    root = Path(__file__).resolve().parent.parent
    plugin = YAML(typ="safe").load((root / "plugin.yaml").read_text(encoding="utf-8"))
    entry = YAML(typ="safe").load((root / "docs" / "catalog-entry.yaml").read_text(encoding="utf-8"))
    assert plugin["description"] == entry["description"]
    text = plugin["description"]
    assert "merge_check_run" in text
    assert "gh api repos/<owner>/<repo>/actions/runs" in text and "/jobs" in text
