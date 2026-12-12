# Migrated for "Git blindado na fila 3/3": the proof runs in the queue's mirror (`safegit`), not in the workspace.
"""Acceptance tests of "Testes congelados com a main 2/2", migrated to the mirror ("Git blindado na fila 3/3").

Before `gh pr merge`, a card with a TESTS field proves the Architect's tests against the main of the
pull request's repository on GitHub (read with `gh api`), never against the local `origin` ref.
The handoff turns on the three-way exception with `local_main=True` in the same commit.

The fake runner answers gh, hermes and gitleaks; a git command through it is an error. The proof's git runs
through `safegit.run` in the queue's mirror: the `world` fixture wraps `safegit.run` in a spy (`world.spy`) and
swaps `mirror.github_url` for a local bare repository and `safegit.NETWORK_PROTOCOL` for "file", as
tests/test_checkout.py does. The code under test must look `safegit.run` up when it runs, not keep a copy.
No real data.
"""

import json
import os
import subprocess

import pytest

from conveyor import gates, merge, mirror, safegit

KNOWN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
FULL_SHA = "[0-9a-f]{40}"
CURRENT = {}
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
F = "tests/test_f.py"
URL = "https://github.com/o/r/pull/7"
GITHUB = "https://github.com/o/r.git"
MAIN_READ = ["gh", "api", "repos/o/r/commits/main"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
SETTINGS = merge.MergeSettings(enabled=True, repos=("o/r",), required_checks={"o/r": ("test",)})
ACTIONS = 15368
PROTECTION = json.dumps({"name": "main", "protected": True, "protection": {"required_status_checks": {
    "enforcement_level": "everyone", "checks": [{"context": "test", "app_id": ACTIONS}]}}})
REVIEW_RUN = 9
NEW_REASONS = ("tests-changed", "main-read-failed", "mirror-failed")
GONE_REASONS = ("tests-unproven", "main-fetch-failed")


class Spy:
    """Wraps `safegit.run`: records each call with its env, in the same list as the queue runner's calls.

    `hook(argv, env)` may answer a `safegit.Result` (the call is faked), a list (that argv runs instead) or None.
    """

    def __init__(self, real):
        self.real, self.log, self.hook = real, [], None

    def __call__(self, argv, *, env, stdin=None, text=True):
        argv = list(argv)
        self.log.append(("safegit", argv, dict(env)))
        step = self.hook(argv, env) if self.hook else None
        if isinstance(step, safegit.Result):
            return step
        if isinstance(step, list):
            argv = step
        return self.real(argv, env=env, stdin=stdin, text=text)

    def calls(self):
        return [argv for kind, argv, _ in self.log if kind == "safegit"]


def mirror_fetches(calls):
    return [argv for argv in calls if len(argv) > 2 and argv[1].startswith("--git-dir=") and argv[2] == "fetch"]


def fetched_shas(calls):
    import re
    return {part for argv in mirror_fetches(calls) for part in argv if re.fullmatch(FULL_SHA, part)}


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=GIT_ENV, check=True)
    return done.stdout.strip()


def lines(changes=None):
    changes = changes or {}
    return "".join(changes.get(n, f"line {n:02d}") + "\n" for n in range(1, 13))


class Repo:
    """ws: main B; card T (the Architect's tests) then W (code). `bare` plays the GitHub repository."""

    def __init__(self, tmp_path):
        self.ws, self.bare = tmp_path / "ws", tmp_path / "github.git"
        self.ws.mkdir()
        git(self.ws, "init", "-q", "-b", "main")
        self.write("README", "base\n")
        self.write(F, lines())
        self.base = self.commit_all("base")
        git(self.ws, "checkout", "-q", "-b", "card")
        self.write(F, lines({1: "line 01 architect"}))
        self.tests = self.commit_all("acceptance tests")
        self.write("src/app.py", "print('app')\n")
        self.work = self.commit_all("implementation")

    def write(self, name, text):
        target = self.ws / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit_all(self, message):
        git(self.ws, "add", "-A")
        git(self.ws, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.ws, "rev-parse", "HEAD")

    def on_branch(self, name, start, changes):
        """One commit on branch `name`, started at `start`; the work tree goes back to `card`."""
        git(self.ws, "checkout", "-q", "-B", name, start)
        for path, text in changes.items():
            self.write(path, text)
        sha = self.commit_all(f"{name} moves")
        if name != "card":
            git(self.ws, "checkout", "-q", "card")
        return sha

    def merge(self, sha):
        git(self.ws, "merge", "-q", "--no-edit", sha)
        return git(self.ws, "rev-parse", "HEAD")

    def publish_local(self, sha):
        git(self.ws, "update-ref", "refs/remotes/origin/main", sha)

    def push_github(self, main):
        """The GitHub repository: every branch of ws, with main at `main`."""
        git(self.ws.parent, "clone", "-q", "--bare", str(self.ws), str(self.bare))
        git(self.bare, "update-ref", "refs/heads/main", main)

    def github_only(self, start, changes):
        """A commit on GitHub's main that ws does not have."""
        other = self.ws.parent / "other"
        git(self.ws.parent, "clone", "-q", str(self.bare), str(other))
        git(other, "checkout", "-q", "-B", "main", start)
        for path, text in changes.items():
            (other / path).write_text(text)
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "github moves")
        sha = git(other, "rev-parse", "HEAD")
        git(other, "push", "-q", "origin", "main")
        return sha

    def has(self, sha):
        return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=self.ws, env=GIT_ENV,
                              capture_output=True).returncode == 0

    def refs(self):
        return git(self.ws, "for-each-ref")


def body(tests):
    field = f"TESTS: {tests}\n" if tests else ""
    return f"GOAL: x\nACCEPTANCE:\n- one\n{field}VERIFY: x\n"


def card_json(head, workspace, tests):
    approval = {"review_outcome": "approved", "approved_head_sha": head,
                "conveyor_chain": {"chain": ["rev"], "head_sha": head, "approvals": ["rev"]}}
    runs = [
        {"id": 7, "profile": "impl", "status": "review", "outcome": "review_requested",
         "metadata": {"pr": URL, "head_sha": head, "conveyor_required": {"chain": ["rev"], "head_sha": head}}},
        {"id": REVIEW_RUN, "profile": "rev", "status": "done", "outcome": "completed", "metadata": approval},
    ]
    events = [{"kind": kind, "run_id": REVIEW_RUN} for kind in ("claimed", "spawned", "worker_bound", "completed")]
    return json.dumps({"task": {"id": "t_1", "status": "done", "workspace_path": str(workspace), "body": body(tests)},
                       "runs": runs, "events": events})


def pr_view(state, head):
    return json.dumps({"state": state, "mergeCommit": {"oid": "c" * 40} if state == "MERGED" else None,
                       "headRefName": "feature/x", "headRefOid": head, "baseRefName": "main",
                       "isCrossRepository": False})


class Fake:
    """gh, hermes and gitleaks answered here; git runs for real, with GITHUB swapped for the bare repository."""

    def __init__(self, card, head, bare, main_read, *, before="OPEN"):
        self.card, self.head, self.bare, self.main_read = card, head, str(bare), main_read
        self.before = before
        self.calls, self.views = [], 0
        self.spy = CURRENT["spy"]

    def __call__(self, argv, stdin=None):
        argv = list(argv)
        self.calls.append(argv)
        self.spy.log.append(("run", argv, None))
        ok = merge.CommandResult(0, "", "")
        if argv[0] == "git":
            return merge.CommandResult(1, "", "git through the queue's runner")
        if argv[0] == "gitleaks":
            return ok
        if argv[0] == "hermes":
            return merge.CommandResult(0, self.card, "") if "show" in argv else ok
        if argv == MAIN_READ:
            return self.main_read
        if argv[:2] == ["gh", "api"]:
            path = argv[-1]
            if "DELETE" in argv:
                return ok
            if "/rules/" in path:
                return merge.CommandResult(0, "[]", "")
            if path.endswith("/branches/main"):
                return merge.CommandResult(0, PROTECTION, "")
            if "/check-runs" in path:
                return merge.CommandResult(0, json.dumps([{"total_count": 1, "check_runs": [
                    {"id": 1, "name": "test", "head_sha": self.head, "status": "completed", "conclusion": "success",
                     "app": {"id": ACTIONS}, "check_suite": {"id": 100}}]}]), "")
            if path.endswith("/status"):
                return merge.CommandResult(0, json.dumps({"state": "success", "statuses": []}), "")
        if argv[:3] == ["gh", "pr", "view"]:
            self.views += 1
            return merge.CommandResult(0, pr_view(self.before if self.views == 1 else "MERGED", self.head), "")
        if argv[:3] == ["gh", "pr", "diff"]:
            return merge.CommandResult(0, "diff --git a/f b/f\n+x\n", "")
        if argv[:3] == ["gh", "pr", "merge"]:
            return ok
        return merge.CommandResult(1, "", "unexpected command")

    def index(self, predicate):
        found = [n for n, argv in enumerate(self.calls) if predicate(argv)]
        return found[0] if found else None

    def tindex(self, predicate):
        """Like `index`, over the queue runner's calls and the mirror's `safegit` calls in the order they ran."""
        found = [n for n, (_, argv, _) in enumerate(self.spy.log) if predicate(argv)]
        return found[0] if found else None

    def merges(self):
        return [argv for argv in self.calls if argv[:3] == ["gh", "pr", "merge"]]

    def git(self):
        """git commands that went through the queue's runner: none, the proof uses safegit."""
        return [argv for argv in self.calls if argv[0] == "git"]

    def fetches(self):
        """The fetches of the mirror (`git --git-dir=<mirror> fetch ...`) the queue ran through safegit."""
        return mirror_fetches(self.spy.calls())


def sha_read(sha):
    return merge.CommandResult(0, json.dumps({"sha": sha, "commit": {"message": "m"}}), "")


@pytest.fixture
def world(home, tmp_path, monkeypatch):
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("PATH", KNOWN_PATH)
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(mirror, "github_url", lambda owner, name: str(tmp_path / "github.git"))
    monkeypatch.setattr(safegit, "NETWORK_PROTOCOL", "file")
    spy = Spy(safegit.run)
    monkeypatch.setattr(safegit, "run", spy)
    CURRENT["spy"] = spy
    home.spy = spy
    return home


def run(world, fake, dry_run=False):
    merge.enqueue(world.root, board="main", task_id="t_1", run_id=REVIEW_RUN, profile_name="rev")
    (outcome,) = merge.run_queue(world.root, SETTINGS, runner=fake, dry_run=dry_run)
    return outcome


def saved(root, state):
    return json.loads((merge.queue_dir(root) / state / f"main--t_1--{REVIEW_RUN}.json").read_text())


def legit(repo):
    """main changed the tests file in a disjoint line; the head merged that main cleanly."""
    m = repo.on_branch("main", repo.base, {F: lines({12: "line 12 main"})})
    head = repo.merge(m)
    return m, head


def gh_merge(head):
    return ["gh", "pr", "merge", URL, "--squash", "--match-head-commit", head]


# 1. A legitimate main: read on GitHub, proven, then merged with the head lock.

def test_1_legitimate_main_is_read_on_github_proven_and_merged(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    scan = fake.tindex(lambda a: a[0] == "gitleaks")
    read = fake.tindex(lambda a: a == MAIN_READ)
    fetch = fake.tindex(lambda a: len(a) > 2 and a[2] == "fetch")
    proof = fake.tindex(lambda a: a[0] == "git" and repo.tests in " ".join(a))
    done = fake.tindex(lambda a: a[:3] == ["gh", "pr", "merge"])
    assert None not in (scan, read, fetch, proof, done)
    assert scan < read < fetch < proof < done
    assert fake.git() == []


def test_1_github_main_missing_locally_is_fetched_by_sha_into_the_mirror_only(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    newer = repo.github_only(m, {"README": "newer\n"})
    assert not repo.has(newer)
    refs = repo.refs()
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(newer))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fetched_shas(world.spy.calls()) == {newer, head}
    assert fake.tindex(lambda a: len(a) > 2 and a[2] == "fetch") < fake.tindex(lambda a: a[:3] == ["gh", "pr", "merge"])
    assert not repo.has(newer)
    assert repo.refs() == refs
    assert not (repo.ws / ".git" / "FETCH_HEAD").exists()


# 2. A forged local main does not get past the merge: the proof uses GitHub's main.

def test_2_a_forged_local_main_is_rejected_with_a_comment_and_no_merge(world, tmp_path):
    repo = Repo(tmp_path)
    m = repo.on_branch("main", repo.base, {F: lines({12: "line 12 main"})})
    forged = repo.on_branch("forged", m, {F: lines({6: "line 06 forged", 12: "line 12 main"})})
    head = repo.merge(forged)
    repo.publish_local(forged)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("tests-changed", merge.REASONS["tests-changed"])
    comments = [a for a in fake.calls if a[0] == "hermes" and "comment" in a]
    assert any(F in a[-1] and repo.tests in a[-1] for a in comments)


# 3. A failed or malformed read of GitHub's main is retried, never merged.

@pytest.mark.parametrize("answer", [
    merge.CommandResult(1, "", "api read stderr"),
    merge.CommandResult(0, "not json", ""),
    merge.CommandResult(0, json.dumps({"sha": "abc123"}), ""),
    merge.CommandResult(0, json.dumps({"sha": "g" * 40}), ""),
    merge.CommandResult(0, json.dumps({"sha": "a" * 40 + "0"}), ""),
    merge.CommandResult(0, json.dumps({"commit": {}}), ""),
], ids=["exit-1", "not-json", "short", "not-hex", "too-long", "no-sha"])
def test_3_a_bad_main_read_is_retried(world, tmp_path, answer):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, answer)
    outcome = run(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "main-read-failed")
    assert fake.merges() == [] and fake.fetches() == []
    assert saved(world.root, "pending")["last_error"] == "main-read-failed"


# 4. A failed fetch, or a fetch that still leaves the commit missing, is retried.

def is_fetch(argv):
    return len(argv) > 2 and argv[1].startswith("--git-dir=") and argv[2] == "fetch"


@pytest.mark.parametrize("kind", ["fails", "fetches-nothing", "head-missing"])
def test_4_a_main_that_cannot_be_fetched_is_retried_as_mirror_failed(world, tmp_path, kind):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    newer = repo.github_only(m, {"README": "newer\n"})
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(newer))
    if kind == "fails":
        world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal: fetch stderr") if is_fetch(argv) else None
    elif kind == "fetches-nothing":
        world.spy.hook = lambda argv, env: safegit.Result(0, "", "") if is_fetch(argv) else None
    else:
        # git exits 0 but the approved head never reaches the mirror
        world.spy.hook = lambda argv, env: [part for part in argv if part != head] if is_fetch(argv) else None
    outcome = run(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "mirror-failed")
    assert fake.merges() == [] and fake.git() == []
    assert saved(world.root, "pending")["last_error"] == "mirror-failed"
    assert not [a for a in fake.calls if a[0] == "hermes" and "comment" in a]


# 5. A card whose workspace is gone, is not a repository or has no path is proven in the mirror all the same.

def forged_local_main(repo):
    """GitHub's main `m` is honest; the head carries a changed test and a forged local origin/main covers it."""
    m = repo.on_branch("main", repo.base, {F: lines({12: "line 12 main"})})
    forged = repo.on_branch("forged", m, {F: lines({6: "line 06 forged", 12: "line 12 main"})})
    head = repo.merge(forged)
    repo.publish_local(forged)
    repo.push_github(m)
    return m, head


def workspace_of(tmp_path, kind):
    if kind == "empty-path":
        return ""
    workspace = tmp_path / "gone"
    if kind == "not-a-repo":
        workspace.mkdir()
    return workspace


@pytest.mark.parametrize("kind", ["missing", "not-a-repo", "empty-path"])
def test_5_a_card_without_a_workspace_is_proven_in_the_mirror_and_merges(world, tmp_path, kind):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    fake = Fake(card_json(head, workspace_of(tmp_path, kind), repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    assert fake.git() == [] and fetched_shas(world.spy.calls()) == {m, head}
    assert saved(world.root, "done")["tests_check"] == "proven"


@pytest.mark.parametrize("kind", ["missing", "not-a-repo", "empty-path"])
def test_5_a_card_without_a_workspace_gets_the_same_refusal_as_one_with_it(world, tmp_path, kind):
    repo = Repo(tmp_path)
    m, head = forged_local_main(repo)
    fake = Fake(card_json(head, workspace_of(tmp_path, kind), repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("tests-changed", merge.REASONS["tests-changed"])
    assert any(F in a[-1] and repo.tests in a[-1] for a in fake.calls if a[0] == "hermes" and "comment" in a)


# 6. A card without a TESTS field merges as today and says so in the done entry.

def test_6_a_card_without_tests_merges_as_today(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, ""), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    assert MAIN_READ not in fake.calls and fake.fetches() == []
    assert saved(world.root, "done")["tests_check"] == "no-tests-field"


# 7. dry-run and an already merged pull request run no GitHub read of main and no fetch.

def test_7_dry_run_reads_nothing_and_says_the_tests_were_not_checked(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake, dry_run=True)
    assert outcome.action == "dry-run"
    assert outcome.detail == " ".join(gh_merge(head)) + "; ci: not checked (dry-run); tests: not checked (dry-run)"
    assert [a[0] for a in fake.calls] == ["hermes"]


def test_7_an_already_merged_pull_request_is_reconciled_without_the_proof(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m), before="MERGED")
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert saved(world.root, "done")["reconciled"] is True
    assert MAIN_READ not in fake.calls and fake.fetches() == [] and fake.merges() == []


# 8. The handoff turns the exception on: the clean merge of main is accepted there too.

def handoff(repo, head):
    card = merge.Card(runs=(), task_id="t_1", status="running", workspace=str(repo.ws), body=body(repo.tests))
    proof = {"criterion": "one", "command": "true", "exit_code": 0, "output": "ok"}
    args = {"metadata": {"head_sha": head, "acceptance": [proof], "pr": "https://github.com/acme/shop/pull/7"}}
    return gates.handoff_refusal(args, show=lambda: card, git=merge.run_command)


def test_8_the_handoff_accepts_the_clean_three_way_merge(tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.publish_local(m)
    assert handoff(repo, head) == ""


def test_8_the_handoff_still_refuses_a_changed_test(tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.publish_local(m)
    head = repo.on_branch("card", head, {F: lines({1: "line 01 weaker", 12: "line 12 main"})})
    message = handoff(repo, head)
    assert message.startswith("conveyor: ") and F in message


# 9. No fetch names the local remote, and the new reasons are fixed texts.

def test_9_no_fetch_before_the_merge_names_origin(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    newer = repo.github_only(m, {"README": "newer\n"})
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(newer))
    run(world, fake)
    done = fake.index(lambda a: a[:3] == ["gh", "pr", "merge"])
    assert done is not None
    fetches = fake.fetches()
    assert fetches and all("origin" not in part for a in fetches for part in a)


def test_9_the_new_reasons_are_fixed_texts():
    for code in NEW_REASONS:
        assert isinstance(merge.REASONS.get(code), str) and merge.REASONS[code]
    for code in GONE_REASONS:
        assert code not in merge.REASONS
