"""Failure cases of the three-way TESTS gate that the acceptance tests of the card do not reach.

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


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def merged_world(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    return m, world.merge(m)


def git_failing(word, code=128):
    """A text runner that answers `code` for the first git call that names `word`, and runs the rest."""
    def run(argv, stdin=None):
        if word in argv:
            return merge.CommandResult(code, "", "")
        return merge.run_command(argv)
    return run


def test_run_bytes_keeps_raw_bytes_in_and_out(tmp_path):
    data = b"a\r\nb\x00c\xff\n"
    done = gates.run_bytes(["git", "-C", str(tmp_path), "hash-object", "--stdin"], data)
    expected = subprocess.run(["git", "hash-object", "--stdin"], input=data, capture_output=True, check=True)
    assert done.returncode == 0 and done.stdout == expected.stdout


def test_run_bytes_reports_a_command_that_cannot_start(tmp_path):
    done = gates.run_bytes(["git", "-C", str(tmp_path / "missing"), "hash-object", "--stdin"], b"x")
    assert done.returncode != 0 and done.stdout == b""
    done = gates.run_bytes(["/nonexistent/conveyor-no-such-command"])
    assert done.returncode == -1 and done.stdout == b""


def test_a_main_that_is_not_a_sha_is_refused_and_never_reaches_git(world):
    calls = []

    def text(argv, stdin=None):
        calls.append(list(argv))
        return merge.run_command(argv)

    message = gates.tests_refusal(text, str(world.path), world.tests, world.work, main="--output=/tmp/x")
    assert message.startswith("conveyor: the main commit unknown is not a commit")
    assert not any(any("--output" in part for part in argv) for argv in calls)


def test_an_unreadable_main_ref_is_an_error_not_the_old_rule(world):
    _, head = merged_world(world)
    message = gates.tests_refusal(git_failing("refs/remotes/origin/main^{commit}"), str(world.path), world.tests,
                                  head, local_main=True)
    assert "could not compute" in message and "kanban_block" in message
    assert message != old_message(world, head, F)


@pytest.mark.parametrize("word", ["--first-parent", "--all", "--parents"])
def test_an_unreadable_topology_is_an_error_not_the_old_rule(world, word):
    _, head = merged_world(world)
    message = gates.tests_refusal(git_failing(word), str(world.path), world.tests, head, local_main=True)
    assert message.startswith("conveyor: ") and "could not compute" in message
    assert message != old_message(world, head, F)


def test_an_unreadable_ancestry_check_is_an_error(world):
    _, head = merged_world(world)
    calls = {"n": 0}

    def run(argv, stdin=None):
        if "--is-ancestor" in argv:
            calls["n"] += 1
            if calls["n"] == 2:
                return merge.CommandResult(128, "", "")
        return merge.run_command(argv)

    message = gates.tests_refusal(run, str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message


def test_main_with_no_common_history_falls_back_to_the_old_rule(world):
    _, head = merged_world(world)
    git(world.path, "checkout", "-q", "--orphan", "lonely")
    git(world.path, "rm", "-rq", "--cached", ".")
    (world.path / "lonely.txt").write_text("x\n")
    git(world.path, "add", "lonely.txt")
    git(world.path, "commit", "-q", "-m", "lonely")
    world.publish(git(world.path, "rev-parse", "HEAD"))
    git(world.path, "checkout", "-q", "-f", "card")
    assert world.check(head) == old_message(world, head, F)


def test_a_failing_ls_tree_is_an_error_for_that_file_only(world):
    head = merged_world(world)[1]
    head = world.commit(G, lines({1: "line 01 changed"}))

    def run(argv, stdin=None):
        if "ls-tree" in argv and argv[-1] == F:
            return merge.CommandResult(128, "", "")
        return merge.run_command(argv)

    message = gates.tests_refusal(run, str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message and F in message
    assert G in message and f"git checkout {world.tests} -- <path>" in message


def test_a_binary_file_main_changed_is_refused_by_merge_file_as_could_not_compute(tmp_path):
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
    git(tmp_path, "update-ref", "refs/remotes/origin/main", m)
    git(tmp_path, "checkout", "-q", "card")
    assert subprocess.run(["git", "merge", "-q", "--no-edit", m], cwd=tmp_path, capture_output=True,
                          env=GIT_ENV, check=False).returncode != 0
    (tmp_path / data).write_bytes(b"\x00\x01architect\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "--no-edit")
    head = git(tmp_path, "rev-parse", "HEAD")
    message = gates.tests_refusal(runner, str(tmp_path), tests, head, local_main=True)
    assert "could not compute" in message and data in message
    assert "cannot prove" not in message


def test_a_conflict_code_from_merge_file_is_unproven_and_a_code_above_127_is_an_error(world):
    m = world.on_main({F: lines({1: "line 01 architect"})})
    world.publish(m)
    head = world.merge(m)

    def answer(code):
        def raw(argv, stdin=b""):
            if "merge-file" in argv:
                return types.SimpleNamespace(returncode=code, stdout=b"")
            return gates.run_bytes(argv, stdin)
        return raw

    assert "cannot prove" in world.check(head, raw=answer(127))
    assert "could not compute" in world.check(head, raw=answer(128))
    assert "could not compute" in world.check(head, raw=answer(-9))


def test_a_malformed_hash_is_an_error(world):
    head = merged_world(world)[1]

    def raw(argv, stdin=b""):
        if "hash-object" in argv:
            return types.SimpleNamespace(returncode=0, stdout=b"not a hash\n")
        return gates.run_bytes(argv, stdin)

    assert "could not compute" in world.check(head, raw=raw)


def test_the_gate_gives_the_same_answer_twice(world):
    head = merged_world(world)[1]
    assert world.check(head) == world.check(head) == ""
    bad = world.commit(F, main_bottom())
    assert world.check(bad) == world.check(bad) != ""


def test_the_listed_paths_never_pass_eight_in_total_and_an_unlisted_kind_keeps_its_instruction(tmp_path):
    world = World(tmp_path, extra=9)
    m = world.on_main({F: lines({1: "line 01 main"}), G: main_bottom()})
    world.publish(m)
    world.merge_resolving(m, {F: lines({1: "line 01 architect"})})
    for name in world.extras:
        world.write(name, "def test_extra():\n    assert True\n")
    world.write(G, lines({1: "line 01 architect"}))
    head = world.commit_all("edit")
    message = world.check(head)
    listed = [name for name in [*world.extras, F, G] if name in message]
    assert len(listed) == 8
    assert listed == world.extras[:8]
    assert ": " + ", ".join(world.extras[:8]) + " and 1 more." in message
    assert message.count("1 more, not listed") == 2
    assert "git merge-file --object-id -p" in message and "cannot prove" in message
    assert f"git checkout {world.tests} -- <path>" in message
