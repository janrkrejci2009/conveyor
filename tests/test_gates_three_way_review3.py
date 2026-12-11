"""The contract of `raw` in the three-way TESTS gate: two read-only git commands, and any failure is a refusal.

`raw` carries exactly `merge-file` and `hash-object`; any other command is refused without running. A binary
file is left to `git merge-file`, which exits non-zero on it, and no command that exits non-zero, is killed or
raises ever lets a file pass. Every scenario runs the real git in a throwaway repository under `tmp_path`,
with made-up files.
"""

import subprocess
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import F, World, main_bottom, runner  # noqa: E402
from test_gates_three_way_review2 import DATA, merge_file, three_sides  # noqa: E402

TWO = ("merge-file", "hash-object")


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def merged_world(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    return m, world.merge(m)


def only_the_two(seen):
    """A `raw` that forwards exactly the two allowed commands and refuses every other one."""
    def raw(argv, stdin=b""):
        name = next((word for word in TWO if word in argv), None)
        seen.append(name)
        if name is None:
            return types.SimpleNamespace(returncode=-1, stdout=b"")
        return gates.run_bytes(argv, stdin)
    return raw


# 4. The clean merge of the QA case passes with a runner that sends only the two commands.

def test_a_raw_that_forwards_only_the_two_commands_lets_the_clean_merge_pass(world):
    _, head = merged_world(world)
    seen = []
    assert world.check(head, raw=only_the_two(seen)) == ""
    assert sorted(set(seen)) == sorted(TWO) and None not in seen


def test_the_gate_never_asks_raw_for_cat_file(world):
    _, head = merged_world(world)
    calls = []

    def raw(argv, stdin=b""):
        calls.append(list(argv))
        return gates.run_bytes(argv, stdin)

    assert world.check(head, raw=raw) == ""
    assert not any("cat-file" in argv for argv in calls)
    assert not hasattr(gates, "_read_prefix") and not hasattr(gates, "FIRST_FEW_BYTES")


# 1. `cat-file` and every other command are refused, fail-closed.

@pytest.mark.parametrize("extra", [
    ["status"],
    ["cat-file", "blob", "0" * 40],
    ["cat-file", "-p", "0" * 40],
    ["hash-object", "-w", "--stdin"],
    ["hash-object", "--stdin", "--path=x"],
    ["merge-file", "--object-id", "-p", "0" * 40, "0" * 40],
    ["merge-file", "-p", "a", "b", "c"],
    ["merge-file", "--object-id", "-p", "0" * 40, "0" * 40, "0" * 40, "0" * 40],
    ["update-ref", "refs/heads/x", "0" * 40],
])
def test_run_bytes_refuses_any_other_command_without_running_it(tmp_path, monkeypatch, extra):
    ran = []
    monkeypatch.setattr(gates.subprocess, "run", lambda *a, **k: ran.append(a) or None)
    monkeypatch.setattr(gates.subprocess, "Popen", lambda *a, **k: ran.append(a) or None)
    done = gates.run_bytes(["git", "-C", str(tmp_path), *extra], b"data")
    assert done.returncode == -1 and done.stdout == b"" and not ran


@pytest.mark.parametrize("argv", [["cat"], ["sh", "-c", "echo hi"], ["git", "status"], [], "git status", None])
def test_run_bytes_refuses_a_command_that_is_not_git_dash_c(argv):
    done = gates.run_bytes(argv)
    assert done.returncode == -1 and done.stdout == b""


def test_a_refused_command_in_raw_is_could_not_compute_and_never_accepts(world):
    _, head = merged_world(world)

    def raw(argv, stdin=b""):
        if "hash-object" in argv:
            return gates.run_bytes(["git", "-C", str(world.path), "cat-file", "blob", "0" * 40])
        return gates.run_bytes(argv, stdin)

    message = world.check(head, raw=raw)
    assert "could not compute" in message and message != ""


# 2. A binary test file main changed is refused by `git merge-file`: "could not compute", with the real git.

@pytest.mark.parametrize("nul_at,binary", [(0, True), (7999, True), (20_000, False)])
def test_a_nul_byte_makes_merge_file_refuse_and_the_gate_could_not_compute(tmp_path, nul_at, binary):
    pad = b"x" * nul_at + b"\x00\n"
    t, m, head = three_sides(tmp_path, pad + b"a\nb\nc\nd\ne\nf\ng\nh\n", pad + b"A\nb\nc\nd\ne\nf\ng\nh\n",
                             pad + b"a\nb\nc\nd\ne\nf\ng\nH\n", pad + b"A\nb\nc\nd\ne\nf\ng\nH\n")
    base = subprocess.run(["git", "rev-parse", f"{t}^"], cwd=tmp_path, capture_output=True, text=True,
                          check=True).stdout.strip()
    assert (merge_file(tmp_path, t, base, m, DATA)[0] != 0) is binary
    message = gates.tests_refusal(runner, str(tmp_path), t, head, main=m)
    if binary:
        assert "could not compute" in message and DATA in message and "cannot prove" not in message
    else:
        assert message == ""


def test_a_binary_test_file_marked_binary_in_gitattributes_is_could_not_compute(tmp_path):
    t, m, head = three_sides(tmp_path, b"\x00base\n", b"\x00architect\n", b"\x00main\n", b"\x00architect\n")
    (tmp_path / ".gitattributes").write_text("*.bin binary\n")
    message = gates.tests_refusal(runner, str(tmp_path), t, head, main=m)
    assert "could not compute" in message and DATA in message and "cannot prove" not in message


# 3. A runner that returns the whole output and a non-zero exit is refused, never accepted.

@pytest.mark.parametrize("command", ["merge-file", "hash-object"])
@pytest.mark.parametrize("code", [128, 255, -9, 129])
def test_a_command_with_full_output_and_a_failing_exit_is_could_not_compute(world, command, code):
    _, head = merged_world(world)

    def raw(argv, stdin=b""):
        done = gates.run_bytes(argv, stdin)
        if command in argv:
            return types.SimpleNamespace(returncode=code, stdout=done.stdout)
        return done

    message = world.check(head, raw=raw)
    assert "could not compute" in message and F in message and "cannot prove" not in message


@pytest.mark.parametrize("command", ["merge-file", "hash-object"])
def test_a_command_that_raises_is_could_not_compute(world, command):
    _, head = merged_world(world)

    def raw(argv, stdin=b""):
        if command in argv:
            raise OSError("boom")
        return gates.run_bytes(argv, stdin)

    assert "could not compute" in world.check(head, raw=raw)


def test_hash_object_with_empty_output_is_could_not_compute(world):
    _, head = merged_world(world)

    def raw(argv, stdin=b""):
        if "hash-object" in argv:
            return types.SimpleNamespace(returncode=0, stdout=b"")
        return gates.run_bytes(argv, stdin)

    assert "could not compute" in world.check(head, raw=raw)
