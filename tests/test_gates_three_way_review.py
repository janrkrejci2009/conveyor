"""Regressions from the first QA round of the three-way TESTS gate.

Every scenario runs the real git in a throwaway repository under `tmp_path`, with made-up files.
"""

import subprocess
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import F, G, GIT_ENV, World, git, lines, main_bottom, old_message, runner  # noqa: E402

MISSING = "f" * 40


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def merged_world(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    return m, world.merge(m)


def root_tests(path):
    """A repository whose first commit is the Architect's tests commit, and nothing on top of it."""
    git(path, "init", "-q", "-b", "card")
    (path / "tests").mkdir()
    (path / F).write_text("def test_one():\n    assert True\n")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "acceptance tests")
    return git(path, "rev-parse", "HEAD")


# Blocker 1: an explicit main that does not resolve is refused, even when T is a root commit.

def test_a_missing_explicit_main_is_refused_for_a_root_tests_commit(tmp_path):
    tests = root_tests(tmp_path)
    assert subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{MISSING}^{{commit}}"], cwd=tmp_path,
                          capture_output=True, env=GIT_ENV, check=False).returncode != 0
    message = gates.tests_refusal(runner, str(tmp_path), tests, tests, main=MISSING)
    assert message.startswith(f"conveyor: the main commit {MISSING} is not a commit in this repository")
    assert "kanban_block" in message


def test_a_valid_explicit_main_keeps_the_old_rule_for_a_root_tests_commit(tmp_path):
    tests = root_tests(tmp_path)
    assert gates.tests_refusal(runner, str(tmp_path), tests, tests, main=tests) == ""
    (tmp_path / F).write_text("def test_one():\n    assert False\n")
    git(tmp_path, "commit", "-q", "-am", "edit")
    head = git(tmp_path, "rev-parse", "HEAD")
    message = gates.tests_refusal(runner, str(tmp_path), tests, head, main=tests)
    assert message.startswith(f"conveyor: the Architect's tests (commit {tests}) differ in your commit {head}: {F}.")


def test_a_root_tests_commit_without_options_keeps_the_old_rule(tmp_path):
    tests = root_tests(tmp_path)
    assert gates.tests_refusal(runner, str(tmp_path), tests, tests) == ""


# Blocker 2: a merge-file process that fails is an error, even when the path looks binary to `git diff`.

def killed_merge(argv, stdin=b""):
    if "merge-file" in argv:
        return types.SimpleNamespace(returncode=-9, stdout=b"")
    return gates.run_bytes(argv, stdin)


def test_a_killed_merge_of_a_path_marked_not_diffable_is_an_error_not_unproven(world):
    _, head = merged_world(world)
    (world.path / ".gitattributes").write_text(f"{F} -diff\n")
    assert git(world.path, "diff", "--numstat", world.base, world.tests, "--", F).startswith("-\t-\t")
    assert world.check(head) == ""
    message = world.check(head, raw=killed_merge)
    assert "could not compute" in message and F in message
    assert "cannot prove" not in message


@pytest.mark.parametrize("code", [255, 128, -9, -1])
def test_a_failed_merge_process_of_a_text_file_is_an_error(world, code):
    _, head = merged_world(world)

    def raw(argv, stdin=b""):
        if "merge-file" in argv:
            return types.SimpleNamespace(returncode=code, stdout=b"")
        return gates.run_bytes(argv, stdin)

    message = world.check(head, raw=raw)
    assert "could not compute" in message and "cannot prove" not in message


def test_a_binary_file_is_unproven_without_running_merge_file(tmp_path):
    data = "tests/data.bin"
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "tests").mkdir()
    (tmp_path / data).write_bytes(b"\x00\x01base\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "card")
    (tmp_path / data).write_bytes(b"\x00\x01architect\n")
    git(tmp_path, "commit", "-q", "-am", "tests")
    tests = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "-q", "main")
    (tmp_path / data).write_bytes(b"\x00\x01main\n")
    git(tmp_path, "commit", "-q", "-am", "main")
    m = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "-q", "card")
    subprocess.run(["git", "merge", "-q", "--no-edit", m], cwd=tmp_path, capture_output=True, env=GIT_ENV,
                   check=False)
    (tmp_path / data).write_bytes(b"\x00\x01architect\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "--no-edit")
    head = git(tmp_path, "rev-parse", "HEAD")
    calls = []

    def raw(argv, stdin=b""):
        calls.append(list(argv))
        if "merge-file" in argv:
            return types.SimpleNamespace(returncode=-9, stdout=b"")
        return gates.run_bytes(argv, stdin)

    message = gates.tests_refusal(runner, str(tmp_path), tests, head, main=m, raw=raw)
    assert "cannot prove" in message and data in message and "could not compute" not in message
    assert not any("merge-file" in argv for argv in calls)


def test_an_unreadable_blob_size_is_an_error(world):
    _, head = merged_world(world)

    def run(argv, stdin=None):
        if "cat-file" in argv:
            return merge.CommandResult(128, "", "")
        return merge.run_command(argv)

    message = gates.tests_refusal(run, str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message and F in message


# Blocker 3: a failed read is an error, and the refusal keeps the commits already read.

def failing_on(word, code=128):
    def run(argv, stdin=None):
        if word in argv:
            return merge.CommandResult(code, "", "")
        return merge.run_command(argv)
    return run


def test_an_unreadable_file_list_is_an_error_in_the_three_way_rule(world):
    _, head = merged_world(world)
    message = gates.tests_refusal(failing_on("diff-tree"), str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message and "kanban_request_review again" in message
    assert "changes no file" not in message
    assert world.base in message


def test_an_unreadable_file_list_keeps_todays_message_without_options(world):
    _, head = merged_world(world)
    message = gates.tests_refusal(failing_on("diff-tree"), str(world.path), world.tests, head)
    assert message == (f"conveyor: the TESTS commit {world.tests} changes no file, so there are no tests to keep. "
                       "Post a kanban_comment for the Architect and call kanban_block.")


def test_an_empty_tests_commit_keeps_the_no_file_refusal_in_the_three_way_rule(world):
    git(world.path, "checkout", "-q", "-b", "empty", world.base)
    empty = world.commit_all("no change")
    message = gates.tests_refusal(runner, str(world.path), empty, empty, local_main=True)
    assert "changes no file" in message and "could not compute" not in message


@pytest.mark.parametrize("step", ["--first-parent", "ancestor-1", "ancestor-2"])
def test_a_read_that_fails_after_main_is_known_names_that_main(world, step):
    m, head = merged_world(world)
    seen = {"n": 0}

    def run(argv, stdin=None):
        if step == "--first-parent" and "--first-parent" in argv:
            return merge.CommandResult(128, "", "")
        if step.startswith("ancestor") and "--is-ancestor" in argv:
            seen["n"] += 1
            if seen["n"] == int(step[-1]) + 1:
                return merge.CommandResult(128, "", "")
        return merge.run_command(argv)

    message = gates.tests_refusal(run, str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message
    assert m in message and "unknown" not in message
    assert world.base in message


def test_a_failed_merge_base_still_names_main_as_unknown(world):
    _, head = merged_world(world)
    message = gates.tests_refusal(failing_on("--all"), str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message and "unknown" in message


def test_without_options_the_old_message_is_word_for_word(world):
    _, head = merged_world(world)
    assert gates.tests_refusal(runner, str(world.path), world.tests, head) == old_message(world, head, F)
    assert G not in old_message(world, head, F)
