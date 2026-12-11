"""Acceptance test: `floor_probe.sh --expect-reject` against the real Hermes tag v0.23.5 (card "Piso Hermes 1.0 2/2").

Runs only when CONVEYOR_HERMES_REPO names a Hermes git clone that has the tag v0.23.5; the proof
of the card runs it with `-rs` and must show 0 skipped. The probe prepares the tag with the network,
enables conveyor explicitly in `plugins.enabled`, and passes only when the tag's own loader leaves
conveyor out with the version diagnostic, before importing it and before registering anything.

Summary shape this test reads (stdout, one JSON object):
    {"mode": "expect-reject", "tag": "v0.23.5", "tag_commit": "<sha>", "conveyor_commit": "<sha>",
     "python": "3.14.x", "runtime": {"base_version": "0.23.5", "commit": "<sha>", "module_origin": "<root>/hermes"},
     "reject": {"enabled_in_config": true, "listed": true, "enabled": false, "error": "<list_plugins() error>",
                "module_imported": false, "registered": {"hooks": [], "cli_commands": [], "skills": []}},
     "result": "ok"}
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
REPO = os.environ.get("CONVEYOR_HERMES_REPO")
V0235 = "a428f5344f777ccafe389c79d5b09384abef1437"
REFUSAL = "requires hermes >=1.0.0, running 0.23.5"

pytestmark = pytest.mark.skipif(not REPO, reason="set CONVEYOR_HERMES_REPO to a Hermes clone to run the floor probe")


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    base = tmp_path_factory.mktemp("floor-reject")
    tmpdir = base / "tmpdir"
    tmpdir.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "TMPDIR": str(tmpdir)}
    done = subprocess.run([str(SCRIPT), "--expect-reject", "--hermes-repo", REPO, "v0.23.5"], capture_output=True,
                          text=True, env=env, timeout=1200, cwd=base)
    return done, tmpdir


@pytest.fixture(scope="module")
def summary(probe):
    done, _ = probe
    return json.loads(done.stdout)


def test_the_probe_exits_0_when_the_tag_refuses_conveyor(probe):
    done, _ = probe
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_summary_names_the_mode_the_tag_and_its_commit(summary):
    assert summary["mode"] == "expect-reject"
    assert summary["tag"] == "v0.23.5"
    assert summary["tag_commit"] == V0235


def test_the_runtime_seen_in_process_is_v0_23_5_on_python_3_14(summary):
    runtime = summary["runtime"]
    assert runtime["base_version"] == "0.23.5", "the version the plugin loader compares must be the tag's, never unknown"
    assert runtime["commit"] == V0235
    assert summary["python"].startswith("3.14.")
    assert "/.hermes/hermes-agent" not in runtime["module_origin"], "modules must come from the throwaway checkout"


def test_the_summary_names_the_conveyor_commit_it_offered(summary):
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    assert summary["conveyor_commit"] == head.stdout.strip()


def test_the_loader_lists_conveyor_disabled_with_the_version_diagnostic(summary):
    reject = summary["reject"]
    assert reject["enabled_in_config"] is True, "conveyor must be enabled explicitly in plugins.enabled"
    assert reject["listed"] is True, "a missing plugin is a fail, not a refusal"
    assert reject["enabled"] is False
    assert REFUSAL in reject["error"]


def test_nothing_of_conveyor_was_imported_or_registered(summary):
    reject = summary["reject"]
    assert reject["module_imported"] is False, "the version gate must run before the import (sys.modules)"
    assert reject["registered"] == {"hooks": [], "cli_commands": [], "skills": []}
    assert summary["result"] == "ok"


def test_the_throwaway_root_is_removed(probe):
    _, tmpdir = probe
    assert list(tmpdir.iterdir()) == []
