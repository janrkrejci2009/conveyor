"""QA round 2 of "Testes congelados com a main 2/2": the proof's git option stays in the proof's children.

The merge proof turns replacement objects off (`GIT_NO_REPLACE_OBJECTS=1`). The option must reach every
git child of the proof and nothing else: the merge queue runs on a thread of the dispatcher, so writing
it into `os.environ` would leak it into any process the dispatcher starts while the proof runs.
Fixtures are made up; the repository and the fake runner come from tests/test_merge_main.py.
"""

import ast
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import conveyor
from conveyor import gates, merge, safegit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import MAIN_READ, Fake, Repo, card_json, legit, run, sha_read, world  # noqa: E402, F401

NAME = "GIT_NO_REPLACE_OBJECTS"
MERGE_PY = Path(merge.__file__)
WRITERS = {"pop", "update", "setdefault", "clear", "popitem", "__setitem__", "__delitem__"}


def _is_environ(node):
    return (isinstance(node, ast.Attribute) and node.attr == "environ"
            and isinstance(node.value, ast.Name) and node.value.id == "os")


def environ_writes(tree):
    """Each line of the module that writes os.environ (item, method, or os.putenv/os.unsetenv)."""
    found = []
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, (ast.Assign, ast.Delete)):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        for target in targets:
            if _is_environ(target) or (isinstance(target, ast.Subscript) and _is_environ(target.value)):
                found.append(node.lineno)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            func = node.func
            if func.attr in WRITERS and _is_environ(func.value):
                found.append(node.lineno)
            if func.attr in ("putenv", "unsetenv") and isinstance(func.value, ast.Name) and func.value.id == "os":
                found.append(node.lineno)
    return sorted(found)


def probe():
    """What an unrelated child process of this process sees for the option ("-" when absent)."""
    code = f"import os; print(os.environ.get({NAME!r}, '-'))"
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()


def legit_world(tmp_path):
    repo = Repo(tmp_path)
    m, head = legit(repo)
    repo.push_github(m)
    return repo, m, head


class Paused(Fake):
    """The fake of tests/test_merge_main.py, holding the merge at one command until the test releases it."""

    def __init__(self, *args, pause_at, **kwargs):
        super().__init__(*args, **kwargs)
        self.pause_at = pause_at
        self.reached, self.release = threading.Event(), threading.Event()

    def __call__(self, argv, stdin=None):
        if self.pause_at(list(argv)) and not self.reached.is_set():
            self.reached.set()
            assert self.release.wait(60), "the test never released the merge"
        return super().__call__(argv, stdin)


# 1. merge.py never writes os.environ.

def test_1_merge_py_never_writes_os_environ():
    assert environ_writes(ast.parse(MERGE_PY.read_text(encoding="utf-8"))) == []


def test_1_the_check_finds_each_kind_of_write():
    sample = ("import os\nos.environ['A'] = '1'\nos.environ.pop('A')\ndel os.environ['A']\n"
              "os.environ.update(A='1')\nos.putenv('A', '1')\nos.environ = {}\nos.environ.get('A')\n")
    assert environ_writes(ast.parse(sample)) == [2, 3, 4, 5, 6, 7]


# 2. A process the dispatcher starts while the proof runs does not get the option.

@pytest.mark.parametrize("where", ["main-read", "mirror-fetch"])
def test_2_an_unrelated_child_never_sees_the_option_while_the_proof_runs(world, tmp_path, monkeypatch, where):
    monkeypatch.delenv(NAME, raising=False)
    repo, m, head = legit_world(tmp_path)
    pause_at = (lambda argv: argv == MAIN_READ) if where == "main-read" else (lambda argv: False)
    fake = Paused(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m), pause_at=pause_at)
    if where == "mirror-fetch":
        def hold(argv, env):
            if len(argv) > 2 and argv[1].startswith("--git-dir=") and argv[2] == "fetch" and not fake.reached.is_set():
                fake.reached.set()
                assert fake.release.wait(60), "the test never released the merge"
        world.spy.hook = hold
    outcomes = []
    before = probe()
    thread = conveyor._spawn(lambda: outcomes.append(run(world, fake)))
    try:
        assert fake.reached.wait(60), "the merge never reached the pause"
        during = probe()
    finally:
        fake.release.set()
        thread.join(120)
    after = probe()
    assert [o.action for o in outcomes] == ["merged"]
    assert (before, during, after) == ("-", "-", "-")


# 3. Every git child of the proof gets the option; git children outside the proof do not.

def test_3_every_git_child_of_the_proof_gets_the_option(world, tmp_path, monkeypatch):
    monkeypatch.delenv(NAME, raising=False)
    repo, m, head = legit_world(tmp_path)
    log = []
    real_run = subprocess.run

    def recording_run(argv, *args, **kwargs):
        argv = list(argv)
        if argv and argv[0] == "git":
            env = kwargs.get("env")
            log.append(("git", argv, dict(env) if env is not None else None))
        return real_run(argv, *args, **kwargs)

    class Marking(Fake):
        def __call__(self, argv, stdin=None):
            argv = list(argv)
            if argv == MAIN_READ:
                log.append(("mark", "read", None))
            if argv[:3] == ["gh", "pr", "merge"]:
                log.append(("mark", "merge", None))
            return super().__call__(argv, stdin)

    monkeypatch.setattr(subprocess, "run", recording_run)
    fake = Marking(card_json(head, repo.ws, repo.tests), head, repo.bare, sha_read(m))
    assert run(world, fake).action == "merged"
    marks = [n for n, (kind, what, _) in enumerate(log) if kind == "mark"]
    assert [log[n][1] for n in marks] == ["read", "merge"]
    proof = [(argv, env) for kind, argv, env in log[marks[0] + 1:marks[1]] if kind == "git"]
    commands = [" ".join(argv) for argv, _ in proof]
    for expected in ("--is-bare-repository", " fetch ", "cat-file -e", "merge-file --object-id -p", "hash-object --stdin"):
        assert any(expected in command for command in commands), expected
    assert any(repo.tests in " ".join(argv) for argv, _ in proof)
    missing = [" ".join(argv) for argv, env in proof if env is None or env.get(NAME) != "1"]
    assert missing == []
    # Every proof child runs in the safegit environment (minimal, with its own config), never in the parent's.
    unsafe = [" ".join(argv) for argv, env in proof if "GIT_CONFIG_COUNT" not in env or "GH_TOKEN" in env]
    assert unsafe == []
    assert not [c for c in commands if str(repo.ws) in c]
    # The checkout's own git children (safegit) build a minimal environment of their own, which carries the option
    # by design; only a child that got it from the proof's environment (no safegit config) is a leak.
    outside = [" ".join(argv) for kind, argv, env in log[:marks[0]] + log[marks[1] + 1:]
               if kind == "git" and env is not None and NAME in env and "GIT_CONFIG_COUNT" not in env]
    assert outside == []
    assert probe() == "-"


def test_3_a_git_child_outside_the_proof_gets_no_environment_of_its_own():
    assert merge._child_env(["git", "status"]) is None
    with merge._proof_git_env():
        assert merge._child_env(["git", "status"])[NAME] == "1"
        assert merge._child_env(["gh", "api", "x"]) is None
    assert merge._child_env(["git", "status"]) is None


# 4. The proof's byte runner keeps the gate's check of the two allowed binary commands.

def test_4_the_proofs_byte_runner_keeps_the_allowed_command_check(tmp_path, monkeypatch):
    repo = Repo(tmp_path)
    ran = []
    real_run = subprocess.run

    def recording_run(argv, *args, **kwargs):
        ran.append((list(argv), kwargs.get("env")))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    monkeypatch.setenv("GH_TOKEN", "made-up-token")
    monkeypatch.setenv("GITHUB_TOKEN", "made-up-token")
    ws = str(repo.ws)
    blob = "a" * 40
    refused = [
        ["git", "-C", ws, "hash-object", "-w", "--stdin"],
        ["git", "-C", ws, "cat-file", "-p", blob],
        ["git", "-C", ws, "merge-file", "--object-id", "-p", blob, blob],
        ["git", "-C", ws, "merge-file", "--object-id", "-p", blob, blob, "HEAD"],
        ["sh", "-c", "true"],
        ["git", "-C", "", "hash-object", "--stdin"],
    ]
    for argv in refused:
        assert merge._proof_raw(argv, b"x") == gates.BytesResult(-1, b"")
    assert ran == []
    done = merge._proof_raw(["git", "-C", ws, "hash-object", "--stdin"], b"made-up\n")
    expected = real_run(["git", "-C", ws, "hash-object", "--stdin"], input=b"made-up\n", capture_output=True)
    assert done == gates.BytesResult(0, expected.stdout)
    assert len(ran) == 1 and ran[0][1] is not None and ran[0][1].get(NAME) == "1"
    # The byte runner's child gets the same minimal environment as the other git children of the proof.
    assert ran[0][1] == safegit.env("none")
    assert not {"GH_TOKEN", "GITHUB_TOKEN"} & set(ran[0][1])
