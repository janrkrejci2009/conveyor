"""On the real Hermes v1.0.0: the guard never turns a call the tool refuses into a block, and never writes for a
delegated child that only inherited the worker's variables. Runs only when CONVEYOR_HERMES_REPO is set; use `-rs`.
"""

import json
import os
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
REPO = os.environ.get("CONVEYOR_HERMES_REPO")
V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"

pytestmark = pytest.mark.skipif(not REPO, reason="set CONVEYOR_HERMES_REPO to the public Hermes clone")


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    sys.path.insert(0, str(TESTS))
    from hermes_runtime import Runtime

    runtime = Runtime(REPO, V100, tmp_path_factory.mktemp("runtime"))
    done = runtime.python(str(TESTS / "triage_invalid_live_runner.py"), "guard-invalid-live")
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", ["goal", "plain"])
@pytest.mark.parametrize("label", ["no_reason", "blank_reason", "numeric_kind"])
def test_a_call_the_tool_refuses_is_left_to_the_tool_and_the_card_stays_running(live, name, label):
    seen = live[name]["refused"][label]
    assert seen["directive"] is None and seen["tool"] is True
    assert seen["status"] == "running" and seen["recurrences"] == 1


@pytest.mark.parametrize("name", ["goal", "plain"])
def test_a_delegated_child_that_inherited_the_variables_changes_and_writes_nothing(live, name):
    seen = live[name]["child"]
    assert seen["directive"] is None and seen["status"] == "running" and seen["recurrences"] == 1
