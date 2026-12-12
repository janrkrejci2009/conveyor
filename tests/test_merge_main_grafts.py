"""Security round 2 of "Testes congelados com a main 2/2": a grafts file does not forge the proof.

`info/grafts` lives in the repository the card's worktree shares, and the implementer writes there.
A graft that gives GitHub's main a commit of the implementer as parent makes the proof take that
commit as "the main the head holds", so every git command of the proof must ignore the grafts file.
Fixtures are made up; the fake runner comes from tests/test_merge_main.py.
"""

import os
import sys
from pathlib import Path

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import F, Fake, Repo, card_json, git, lines, run, saved, sha_read, world  # noqa: E402, F401


def forged_by_graft(tmp_path, *, graft):
    """GitHub's main `m` leaves the tests file alone; the card merges `x`, which changes the Architect's test."""
    repo = Repo(tmp_path)
    m = repo.on_branch("main", repo.base, {"README": "main moves\n"})
    x = repo.on_branch("x", repo.base, {F: lines({1: "line 01 architect", 6: "line 06 forged"})})
    head = repo.merge(x)
    repo.push_github(m)
    if graft:
        grafts = Path(git(repo.ws, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "info" / "grafts"
        grafts.parent.mkdir(parents=True, exist_ok=True)
        grafts.write_text(f"{m} {x}\n")
    return Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))


def test_1_a_graft_of_main_does_not_forge_the_proof(world, tmp_path):
    fake = forged_by_graft(tmp_path, graft=True)
    outcome = run(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == ("tests-changed", merge.REASONS["tests-changed"])


def test_2_the_same_card_without_a_graft_is_rejected_too(world, tmp_path):
    fake = forged_by_graft(tmp_path, graft=False)
    assert run(world, fake).action == "rejected"
    assert fake.merges() == []
    assert saved(world.root, "failed")["code"] == "tests-changed"


def test_3_the_proof_grafts_file_is_a_path_no_one_can_create():
    path = merge.PROOF_GIT_ENV["GIT_GRAFT_FILE"]
    assert os.path.isabs(path)
    assert not os.path.exists(path)
    assert not os.path.isdir(os.path.dirname(path))
