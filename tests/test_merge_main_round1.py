"""QA round 1 of "Testes congelados com a main 2/2": two closed findings, one test each.

1. The sha read from GitHub's main counts only when it is exactly 40 lowercase hex characters, with
   nothing trimmed: a trailing line break is a malformed read (retry `main-read-failed`).
2. The proof never reads the card's workspace (it runs in the queue's mirror): a directory with an empty
   `.git` changes nothing, and a valid linked worktree keeps working.

Fixtures are made up; the fake runner comes from tests/test_merge_main.py.
"""

import json
import sys
from pathlib import Path

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (Fake, Repo, card_json, git, gh_merge, legit, run, saved, sha_read,  # noqa: E402, F401
                             world)


def test_1_a_main_sha_with_a_line_break_is_a_malformed_read(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    answer = merge.CommandResult(0, json.dumps({"sha": m + "\n"}), "")
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, answer)
    outcome = run(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "main-read-failed")
    assert fake.merges() == [] and fake.fetches() == []
    assert saved(world.root, "pending")["last_error"] == "main-read-failed"


def test_2_a_directory_with_an_empty_dot_git_is_not_read_at_all(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    workspace = tmp_path / "fake-repo"
    (workspace / ".git").mkdir(parents=True)
    fake = Fake(card_json(head, workspace, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    assert fake.git() == []
    assert saved(world.root, "done")["tests_check"] == "proven"
    before_merge = fake.tindex(lambda a: a[:3] == ["gh", "pr", "merge"])
    proof = [argv for kind, argv, _ in world.spy.log[:before_merge] if kind == "safegit"]
    assert proof and not [argv for argv in proof if str(workspace) in " ".join(argv)]


def test_3_a_linked_worktree_still_proves_and_merges(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    linked = tmp_path / "linked"
    git(repo.ws, "worktree", "add", "-q", "--detach", str(linked), head)
    assert (linked / ".git").is_file()
    fake = Fake(card_json(head, linked, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
