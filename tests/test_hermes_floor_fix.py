"""Acceptance tests for card "Piso Hermes 1.0 1/2, correção 1": the main branch back to green.

Two things broke when the floor probe met the plan-review hooks and a CI runner with no uv:
the dependency table in docs/hermes-floor.md had no row for the two new hooks, and
acceptance/floor_probe.sh asked for uv before it checked the identity of the tag, so a wrong
tag was refused without naming the expected commit. No Hermes import, no network.
"""

import os
import re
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
NEW_HOOKS = ["pre_api_request", "pre_auxiliary_call"]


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


@pytest.fixture
def path_without_uv(tmp_path):
    """A PATH with one directory that links every command of the current PATH except uv and uvx."""
    bindir = tmp_path / "bin-without-uv"
    bindir.mkdir()
    for directory in os.environ["PATH"].split(os.pathsep):
        if not directory or not os.path.isdir(directory):
            continue
        for entry in os.listdir(directory):
            source = os.path.join(directory, entry)
            target = bindir / entry
            if entry in ("uv", "uvx") or target.exists() or target.is_symlink():
                continue
            if os.path.isfile(source) and os.access(source, os.X_OK):
                target.symlink_to(source)
    assert shutil.which("uv", path=str(bindir)) is None
    assert shutil.which("git", path=str(bindir)) is not None
    return str(bindir)


def run_without_uv(tmp_path, path, *args):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    env = {"PATH": path, "HOME": str(tmp_path), "TMPDIR": str(tmpdir)}
    done = subprocess.run([str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60, cwd=tmp_path)
    return done, tmpdir


@pytest.mark.parametrize("tag,commit", [("v1.0.0", V100), ("v0.23.5", V0235)])
def test_a_wrong_tag_is_refused_with_the_expected_commit_even_without_uv(tmp_path, fake_hermes_repo,
                                                                          path_without_uv, tag, commit):
    done, tmpdir = run_without_uv(tmp_path, path_without_uv, "--hermes-repo", str(fake_hermes_repo), tag)
    assert done.returncode == 2, done.stdout + done.stderr
    assert commit in done.stderr, f"the refusal must name the pinned commit, got: {done.stderr!r}"
    assert "uv is not on PATH" not in done.stderr, "the identity of the tag is checked before uv is required"
    assert list(tmpdir.iterdir()) == []


def test_a_missing_clone_is_refused_before_uv_is_required(tmp_path, path_without_uv):
    done, tmpdir = run_without_uv(tmp_path, path_without_uv, "--hermes-repo", str(tmp_path / "nowhere"), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert "uv is not on PATH" not in done.stderr
    assert V100 in done.stderr
    assert list(tmpdir.iterdir()) == []


def test_uv_is_still_required_after_the_identity_and_before_the_root():
    """The fix moves the uv refusal; it does not drop it. A fake repo cannot carry the pinned commit,
    so the order is read from the script."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'refuse "uv is not on PATH"' in text
    identity = text.index('refs/tags/$TAG^{commit}')
    uv_check = text.index('refuse "uv is not on PATH"')
    assert identity < uv_check, "the tag identity is checked before uv is required"
    assert uv_check < text.index('ROOT=$(mktemp -d "$BASE/'), "uv is still required before the throwaway root is created"


FAKE_GIT = """#!/bin/sh
# Answers the pinned commit only for the identity query of the tag v1.0.0; every other call is the real git.
rev_parse=""
tag_query=""
for arg in "$@"; do
\tcase "$arg" in
\trev-parse) rev_parse=1 ;;
\t"refs/tags/v1.0.0^{commit}") tag_query=1 ;;
\tesac
done
if [ -n "$rev_parse" ] && [ -n "$tag_query" ]; then
\techo "$*" >> "__LOG__"
\techo "__COMMIT__"
\texit 0
fi
exec "__GIT__" "$@"
"""


def test_with_a_valid_identity_and_no_uv_the_probe_refuses_uv_after_checking_the_tag(tmp_path):
    """Behaviour, not text: the identity passes (a fake git answers the pinned commit for the tag), uv is
    missing, and the script must stop with exit 2 and "uv is not on PATH" before it creates anything. The
    fake git logs the identity query, so the identity must have been checked before the uv refusal."""
    real_git = shutil.which("git")
    real_bash = shutil.which("bash")
    assert real_git and real_bash
    bindir = tmp_path / "bin-fake-git"
    bindir.mkdir()
    log = tmp_path / "identity-queries.log"
    fake = bindir / "git"
    fake.write_text(FAKE_GIT.replace("__LOG__", str(log)).replace("__COMMIT__", V100).replace("__GIT__", real_git))
    fake.chmod(0o755)
    path = os.pathsep.join([str(bindir), "/usr/bin", "/bin"])
    if shutil.which("uv", path=path) or shutil.which("uvx", path=path):
        pytest.skip("uv is installed in /usr/bin or /bin; this test needs a PATH without uv")
    assert shutil.which("realpath", path=path), "the script requires realpath"
    clone = tmp_path / "any-hermes-dir"
    clone.mkdir()
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    env = {"PATH": path, "HOME": str(tmp_path), "TMPDIR": str(tmpdir)}
    done = subprocess.run([real_bash, str(SCRIPT), "--hermes-repo", str(clone), "v1.0.0"],
                          capture_output=True, text=True, env=env, timeout=60, cwd=tmp_path)
    assert done.returncode == 2, done.stdout + done.stderr
    assert log.exists() and "refs/tags/v1.0.0^{commit}" in log.read_text(), \
        f"the identity of the tag must be checked before uv is required; stderr: {done.stderr!r}"
    assert "uv is not on PATH" in done.stderr, f"with a valid identity and no uv, uv is refused: {done.stderr!r}"
    assert "not the pinned commit" not in done.stderr and "has no tag" not in done.stderr, done.stderr
    assert list(tmpdir.iterdir()) == []


def matrix_rows():
    rows = []
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if not line.strip().startswith("|"):
            if rows:
                break
            continue
        rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows[2:]


@pytest.mark.parametrize("hook", NEW_HOOKS)
def test_the_floor_table_has_a_static_row_for_each_plan_review_hook(hook):
    rows = {row[0].strip("`"): row for row in matrix_rows()}
    assert hook in rows, f"docs/hermes-floor.md has no row for {hook}"
    line = " | ".join(rows[hook])
    assert re.search(r"[\w/]+\.py:\d+", line), f"no emitter file:line at the tag in: {line}"
    assert re.search(r"static: `tests/test_plan_review_receipt\.py::\w+`", line), \
        f"the row must cite the unit test of tests/test_plan_review_receipt.py that proves conveyor's effect: {line}"
    assert "provider" in line and "model" in line, f"the row must name the fields conveyor reads: {line}"
