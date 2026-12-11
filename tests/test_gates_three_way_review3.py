"""Regressions from the third QA round of the three-way TESTS gate: the contract of `raw`.

`raw` carries exactly three read-only git commands: `merge-file`, `hash-object` and `cat-file blob`, and
`cat-file` never reads more than the first 8000 bytes of a blob. Every scenario runs the real git in a
throwaway repository under `tmp_path`, with made-up files.
"""

import io
import subprocess
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import F, World, git, main_bottom, runner  # noqa: E402
from test_gates_three_way_review2 import DATA, three_sides  # noqa: E402

THREE = ("merge-file", "hash-object", "cat-file")


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def merged_world(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    return m, world.merge(m)


def only_the_three(seen):
    """A `raw` that forwards exactly the three allowed commands and refuses every other one."""
    def raw(argv, stdin=b""):
        name = next((word for word in THREE if word in argv), None)
        seen.append(name)
        if name is None:
            return types.SimpleNamespace(returncode=-1, stdout=b"")
        return gates.run_bytes(argv, stdin)
    return raw


# 1. The case of the QA: a runner that sends only the three commands lets the clean merge through.

def test_a_raw_that_forwards_only_the_three_commands_lets_the_clean_merge_pass(world):
    _, head = merged_world(world)
    seen = []
    assert world.check(head, raw=only_the_three(seen)) == ""
    assert sorted(set(seen)) == sorted(THREE)
    assert None not in seen


# 2. Any other command is refused, fail-closed.

@pytest.mark.parametrize("extra", [
    ["status"],
    ["cat-file", "-p", "0" * 40],
    ["cat-file", "blob", "HEAD:file"],
    ["cat-file", "blob", "--textconv", "0" * 40],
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
            return gates.run_bytes(["git", "-C", str(world.path), "status"])
        return gates.run_bytes(argv, stdin)

    message = world.check(head, raw=raw)
    assert "could not compute" in message and message != ""


# 3. A blob bigger than 8000 bytes is never read past its prefix.

class Counting:
    """A stand-in for the process stream that records every read."""

    def __init__(self, blob):
        self.stream, self.sizes, self.total, self.killed = io.BytesIO(blob), [], 0, False

    def read(self, size=-1):
        data = self.stream.read(size)
        self.sizes.append(size)
        self.total += len(data)
        return data


def test_cat_file_reads_only_the_prefix_of_a_big_blob(tmp_path, monkeypatch):
    stream = Counting(b"x" * 100_000)
    state = types.SimpleNamespace(killed=False)

    class Proc:
        stdout = stream

        def __init__(self, argv, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def kill(self):
            state.killed = True

        def wait(self, timeout=None):
            return -9 if state.killed else 0

    monkeypatch.setattr(gates.subprocess, "Popen", Proc)
    done = gates.run_bytes(["git", "-C", str(tmp_path), "cat-file", "blob", "a" * 40])
    assert done.returncode == 0 and done.stdout == b"x" * gates.FIRST_FEW_BYTES
    assert stream.total == gates.FIRST_FEW_BYTES and all(0 < size <= gates.FIRST_FEW_BYTES for size in stream.sizes)
    assert state.killed


def test_cat_file_of_a_small_blob_returns_it_whole_with_its_exit_code(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "f").write_bytes(b"a\x00b\n")
    git(tmp_path, "add", "f")
    oid = git(tmp_path, "rev-parse", ":f")
    done = gates.run_bytes(["git", "-C", str(tmp_path), "cat-file", "blob", oid])
    assert (done.returncode, done.stdout) == (0, b"a\x00b\n")
    missing = gates.run_bytes(["git", "-C", str(tmp_path), "cat-file", "blob", "0" * 40])
    assert missing.returncode != 0 and missing.stdout == b""


def test_a_big_blob_through_the_gate_reads_at_most_the_prefix(tmp_path, monkeypatch):
    body = "".join(f"line {n:04d} " + "x" * 40 + "\n" for n in range(400))
    assert len(body) > 2 * gates.FIRST_FEW_BYTES
    edit = lambda text, n, word: text.replace(f"line {n:04d} ", f"line {n:04d} {word} ", 1)  # noqa: E731
    t, m, head = three_sides(tmp_path, body.encode(), edit(body, 1, "architect").encode(),
                             edit(body, 399, "main").encode(),
                             edit(edit(body, 1, "architect"), 399, "main").encode())
    reads = []
    real = gates._read_prefix

    def watch(argv):
        done = real(argv)
        reads.append(len(done.stdout))
        return done

    monkeypatch.setattr(gates, "_read_prefix", watch)
    assert gates.tests_refusal(runner, str(tmp_path), t, head, main=m) == ""
    assert reads and max(reads) <= gates.FIRST_FEW_BYTES
    assert DATA


def test_a_raw_that_returns_only_the_prefix_of_a_big_blob_is_enough_for_the_gate(tmp_path):
    body = "".join(f"line {n:04d} " + "x" * 40 + "\n" for n in range(400))
    edit = lambda text, n, word: text.replace(f"line {n:04d} ", f"line {n:04d} {word} ", 1)  # noqa: E731
    t, m, head = three_sides(tmp_path, body.encode(), edit(body, 1, "architect").encode(),
                             edit(body, 399, "main").encode(),
                             edit(edit(body, 1, "architect"), 399, "main").encode())
    sizes = []

    def raw(argv, stdin=b""):
        done = gates.run_bytes(argv, stdin)
        if "cat-file" in argv:
            sizes.append(len(done.stdout))
        return done

    assert gates.tests_refusal(runner, str(tmp_path), t, head, main=m, raw=raw) == ""
    assert sizes and set(sizes) == {gates.FIRST_FEW_BYTES}


def test_a_nul_in_the_prefix_of_a_big_blob_is_still_binary(tmp_path):
    pad = b"\x00" + b"x" * 20_000 + b"\n"
    t, m, head = three_sides(tmp_path, pad + b"a\nb\nc\nd\ne\nf\ng\nh\n", pad + b"A\nb\nc\nd\ne\nf\ng\nh\n",
                             pad + b"a\nb\nc\nd\ne\nf\ng\nH\n", pad + b"A\nb\nc\nd\ne\nf\ng\nH\n")
    message = gates.tests_refusal(runner, str(tmp_path), t, head, main=m)
    assert "cannot prove" in message and "could not compute" not in message
