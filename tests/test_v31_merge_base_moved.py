"""Acceptance tests for Guardas v31 10/11: refuse the green of a base that has already moved (v31 §13, T22).

Written by the Architect before the code. The implementer must not change this file.

The piece is `merge_base_moved` of the `v31` setting. With it on, a same-repository pull request of a repository listed in
`merge_unprotected_repos` is refused by the merge queue with the code `base-moved` when the tip of main (read on GitHub by
`merge._github_main`) is NOT an ancestor of the approved head, checked in the queue's mirror with
`git merge-base --is-ancestor <main> <head>` (through `safegit`, never through the queue's runner). The run's own
`base.sha` is never read: no read of `actions/runs` happens.

Decisions the card body repeats (the tests rely on them):
  * Where: after the guard step of `merge_guard` and before any policy or check read, so a red or pending card whose base
    moved is `base-moved` and reads no check. Off, an unlisted repository and a fork read nothing at all.
  * The fixed text of the code is `merge.REASONS["base-moved"]` (see TEXT); the notice on the card carries the code and
    that text, and nothing else (no path, sha or repository).
  * One merge per repository per pass (one `run_queue` call). Once a card of a repository was merged by this pass, another
    card of the same repository that reaches the step (piece on, not shadow) WAITS: the outcome is action `waiting`, detail
    `repo-merged-this-pass`, nothing is read or merged for it, the entry stays in pending with the same attempts, and it is
    not failed. The next pass reads main again, and the card is `base-moved` or goes on, by the ancestor check. A card that
    was refused, retried or waiting does not count as a merge. A reconciled card (already merged) does not count either.
  * Reads that fail: on = today's retries (`main-read-failed`, `mirror-failed`; a git answer of the ancestor check that is
    neither exit code 0 nor 1 is `mirror-failed`); shadow = no retry, no refusal, the merge goes on, one line `leitura-falhou`.
  * Shadow: one line (peca `merge_base_moved`, card, code `base-moved`, head sha) for each refusal that would have
    happened, the merge goes on, and nothing waits. Off = today.
"""

import json
import re
import sys
import types
from pathlib import Path

import pytest

from conveyor import merge, safegit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (CURRENT, MAIN_READ, REVIEW_RUN, Fake, Repo, card_json, git,  # noqa: E402,F401
                             is_fetch, saved, sha_read, world)

PIECE = "merge_base_moved"
CODE = "base-moved"
WAIT = "repo-merged-this-pass"
TEXT = "A main andou depois da prova deste card; traga a main com git merge e repita as provas."
URL_OF = {"t_1": "https://github.com/o/r/pull/7", "t_2": "https://github.com/o/r/pull/8",
          "t_3": "https://github.com/o/r/pull/9"}


def settings(mode="on", unprotected=("o/r",), attempts=merge.DEFAULT_MAX_ATTEMPTS):
    return merge.MergeSettings(enabled=True, repos=("o/r",), required_checks={"o/r": ("test",)},
                               unprotected_repos=tuple(unprotected), max_attempts=attempts,
                               v31={PIECE: mode} if mode else None)


class Scene:
    """main M0, then heads built on their own branches, then main M1 (one commit on top of M0)."""

    def __init__(self, tmp_path):
        self.repo = Repo(tmp_path)
        self.m0 = self.repo.on_branch("main", self.repo.base, {"src/m.py": "m = 0\n"})

    def head(self, name, path, start=None):
        git(self.repo.ws, "checkout", "-q", "-B", name, start or self.m0)
        self.repo.write(path, f"{name} = 1\n")
        return self.repo.commit_all(f"work {name}")

    def move_main(self):
        self.m1 = self.repo.on_branch("main", self.m0, {"src/m.py": "m = 1\n"})
        return self.m1

    def take_main(self, head, name):
        """A head that merged the new main (git merge, never a rebase)."""
        git(self.repo.ws, "checkout", "-q", "-B", name, head)
        return self.repo.merge(self.m1)

    def publish(self, main):
        self.repo.push_github(main)
        return sha_read(main)


class RedFake(Fake):
    """The check of the head is red."""

    def __call__(self, argv, stdin=None):
        done = super().__call__(argv, stdin)
        if list(argv)[:2] == ["gh", "api"] and "/check-runs" in argv[-1]:
            data = json.loads(done.stdout)
            data[0]["check_runs"][0]["conclusion"] = "failure"
            return merge.CommandResult(0, json.dumps(data), "")
        return done


class CrossFake(Fake):
    """The pull request comes from a fork."""

    def __call__(self, argv, stdin=None):
        done = super().__call__(argv, stdin)
        if list(argv)[:3] == ["gh", "pr", "view"]:
            data = json.loads(done.stdout)
            data["isCrossRepository"] = True
            return merge.CommandResult(0, json.dumps(data), "")
        return done


def with_url(text, task, url):
    data = json.loads(text)
    data["task"]["id"] = task
    data["runs"][0]["metadata"]["pr"] = url
    return json.dumps(data)


def fake_for(scene, task, head, main_read, **options):
    sub = Fake(with_url(card_json(head, scene.repo.ws, ""), task, URL_OF[task]), head, scene.repo.bare, main_read,
               **options)
    return sub


class Multi:
    """One runner for several cards of the same pass: each call goes to the card it names (task id, PR url or head)."""

    def __init__(self, subs):
        self.subs = dict(subs)
        for sub in self.subs.values():
            sub.spy = types.SimpleNamespace(log=[])
        self.calls = []
        self.spy = CURRENT["spy"]

    def pick(self, argv):
        for task, sub in self.subs.items():
            if task in argv or URL_OF[task] in argv:
                return sub
        for sub in self.subs.values():
            if any(sub.head in part for part in argv):
                return sub
        return next(iter(self.subs.values()))

    def __call__(self, argv, stdin=None):
        argv = list(argv)
        self.calls.append(argv)
        self.spy.log.append(("run", argv, None))
        return self.pick(argv)(argv, stdin)

    def merges(self):
        return [a for a in self.calls if a[:3] == ["gh", "pr", "merge"]]

    def git(self):
        return [a for a in self.calls if a[0] == "git"]

    def tindex(self, predicate):
        found = [n for n, (_, argv, _) in enumerate(self.spy.log) if predicate(argv)]
        return found[0] if found else None


def go(world, runner, cfg, tasks=("t_1",)):
    for task in tasks:
        merge.enqueue(world.root, board="main", task_id=task, run_id=REVIEW_RUN, profile_name="rev")
    return merge.run_queue(world.root, cfg, runner=runner)


def one(world, runner, cfg=None):
    (outcome,) = go(world, runner, cfg or settings())
    return outcome


def entry(world, task, state):
    path = merge.queue_dir(world.root) / state / f"main--{task}--{REVIEW_RUN}.json"
    return json.loads(path.read_text()) if path.exists() else None


def failed_code(world):
    return saved(world.root, "failed")["code"]


def shadow_lines(world):
    path = world.root / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def lines_of(world):
    return [(line["peca"], line["card"], line["codigo"], line["sha"]) for line in shadow_lines(world)]


def stale(tmp_path):
    """main moved to M1 after the head was built: the head does not hold M1."""
    scene = Scene(tmp_path)
    head = scene.head("c1", "src/a.py")
    m1 = scene.move_main()
    return scene, head, scene.publish(m1)


def fresh(tmp_path):
    """main moved to M1 and the head merged it."""
    scene = Scene(tmp_path)
    head = scene.head("c1", "src/a.py")
    scene.move_main()
    head = scene.take_main(head, "c1m")
    return scene, head, scene.publish(scene.m1)


def refused(world, fake, cfg=None):
    outcome = one(world, fake, cfg or settings())
    assert outcome.action == "rejected" and fake.merges() == []
    assert failed_code(world) == CODE and saved(world.root, "failed")["reason"] == merge.REASONS[CODE]
    assert fake.git() == []  # the mirror is read through safegit, never through the queue's runner
    notices = [a[-1] for a in fake.calls if a[0] == "hermes" and "comment" in a]
    assert any(CODE in text and TEXT in text for text in notices)
    return outcome


# 1. The head does not hold the tip of main: refusal, with the fixed text.

def test_1_a_head_without_the_tip_of_main_is_base_moved_and_nothing_is_merged(world, tmp_path):
    scene, head, main_read = stale(tmp_path)
    outcome = refused(world, Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read))
    assert outcome.attempts == 0 and entry(world, "t_1", "pending") is None
    assert shadow_lines(world) == []


def test_1_the_fixed_text_is_the_one_of_the_card_and_holds_no_path_sha_or_repository():
    assert merge.REASONS[CODE] == TEXT
    assert re.fullmatch(r"[a-z]+(-[a-z]+)*", CODE)
    assert "/" not in TEXT and not re.search(r"[0-9a-fA-F]{7,}", TEXT) and "https://" not in TEXT
    assert "o/r" not in TEXT and "acme" not in TEXT


def test_1_the_head_is_read_in_the_mirror_with_is_ancestor_and_no_run_of_github_is_read(world, tmp_path):
    scene, head, main_read = stale(tmp_path)
    main = json.loads(main_read.stdout)["sha"]
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    refused(world, fake)
    asks = [argv for argv in world.spy.calls() if "--is-ancestor" in argv]
    assert asks and all(argv[1].startswith("--git-dir=") and argv[2:5] == ["merge-base", "--is-ancestor", main]
                        and argv[-1] == head for argv in asks)
    assert not any("actions/runs" in part for argv in fake.calls for part in argv)


def test_1_a_red_check_with_a_base_that_moved_is_base_moved_and_reads_no_check(world, tmp_path):
    scene, head, main_read = stale(tmp_path)
    fake = RedFake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    refused(world, fake)
    assert not any("/check-runs" in a[-1] for a in fake.calls if a[:2] == ["gh", "api"])


# 2. The head holds the tip of main: the merge goes on, in the order main -> mirror -> ancestor -> merge.

def test_2_a_head_that_merged_the_new_main_is_merged_after_the_ancestor_check(world, tmp_path):
    scene, head, main_read = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    outcome = one(world, fake)
    assert (outcome.action, outcome.detail) == ("merged", "https://github.com/o/r/pull/7")
    assert fake.merges() and fake.git() == [] and shadow_lines(world) == []
    read = fake.tindex(lambda a: a == MAIN_READ)
    fetch = fake.tindex(lambda a: is_fetch(a))
    ask = fake.tindex(lambda a: "--is-ancestor" in a)
    done = fake.tindex(lambda a: a[:3] == ["gh", "pr", "merge"])
    assert None not in (read, fetch, ask, done) and read < fetch < ask < done


def test_2_a_head_that_is_the_tip_of_main_itself_passes(world, tmp_path):
    scene = Scene(tmp_path)
    main_read = scene.publish(scene.m0)
    fake = Fake(card_json(scene.m0, scene.repo.ws, ""), scene.m0, scene.repo.bare, main_read)
    assert one(world, fake).action == "merged"


def test_2_the_tip_of_main_is_the_one_read_now_not_one_the_head_had_when_it_was_built(world, tmp_path):
    scene = Scene(tmp_path)
    head = scene.head("c1", "src/a.py")
    older = scene.move_main()
    newer = scene.repo.on_branch("main", older, {"src/m.py": "m = 2\n"})
    head_with_older = scene.take_main(head, "c1m")  # holds M1 but not M2
    fake = Fake(card_json(head_with_older, scene.repo.ws, ""), head_with_older, scene.repo.bare, scene.publish(newer))
    refused(world, fake)


# 3. Two or more cards of the same repository in one pass: one merge, the others wait, the main is read again next pass.

def two_cards(tmp_path, second_has_main):
    scene = Scene(tmp_path)
    h1 = scene.head("c1", "src/a.py")
    h2 = scene.head("c2", "src/b.py")
    scene.move_main()
    if second_has_main:
        h2 = scene.take_main(h2, "c2m")
    return scene, h1, h2


def multi(scene, heads, main_sha, tasks):
    read = sha_read(main_sha)
    return Multi({task: fake_for(scene, task, head, read) for task, head in zip(tasks, heads)})


def test_3_the_second_card_of_the_same_pass_waits_without_spending_an_attempt_and_without_failing(world, tmp_path):
    scene, h1, h2 = two_cards(tmp_path, second_has_main=False)
    scene.publish(scene.m0)  # main is still M0 for the first pass: both heads hold it
    runner = multi(scene, (h1, h2), scene.m0, ("t_1", "t_2"))
    first, second = go(world, runner, settings(), tasks=("t_1", "t_2"))
    assert (first.task_id, first.action) == ("t_1", "merged")
    assert (second.task_id, second.action, second.detail, second.attempts) == ("t_2", "waiting", WAIT, 0)
    assert [m[3] for m in runner.merges()] == [URL_OF["t_1"]]
    assert entry(world, "t_2", "pending")["attempts"] == 0
    assert entry(world, "t_2", "failed") is None and entry(world, "t_2", "done") is None
    assert runner.git() == []
    read = runner.tindex(lambda a: a == MAIN_READ)
    done = runner.tindex(lambda a: a[:3] == ["gh", "pr", "merge"])
    assert read < done  # the main of the first card is read before its merge


def test_3_on_the_next_pass_the_main_is_read_again_and_the_waiting_card_is_base_moved(world, tmp_path):
    scene, h1, h2 = two_cards(tmp_path, second_has_main=False)
    scene.publish(scene.m0)
    go(world, multi(scene, (h1, h2), scene.m0, ("t_1", "t_2")), settings(), tasks=("t_1", "t_2"))
    assert entry(world, "t_2", "pending") is not None
    git(scene.repo.bare, "update-ref", "refs/heads/main", scene.m1)
    runner = multi(scene, (h2,), scene.m1, ("t_2",))
    (outcome,) = merge.run_queue(world.root, settings(), runner=runner)
    assert (outcome.task_id, outcome.action) == ("t_2", "rejected") and runner.merges() == []
    assert runner.tindex(lambda a: a == MAIN_READ) is not None
    assert entry(world, "t_2", "failed")["code"] == CODE


def test_3_on_the_next_pass_a_waiting_card_that_took_the_new_main_is_merged(world, tmp_path):
    scene, h1, h2 = two_cards(tmp_path, second_has_main=True)
    scene.publish(scene.m0)
    go(world, multi(scene, (h1, h2), scene.m0, ("t_1", "t_2")), settings(), tasks=("t_1", "t_2"))
    git(scene.repo.bare, "update-ref", "refs/heads/main", scene.m1)
    runner = multi(scene, (h2,), scene.m1, ("t_2",))
    (outcome,) = merge.run_queue(world.root, settings(), runner=runner)
    assert (outcome.task_id, outcome.action) == ("t_2", "merged") and len(runner.merges()) == 1
    assert entry(world, "t_2", "done") is not None


def test_3_three_cards_of_one_repository_in_one_pass_make_one_merge_and_two_waits(world, tmp_path):
    scene = Scene(tmp_path)
    heads = [scene.head(f"c{n}", f"src/f{n}.py") for n in (1, 2, 3)]
    scene.publish(scene.m0)
    runner = multi(scene, heads, scene.m0, ("t_1", "t_2", "t_3"))
    outcomes = go(world, runner, settings(), tasks=("t_1", "t_2", "t_3"))
    assert [(o.action, o.detail) for o in outcomes[1:]] == [("waiting", WAIT)] * 2
    assert outcomes[0].action == "merged" and len(runner.merges()) == 1


def test_3_a_card_that_was_refused_does_not_count_as_a_merge_for_the_next_one(world, tmp_path):
    scene, h1, h2 = two_cards(tmp_path, second_has_main=True)
    scene.publish(scene.m1)
    runner = multi(scene, (h1, h2), scene.m1, ("t_1", "t_2"))
    first, second = go(world, runner, settings(), tasks=("t_1", "t_2"))
    assert (first.action, second.action) == ("rejected", "merged")
    assert entry(world, "t_1", "failed")["code"] == CODE and [m[3] for m in runner.merges()] == [URL_OF["t_2"]]


@pytest.mark.parametrize("mode", ["shadow", "off", None])
def test_3_in_shadow_and_off_nothing_waits_and_both_cards_merge(world, tmp_path, mode):
    scene, h1, h2 = two_cards(tmp_path, second_has_main=False)
    scene.publish(scene.m0)
    runner = multi(scene, (h1, h2), scene.m0, ("t_1", "t_2"))
    outcomes = go(world, runner, settings(mode), tasks=("t_1", "t_2"))
    assert [o.action for o in outcomes] == ["merged", "merged"] and len(runner.merges()) == 2


# 4. Shadow: a line for the refusal that would have happened; the merge goes on.

def test_4_shadow_writes_a_line_for_a_base_that_moved_and_merges(world, tmp_path):
    scene, head, main_read = stale(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    assert one(world, fake, settings("shadow")).action == "merged" and fake.merges()
    assert lines_of(world) == [(PIECE, "t_1", CODE, head)]


def test_4_shadow_writes_nothing_for_a_head_that_holds_main(world, tmp_path):
    scene, head, main_read = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    assert one(world, fake, settings("shadow")).action == "merged"
    assert shadow_lines(world) == []


def test_4_in_shadow_a_failed_read_of_main_is_a_line_and_no_retry(world, tmp_path):
    scene, head, _ = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, merge.CommandResult(1, "", "HTTP 502"))
    assert one(world, fake, settings("shadow")).action == "merged" and fake.merges()
    assert lines_of(world) == [(PIECE, "t_1", "leitura-falhou", head)]


def test_4_in_shadow_a_failed_fetch_of_the_mirror_is_a_line_and_no_retry(world, tmp_path):
    scene, head, main_read = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    assert one(world, fake, settings("shadow")).action == "merged" and fake.merges()
    assert lines_of(world) == [(PIECE, "t_1", "leitura-falhou", head)]


def test_4_in_shadow_a_failed_ancestor_check_is_a_line_and_no_retry(world, tmp_path):
    scene, head, main_read = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if "--is-ancestor" in argv else None
    assert one(world, fake, settings("shadow")).action == "merged" and fake.merges()
    assert lines_of(world) == [(PIECE, "t_1", "leitura-falhou", head)]


# 5. On: a read that fails is today's retry, and nothing is merged.

def test_5_on_a_failed_read_of_main_is_the_retry_main_read_failed(world, tmp_path):
    scene, head, _ = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, merge.CommandResult(1, "", "HTTP 502"))
    outcome = one(world, fake)
    assert (outcome.action, outcome.detail, outcome.attempts) == ("retry", "main-read-failed", 1)
    assert fake.merges() == [] and entry(world, "t_1", "pending")["attempts"] == 1


def test_5_on_a_failed_fetch_of_the_mirror_is_the_retry_mirror_failed(world, tmp_path):
    scene, head, main_read = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    outcome = one(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "mirror-failed") and fake.merges() == []


def test_5_on_an_ancestor_check_that_is_neither_yes_nor_no_is_the_retry_mirror_failed(world, tmp_path):
    scene, head, main_read = fresh(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if "--is-ancestor" in argv else None
    outcome = one(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "mirror-failed") and fake.merges() == []
    assert entry(world, "t_1", "failed") is None


# 6. Where it runs: only a same-repository pull request of a listed repository, and only with the piece on or in shadow.

@pytest.mark.parametrize("mode", [None, "off"])
def test_6_off_is_today_and_reads_nothing(world, tmp_path, mode):
    scene, head, main_read = stale(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    assert one(world, fake, settings(mode)).action == "merged" and fake.merges()
    assert world.spy.calls() == [] and shadow_lines(world) == []


def test_6_a_repository_that_is_not_listed_is_not_checked(world, tmp_path):
    scene, head, main_read = stale(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    assert one(world, fake, settings(unprotected=())).action == "merged"
    assert world.spy.calls() == [] and shadow_lines(world) == []


def test_6_a_pull_request_of_a_fork_is_out(world, tmp_path):
    scene, head, main_read = stale(tmp_path)
    fake = CrossFake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    assert one(world, fake).action == "merged" and world.spy.calls() == []


def test_6_the_other_pieces_stay_as_they_are(world, tmp_path):
    """merge_guard, merge_check_run and the rest are off here: nothing but this piece reads."""
    scene, head, main_read = stale(tmp_path)
    fake = Fake(card_json(head, scene.repo.ws, ""), head, scene.repo.bare, main_read)
    refused(world, fake)
    assert shadow_lines(world) == []
