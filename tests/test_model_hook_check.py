"""acceptance/check_model_hook.py: it runs the model hook of a checkout against a Kanban layer and a fenced terminal.

Here the Kanban layer is the stand-in in `tests/hermes_stub`; on a machine with Hermes installed the same script
runs against the real one. The script has to fail when the hook stops working, so two broken copies of the hook are
run through it too.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_model_hook", ROOT / "acceptance" / "check_model_hook.py")
probe = importlib.util.module_from_spec(spec)
sys.modules["check_model_hook"] = probe
spec.loader.exec_module(probe)

REFUSAL = "kanban: delegate_task child contexts cannot mutate Kanban tasks or boards"
PLUGIN_FILES = ("__init__.py", "chain.py", "doctor.py", "merge.py", "reviewer.py", "stage_model.py")


def fenced_cli(argv, env):
    """A shell that refuses a Kanban write when its environment carries the fence marker, as Hermes does."""
    if probe.MARKER in env:
        return subprocess.CompletedProcess(argv, 1, "", REFUSAL)
    return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def env(stub, tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(tmp_path / "kanban-home"))
    for name in ("HERMES_KANBAN_DB", probe.MARKER):
        monkeypatch.delenv(name, raising=False)
    return {"HERMES_KANBAN_HOME": str(tmp_path / "kanban-home")}


def checked(env, checkout=ROOT, cli=fenced_cli):
    lines = []
    return probe.check(env, checkout, cli=cli, out=lines.append), lines


def broken_copy(tmp_path, old, new):
    copy = tmp_path / "broken-conveyor"
    copy.mkdir()
    for name in PLUGIN_FILES:
        shutil.copy(ROOT / name, copy / name)
    shutil.copytree(ROOT / "skills", copy / "skills")
    source = (copy / "stage_model.py").read_text(encoding="utf-8")
    assert old in source
    (copy / "stage_model.py").write_text(source.replace(old, new, 1), encoding="utf-8")
    return copy


def test_a_hook_that_works_from_the_workers_process_passes_every_check(env):
    code, lines = checked(env)
    assert code == 0
    assert [line.split()[0] for line in lines] == ["ok"] * 10


def test_the_hook_never_uses_the_fenced_terminal(env):
    seen = []

    def watching(argv, environment):
        seen.append((list(argv), probe.MARKER in environment))
        return fenced_cli(argv, environment)
    checked(env, cli=watching)
    assert [fenced for _, fenced in seen] == [True]


def test_a_terminal_that_is_not_fenced_fails_the_check(env):
    code, lines = checked(env, cli=lambda argv, environment: subprocess.CompletedProcess(argv, 0, "", ""))
    assert code == 1 and lines[-1].startswith("FAIL the terminal of a worker was not refused")


def test_a_terminal_command_that_fails_for_another_reason_is_not_run(env):
    code, lines = checked(env, cli=lambda argv, environment: subprocess.CompletedProcess(argv, 127, "", "not found"))
    assert code == 2 and lines[-1].startswith("not run: the command of the fenced terminal failed")


def test_a_hook_that_changes_nothing_fails_the_check(env, tmp_path):
    copy = broken_copy(tmp_path, "                    switched = self._write(kb, conn, task, run_id, target, record, job)",
                       "                    switched = Switched(Status.UNCHANGED)")
    code, lines = checked(env, copy)
    assert code == 1 and lines[-1].startswith("FAIL kanban_request_review did not put the review model")


def test_a_hook_that_ignores_which_run_owns_the_card_fails_the_check(env, tmp_path):
    copy = broken_copy(tmp_path, "            if not _owns(row[1], run_id):\n                return Switched(Status.STALE)\n",
                       "")
    code, lines = checked(env, copy)
    assert code == 1 and "a run that is not the card's active run changed the card" in lines[-1]


@pytest.mark.parametrize("variables", [
    {},
    {"HERMES_KANBAN_HOME": "relative/dir"},
    {"HERMES_KANBAN_DB": "/data/kanban.db"},
    {"HERMES_DELEGATED_CHILD_CONTEXT": "1"},
])
def test_a_check_that_could_touch_a_board_in_use_runs_nothing(tmp_path, variables):
    base = {"HERMES_KANBAN_HOME": str(tmp_path)} if "HERMES_KANBAN_HOME" not in variables and variables else {}
    called = []
    lines = []
    code = probe.check({**base, **variables}, ROOT, cli=lambda *a: called.append(a), out=lines.append)
    assert code == 2 and called == [] and lines[0].startswith("not run:")


def test_a_python_that_cannot_import_hermes_is_not_run(env, monkeypatch):
    monkeypatch.setitem(sys.modules, "hermes_cli", None)
    code, lines = checked(env)
    assert code == 2 and lines[0].startswith("not run: this Python cannot import the Kanban layer of Hermes")


def test_the_script_puts_the_environment_of_the_process_back(env, monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_before")
    checked(env)
    assert os.environ["HERMES_KANBAN_TASK"] == "t_before"
    assert "HERMES_KANBAN_DB" not in os.environ and probe.MARKER not in os.environ


def launcher(tmp_path, answer, exit_code=0):
    """A `hermes` on PATH that answers `--print-runtime-command` with `answer`, the way the real launcher does."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    reply = tmp_path / "reply.json"
    reply.write_text(answer, encoding="utf-8")
    command = bin_dir / "hermes"
    command.write_text(f'#!/bin/sh\ncat "{reply}"\nexit {exit_code}\n', encoding="utf-8")
    command.chmod(0o755)
    return f"{bin_dir}{os.pathsep}{os.environ['PATH']}"


def run_in_hermes(tmp_path, path, script_body="print('ran')", *args):
    script = tmp_path / "script.py"
    script.write_text(script_body, encoding="utf-8")
    return subprocess.run([sys.executable, str(ROOT / "acceptance" / "run_in_hermes.py"), str(script), *args],
                          capture_output=True, text=True, env={**os.environ, "PATH": path}, check=False)


RUNTIME = ["PYTHON", "-I", "-c", "import os, sys, runpy; sys.path.insert(0, '/nowhere'); "
           "runpy.run_module('conveyor_acceptance_entry', run_name='__main__', alter_sys=True)", "--flag"]


def test_run_in_hermes_runs_the_script_in_the_python_the_launcher_names(tmp_path):
    answer = json.dumps([sys.executable, *RUNTIME[1:]])
    done = run_in_hermes(tmp_path, launcher(tmp_path, answer),
                         "import sys; print(__name__, sys.argv[1:], '/nowhere' in sys.path); sys.exit(3)", "extra")
    assert done.returncode == 3
    assert done.stdout.strip() == "__main__ ['--flag', 'extra'] True"


@pytest.mark.parametrize("answer, exit_code", [
    ("not json", 0),
    (json.dumps({"command": "x"}), 0),
    (json.dumps([sys.executable, "-I", "-c", "print(1)"]), 0),
    (json.dumps([sys.executable, "-c", RUNTIME[3]]), 0),
    (json.dumps([sys.executable, *RUNTIME[1:]]), 1),
])
def test_run_in_hermes_is_not_run_when_the_launcher_answers_in_a_shape_it_does_not_know(tmp_path, answer, exit_code):
    done = run_in_hermes(tmp_path, launcher(tmp_path, answer, exit_code), "print('ran')")
    assert done.returncode == 2 and done.stdout == "" and done.stderr.startswith("not run:")


def test_run_in_hermes_is_not_run_without_a_hermes_on_the_path(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    done = run_in_hermes(tmp_path, str(empty))
    assert done.returncode == 2 and done.stderr.strip() == "not run: `hermes` is not on PATH."


def test_run_in_hermes_is_not_run_for_a_script_that_does_not_exist(tmp_path):
    path = launcher(tmp_path, json.dumps([sys.executable, *RUNTIME[1:]]))
    done = subprocess.run([sys.executable, str(ROOT / "acceptance" / "run_in_hermes.py"), str(tmp_path / "none.py")],
                          capture_output=True, text=True, env={**os.environ, "PATH": path}, check=False)
    assert done.returncode == 2 and done.stderr.startswith("not run:")
