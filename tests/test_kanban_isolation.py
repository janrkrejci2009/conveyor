"""Acceptance tests for "Testes isolados do Kanban 1/1" (owned by the Architect; do not change).

A Hermes worker carries HERMES_KANBAN_HOME / HERMES_KANBAN_DB, which pin the real Kanban board.
No test may see them: the suite, run inside a worker, must never write to the real board.
Each check runs pytest in a subprocess whose "real board" is a temporary folder.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINS = ("HERMES_KANBAN_HOME", "HERMES_KANBAN_DB", "HERMES_KANBAN_RUN_ID", "HERMES_KANBAN_TASK", "HERMES_KANBAN_BOARD")


def test_the_probe_sees_no_kanban_pin():
    """Runs inside the suite and inside the subprocesses below."""
    present = [name for name in PINS if name in os.environ]  # names only: a failure never prints a value
    assert present == []


def _pytest_as_a_worker(tmp_path, target):
    real = tmp_path / "real-kanban"
    env = {**os.environ, "HERMES_KANBAN_HOME": str(real), "HERMES_KANBAN_DB": str(real / "kanban.db"),
           "HERMES_KANBAN_RUN_ID": "1", "HERMES_KANBAN_TASK": "t_00000001", "HERMES_KANBAN_BOARD": "default"}
    env.pop("PYTEST_ADDOPTS", None)
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", target],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    return done, real


def _summary(done):
    """The last line of pytest's output (counts only), so a failure never echoes the environment."""
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def test_a_worker_pin_does_not_reach_a_test(tmp_path):
    done, real = _pytest_as_a_worker(tmp_path, "tests/test_kanban_isolation.py::test_the_probe_sees_no_kanban_pin")
    assert done.returncode == 0, _summary(done)
    assert not real.exists()


def test_the_tests_that_create_cards_never_touch_the_pinned_board(tmp_path):
    done, real = _pytest_as_a_worker(tmp_path, "tests/test_escalated_model.py")
    assert done.returncode in (0, 5), _summary(done)
    assert not real.exists(), "a test wrote to the pinned (real) Kanban home"
