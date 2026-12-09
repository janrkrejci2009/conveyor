import subprocess
from pathlib import Path

import pytest

from conveyor import checkout, merge

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=GIT_ENV, check=True)
    return done.stdout.strip()


def runner(argv, stdin=None):
    return merge.run_command(argv)


@pytest.fixture
def repo(tmp_path):
    """`origin` is acme/shop.git; `checkout` is the local clone; the card's worktree hangs under it."""
    origin = tmp_path / "acme" / "shop.git"
    origin.mkdir(parents=True)
    git(origin, "init", "-q", "--bare", "-b", "main")
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(origin), str(seed))
    git(seed, "checkout", "-q", "-b", "main")
    (seed / "a.txt").write_text("one\n")
    git(seed, "add", "a.txt")
    git(seed, "commit", "-q", "-m", "one")
    git(seed, "push", "-q", "origin", "main")
    checkout_dir = tmp_path / "checkout"
    git(tmp_path, "clone", "-q", str(origin), str(checkout_dir))
    git(checkout_dir, "worktree", "add", "-q", "-b", "card", str(checkout_dir / ".worktrees" / "t_1"))
    return type("Repo", (), {"origin": origin, "seed": seed, "checkout": checkout_dir,
                              "worktree": checkout_dir / ".worktrees" / "t_1"})


def merged_upstream(repo, name="b.txt"):
    (repo.seed / name).write_text("two\n")
    git(repo.seed, "add", name)
    git(repo.seed, "commit", "-q", "-m", "two")
    git(repo.seed, "push", "-q", "origin", "main")


def sync(repo, workspace=None):
    return checkout.sync(runner, str(workspace or repo.worktree), "acme/shop", "main")


def test_a_clean_main_behind_origin_advances_by_fast_forward(repo):
    merged_upstream(repo)
    result = sync(repo)
    assert (result.status, result.ok) == ("updated", True)
    assert (repo.checkout / "b.txt").read_text() == "two\n"
    assert git(repo.checkout, "rev-parse", "HEAD") == git(repo.seed, "rev-parse", "HEAD")


def test_a_main_that_is_already_current_changes_nothing(repo):
    assert sync(repo).status == "current"


def test_a_dirty_main_is_left_alone_and_says_so(repo):
    merged_upstream(repo)
    (repo.checkout / "a.txt").write_text("edited\n")
    result = sync(repo)
    assert (result.status, result.ok) == ("dirty", False)
    assert (repo.checkout / "a.txt").read_text() == "edited\n"
    assert not (repo.checkout / "b.txt").exists()
    assert "uncommitted" in result.detail


def test_a_main_with_a_commit_of_its_own_is_left_alone(repo):
    merged_upstream(repo)
    (repo.checkout / "own.txt").write_text("mine\n")
    git(repo.checkout, "add", "own.txt")
    git(repo.checkout, "commit", "-q", "-m", "own")
    before = git(repo.checkout, "rev-parse", "HEAD")
    result = sync(repo)
    assert (result.status, result.ok) == ("local-commits", False)
    assert git(repo.checkout, "rev-parse", "HEAD") == before


def test_a_checkout_on_another_branch_is_left_alone(repo):
    merged_upstream(repo)
    git(repo.checkout, "checkout", "-q", "-b", "wip")
    result = sync(repo)
    assert (result.status, result.ok) == ("not-on-base", False)
    assert git(repo.checkout, "rev-parse", "--abbrev-ref", "HEAD") == "wip"


def test_a_checkout_of_another_repository_is_left_alone(repo):
    git(repo.checkout, "remote", "set-url", "origin", str(repo.origin.parent / "other.git"))
    assert sync(repo).status == "wrong-remote"


def test_a_workspace_that_is_gone_is_reported(repo, tmp_path):
    assert sync(repo, tmp_path / "gone").status == "no-workspace"


def test_a_failing_fetch_is_reported_and_changes_nothing(repo):
    git(repo.checkout, "remote", "set-url", "origin", str(repo.origin.parent.parent / "missing" / "acme" / "shop.git"))
    result = sync(repo)
    assert (result.status, result.ok) == ("fetch-failed", False)


def test_a_card_with_no_workspace_path_has_nothing_to_update(repo):
    assert checkout.sync(runner, "", "acme/shop", "main").status == "no-workspace"
