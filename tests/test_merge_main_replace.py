"""Security round 1 of "Testes congelados com a main 2/2": replacement objects do not forge the proof.

`refs/replace` lives in the repository the card's worktree shares, and the implementer writes there.
The proof of the merge reads GitHub's main by sha, so every git command it runs must ignore
replacement objects: a `git replace` of GitHub's main (a commit or a blob) must not make a changed
test of the Architect pass. Fixtures are made up; the fake runner comes from tests/test_merge_main.py.
"""

import os
import sys
from pathlib import Path

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (F, Fake, Repo, card_json, git, gh_merge, lines, legit, run, saved,  # noqa: E402, F401
                             sha_read, world)


def assert_rejected_as_changed(world, fake):
    outcome = run(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("tests-changed", merge.REASONS["tests-changed"])


def test_1_a_replaced_main_commit_does_not_forge_the_proof(world, tmp_path):
    repo = Repo(tmp_path)
    m = repo.on_branch("main", repo.base, {F: lines({12: "line 12 main"})})
    forged = repo.on_branch("forged", repo.base, {F: lines({6: "line 06 forged", 12: "line 12 main"})})
    git(repo.ws, "replace", "-f", m, forged)
    head = repo.merge(m)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    assert_rejected_as_changed(world, fake)


def test_2_a_replaced_main_blob_does_not_forge_the_proof(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.write(F, lines({1: "line 01 architect", 6: "line 06 forged", 12: "line 12 main"}))
    head = repo.commit_all("forged edit of the tests file")
    honest = git(repo.ws, "rev-parse", f"{m}:{F}")
    forged_file = tmp_path / "forged.txt"
    forged_file.write_text(lines({6: "line 06 forged", 12: "line 12 main"}))
    forged = git(repo.ws, "hash-object", "-w", str(forged_file))
    git(repo.ws, "replace", honest, forged)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    assert_rejected_as_changed(world, fake)


def test_3_the_environment_is_restored_after_the_proof(world, tmp_path, monkeypatch):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    monkeypatch.delenv("GIT_NO_REPLACE_OBJECTS", raising=False)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    assert run(world, fake).action == "merged"
    assert "GIT_NO_REPLACE_OBJECTS" not in os.environ
