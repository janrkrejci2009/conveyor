"""Regressions from the second QA round of the three-way TESTS gate.

Binary is judged by the blobs' own bytes, as `git merge-file` judges them, never by how `git diff`
shows the file; and a refusal for a failed read names every commit the gate had already read, also
when the runner raises. Every scenario runs the real git in a throwaway repository under `tmp_path`,
with made-up files.
"""

import subprocess
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import F, GIT_ENV, World, git, lines, main_bottom, runner  # noqa: E402

DATA = "tests/data.bin"


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def merged_world(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    return m, world.merge(m)


def merge_file(cwd, tests, base, main, path):
    """(exit code, blob id) of `git merge-file` on the three sides, computed apart from the gate."""
    ids = [git(cwd, "rev-parse", f"{rev}:{path}") for rev in (tests, base, main)]
    done = subprocess.run(["git", "merge-file", "--object-id", "-p", *ids], cwd=cwd, capture_output=True, env=GIT_ENV)
    blob = subprocess.run(["git", "hash-object", "--stdin"], cwd=cwd, input=done.stdout, capture_output=True,
                          env=GIT_ENV, check=True).stdout.decode().strip()
    return done.returncode, blob


def three_sides(path, base, tests, main, head):
    """main: B. card: T with one parent B. main moves to M; the card merges M and commits `head` as the file.

    Returns (T, M, H). Every side is raw bytes, so a side may hold a NUL byte.
    """
    git(path, "init", "-q", "-b", "main")
    (path / "tests").mkdir()
    (path / DATA).write_bytes(base)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "base")
    git(path, "checkout", "-q", "-b", "card")
    (path / DATA).write_bytes(tests)
    git(path, "commit", "-q", "-am", "tests")
    t = git(path, "rev-parse", "HEAD")
    git(path, "checkout", "-q", "main")
    (path / DATA).write_bytes(main)
    git(path, "commit", "-q", "-am", "main")
    m = git(path, "rev-parse", "HEAD")
    git(path, "checkout", "-q", "card")
    clean = subprocess.run(["git", "merge", "-q", "--no-edit", m], cwd=path, capture_output=True, env=GIT_ENV,
                           check=False).returncode == 0
    (path / DATA).write_bytes(head)
    git(path, "add", "-A")
    git(path, "commit", "-q", "--allow-empty", *(["-m", "after the merge"] if clean else ["--no-edit"]))
    return t, m, git(path, "rev-parse", "HEAD")


def spy(calls, fail=None):
    def raw(argv, stdin=b""):
        calls.append(list(argv))
        if fail and fail[0] in argv:
            if isinstance(fail[1], Exception):
                raise fail[1]
            return types.SimpleNamespace(returncode=fail[1], stdout=fail[2] if len(fail) > 2 else b"")
        return gates.run_bytes(argv, stdin)
    return raw


def merged_file(calls):
    return any("merge-file" in argv for argv in calls)


# Blocker 1: binary is judged by the blobs, not by `git diff`.

def test_a_clean_text_merge_passes_when_diff_calls_the_file_binary_by_size(world):
    _, head = merged_world(world)
    git(world.path, "config", "core.bigFileThreshold", "32")
    assert git(world.path, "diff", "--numstat", "--no-renames", world.base, world.tests, "--", F).startswith("-\t-\t")
    calls = []
    assert world.check(head, raw=spy(calls)) == ""
    assert merged_file(calls)


def test_a_clean_text_merge_passes_when_the_path_is_marked_binary_for_diff(world):
    _, head = merged_world(world)
    (world.path / ".gitattributes").write_text(f"{F} -diff\n")
    assert git(world.path, "diff", "--numstat", "--no-renames", world.base, world.tests, "--", F).startswith("-\t-\t")
    assert world.check(head) == ""


def test_a_real_binary_marked_binary_in_gitattributes_is_unproven_not_an_error(tmp_path):
    t, m, head = three_sides(tmp_path, b"\x00base\n", b"\x00architect\n", b"\x00main\n", b"\x00architect\n")
    (tmp_path / ".gitattributes").write_text("*.bin binary\n")
    assert merge_file(tmp_path, t, git(tmp_path, "rev-parse", f"{t}^"), m, DATA)[0] == 255
    calls = []
    message = gates.tests_refusal(runner, str(tmp_path), t, head, main=m, raw=spy(calls))
    assert "cannot prove" in message and DATA in message
    assert "could not compute" not in message
    assert not merged_file(calls)


@pytest.mark.parametrize("before", [0, 7999])
def test_a_nul_byte_in_the_first_8000_bytes_is_binary(tmp_path, before):
    pad = b"x" * before + b"\x00\n"
    t, m, head = three_sides(tmp_path, pad + lines().encode(), pad + lines({1: "line 01 architect"}).encode(),
                             pad + main_bottom().encode(),
                             pad + lines({1: "line 01 architect", 12: "line 12 main"}).encode())
    assert merge_file(tmp_path, t, git(tmp_path, "rev-parse", f"{t}^"), m, DATA)[0] == 255
    calls = []
    message = gates.tests_refusal(runner, str(tmp_path), t, head, main=m, raw=spy(calls))
    assert "cannot prove" in message and not merged_file(calls)


def test_a_nul_byte_after_the_first_8000_bytes_is_text_and_merges(tmp_path):
    pad = b"x" * 8000 + b"\x00\n"
    t, m, head = three_sides(tmp_path, pad + lines().encode(), pad + lines({1: "line 01 architect"}).encode(),
                             pad + main_bottom().encode(),
                             pad + lines({1: "line 01 architect", 12: "line 12 main"}).encode())
    assert merge_file(tmp_path, t, git(tmp_path, "rev-parse", f"{t}^"), m, DATA) == (
        0, git(tmp_path, "rev-parse", f"{head}:{DATA}"))
    calls = []
    assert gates.tests_refusal(runner, str(tmp_path), t, head, main=m, raw=spy(calls)) == ""
    assert merged_file(calls)


@pytest.mark.parametrize("fail", [("cat-file", 128), ("cat-file", -9), ("cat-file", OSError("boom")),
                                  ("cat-file", 0, b"short")])
def test_a_blob_that_cannot_be_read_is_an_error(world, fail):
    _, head = merged_world(world)
    calls = []
    message = world.check(head, raw=spy(calls, fail))
    assert "could not compute" in message and F in message and "cannot prove" not in message
    assert not merged_file(calls)


# Blocker 2: a failed read names the commits already read, and a read failure is not "no such commit".

def raising_on(word, after=0):
    seen = {"n": 0}

    def run(argv, stdin=None):
        if any(word in part for part in argv):
            seen["n"] += 1
            if seen["n"] > after:
                raise OSError("boom")
        return merge.run_command(argv)
    return run


@pytest.mark.parametrize("word,after", [("--first-parent", 0), ("--is-ancestor", 1), ("--is-ancestor", 2)])
def test_an_exception_after_main_is_known_names_the_base_and_main(world, word, after):
    m, head = merged_world(world)
    message = gates.tests_refusal(raising_on(word, after), str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message
    assert world.base in message and m in message and "unknown" not in message


def test_an_exception_reading_the_main_ref_names_the_base(world):
    _, head = merged_world(world)
    run = raising_on("refs/remotes/origin/main")
    message = gates.tests_refusal(run, str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message and world.base in message


def test_an_exception_reading_the_files_names_the_base(world):
    _, head = merged_world(world)
    message = gates.tests_refusal(raising_on("diff-tree"), str(world.path), world.tests, head, local_main=True)
    assert "could not compute" in message and world.base in message


@pytest.mark.parametrize("code", [128, -9, 129])
def test_a_failed_read_of_an_explicit_main_is_not_called_a_missing_commit(world, code):
    m, head = merged_world(world)

    def run(argv, stdin=None):
        if f"{m}^{{commit}}" in argv:
            return merge.CommandResult(code, "", "")
        return merge.run_command(argv)

    message = gates.tests_refusal(run, str(world.path), world.tests, head, main=m)
    assert "could not compute" in message and m in message and "kanban_request_review again" in message
    assert "is not a commit" not in message


def test_an_exception_reading_an_explicit_main_is_an_error(world):
    m, head = merged_world(world)
    message = gates.tests_refusal(raising_on(f"{m}^{{commit}}"), str(world.path), world.tests, head, main=m)
    assert "could not compute" in message and "is not a commit" not in message


def test_an_explicit_main_that_does_not_exist_is_still_called_missing(world):
    _, head = merged_world(world)
    missing = "e" * 40
    message = gates.tests_refusal(runner, str(world.path), world.tests, head, main=missing)
    assert message.startswith(f"conveyor: the main commit {missing} is not a commit in this repository")
