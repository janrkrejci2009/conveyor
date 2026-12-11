"""Acceptance tests for card "Piso Hermes 1.0 2/2": the expect-reject mode of the floor probe.

Fast part, in the unit suite: no Hermes import, no network. `floor_probe.sh --expect-reject`
keeps every refusal of the normal mode (pinned tag, its commit, nothing created), and
docs/hermes-floor.md documents the refusal by v0.23.5. The run against the real tag lives in
tests/test_hermes_floor_reject_live.py.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
DOC = ROOT / "docs" / "hermes-floor.md"
GIT = shutil.which("git")

V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
V0235 = "a428f5344f777ccafe389c79d5b09384abef1437"
REFUSAL = "requires hermes >=1.0.0, running 0.23.5"


def git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run([GIT, "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          capture_output=True, text=True, check=True, env=env)


@pytest.fixture
def fake_hermes_repo(tmp_path):
    """A git repository whose annotated tags v1.0.0 and v0.23.5 point at a commit other than the pinned ones."""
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


@pytest.mark.parametrize("args", [["--expect-reject", "--hermes-repo", "{repo}", "v0.23.5"],
                                  ["--hermes-repo", "{repo}", "--expect-reject", "v0.23.5"]])
def test_expect_reject_still_checks_the_identity_of_the_tag(tmp_path, fake_hermes_repo, args):
    args = [str(fake_hermes_repo) if arg == "{repo}" else arg for arg in args]
    done, tmpdir = run_probe(tmp_path, *args)
    assert done.returncode == 2, done.stdout + done.stderr
    assert V0235 in done.stderr, f"the refusal must name the pinned commit of v0.23.5, got: {done.stderr!r}"
    assert list(tmpdir.iterdir()) == [], "nothing is prepared when the tag does not match"


def test_expect_reject_refuses_a_tag_outside_the_pinned_list(tmp_path, fake_hermes_repo):
    git(fake_hermes_repo, "tag", "-a", "v9.9.9", "-m", "fake tag")
    done, tmpdir = run_probe(tmp_path, "--expect-reject", "--hermes-repo", str(fake_hermes_repo), "v9.9.9")
    assert done.returncode == 2, done.stdout + done.stderr
    assert "not pinned" in done.stderr
    assert list(tmpdir.iterdir()) == []


def test_expect_reject_given_twice_is_a_usage_error(tmp_path, fake_hermes_repo):
    done, tmpdir = run_probe(tmp_path, "--expect-reject", "--expect-reject", "--hermes-repo", str(fake_hermes_repo),
                             "v0.23.5")
    assert done.returncode == 2, done.stdout + done.stderr
    assert V0235 not in done.stderr, "a repeated flag is refused as usage, before the tag is read"
    assert list(tmpdir.iterdir()) == []


def test_the_floor_doc_documents_the_refusal_by_v0_23_5():
    text = DOC.read_text(encoding="utf-8")
    assert "--expect-reject" in text
    assert V0235 in text
    assert REFUSAL in text
    assert '"mode": "expect-reject"' in text, "the doc shows the summary field that names the mode"
