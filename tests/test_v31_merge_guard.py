"""Acceptance tests for Guardas v31 7/11: the merge refuses the pull request that touches the workflows folder.

Written by the Architect before the code. The implementer must not change this file.

The piece is `merge_guard` of the `v31` setting. With it on, a pull request of a repository listed in
`merge_unprotected_repos` (same repository, not a fork) that touches the `.github/` folder of the repository is refused
by the merge queue before the CI verdict is read. Everything is read from the queue's local mirror (the bare repository
under the Hermes root, `safegit`), through `git`, never through GitHub's REST API for diffs or commits. The tip of main
comes from `merge._github_main` (a failed read is the retry `main-read-failed`, as today).

Codes (kebab, lowercase): `toca-github`, `workflow-diferente`, `leitura-falhou`. Their texts are fixed (`merge.REASONS`).

How the guard reads (the tests rely on this, so the card body repeats it):
  * the commits of the pull request are `git rev-list <head> ^<main>` (a commit that only main has is out);
  * the diff is `merge-base(head, main)..head`, read with `git diff` or `git diff-tree`, with `-z`, WITHOUT a path
    filter (so an empty answer for commits that exist is told apart from "nothing under .github/"), and no renames;
  * a commit of the pull request that touched `.github/` is found one by one (a commit in the middle that a later commit
    reverts counts); a merge commit of two parents has to hold, under `.github/`, the tree of one of its parents;
  * the `.github/` tree of the head has to be the one of the tip of main;
  * an answer that is truncated (a `-z` list that does not end in NUL), a list of commits that is not a list of
    40-hex shas, a shallow mirror, no merge-base, or an empty diff with commits, is `leitura-falhou` (terminal).
A transient failure (the fetch of the mirror, a 5xx, 429 or timeout of the main read) is a retry that uses
`merge_max_attempts`, with the codes `mirror-failed` and `main-read-failed` that exist today.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conveyor import merge, safegit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (F, GIT_ENV, MAIN_READ, REVIEW_RUN, Fake, Repo, card_json, git, is_fetch,  # noqa: E402,F401
                             mirror_fetches, saved, sha_read, world)

WF = ".github/workflows/verify.yml"
WF_V1 = "name: verify\n"
CODES = ("toca-github", "workflow-diferente", "leitura-falhou")
PIECE = "merge_guard"


def settings(mode="on", unprotected=("o/r",), attempts=merge.DEFAULT_MAX_ATTEMPTS):
    return merge.MergeSettings(enabled=True, repos=("o/r",), required_checks={"o/r": ("test",)},
                               unprotected_repos=tuple(unprotected), max_attempts=attempts,
                               v31={PIECE: mode} if mode else None)


class GFake(Fake):
    """The fake of tests/test_merge_main.py with a few more switches; every card id gets its own card."""

    def __init__(self, *args, always_open=False, cross=False, checks="green", **kwargs):
        super().__init__(*args, **kwargs)
        self.always_open, self.cross, self.checks = always_open, cross, checks

    def __call__(self, argv, stdin=None):
        done = super().__call__(argv, stdin)
        argv = list(argv)
        if argv[:3] == ["gh", "pr", "view"] and (self.always_open or self.cross):
            data = json.loads(done.stdout)
            if self.cross:
                data["isCrossRepository"] = True
            if self.always_open:
                data["state"], data["mergeCommit"] = "OPEN", None
            return merge.CommandResult(0, json.dumps(data), "")
        if argv[:2] == ["gh", "api"] and "/check-runs" in argv[-1] and self.checks != "green":
            pages = json.loads(done.stdout)
            for run in pages[0]["check_runs"]:
                if self.checks == "pending":
                    run["status"], run["conclusion"] = "in_progress", None
                else:
                    run["conclusion"] = "failure"
            return merge.CommandResult(0, json.dumps(pages), "")
        if argv[0] == "hermes" and "show" in argv and argv[5] != "t_1":
            return merge.CommandResult(0, done.stdout.replace('"id": "t_1"', f'"id": "{argv[5]}"'), "")
        return done


def sub(argv):
    """The git subcommand of a safegit call (`git --git-dir=<mirror> <sub> ...`)."""
    rest = [part for part in argv[1:] if not part.startswith("--git-dir=")]
    return rest[0] if rest else ""


def build(tmp_path, workflow=WF_V1):
    """ws: main M0 (base + the workflow). The head is built on branch `card`, which the tests move around."""
    repo = Repo(tmp_path)
    m0 = repo.on_branch("main", repo.base, {WF: workflow})
    return repo, m0


def edit(repo, start, actions=None, files=None, message="edit"):
    """One commit on branch `card` on top of `start`: `files` (path -> text) written, `actions` (git argv) run."""
    git(repo.ws, "checkout", "-q", "-B", "card", start)
    for path, text in (files or {}).items():
        repo.write(path, text)
    for action in actions or []:
        git(repo.ws, *action)
    return repo.commit_all(message)


def publish(repo, main):
    repo.push_github(main)
    return sha_read(main)


def go(world, fake, cfg, tasks=("t_1",)):
    for task in tasks:
        merge.enqueue(world.root, board="main", task_id=task, run_id=REVIEW_RUN, profile_name="rev")
    return merge.run_queue(world.root, cfg, runner=fake)


def one(world, fake, cfg):
    (outcome,) = go(world, fake, cfg)
    return outcome


def failed_code(world):
    return saved(world.root, "failed")["code"]


def checks_read(fake):
    return [argv for argv in fake.calls if argv[:2] == ["gh", "api"] and ("/check-runs" in argv[-1] or argv[-1].endswith("/status"))]


def shadow_lines(world):
    path = world.root / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def refused(world, fake, code, cfg=None):
    outcome = one(world, fake, cfg or settings())
    assert outcome.action == "rejected"
    assert fake.merges() == []
    assert failed_code(world) == code
    assert saved(world.root, "failed")["reason"] == merge.REASONS[code]
    assert checks_read(fake) == []  # the check is never read
    assert fake.git() == []  # no git through the queue's runner: the guard reads the mirror
    notices = [a[-1] for a in fake.calls if a[0] == "hermes" and "comment" in a]
    assert any(code in text and merge.REASONS[code] in text for text in notices)
    return outcome


def fake_for(repo, head, main_read, tests=False, **options):
    return GFake(card_json(head, repo.ws, repo.tests if tests else ""), head, repo.bare, main_read, **options)


# 1. A diff merge-base..head that touches .github/ is refused, and the check is not read.

def test_1_a_pull_request_that_edits_the_workflow_is_refused(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={WF: "name: verify\non: push\n"})
    refused(world, fake_for(repo, head, publish(repo, m0)), "toca-github")


@pytest.mark.parametrize("kind", ["new-file", "delete", "rename-out", "rename-in", "mode", "codeowners"])
def test_1_every_way_of_touching_the_folder_is_refused(world, tmp_path, kind):
    repo, m0 = build(tmp_path, workflow=WF_V1)
    m1 = repo.on_branch("main", m0, {"src/a.py": "a = 1\n", ".github/CODEOWNERS": "* @owner\n"})
    if kind == "new-file":
        head = edit(repo, m1, files={".github/workflows/other.yml": "name: other\n"})
    elif kind == "delete":
        head = edit(repo, m1, actions=[["rm", "-q", WF]])
    elif kind == "rename-out":
        head = edit(repo, m1, actions=[["mv", WF, "docs-verify.yml"]])
    elif kind == "rename-in":
        head = edit(repo, m1, actions=[["mv", "src/a.py", ".github/a.py"]])
    elif kind == "mode":
        git(repo.ws, "checkout", "-q", "-B", "card", m1)
        git(repo.ws, "update-index", "--chmod=+x", WF)
        git(repo.ws, "commit", "-q", "-m", "mode only")  # no `add -A`: it would put the file mode back
        head = git(repo.ws, "rev-parse", "HEAD")
        assert git(repo.ws, "diff", "--name-only", m1, head) == WF
    else:
        head = edit(repo, m1, files={".github/CODEOWNERS": "* @someone-else\n"})
    refused(world, fake_for(repo, head, publish(repo, m1)), "toca-github")


def test_1_a_folder_that_only_looks_like_it_is_not_the_folder(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={".githubx/a.yml": "x: 1\n", "src/.githubrc": "x\n"})
    fake = fake_for(repo, head, publish(repo, m0))
    assert one(world, fake, settings()).action == "merged"


# 2. A commit in the middle that touches .github/ and a later commit that reverts it.

def test_2_a_middle_commit_that_touches_the_folder_and_a_revert_is_refused(world, tmp_path):
    repo, m0 = build(tmp_path)
    middle = edit(repo, m0, files={WF: "name: evil\n"}, message="middle")
    head = edit(repo, middle, files={WF: WF_V1, "src/a.py": "a = 1\n"}, message="revert")
    assert git(repo.ws, "diff", "--name-only", m0, head) == "src/a.py"  # the net diff is clean
    refused(world, fake_for(repo, head, publish(repo, m0)), "toca-github")


# 3. The .github/ tree of the head differs from the tip of main.

def test_3_a_head_that_did_not_take_the_new_workflow_of_main_is_workflow_diferente(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    m1 = repo.on_branch("main", m0, {WF: "name: verify\non: push\n"})
    refused(world, fake_for(repo, head, publish(repo, m1)), "workflow-diferente")


# 4. A merge of main that brought .github/ and tests/ (commits that only main has) is accepted.

def test_4_a_merge_of_main_with_workflow_and_tests_changes_is_accepted(world, tmp_path):
    repo, m0 = build(tmp_path)
    work = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    m1 = repo.on_branch("main", m0, {WF: "name: verify\non: push\n", "tests/test_new.py": "def test_x():\n    pass\n"})
    git(repo.ws, "checkout", "-q", "-B", "card", work)
    head = repo.merge(m1)
    fake = fake_for(repo, head, publish(repo, m1))
    outcome = one(world, fake, settings())
    assert outcome.action == "merged" and fake.merges()
    assert fake.git() == []
    assert saved(world.root, "done")["merged_head_sha"] == head


def test_4_a_merge_of_a_side_branch_that_does_not_touch_the_folder_is_accepted(world, tmp_path):
    repo, m0 = build(tmp_path)
    side = repo.on_branch("side", m0, {"docs/a.md": "a\n"})
    work = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    git(repo.ws, "checkout", "-q", "-B", "card", work)
    head = repo.merge(side)
    assert one(world, fake_for(repo, head, publish(repo, m0)), settings()).action == "merged"


# 5. An edit of .github/ hidden in a merge commit of two parents.

def hidden_in_merge(repo, m0, *, edit_folder):
    side = repo.on_branch("side", m0, {"docs/a.md": "a\n"})
    work = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    git(repo.ws, "checkout", "-q", "-B", "card", work)
    git(repo.ws, "merge", "-q", "--no-commit", "--no-ff", side)
    if edit_folder:
        repo.write(WF, "name: evil\n")
    git(repo.ws, "add", "-A")
    git(repo.ws, "commit", "-q", "-m", "merge")
    merged = git(repo.ws, "rev-parse", "HEAD")
    return edit(repo, merged, files={WF: WF_V1, "src/b.py": "b = 1\n"}, message="revert") if edit_folder else merged


def test_5_an_edit_hidden_in_a_merge_commit_is_refused(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = hidden_in_merge(repo, m0, edit_folder=True)
    assert WF not in git(repo.ws, "diff", "--name-only", m0, head).splitlines()  # the net diff is clean
    refused(world, fake_for(repo, head, publish(repo, m0)), "toca-github")


def test_5_the_same_merge_without_the_edit_is_accepted(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = hidden_in_merge(repo, m0, edit_folder=False)
    assert one(world, fake_for(repo, head, publish(repo, m0)), settings()).action == "merged"


# 6. Failures of the read.

def test_6_a_transient_failure_of_the_mirror_is_a_retry_with_the_attempts_of_the_queue(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0), always_open=True)  # the pull request stays open between passes
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    cfg = settings(attempts=2)
    first = one(world, fake, cfg)
    assert (first.action, first.detail) == ("retry", "mirror-failed")
    assert saved(world.root, "pending")["last_error"] == "mirror-failed"
    assert fake.merges() == [] and checks_read(fake) == []
    (second,) = merge.run_queue(world.root, cfg, runner=fake)
    assert (second.action, second.detail) == ("failed", "mirror-failed")
    assert failed_code(world) == "mirror-failed"


@pytest.mark.parametrize("answer", [merge.CommandResult(1, "", "HTTP 502"), merge.CommandResult(1, "", "HTTP 429"),
                                    merge.CommandResult(124, "", "timed out")], ids=["5xx", "429", "timeout"])
def test_6_a_failed_read_of_the_tip_of_main_is_the_retry_main_read_failed(world, tmp_path, answer):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    publish(repo, m0)
    fake = fake_for(repo, head, answer)
    outcome = one(world, fake, settings())
    assert (outcome.action, outcome.detail) == ("retry", "main-read-failed")
    assert fake.merges() == [] and fake.fetches() == []


def sabotage(kind, world):
    def hook(argv, env):
        name = sub(argv)
        if kind == "diff-empty" and name in ("diff", "diff-tree"):
            return safegit.Result(0, "", "")
        if kind == "diff-garbage" and name in ("diff", "diff-tree"):
            return safegit.Result(0, "garbage that is not a z-list", "")
        if kind == "diff-truncated" and name in ("diff", "diff-tree"):
            real = world.spy.real(argv, env=env)
            return safegit.Result(real.returncode, real.stdout[:-1], real.stderr)
        if kind == "rev-list-garbage" and name == "rev-list":
            return safegit.Result(0, "not-a-sha\n", "")
        if kind == "shallow" and is_fetch(argv):
            real = world.spy.real(argv, env=env)
            gitdir = argv[1].split("=", 1)[1]
            head = [part for part in argv if re.fullmatch("[0-9a-f]{40}", part)][-1]
            Path(gitdir, "shallow").write_text(head + "\n")
            return safegit.Result(real.returncode, real.stdout, real.stderr)
        return None
    return hook


KINDS = ["diff-empty", "diff-garbage", "diff-truncated", "rev-list-garbage", "shallow"]


@pytest.mark.parametrize("kind", KINDS)
def test_6_an_answer_that_cannot_be_trusted_is_leitura_falhou_and_terminal(world, tmp_path, kind):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0))
    world.spy.hook = sabotage(kind, world)
    refused(world, fake, "leitura-falhou")
    assert saved(world.root, "failed")["code"] == "leitura-falhou"


@pytest.mark.parametrize("kind", KINDS)
def test_6_in_shadow_a_read_that_fails_writes_a_line_and_the_merge_goes_on(world, tmp_path, kind):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0))
    world.spy.hook = sabotage(kind, world)
    outcome = one(world, fake, settings("shadow"))
    assert outcome.action == "merged" and fake.merges()
    assert [(line["peca"], line["card"], line["codigo"], line["sha"]) for line in shadow_lines(world)] == [
        (PIECE, "t_1", "leitura-falhou", head)]


def test_6_in_shadow_a_failed_fetch_is_a_line_and_no_retry(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0))
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    outcome = one(world, fake, settings("shadow"))
    assert outcome.action == "merged"
    assert [line["codigo"] for line in shadow_lines(world)] == ["leitura-falhou"]


def test_6_in_shadow_a_failed_read_of_main_is_a_line_and_no_retry(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    publish(repo, m0)
    fake = fake_for(repo, head, merge.CommandResult(1, "", "HTTP 502"))
    outcome = one(world, fake, settings("shadow"))
    assert outcome.action == "merged"
    assert [line["codigo"] for line in shadow_lines(world)] == ["leitura-falhou"]


# 7. Where the guard runs: only a same-repository pull request of a repository in merge_unprotected_repos.

def touching(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={WF: "name: verify\non: push\n"})
    return repo, head, publish(repo, m0)


def test_7_a_repository_that_is_not_listed_is_not_guarded(world, tmp_path):
    repo, head, main_read = touching(world, tmp_path)
    fake = fake_for(repo, head, main_read)
    assert one(world, fake, settings(unprotected=())).action == "merged"
    assert world.spy.calls() == [] and shadow_lines(world) == []


def test_7_a_pull_request_of_a_fork_is_out(world, tmp_path):
    repo, head, main_read = touching(world, tmp_path)
    fake = fake_for(repo, head, main_read, cross=True)
    assert one(world, fake, settings()).action == "merged"
    assert world.spy.calls() == []


# 8. An honest pull request goes on to the CI verdict; off is today; shadow writes a line.

def test_8_an_honest_pull_request_goes_on_to_the_ci_verdict_and_merges(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0))
    assert one(world, fake, settings()).action == "merged"
    assert checks_read(fake) and fake.merges()
    assert fake.git() == []
    assert not [a for a in fake.calls if "compare" in a[-1] or "/git/trees" in a[-1] or "/contents/" in a[-1]]
    reads = [argv for argv in world.spy.calls() if sub(argv) in ("diff", "diff-tree", "rev-list", "merge-base")]
    assert reads  # the guard read the mirror


def test_8_an_honest_pull_request_with_a_red_check_is_ci_failed(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0), checks="red")
    outcome = one(world, fake, settings())
    assert outcome.action == "rejected" and failed_code(world) == "ci-failed"


@pytest.mark.parametrize("mode", [None, "off"])
def test_8_off_is_today(world, tmp_path, mode):
    repo, head, main_read = touching(world, tmp_path)
    fake = fake_for(repo, head, main_read)
    assert one(world, fake, settings(mode)).action == "merged"
    assert world.spy.calls() == [] and shadow_lines(world) == []


def test_8_shadow_writes_a_line_for_the_refusal_that_would_have_happened(world, tmp_path):
    repo, head, main_read = touching(world, tmp_path)
    fake = fake_for(repo, head, main_read)
    assert one(world, fake, settings("shadow")).action == "merged"
    assert [(line["peca"], line["card"], line["codigo"], line["sha"]) for line in shadow_lines(world)] == [
        (PIECE, "t_1", "toca-github", head)]


def test_8_shadow_writes_nothing_for_an_honest_pull_request(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = fake_for(repo, head, publish(repo, m0))
    assert one(world, fake, settings("shadow")).action == "merged"
    assert shadow_lines(world) == []


def test_8_the_guard_runs_before_the_proof_of_the_tests_and_does_not_change_it(world, tmp_path):
    repo, _ = build(tmp_path)
    m0 = git(repo.ws, "rev-parse", "main")
    git(repo.ws, "checkout", "-q", "card")
    git(repo.ws, "reset", "-q", "--hard", repo.work)
    honest_head = repo.merge(m0)
    fake = fake_for(repo, honest_head, publish(repo, m0), tests=True)
    assert one(world, fake, settings()).action == "merged"
    assert saved(world.root, "done")["tests_check"] == "proven"


def test_8_a_card_with_tests_and_a_touched_folder_is_refused_by_the_guard_first(world, tmp_path):
    repo, _ = build(tmp_path)
    m0 = git(repo.ws, "rev-parse", "main")
    git(repo.ws, "checkout", "-q", "card")
    git(repo.ws, "reset", "-q", "--hard", repo.work)
    repo.merge(m0)
    repo.write(WF, "name: verify\non: push\n")
    head = repo.commit_all("touch the workflow")
    fake = fake_for(repo, head, publish(repo, m0), tests=True)
    refused(world, fake, "toca-github")


# 9. The fixed texts.

@pytest.mark.parametrize("code", CODES)
def test_9_the_text_of_a_code_holds_no_path_sha_or_repository(code):
    text = merge.REASONS[code]
    assert text and "/" not in text and not re.search(r"[0-9a-fA-F]{7,}", text)
    assert "feedback" not in text.lower() and ".github/" not in text
    assert "https://" not in text and "o/r" not in text and "acme" not in text


def test_9_toca_github_says_that_a_human_decides():
    text = merge.REASONS["toca-github"].lower()
    assert "workflow" in text and "human" in text


# 10. The cache: one pass reads the mirror once for the same (head, main); a failure is not cached.

def waiting(repo, head, main_read):
    return fake_for(repo, head, main_read, always_open=True, checks="pending")


def test_10_two_entries_with_the_same_head_and_main_read_the_mirror_once(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = waiting(repo, head, publish(repo, m0))
    first, second = go(world, fake, settings(), tasks=("t_1", "t_2"))
    assert (first.action, second.action) == ("waiting", "waiting")
    assert len(mirror_fetches(world.spy.calls())) == 1


def test_10_the_cache_belongs_to_one_pass_and_is_not_global(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = waiting(repo, head, publish(repo, m0))
    cfg = settings()
    go(world, fake, cfg, tasks=("t_1",))
    assert len(mirror_fetches(world.spy.calls())) == 1
    merge.run_queue(world.root, cfg, runner=fake)
    assert len(mirror_fetches(world.spy.calls())) == 2


def test_10_a_failed_read_is_not_cached(world, tmp_path):
    repo, m0 = build(tmp_path)
    head = edit(repo, m0, files={"src/a.py": "a = 1\n"})
    fake = waiting(repo, head, publish(repo, m0))
    turns = {"n": 0}

    def hook(argv, env):
        if is_fetch(argv):
            turns["n"] += 1
            if turns["n"] == 1:
                return safegit.Result(128, "", "fatal")
        return None

    world.spy.hook = hook
    first, second = go(world, fake, settings(), tasks=("t_1", "t_2"))
    assert (first.action, first.detail) == ("retry", "mirror-failed")
    assert second.action == "waiting"
    assert len(mirror_fetches(world.spy.calls())) == 2


def test_10_a_refusal_is_cached_for_the_same_head_and_main(world, tmp_path):
    repo, head, main_read = touching(world, tmp_path)
    fake = waiting(repo, head, main_read)
    first, second = go(world, fake, settings(), tasks=("t_1", "t_2"))
    assert (first.action, second.action) == ("rejected", "rejected")
    assert len(mirror_fetches(world.spy.calls())) == 1
    assert {path.name for path in (merge.queue_dir(world.root) / "failed").glob("*.json")} == {
        "main--t_1--9.json", "main--t_2--9.json"}


# 11. The descriptions of plugin.yaml and docs/catalog-entry.yaml stay equal.

def test_11_the_descriptions_of_the_plugin_and_of_the_catalog_entry_are_equal():
    from ruamel.yaml import YAML
    root = Path(__file__).resolve().parent.parent
    plugin = YAML(typ="safe").load((root / "plugin.yaml").read_text(encoding="utf-8"))
    entry = YAML(typ="safe").load((root / "docs" / "catalog-entry.yaml").read_text(encoding="utf-8"))
    assert plugin["description"] == entry["description"]
