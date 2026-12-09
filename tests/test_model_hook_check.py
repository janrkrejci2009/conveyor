"""The decisions of acceptance/check_model_hook.py, with a stand-in for the `hermes kanban` commands it runs."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_model_hook", ROOT / "acceptance" / "check_model_hook.py")
probe = importlib.util.module_from_spec(spec)
sys.modules["check_model_hook"] = probe
spec.loader.exec_module(probe)

HOME = "/data/kanban-probe"
ENV = {"HERMES_KANBAN_HOME": HOME, "PATH": "/bin"}
CARD = "t_0a1b2c3d4e"


class FakeHermes:
    """`hermes kanban` on a board of one card. `fence` says whether a marker in the environment refuses writes."""

    def __init__(self, fence=True, writes_allowed=True, create_fails=False):
        self.fence, self.writes_allowed, self.create_fails = fence, writes_allowed, create_fails
        self.model = self.provider = None
        self.calls = []

    def __call__(self, argv, env):
        self.calls.append((list(argv), dict(env)))
        verbs = argv[2:]
        if verbs[:2] == ["boards", "create"] or verbs[2:3] == ["create"]:
            code = 1 if self.create_fails else 0
            return subprocess.CompletedProcess(argv, code, f"Created {CARD}\n" if not code else "", "")
        if "show" in verbs:
            task = {"id": CARD, "model_override": self.model, "provider_override": self.provider}
            return subprocess.CompletedProcess(argv, 0, json.dumps({"task": task, "runs": []}), "")
        if "set-model" in verbs:
            if (self.fence and probe.MARKER in env) or not self.writes_allowed:
                return subprocess.CompletedProcess(argv, 1, "", "refused")
            model = verbs[verbs.index("set-model") + 2]
            self.model = None if model == "none" else model
            self.provider = verbs[verbs.index("--provider") + 1] if "--provider" in verbs else None
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 2, "", "unknown")


def checked(hermes, env=ENV):
    lines = []
    return probe.check(env, runner=hermes, out=lines.append), lines


def test_a_hermes_that_fences_the_terminal_and_lets_the_worker_write_passes():
    hermes = FakeHermes()
    code, lines = checked(hermes)
    assert code == 0
    assert [line.split()[0] for line in lines] == ["ok", "ok", "ok"]
    assert hermes.model is None and hermes.provider is None


def test_the_fenced_write_carries_the_marker_and_the_worker_write_does_not():
    hermes = FakeHermes()
    checked(hermes)
    writes = [(argv, env) for argv, env in hermes.calls if "set-model" in argv]
    assert [probe.MARKER in env for _, env in writes] == [True, False, False]
    assert writes[0][1][probe.MARKER] == HOME


def test_a_hermes_that_does_not_fence_the_terminal_fails():
    code, lines = checked(FakeHermes(fence=False))
    assert code == 1 and lines[-1].startswith("FAIL set-model succeeded from a child that carries the fence marker")


def test_a_hermes_that_refuses_the_worker_process_too_fails():
    code, lines = checked(FakeHermes(writes_allowed=False))
    assert code == 1 and lines[-1].startswith("FAIL set-model from a child of the worker's process did not switch")


@pytest.mark.parametrize("env", [
    {},
    {"HERMES_KANBAN_HOME": "relative/dir"},
    {**ENV, "HERMES_KANBAN_DB": "/data/kanban.db"},
    {**ENV, "HERMES_DELEGATED_CHILD_CONTEXT": "1"},
])
def test_a_check_that_could_touch_a_board_in_use_runs_nothing(env):
    hermes = FakeHermes()
    code, lines = checked(hermes, env)
    assert code == 2 and hermes.calls == [] and lines[0].startswith("not run:")


def test_a_board_or_card_that_cannot_be_created_is_not_run():
    code, lines = checked(FakeHermes(create_fails=True))
    assert code == 2 and lines[0].startswith("not run:")
