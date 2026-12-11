"""Acceptance tests for "Contrato no prompt 1/1": the floor probe proves the section on the tag v1.0.0.

The probe gets one more check, `prompt_section`. In the tag's own process it renders the prompt
sections the way the tag's worker does, for the implementer profile of the fixture: inside the
Kanban worker policy (session_source() == "kanban", HERMES_KANBAN_TASK set) the conveyor-contract
section is there and carries the implementer contract; outside the policy it is absent. When
session_source() is not "kanban" where the worker builds its prompt, the check fails: the section
must never be silently empty for every worker.

The static tests always run. The live test runs only with CONVEYOR_HERMES_REPO (a Hermes clone with
the tag v1.0.0), like tests/test_hermes_floor_live.py, and must show 0 skipped in the card's proof.
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PROBE = ROOT / "acceptance" / "floor_probe.py"
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
DOC = ROOT / "docs" / "hermes-floor.md"
REPO = os.environ.get("CONVEYOR_HERMES_REPO")


def probe_checks() -> list:
    found = re.search(r"^CHECKS = \(([^)]*)\)", PROBE.read_text(encoding="utf-8"), re.MULTILINE)
    assert found, "acceptance/floor_probe.py has no CHECKS tuple"
    return re.findall(r'"(\w+)"', found.group(1))


def test_the_probe_has_a_prompt_section_check():
    assert "prompt_section" in probe_checks()


def test_the_floor_matrix_has_a_row_for_the_section_proven_by_the_probe():
    rows = [line for line in DOC.read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("| `register_system_prompt_section`")]
    assert len(rows) == 1, "docs/hermes-floor.md needs one matrix row for register_system_prompt_section"
    assert "probe:prompt_section" in rows[0]
    assert re.search(r"[\w/]+\.py:\d+", rows[0]), "the row names where the tag renders the section (file:line)"


@pytest.mark.skipif(not REPO, reason="set CONVEYOR_HERMES_REPO to a Hermes clone to run the floor probe")
def test_the_probe_renders_the_section_in_a_worker_on_the_tag(tmp_path):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "TMPDIR": str(tmpdir)}
    done = subprocess.run([str(SCRIPT), "--hermes-repo", REPO, "v1.0.0"], capture_output=True, text=True,
                          env=env, timeout=1200, cwd=tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    summary = json.loads(done.stdout)
    check = summary["checks"]["prompt_section"]
    assert check["status"] == "ok", check
    assert "kanban" in check["detail"]
    assert list(tmpdir.iterdir()) == []
