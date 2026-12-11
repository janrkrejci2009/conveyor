"""Acceptance tests: read_card == `hermes kanban show --json` of the SAME runtime (card "Leitura em processo 1/2").

Runs only when CONVEYOR_HERMES_REPO names the public Hermes clone; the proof of the card runs it
with `-rs` and must show 0 skipped. Two runtimes: the tag v1.0.0 and the build 1.0.0+744, both
extracted from that clone by tests/hermes_runtime.py, with HOME and HERMES_HOME in a temporary
folder. The board is seeded through the real Kanban API (tests/reader_seed.py).
"""

import importlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from hermes_runtime import REAL_HERMES, RUNTIMES, Runtime  # noqa: E402
from reader_contract import project  # noqa: E402

REPO = os.environ.get("CONVEYOR_HERMES_REPO")

pytestmark = pytest.mark.skipif(not REPO, reason="set CONVEYOR_HERMES_REPO to the public Hermes clone")


@pytest.fixture
def reader():
    return importlib.import_module("conveyor.reader")


@pytest.fixture(scope="module", params=list(RUNTIMES))
def live(request, tmp_path_factory):
    runtime = Runtime(REPO, RUNTIMES[request.param], tmp_path_factory.mktemp("runtime"))
    seeded = runtime.python(str(TESTS / "reader_seed.py"), "alpha", "alpha")
    assert seeded.returncode == 0, seeded.stderr[-3000:]
    ids = json.loads(seeded.stdout.strip().splitlines()[-1])
    shows = {}
    for key in ("first", "second"):
        done = runtime.hermes("kanban", "--board", "alpha", "show", ids[key], "--json")
        assert done.returncode == 0, done.stderr[-3000:]
        shows[key] = json.loads(done.stdout)
    return runtime, ids, shows


def _later():
    return time.monotonic() + 20


def _copy(source: Path, target: Path, sql: str = "", args=()) -> None:
    """A consistent copy of a board file (backup API, so WAL content comes along), then one change."""
    src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)
    if sql:
        with dst:
            dst.execute(sql, args)
    src.close()
    dst.close()


def _in_runtime(runtime: Runtime, board_argv: str, task: str, **env: str) -> dict:
    done = runtime.python(str(TESTS / "reader_live_runner.py"), board_argv, task, **env)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_runtime_is_python_3_14_and_never_the_real_hermes(live):
    runtime, _, _ = live
    facts = runtime.facts()
    assert facts["version"].startswith("3.14.")
    real = os.path.realpath(REAL_HERMES)
    for key in ("executable", "prefix", "hermes_cli"):
        assert not facts[key].startswith(real + os.sep), f"{key} is under ~/.hermes: {facts[key]}"
    assert facts["hermes_cli"].startswith(os.path.realpath(runtime.src) + os.sep)


def test_the_seeded_card_has_what_the_contract_must_cover(live):
    _, ids, shows = live
    second = shows["second"]
    assert second["parents"] == [ids["first"]]
    assert any(run["ended_at"] is None for run in second["runs"]), "an active run"
    assert sum(run["ended_at"] is not None for run in second["runs"]) >= 1, "a finished run"
    assert len(second["events"]) > 50
    assert any(event["kind"] == "relay" for event in second["events"])
    assert any(run["metadata"] for run in shows["first"]["runs"]), "a run with metadata"


@pytest.mark.parametrize("key", ["first", "second"])
def test_read_card_equals_show_json_of_the_same_runtime(reader, live, key):
    _, ids, shows = live
    assert reader.read_card(Path(ids["db"]), ids[key], _later()) == project(shows[key])


@pytest.mark.parametrize("key", ["first", "second"])
def test_db_runner_inside_the_runtime_equals_show_json(live, key):
    runtime, ids, shows = live
    found = _in_runtime(runtime, "alpha", ids[key], HERMES_KANBAN_BOARD="alpha")
    assert (found["returncode"], found["stderr"], found["failure"]) == (0, "", "")
    assert json.loads(found["stdout"]) == project(shows[key])


def test_db_runner_inside_the_runtime_reports_a_missing_card_like_hermes(live):
    runtime, _, _ = live
    found = _in_runtime(runtime, "alpha", "t_0000dead", HERMES_KANBAN_BOARD="alpha")
    hermes = runtime.hermes("kanban", "--board", "alpha", "show", "t_0000dead", "--json")
    assert hermes.returncode != 0 and "no such task: t_0000dead" in hermes.stderr
    assert (found["returncode"], found["stdout"], found["stderr"]) == (1, "", "no such task: t_0000dead")


@pytest.mark.parametrize("sql", [
    "UPDATE task_runs SET metadata = '{not json' WHERE task_id = ?",
    "UPDATE task_events SET payload = '[1,' WHERE task_id = ?",
    "UPDATE tasks SET body = CAST(X'47c328ff' AS TEXT) WHERE id = ?",
])
def test_invalid_json_or_text_on_a_real_board_is_a_read_error(reader, live, tmp_path, sql):
    _, ids, _ = live
    broken = tmp_path / "kanban.db"
    _copy(Path(ids["db"]), broken, sql, (ids["second"],))
    with pytest.raises(reader.ReadError) as caught:
        reader.read_card(broken, ids["second"], _later())
    assert caught.value.reason not in ("deadline", "")


@pytest.fixture(scope="module")
def boards(live):
    """beta holds the same ids as alpha with another title and is the current board; a pin holds a third title."""
    runtime, ids, _ = live
    code = ("import hermes_cli.kanban_db as kb; from hermes_cli import kanban_db_boards as kbb;"
            " kbb.create_board('beta'); kb.set_current_board('beta'); print(kb.kanban_db_path(board='beta'))")
    done = runtime.python("-c", code)
    assert done.returncode == 0, done.stderr[-3000:]
    beta = Path(done.stdout.strip().splitlines()[-1])
    _copy(Path(ids["db"]), beta, "UPDATE tasks SET title = 'beta title' WHERE id = ?", (ids["second"],))
    pin = runtime.base / "pinned" / "kanban.db"
    pin.parent.mkdir()
    _copy(Path(ids["db"]), pin, "UPDATE tasks SET title = 'pinned title' WHERE id = ?", (ids["second"],))
    current = runtime.hermes("kanban", "show", ids["second"], "--json")
    assert current.returncode == 0 and json.loads(current.stdout)["task"]["title"] == "beta title", \
        "the current board must be beta, with the same id"
    return runtime, ids, pin


def _title(found: dict) -> str:
    assert found["returncode"] == 0, found
    return json.loads(found["stdout"])["task"]["title"]


def test_db_runner_reads_the_worker_board_not_the_current_one(boards):
    runtime, ids, _ = boards
    assert _title(_in_runtime(runtime, "alpha", ids["second"], HERMES_KANBAN_BOARD="alpha")) == "alpha dev"
    assert _title(_in_runtime(runtime, "beta", ids["second"], HERMES_KANBAN_BOARD="beta")) == "beta title"


def test_db_runner_reads_the_pin_of_a_dispatched_worker(boards):
    runtime, ids, pin = boards
    found = _in_runtime(runtime, "alpha", ids["second"], HERMES_KANBAN_BOARD="alpha",
                        HERMES_KANBAN_DB=str(pin), HERMES_KANBAN_TASK=ids["second"])
    assert _title(found) == "pinned title"


def test_db_runner_inside_the_runtime_refuses_another_board_than_the_workers(boards):
    runtime, ids, _ = boards
    found = _in_runtime(runtime, "beta", ids["second"], HERMES_KANBAN_BOARD="alpha")
    assert found["returncode"] != 0 and found["stdout"] == ""


def test_db_runner_has_no_fallback_to_the_current_board(boards):
    runtime, ids, _ = boards
    found = _in_runtime(runtime, "beta", ids["second"])
    assert found["returncode"] != 0 and found["stdout"] == ""
    assert found["failure"] != ""


def test_reading_leaves_the_real_board_file_untouched(reader, live):
    _, ids, _ = live
    path = Path(ids["db"])
    before = (path.read_bytes(), sorted(p.name for p in path.parent.iterdir()))
    reader.read_card(path, ids["second"], _later())
    assert (path.read_bytes(), sorted(p.name for p in path.parent.iterdir())) == before
