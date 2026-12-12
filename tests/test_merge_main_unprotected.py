"""Interaction of the frozen-tests proof with `merge_unprotected_repos` (main moved after the plan).

A repository listed as unprotected still goes through the proof when the card has a TESTS field, and
`done/` records both `tests_check` and `ci_policy`. Fixtures are made up; the fake runner comes from
tests/test_merge_main.py, with the branch of main answered as `protected: false`.
"""

import dataclasses
import json
import sys
from pathlib import Path

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (F, Fake, Repo, SETTINGS, card_json, gh_merge, legit, lines, run, saved,  # noqa: E402, F401
                             sha_read, world)

UNPROTECTED = json.dumps({"name": "main", "protected": False})
LISTED = dataclasses.replace(SETTINGS, unprotected_repos=("o/r",))


class Unprotected(Fake):
    def __call__(self, argv, stdin=None):
        if list(argv)[:2] == ["gh", "api"] and list(argv)[-1].endswith("/branches/main"):
            self.calls.append(list(argv))
            return merge.CommandResult(0, UNPROTECTED, "")
        return super().__call__(argv, stdin)


def go(world, fake):
    merge.enqueue(world.root, board="main", task_id="t_1", run_id=9, profile_name="rev")
    (outcome,) = merge.run_queue(world.root, LISTED, runner=fake)
    return outcome


def test_1_a_listed_unprotected_repo_is_proven_then_merged_and_records_both(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    fake = Unprotected(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = go(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    assert fake.index(lambda a: a == ["gh", "api", "repos/o/r/commits/main"]) < fake.index(lambda a: a[:3] == ["gh", "pr", "merge"])
    done = saved(world.root, "done")
    assert (done["tests_check"], done["ci_policy"]) == ("proven", "unprotected")


def test_2_a_listed_unprotected_repo_with_a_forged_local_main_is_not_merged(world, tmp_path):
    repo = Repo(tmp_path)
    m = repo.on_branch("main", repo.base, {F: lines({12: "line 12 main"})})
    forged = repo.on_branch("forged", m, {F: lines({6: "line 06 forged", 12: "line 12 main"})})
    head = repo.merge(forged)
    repo.publish_local(forged)
    repo.push_github(m)
    fake = Unprotected(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = go(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    assert saved(world.root, "failed")["code"] == "tests-changed"
