"""Acceptance tests for acceptance/floor_probe.sh and docs/hermes-floor.md (card "Piso Hermes 1.0 1/2").

These run in the unit suite: no Hermes import, no network. They check the parts of the floor
probe that do not need a Hermes runtime: the pinned tag commits, the refusals that happen before
any file is prepared, and the dependency matrix in docs/hermes-floor.md. The run against the
real tag lives in tests/test_hermes_floor_live.py.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
PROBE = ROOT / "acceptance" / "floor_probe.py"
DOC = ROOT / "docs" / "hermes-floor.md"
MANIFEST = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
GIT = shutil.which("git")

V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
V0235 = "a428f5344f777ccafe389c79d5b09384abef1437"
CHECKS = ["register", "veto", "handoff", "session_source", "claim", "dispatch", "kanban_db", "prompt_section"]
DEPENDENCIES = list(MANIFEST["provides_hooks"]) + [
    "session_source", "dispatch_tool terminal", "dispatch_tool relay", "kanban_db", "kanban_db_connect",
    "claim_task", "claim_review_task", "get_config", "profile_name", "register_skill", "register_cli_command",
    "register_system_prompt_section", "create_task", "write_txn",
]


def git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run([GIT, "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True, text=True, check=True, env=env)


@pytest.fixture
def fake_hermes_repo(tmp_path):
    """A git repository with annotated tags v1.0.0 and v0.23.5 that point at commits other than the pinned ones."""
    repo = tmp_path / "fake-hermes"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("fake\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "fake")
    git(repo, "tag", "-a", "v1.0.0", "-m", "fake tag")
    git(repo, "tag", "-a", "v0.23.5", "-m", "fake tag")
    return repo


def run_probe(tmp_path, *args):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmpdir)}
    done = subprocess.run([str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60, cwd=tmp_path)
    return done, tmpdir


def test_the_probe_script_and_the_in_process_probe_exist():
    assert SCRIPT.is_file(), "acceptance/floor_probe.sh is missing"
    assert os.access(SCRIPT, os.X_OK), "acceptance/floor_probe.sh is not executable"
    assert PROBE.is_file(), "acceptance/floor_probe.py is missing"


def test_the_script_pins_the_commit_of_each_tag_and_peels_annotated_tags():
    text = SCRIPT.read_text(encoding="utf-8")
    assert V100 in text
    assert V0235 in text
    assert "^{commit}" in text, "annotated tags must be peeled to their commit before comparing"


def test_the_probe_runs_on_python_3_14():
    assert "3.14" in SCRIPT.read_text(encoding="utf-8")


def test_a_tag_that_points_at_another_commit_exits_2_before_preparing_anything(tmp_path, fake_hermes_repo):
    done, tmpdir = run_probe(tmp_path, "--hermes-repo", str(fake_hermes_repo), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert V100 in done.stdout + done.stderr, "the refusal names the expected commit"
    assert list(tmpdir.iterdir()) == [], "nothing is prepared when the tag does not match"


def test_a_tag_outside_the_pinned_list_exits_2(tmp_path, fake_hermes_repo):
    git(fake_hermes_repo, "tag", "-a", "v9.9.9", "-m", "fake tag")
    done, tmpdir = run_probe(tmp_path, "--hermes-repo", str(fake_hermes_repo), "v9.9.9")
    assert done.returncode == 2, done.stdout + done.stderr
    assert list(tmpdir.iterdir()) == []


def test_a_missing_hermes_repo_exits_2(tmp_path):
    done, tmpdir = run_probe(tmp_path, "--hermes-repo", str(tmp_path / "nowhere"), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert list(tmpdir.iterdir()) == []


def matrix_rows():
    """Rows of the first markdown table in docs/hermes-floor.md, as lists of cells (header and rule skipped)."""
    rows = []
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            if rows:
                break
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        rows.append(cells)
    return rows[2:]


def test_the_floor_doc_names_the_tag_and_its_commit():
    text = DOC.read_text(encoding="utf-8")
    assert "v1.0.0" in text
    assert V100 in text


def test_the_matrix_has_one_row_per_dependency_the_conveyor_uses():
    names = [row[0].strip("`") for row in matrix_rows()]
    assert sorted(names) == sorted(DEPENDENCIES)


def test_every_row_says_how_it_is_proven_and_where_the_tag_emits_it():
    for row in matrix_rows():
        line = " | ".join(row)
        assert re.search(r"[\w/]+\.py:\d+", line), f"no emitter file:line at the tag in: {line}"
        proof = re.search(r"probe:(\w+)|static", line)
        assert proof, f"no proof (probe:<check> or static) in: {line}"
        if proof.group(1):
            assert proof.group(1) in CHECKS, f"unknown probe check in: {line}"


def test_every_probe_check_covers_at_least_one_row():
    text = " ".join(" | ".join(row) for row in matrix_rows())
    assert sorted(set(re.findall(r"probe:(\w+)", text))) == sorted(CHECKS)


def test_the_rows_the_r2_review_asked_to_execute_are_proven_by_the_probe():
    executed = {"pre_tool_call", "post_tool_call", "kanban_task_claimed", "claim_review_task", "session_source",
                "dispatch_tool terminal", "dispatch_tool relay", "kanban_db", "kanban_db_connect", "claim_task",
                "register_cli_command", "create_task", "write_txn"}
    for row in matrix_rows():
        if row[0].strip("`") in executed:
            assert "probe:" in " | ".join(row), f"{row[0]} must be proven by an executed probe check"
