"""Runs the JavaScript acceptance tests of desktop/lean/plugin.js inside the pytest suite."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def run_node_tests():
    node = shutil.which("node")
    if node is None:
        pytest.fail("Node.js not found: the Hermes Desktop entry cannot be checked without it")
    return subprocess.run(
        [node, "--test", "tests/desktop_lean.test.mjs"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


def test_desktop_entry_passes_its_node_tests():
    done = run_node_tests()
    assert done.returncode == 0, done.stdout + done.stderr


def test_missing_node_fails_instead_of_skipping(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda *args, **kwargs: None)
    with pytest.raises(pytest.fail.Exception, match="Node.js not found"):
        run_node_tests()
