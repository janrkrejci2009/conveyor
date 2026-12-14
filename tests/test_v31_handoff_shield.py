"""Acceptance tests for Guardas v31 5/11: the handoff runs every git with the shielded environment of the merge.

Written by the Architect before the code. The implementer must not change this file.

The handoff gate (`gates.handoff_refusal`, called by the worker's `kanban_request_review` hook) reads the card's
repository, which the implementer writes: `refs/replace` and `info/grafts` live there. The merge already reads it with
`GIT_NO_REPLACE_OBJECTS=1` and a grafts file no one can create (`merge._proof_git_env`, `merge._proof_raw`); the handoff
must do the same, with no setting: the hardening cannot refuse an honest handoff, so it is always on.
The attacks run through the real hook, with the real git, in a throwaway repository. Every name and text is made up.
"""

import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import F, G, GIT_ENV, World, both, git, lines, main_bottom, runner  # noqa: E402,F401
from test_inprocess_hooks import (BOARD, CARD, SHA, URL, block, boards, projection, reviewer_home,  # noqa: E402,F401
                                  tool, worker)

BRIEF = """GOAL: add the greeter
SCOPE: src/
OUT OF SCOPE: docs/
ACCEPTANCE:
- first criterion (proof: a)
- second criterion (proof: b)
FAKES: None
TESTS: {tests}
VERIFY: python3 -m pytest -q
"""
SHIELD = "GIT_NO_REPLACE_OBJECTS"
GRAFTS = "GIT_GRAFT_FILE"


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def proofs():
    return [{"criterion": f"criterion {n}", "command": f"cmd {n}", "exit_code": 0, "output": "ok"} for n in (1, 2)]


def handoff(head):
    return {"summary": "s", "metadata": {"head_sha": head, "pr": URL, "not_verified": [], "acceptance": proofs()}}


def call(plugin, monkeypatch, boards, reviewer_home, world, head):
    """The refusal (or None) that the worker's own `kanban_request_review` hook gives for `head`."""
    card = {"task": {"id": CARD, "title": "x", "status": "running", "assignee": "dev",
                     "body": BRIEF.format(tests=world.tests), "workspace_path": str(world.path)}, "runs": []}
    boards.put([card])
    ctx = worker(plugin, monkeypatch, "dev", settings={"review_chain": ["qa", "sec"]})
    return tool(ctx, "kanban_request_review", handoff(head))


def refused(result):
    return result is not None and result["action"] == "block" and "differ in your commit" in result["message"]


def passed(result):
    """The hook lets the handoff go on: no block (the chain may still rewrite the arguments)."""
    return result is None or result.get("action") != "block"


def honest(world):
    """main changed the bottom of the tests file; the head merged it cleanly (the case the gate accepts)."""
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    return m, world.merge(m)


# 1. Attack 09 (refs/replace makes the weak head look like the honest one) and info/grafts are refused.

def test_1_an_honest_handoff_passes(plugin, monkeypatch, boards, reviewer_home, world):
    _, head = honest(world)
    assert passed(call(plugin, monkeypatch, boards, reviewer_home, world, head))


def test_1_attack_09_a_replaced_main_commit_does_not_forge_the_handoff(plugin, monkeypatch, boards, reviewer_home,
                                                                       world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    git(world.path, "checkout", "-q", "-b", "forged", world.base)
    world.write(F, lines({6: "line 06 forged", 12: "line 12 main"}))
    forged = world.commit_all("forged main")
    git(world.path, "checkout", "-q", "card")
    git(world.path, "replace", "-f", m, forged)
    head = world.merge(m)  # git honors the replacement here: the head carries the forged line
    assert git(world.path, "show", f"{head}:{F}") == lines({1: "line 01 architect", 6: "line 06 forged",
                                                            12: "line 12 main"}).rstrip("\n")
    result = call(plugin, monkeypatch, boards, reviewer_home, world, head)
    assert refused(result)


def test_1_a_graft_of_main_does_not_forge_the_handoff(plugin, monkeypatch, boards, reviewer_home, world):
    git(world.path, "checkout", "-q", "main")
    m = world.on_main({"README": "main moves\n"})
    git(world.path, "checkout", "-q", "-b", "x", world.base)
    world.write(F, lines({6: "line 06 forged"}))
    x = world.commit_all("x changes the tests file")
    git(world.path, "checkout", "-q", "card")
    world.publish(m)
    head = world.merge(x)
    grafts = Path(git(world.path, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "info" / "grafts"
    grafts.parent.mkdir(parents=True, exist_ok=True)
    grafts.write_text(f"{m} {x}\n")
    result = call(plugin, monkeypatch, boards, reviewer_home, world, head)
    assert refused(result)


def test_1_the_same_graft_world_without_the_graft_is_refused_too(plugin, monkeypatch, boards, reviewer_home, world):
    git(world.path, "checkout", "-q", "main")
    m = world.on_main({"README": "main moves\n"})
    git(world.path, "checkout", "-q", "-b", "x", world.base)
    world.write(F, lines({6: "line 06 forged"}))
    x = world.commit_all("x changes the tests file")
    git(world.path, "checkout", "-q", "card")
    world.publish(m)
    head = world.merge(x)
    assert refused(call(plugin, monkeypatch, boards, reviewer_home, world, head))


# 2. refs/replace on a BLOB of a file of T: the clean merge changes its result and is refused; the parent's env stays.

def forged_blob_world(world):
    m, _ = honest(world)
    honest_blob = world.blob(m)
    other = world.path / "forged.txt"
    other.write_text(lines({6: "line 06 forged", 12: "line 12 main"}))
    forged = git(world.path, "hash-object", "-w", str(other))
    other.unlink()
    git(world.path, "replace", "-f", honest_blob, forged)
    world.write(F, lines({1: "line 01 architect", 6: "line 06 forged", 12: "line 12 main"}))
    return world.commit_all("forged edit of the tests file")


def test_2_a_replaced_blob_of_main_does_not_forge_the_merge(plugin, monkeypatch, boards, reviewer_home, world):
    head = forged_blob_world(world)
    assert refused(call(plugin, monkeypatch, boards, reviewer_home, world, head))


def test_2_the_environment_of_the_parent_does_not_change(plugin, monkeypatch, boards, reviewer_home, world):
    head = forged_blob_world(world)
    monkeypatch.delenv(SHIELD, raising=False)
    monkeypatch.delenv(GRAFTS, raising=False)
    def git_env():  # the test's own worker() sets HERMES_KANBAN_*; the handoff must leave every GIT_* variable alone
        return {name: value for name, value in os.environ.items() if name.startswith("GIT_")}

    before = git_env()
    assert refused(call(plugin, monkeypatch, boards, reviewer_home, world, head))
    assert git_env() == before and SHIELD not in os.environ and GRAFTS not in os.environ
    assert merge._proof_env.get() is None
    # Back in the parent, git honors the replacement again: the shield lived only in the handoff's children.
    shown = subprocess.run(["git", "cat-file", "blob", world.blob("origin/main")], cwd=world.path,
                           capture_output=True, env=GIT_ENV, check=True).stdout.decode()
    assert shown == lines({6: "line 06 forged", 12: "line 12 main"})


# 3. The handoff hands `raw=merge._proof_raw` to the gate, and each subprocess runs with the shielded environment.

def test_3_the_hook_passes_the_proof_raw_to_the_gate(plugin, monkeypatch, boards, reviewer_home, world):
    seen = {}

    def fake(args, **kwargs):
        seen.update(kwargs)
        return ""

    monkeypatch.setattr(plugin.gates, "handoff_refusal", fake)
    _, head = honest(world)
    assert passed(call(plugin, monkeypatch, boards, reviewer_home, world, head))
    assert seen["raw"] is merge._proof_raw
    assert callable(seen["git"]) and "show" in seen


def test_3_every_git_child_of_the_handoff_has_the_shielded_environment(plugin, monkeypatch, boards, reviewer_home,
                                                                       world):
    _, head = honest(world)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", "/nonexistent-ceiling")  # a GIT_* variable of the parent
    monkeypatch.delenv(SHIELD, raising=False)
    recorded, real = [], subprocess.run
    window = {"on": False}

    def spy(argv, *args, **kwargs):
        if window["on"] and list(argv)[:1] == ["git"]:
            recorded.append((list(argv), kwargs.get("env")))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    window["on"] = True
    try:
        result = call(plugin, monkeypatch, boards, reviewer_home, world, head)
    finally:
        window["on"] = False
    assert passed(result)
    assert recorded
    raw_calls = [(argv, env) for argv, env in recorded if "merge-file" in argv or "hash-object" in argv]
    assert any("merge-file" in argv for argv, _ in raw_calls) and any("hash-object" in argv for argv, _ in raw_calls)
    for argv, env in recorded:
        assert env is not None, argv
        assert env.get(SHIELD) == "1", argv
        assert env.get(GRAFTS) and not os.path.exists(env[GRAFTS]), argv
    for argv, env in raw_calls:
        assert "GIT_CEILING_DIRECTORIES" not in env, argv  # the minimal environment: no GIT_* of the parent


# 4. The gate takes `raw` and uses it for the two read-only commands; without it, today's behavior.

def args_for(head):
    return handoff(head)


def test_4_handoff_refusal_hands_raw_to_the_three_way_check(world):
    _, head = honest(world)
    calls = []

    def raw(argv, stdin=b""):
        calls.append(list(argv))
        return merge._proof_raw(argv, stdin)

    body = BRIEF.format(tests=world.tests)
    card = merge.parse_card(__import__("json").dumps({"task": {"id": CARD, "title": "x", "status": "running",
                                                                "assignee": "dev", "body": body,
                                                                "workspace_path": str(world.path)}, "runs": []}))
    message = gates.handoff_refusal(args_for(head), show=lambda: card, git=runner, raw=raw)
    assert message == ""
    names = [argv[3] for argv in calls]
    assert "merge-file" in names and "hash-object" in names


def test_4_a_raw_that_cannot_compute_is_an_error_not_a_pass(world):
    _, head = honest(world)
    body = BRIEF.format(tests=world.tests)
    card = merge.parse_card(__import__("json").dumps({"task": {"id": CARD, "title": "x", "status": "running",
                                                                "assignee": "dev", "body": body,
                                                                "workspace_path": str(world.path)}, "runs": []}))

    def broken(argv, stdin=b""):
        return types.SimpleNamespace(returncode=-1, stdout=b"")

    message = gates.handoff_refusal(args_for(head), show=lambda: card, git=runner, raw=broken)
    assert "could not compute" in message


def test_4_without_raw_the_gate_works_as_before(world):
    _, head = honest(world)
    body = BRIEF.format(tests=world.tests)
    card = merge.parse_card(__import__("json").dumps({"task": {"id": CARD, "title": "x", "status": "running",
                                                                "assignee": "dev", "body": body,
                                                                "workspace_path": str(world.path)}, "runs": []}))
    assert gates.handoff_refusal(args_for(head), show=lambda: card, git=runner) == ""
