"""The refusals of the floor probe that guard the real Hermes home, and a failure midway.

No Hermes import. acceptance/floor_probe.py is run as a separate process, never imported: its
environment refusal happens before it imports anything of Hermes. The midway-failure test needs a
Hermes clone with the tag v1.0.0 and runs only when CONVEYOR_HERMES_REPO names one.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
PROBE = ROOT / "acceptance" / "floor_probe.py"
GIT = shutil.which("git")
V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
CHECKS = ["register", "veto", "handoff", "session_source", "claim", "dispatch", "kanban_db"]


def git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run([GIT, "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@invalid", *args],
                          capture_output=True, text=True, check=True, env=env)


@pytest.fixture
def fake_hermes_repo(tmp_path):
    repo = tmp_path / "fake-hermes"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("fake\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "fake")
    return repo


def run_script(home, tmpdir, *args, path=None):
    env = {"PATH": path or os.environ["PATH"], "HOME": str(home), "TMPDIR": str(tmpdir)}
    return subprocess.run([str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=1200, cwd=home)


def test_a_tmpdir_inside_the_hermes_home_is_refused_before_anything_is_created(tmp_path, fake_hermes_repo):
    tmpdir = tmp_path / ".hermes" / "profiles" / "worker" / "cache"
    tmpdir.mkdir(parents=True)
    done = run_script(tmp_path, tmpdir, "--hermes-repo", str(fake_hermes_repo), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert "TMPDIR" in done.stderr
    assert list(tmpdir.iterdir()) == []


def test_a_clone_without_the_tag_is_refused_and_named_with_the_expected_commit(tmp_path, fake_hermes_repo):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    done = run_script(tmp_path, tmpdir, "--hermes-repo", str(fake_hermes_repo), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert V100 in done.stderr
    assert list(tmpdir.iterdir()) == []


@pytest.mark.parametrize("args", [[], ["v1.0.0"], ["--hermes-repo"], ["--hermes-repo", "x", "v1.0.0", "v0.23.5"],
                                  ["--hermes-repo", "x", "--unknown", "v1.0.0"], ["--hermes-repo", "", "v1.0.0"]])
def test_missing_or_malformed_arguments_exit_2_and_create_nothing(tmp_path, args):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    done = run_script(tmp_path, tmpdir, *args)
    assert done.returncode == 2, done.stdout + done.stderr
    assert done.stdout == ""
    assert list(tmpdir.iterdir()) == []


def probe_env(root, **changes):
    env = {"PATH": os.environ["PATH"], "HOME": str(root / "user"), "HERMES_HOME": str(root / "home"),
           "XDG_CONFIG_HOME": str(root / "xdg"), "XDG_CACHE_HOME": str(root / "xdg"), "XDG_DATA_HOME": str(root / "xdg"),
           "TMPDIR": str(root / "tmp")}
    env.update(changes)
    return {name: value for name, value in env.items() if value is not None}


def run_probe(root, env):
    args = ["--root", str(root), "--tag", "v1.0.0", "--tag-commit", V100, "--conveyor", str(ROOT),
            "--conveyor-commit", "0" * 40]
    return subprocess.run([sys.executable, "-I", str(PROBE), *args], capture_output=True, text=True, env=env,
                          timeout=60, cwd=root)


@pytest.mark.parametrize("changes", [
    {"HOME": None},
    {"HERMES_HOME": "/"},
    {"TMPDIR": "OUTSIDE"},
    {"XDG_CACHE_HOME": None},
    {"HERMES_KANBAN_TASK": "t_0000abcd"},
])
def test_the_probe_refuses_an_environment_that_reaches_outside_its_root(tmp_path, changes):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    changes = {name: (str(outside) if value == "OUTSIDE" else value) for name, value in changes.items()}
    done = run_probe(root, probe_env(root, **changes))
    assert done.returncode == 2, done.stdout + done.stderr
    assert done.stdout == ""
    assert list(root.iterdir()) == [] and list(outside.iterdir()) == []


REPO = os.environ.get("CONVEYOR_HERMES_REPO")


@pytest.mark.skipif(not REPO, reason="set CONVEYOR_HERMES_REPO to a Hermes clone to run the floor probe")
def test_a_failed_preparation_reports_fail_exits_1_and_removes_the_root(tmp_path):
    """uv fails after the clone: the summary says fail for every check, and the throwaway root is gone."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text("#!/bin/sh\nexit 1\n")
    (bin_dir / "uv").chmod(0o700)
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    done = run_script(Path(os.environ["HOME"]), tmpdir, "--hermes-repo", REPO, "v1.0.0",
                      path=f"{bin_dir}:{os.environ['PATH']}")
    assert done.returncode == 1, done.stdout + done.stderr
    summary = json.loads(done.stdout)
    assert summary["result"] == "fail" and summary["tag_commit"] == V100
    assert sorted(summary["checks"]) == sorted(CHECKS)
    assert all(check["status"] == "fail" for check in summary["checks"].values())
    assert list(tmpdir.iterdir()) == []
