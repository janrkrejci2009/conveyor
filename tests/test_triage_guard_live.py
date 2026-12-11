"""Acceptance tests: on the real Hermes v1.0.0, a conveyor worker that blocks its card again never sends it to triage.

Runs only when CONVEYOR_HERMES_REPO names the public Hermes clone; the proof of the card runs it
with `-rs` and must show 0 skipped. The runtime comes from tests/hermes_runtime.py (card
"Leitura em processo 1/2"), with HOME and HERMES_HOME in a temporary folder. The board is not the
current one, to prove that the guard reads and writes the worker's board.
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
    done = runtime.python(str(TESTS / "triage_live_runner.py"), "guard-live")
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("name", ["goal", "plain"])
def test_three_blocks_in_a_row_always_land_in_blocked_never_in_triage(live, name):
    attempts = live[name]["attempts"]
    assert [attempt["status"] for attempt in attempts] == ["blocked"] * 3, attempts
    assert all(kind != "block_loop_detected" for kind, _ in live[name]["events"])


def test_the_goal_card_repetition_was_written_by_conveyor_with_capability(live):
    attempts = live["goal"]["attempts"]
    assert attempts[0]["directive"] is None and attempts[0]["kind"] == "needs_input"
    assert attempts[1]["directive"] == "block" and attempts[1]["kind"] == "capability"
    assert attempts[1]["result"].startswith("conveyor:")


def test_the_plain_card_repetition_was_modified_and_ran_through_the_tool(live):
    attempts = live["plain"]["attempts"]
    assert attempts[0]["directive"] is None
    assert attempts[1]["directive"] == "modify" and attempts[1]["kind"] == "capability"


def test_no_blocked_event_keeps_the_secret(live):
    for name in ("goal", "plain"):
        for kind, payload in live[name]["events"]:
            assert live["secret"] not in (payload or ""), (name, kind)


def test_the_writes_landed_on_the_worker_board_not_the_current_one(live):
    assert Path(live["db"]).resolve() != Path(live["default_db"]).resolve()
    assert live["default_tasks"] == 0, "nothing may be written on the current board"
