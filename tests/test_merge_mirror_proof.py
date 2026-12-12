"""Acceptance tests of "Git blindado na fila 3/3": the merge queue proves the Architect's tests in the queue's mirror.

Before `gh pr merge`, the proof of a card with a TESTS field never runs git in the card's workspace: the queue
makes the mirror of the repository (`mirror.ensure`), fetches the main read on GitHub and the approved head by sha
(`mirror.fetch`, one git call through `safegit.run`), checks that both commits are in the mirror, and only then runs
`gates.tests_refusal` on the mirror. A failed fetch, a missing commit or a mirror that cannot be trusted is the
retry `mirror-failed`; a sha that is not 40 lowercase hex characters is `mirror-failed` with no git at all.

Fixtures are made up; the fake runner, the `world` fixture and its spy on `safegit.run` come from
tests/test_merge_main.py. No real data.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

from conveyor import checkout, merge, mirror

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (F, Fake, Repo, card_json, fetched_shas, forged_local_main, git, gh_merge,  # noqa: E402, F401
                             legit, lines, mirror_fetches, run, saved, sha_read, world)

ROOT = Path(__file__).resolve().parents[1]
GONE = ("tests-unproven", "main-fetch-failed")


def mirror_of(world):
    return mirror.path(world.root, "o", "r")


def plain(*args):
    """Test setup and checks only: plain git, never through safegit."""
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=False,
                          env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"})
    return done


def hostile(repo, tmp_path):
    """A workspace whose shared config runs a program when git reads it: the repro of the Security review."""
    marker = tmp_path / "marker"
    script = tmp_path / "touch.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for name in ("reference-transaction", "post-checkout", "post-merge", "pre-auto-gc", "post-fetch"):
        (hooks / name).write_text(f"#!/bin/sh\ntouch {marker}\n")
        (hooks / name).chmod(0o755)
    for original in ("https://github.com/o/r.git", str(tmp_path / "github.git")):
        git(repo.ws, "config", "--local", f"url.ext::{script}.insteadOf", original)
    git(repo.ws, "config", "--local", "protocol.ext.allow", "always")
    git(repo.ws, "config", "--local", "core.hooksPath", str(hooks))
    git(repo.ws, "config", "--local", "core.fsmonitor", str(script))
    git(repo.ws, "config", "--local", "core.sshCommand", str(script))
    return marker


# 1. The repro of the Security review: a hostile workspace is never touched by the proof.

def test_1_a_hostile_workspace_config_never_runs_and_the_proof_still_decides(world, tmp_path, monkeypatch):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    marker = hostile(repo, tmp_path)
    # The sync after the merge has its own tests (tests/test_checkout.py); here only the proof's phase is looked at.
    monkeypatch.setattr(merge.checkout, "sync", lambda *args, **kwargs: checkout.Sync("current"))
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    assert saved(world.root, "done")["tests_check"] == "proven"
    assert not marker.exists()
    assert fake.git() == []
    common = git(repo.ws, "rev-parse", "--path-format=absolute", "--git-common-dir")
    calls = world.spy.calls()
    assert calls
    assert not [argv for argv in calls if str(repo.ws) in " ".join(argv) or common in " ".join(argv)]
    # Every git command that names a directory with -C names the mirror, nothing else.
    roots = {argv[argv.index("-C") + 1] for argv in calls if "-C" in argv}
    assert roots <= {str(mirror_of(world))}


def test_1_a_hostile_workspace_does_not_change_the_refusal_of_a_changed_test(world, tmp_path, monkeypatch):
    repo = Repo(tmp_path)
    m, head = forged_local_main(repo)
    marker = hostile(repo, tmp_path)
    monkeypatch.setattr(merge.checkout, "sync", lambda *args, **kwargs: checkout.Sync("current"))
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    assert saved(world.root, "failed")["code"] == "tests-changed"
    assert not marker.exists()


# 2. Positive control: an empty mirror is filled by sha, with no ref and no FETCH_HEAD, and the verdict is right.

def check_by_sha_fetch(world, repo, m, head):
    held = mirror_of(world)
    fetches = mirror_fetches(world.spy.calls())
    assert fetches
    assert fetched_shas(world.spy.calls()) == {m, head}
    for argv in fetches:
        assert "--no-write-fetch-head" in argv and "--no-tags" in argv
        url = str(repo.bare)
        assert url in argv
        operands = argv[argv.index(url) + 1:]
        assert operands and all(re.fullmatch("[0-9a-f]{40}", operand) for operand in operands)
    assert plain("--git-dir", str(held), "for-each-ref").stdout == ""
    assert not (held / "FETCH_HEAD").exists()
    for sha in (m, head):
        assert plain("--git-dir", str(held), "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def test_2_an_empty_mirror_is_filled_by_sha_and_the_proof_passes(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    assert not mirror_of(world).exists()
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert fake.merges() == [gh_merge(head)]
    check_by_sha_fetch(world, repo, m, head)


def test_2_an_empty_mirror_is_filled_by_sha_and_the_proof_refuses_a_changed_test(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = forged_local_main(repo)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "rejected"
    assert fake.merges() == []
    assert saved(world.root, "failed")["code"] == "tests-changed"
    check_by_sha_fetch(world, repo, m, head)


# 3. A sha that is not 40 lowercase hex characters never reaches git: mirror-failed, no mirror, no fetch.

def test_3_an_uppercase_approved_head_is_mirror_failed_without_any_git(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    shouted = head.upper()
    fake = Fake(card_json(shouted, repo.ws, repo.tests), shouted, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "mirror-failed")
    assert fake.merges() == []
    assert fake.git() == [] and world.spy.calls() == []
    assert not mirror_of(world).exists()
    assert saved(world.root, "pending")["last_error"] == "mirror-failed"


# 4. A mirror that cannot be trusted is mirror-failed too: nothing is fetched and nothing is merged.

def test_4_a_mirror_that_is_a_symlink_is_mirror_failed_and_nothing_is_fetched(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    held = mirror_of(world)
    held.parent.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    held.symlink_to(elsewhere)
    fake = Fake(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert (outcome.action, outcome.detail) == ("retry", "mirror-failed")
    assert fake.merges() == [] and fake.git() == []
    assert mirror_fetches(world.spy.calls()) == []
    assert list(elsewhere.iterdir()) == []


# 5. What does not change: run_command, and the card without a TESTS field.

def test_5_run_command_gives_no_environment_of_its_own(monkeypatch):
    seen = []
    real = subprocess.run

    def recording(argv, *args, **kwargs):
        seen.append((list(argv), kwargs))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording)
    done = merge.run_command(["git", "--version"])
    assert done.returncode == 0 and done.stdout.startswith("git version")
    assert len(seen) == 1 and "env" not in seen[0][1]


def test_5_a_card_without_tests_never_makes_the_mirror(world, tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    fake = Fake(card_json(head, repo.ws, ""), head, repo.bare, sha_read(m))
    outcome = run(world, fake)
    assert outcome.action == "merged"
    assert not [argv for argv in world.spy.calls() if "--git-dir=" + str(mirror_of(world)) in argv]
    assert saved(world.root, "done")["tests_check"] == "no-tests-field"


# 6. The code and the docs say the same thing: the new reason is documented and the old workspace code is gone.

def test_6_the_old_workspace_helpers_are_gone():
    assert not hasattr(merge, "_fetch_missing")
    assert not hasattr(merge, "_has_commit")


def test_6_the_docs_name_the_codes_of_the_proof_and_no_code_that_is_gone():
    text = (ROOT / "docs" / "merge.md").read_text(encoding="utf-8")
    for code in ("tests-changed", "main-read-failed", "mirror-failed"):
        assert f"`{code}`" in text, code
    assert re.search(r"(?i)architect's tests", text)
    assert re.search(r"(?i)mirror", text)
    for path in [*sorted((ROOT / "docs").glob("*.md")), ROOT / "README.md", ROOT / "CHANGELOG.md"]:
        body = path.read_text(encoding="utf-8")
        for code in GONE:
            assert code not in body, (path.name, code)


def test_6_the_changelog_says_the_proof_runs_in_the_mirror():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "mirror-failed" in text
