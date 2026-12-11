# Acceptance tests frozen by the Architect for card t_c9f74360 on the main of 2026-12-11 (with #16, #17, #19).
"""Acceptance test: acceptance/floor_probe.sh against the real Hermes tag v1.0.0 (card "Piso Hermes 1.0 1/2").

Runs only when CONVEYOR_HERMES_REPO names a Hermes git clone that has the tag v1.0.0; the proof
of the card runs it with `-rs` and must show 0 skipped. The probe prepares its dependencies with
the network, then runs the checks offline in a throwaway root that it removes.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
REPO = os.environ.get("CONVEYOR_HERMES_REPO")
V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
CHECKS = ["register", "veto", "handoff", "session_source", "claim", "dispatch", "kanban_db", "prompt_section"]

pytestmark = pytest.mark.skipif(not REPO, reason="set CONVEYOR_HERMES_REPO to a Hermes clone to run the floor probe")


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    base = tmp_path_factory.mktemp("floor")
    tmpdir = base / "tmpdir"
    tmpdir.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "TMPDIR": str(tmpdir)}
    done = subprocess.run([str(SCRIPT), "--hermes-repo", REPO, "v1.0.0"], capture_output=True, text=True,
                          env=env, timeout=1200, cwd=base)
    return done, tmpdir


@pytest.fixture(scope="module")
def summary(probe):
    done, _ = probe
    return json.loads(done.stdout)


def test_the_probe_exits_0_on_the_tag(probe):
    done, _ = probe
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_summary_names_the_tag_and_its_commit(summary):
    assert summary["tag"] == "v1.0.0"
    assert summary["tag_commit"] == V100


def test_the_runtime_seen_in_process_is_the_tag_on_python_3_14(summary):
    runtime = summary["runtime"]
    assert runtime["base_version"] == "1.0.0", "the version the plugin loader compares must be the tag's, never unknown"
    assert runtime["commit"] == V100
    assert summary["python"].startswith("3.14.")
    assert "/.hermes/hermes-agent" not in runtime["module_origin"], "modules must come from the throwaway checkout"


def test_the_summary_names_the_conveyor_commit_it_loaded(summary):
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    assert summary["conveyor_commit"] == head.stdout.strip()


def test_every_check_ran_and_passed_and_none_was_skipped(summary):
    assert sorted(summary["checks"]) == sorted(CHECKS)
    for name, check in summary["checks"].items():
        assert check["status"] == "ok", f"{name}: {check}"
    assert summary["result"] == "ok"


def test_the_veto_check_proves_the_comment_rewrite_against_the_tags_guard(summary):
    """Card "Link de PR sem trava 1/1": inside the reviewer's policy a kanban_comment with a pull request URL
    reaches the final handler rewritten, the tag's respawn-guard regex does not match the body it got, and that
    regex has the same pattern and flags as conveyor's links.PR_URL_RE."""
    detail = summary["checks"]["veto"]["detail"]
    for phrase in ("kanban_comment", "rewritten", "respawn guard", "same pattern and flags"):
        assert phrase in detail, phrase


def test_the_handoff_check_proves_the_comment_rewrite_for_the_implementer(summary):
    """Same card: inside the implementer's policy, before its handoff, a kanban_comment is rewritten too."""
    detail = summary["checks"]["handoff"]["detail"]
    for phrase in ("kanban_comment", "rewritten"):
        assert phrase in detail, phrase


def test_the_throwaway_root_is_removed(probe):
    _, tmpdir = probe
    assert list(tmpdir.iterdir()) == []
