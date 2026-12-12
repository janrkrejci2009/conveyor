"""Acceptance tests for safegit.py (Git blindado na fila 1/3).

`safegit.run` runs one git command with a child environment built from scratch, and `safegit.config_refusal`
reads the local and worktree config of a repository against a closed list of keys. Every repository here is a
throwaway one under tmp_path; HOME is a temporary folder and PATH is a known list.
"""

import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

from conveyor import safegit

KNOWN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
FIXED = "the git config of the checkout has a key conveyor does not allow"


@pytest.fixture(autouse=True)
def known_environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", KNOWN_PATH)
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name, raising=False)
    return home


def setup_env(home):
    return {"PATH": KNOWN_PATH, "HOME": str(home), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(cwd, *args):
    """Test setup only: plain git, never through safegit."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env=setup_env(Path(os.environ["HOME"])), check=True)
    return done.stdout.strip()


def unprotected_git(cwd, *args):
    """The control: plain git with no protection at all, so a poisoned config really fires."""
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                          env=setup_env(Path(os.environ["HOME"])), check=False)


def new_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    return path


def upstream(tmp_path):
    """A bare repository with one commit on main: the local stand-in for any remote."""
    seed = new_repo(tmp_path / "seed")
    (seed / "a.txt").write_text("one\n")
    git(seed, "add", "a.txt")
    git(seed, "commit", "-q", "-m", "one")
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(tmp_path / "up.git"))
    return tmp_path / "up.git", git(seed, "rev-parse", "HEAD")


def has_ref(repo, ref):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref], capture_output=True,
                          env=setup_env(Path(os.environ["HOME"]))).returncode == 0


class Fake:
    """A runner that answers `config --list` with a fixed result and records each call."""

    def __init__(self, returncode=0, stdout="", stderr=""):
        self.result = safegit.Result(returncode, stdout, stderr)
        self.calls = []

    def __call__(self, argv, *, env, stdin=None, text=True):
        self.calls.append((list(argv), dict(env)))
        return self.result


# --- constants -----------------------------------------------------------------------------------------------------

def test_constants_are_the_decided_ones():
    assert safegit.TIMEOUT_SECONDS == 600
    assert safegit.NETWORK_PROTOCOL == "https"
    assert safegit.REFUSAL == FIXED
    assert tuple(safegit.FETCH_FLAGS) == ("--quiet", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                                          "--no-auto-maintenance")


# --- env -----------------------------------------------------------------------------------------------------------

PROTECTIONS = {"core.hooksPath": "/dev/null", "core.fsmonitor": "false", "core.commitGraph": "false",
               "submodule.recurse": "false", "fetch.recurseSubmodules": "false", "maintenance.auto": "false",
               "gc.auto": "0"}


def config_pairs(env):
    count = int(env["GIT_CONFIG_COUNT"])
    return {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(count)}


def test_env_is_built_from_scratch_and_carries_no_token(monkeypatch):
    for name, value in {"GH_TOKEN": "TOKEN-MARKER-1", "GITHUB_TOKEN": "TOKEN-MARKER-2", "OPENAI_API_KEY": "KEY-MARKER",
                        "SSH_AUTH_SOCK": "/tmp/agent-marker", "GIT_DIR": "/tmp/gitdir-marker",
                        "GIT_WORK_TREE": "/tmp/worktree-marker", "GIT_CONFIG_GLOBAL": "/tmp/global-marker",
                        "GIT_SSH_COMMAND": "touch /tmp/ssh-marker", "LANG": "C.UTF-8", "TMPDIR": "/tmp"}.items():
        monkeypatch.setenv(name, value)
    before = dict(os.environ)
    env = safegit.env("https")
    assert dict(os.environ) == before
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert env["GIT_GRAFT_FILE"] == "/dev/null/conveyor-no-grafts"
    assert config_pairs(env) == PROTECTIONS
    assert env["PATH"] == KNOWN_PATH and env["HOME"] == os.environ["HOME"]
    assert env["LANG"] == "C.UTF-8" and env["TMPDIR"] == "/tmp"
    allowed = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "GIT_ALLOW_PROTOCOL", "GIT_TERMINAL_PROMPT",
               "GIT_NO_REPLACE_OBJECTS", "GIT_GRAFT_FILE", "GIT_CONFIG_COUNT"}
    extra = {key for key in env if key not in allowed and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    assert extra == set()
    assert "MARKER" not in repr(env) and "marker" not in repr(env)


def test_env_takes_the_protocol_list_it_is_given():
    assert safegit.env("none")["GIT_ALLOW_PROTOCOL"] == "none"
    assert safegit.env("file")["GIT_ALLOW_PROTOCOL"] == "file"
    assert config_pairs(safegit.env("none")) == PROTECTIONS


# --- run -----------------------------------------------------------------------------------------------------------

def test_run_gives_the_child_exactly_the_env_it_was_handed(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "TOKEN-MARKER-1")
    env = safegit.env("none")
    result = safegit.run(["/usr/bin/env"], env=env)
    assert result.returncode == 0
    seen = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    assert seen == env


def test_run_passes_stdin_and_returns_text_by_default():
    result = safegit.run(["/bin/cat"], env=safegit.env("none"), stdin="hello\n")
    assert (result.returncode, result.stdout) == (0, "hello\n")


def test_run_returns_bytes_when_asked():
    result = safegit.run(["/usr/bin/printf", "\\377\\000x"], env=safegit.env("none"), text=False)
    assert (result.returncode, result.stdout) == (0, b"\xff\x00x")


def test_run_a_missing_binary_is_minus_one_and_never_raises():
    result = safegit.run(["conveyor-no-such-binary-xyz"], env=safegit.env("none"))
    assert (result.returncode, result.stdout, result.stderr) == (-1, "", "")


def test_run_a_timeout_is_minus_one(monkeypatch):
    monkeypatch.setattr(safegit, "TIMEOUT_SECONDS", 1)
    started = time.monotonic()
    result = safegit.run(["/bin/sleep", "5"], env=safegit.env("none"))
    assert (result.returncode, result.stdout, result.stderr) == (-1, "", "")
    assert time.monotonic() - started < 4


def test_run_output_that_is_not_utf8_is_minus_one_in_text_mode():
    result = safegit.run(["/usr/bin/printf", "\\377\\376"], env=safegit.env("none"))
    assert (result.returncode, result.stdout, result.stderr) == (-1, "", "")


# --- config_refusal: real repositories ------------------------------------------------------------------------------

def vector_insteadof_ext(repo, marker):
    git(repo, "config", f"url.ext::sh -c touch% {marker}.insteadOf", "git@github.com:")
    git(repo, "config", "protocol.ext.allow", "always")


def vector_credential_helper(repo, marker):
    git(repo, "config", "credential.https://github.com.helper", f"!touch {marker}")


def vector_fsmonitor(repo, marker):
    git(repo, "config", "core.fsmonitor", f"touch {marker}")


def vector_include_path(repo, marker):
    included = repo.parent / "included.cfg"
    included.write_text(f'[url "ext::sh -c touch% {marker}"]\n\tinsteadOf = git@github.com:\n')
    git(repo, "config", "include.path", str(included))


def vector_include_if(repo, marker):
    included = repo.parent / "included-if.cfg"
    included.write_text(f"[core]\n\tfsmonitor = touch {marker}\n")
    git(repo, "config", "includeIf.gitdir:/.path", str(included))


def vector_filter_in_worktree_scope(repo, marker):
    git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--worktree", "filter.x.smudge", f"touch {marker}")


def vector_uploadpack(repo, marker):
    git(repo, "config", "remote.origin.url", "git@github.com:acme/shop.git")
    git(repo, "config", "remote.origin.uploadpack", f"touch {marker}; git-upload-pack")


VECTORS = [vector_insteadof_ext, vector_credential_helper, vector_fsmonitor, vector_include_path, vector_include_if,
           vector_filter_in_worktree_scope, vector_uploadpack]


@pytest.mark.parametrize("vector", VECTORS, ids=[v.__name__ for v in VECTORS])
def test_refusal_names_no_key_and_runs_nothing_for_each_vector(tmp_path, vector):
    repo = new_repo(tmp_path / "repo")
    marker = tmp_path / "MARKER-REFUSAL"
    vector(repo, marker)
    seen = []

    def spy(argv, *, env, stdin=None, text=True):
        seen.append((list(argv), env))
        return safegit.run(argv, env=env, stdin=stdin, text=text)

    answer = safegit.config_refusal(spy, repo)
    assert answer == FIXED
    assert not marker.exists()
    assert "MARKER" not in answer and "sh -c" not in answer and "touch" not in answer
    assert len(seen) == 1
    argv, env = seen[0]
    assert argv == ["git", "-C", str(repo), "config", "--no-includes", "--null", "--name-only", "--show-scope", "--list"]
    assert env == safegit.env("none")


def test_refusal_accepts_a_repo_with_every_key_of_the_inventory(tmp_path):
    repo = new_repo(tmp_path / "repo")
    for key, value in [("core.repositoryformatversion", "1"), ("core.hooksPath", ".githooks"),
                       ("core.untrackedCache", "true"), ("extensions.worktreeConfig", "true"),
                       ("extensions.objectFormat", "sha1"), ("push.autoSetupRemote", "true"),
                       ("user.name", "t"), ("user.email", "t@example.com"),
                       ("remote.origin.url", "git@github.com:acme/shop.git"),
                       ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"),
                       ("branch.main.remote", "origin"), ("branch.main.merge", "refs/heads/main"),
                       ("branch.feature/x.vscode-merge-base", "origin/main")]:
        git(repo, "config", key, value)
    assert safegit.config_refusal(safegit.run, repo) == ""


def test_refusal_ignores_the_global_config_of_the_user(tmp_path, known_environment):
    (known_environment / ".gitconfig").write_text(
        '[url "ext::sh -c true"]\n\tinsteadOf = git@github.com:\n[credential]\n\thelper = !true\n')
    repo = new_repo(tmp_path / "repo")
    assert safegit.config_refusal(safegit.run, repo) == ""


def test_refusal_of_a_path_that_does_not_exist_is_the_fixed_text(tmp_path):
    answer = safegit.config_refusal(safegit.run, tmp_path / "does-not-exist")
    assert answer == FIXED


# --- config_refusal: fake runner ------------------------------------------------------------------------------------

def test_refusal_on_a_failing_command_hides_stderr():
    fake = Fake(returncode=1, stderr="fatal: SECRET-MARKER in url.ext::sh")
    assert safegit.config_refusal(fake, Path("/x")) == FIXED


def test_refusal_on_an_odd_number_of_fields():
    assert safegit.config_refusal(Fake(stdout="local\0core.bare\0local\0"), Path("/x")) == FIXED


def test_refusal_on_an_empty_scope():
    assert safegit.config_refusal(Fake(stdout="\0core.bare\0"), Path("/x")) == FIXED


def test_refusal_reads_only_local_and_worktree_scopes():
    out = ("system\0url.x.insteadof\0global\0credential.helper\0command\0protocol.ext.allow\0"
           "unknown\0credential.helper\0local\0core.bare\0worktree\0core.hookspath\0")
    assert safegit.config_refusal(Fake(stdout=out), Path("/x")) == ""


@pytest.mark.parametrize("name", ["core.sshcommand", "url.x.insteadof", "http.extraheader", "core.pager",
                                  "remote.origin.uploadpack", "branch.main.rebase", "core.bare.extra",
                                  "includeif.gitdir:/.path", "user.signingkey"])
def test_refusal_on_any_key_outside_the_closed_list(name):
    assert safegit.config_refusal(Fake(stdout=f"local\0{name}\0"), Path("/x")) == FIXED


def test_refusal_lets_a_key_of_the_list_in_any_case_and_with_any_subsection():
    out = "local\0Core.HooksPath\0local\0remote.Up Stream.url\0worktree\0branch.a.b.c.merge\0"
    assert safegit.config_refusal(Fake(stdout=out), Path("/x")) == ""


# --- the barrier itself: a poisoned fetch -------------------------------------------------------------------------

def poisoned(tmp_path, name, up, marker):
    repo = new_repo(tmp_path / name)
    git(repo, "config", f"url.ext::sh -c touch% {marker}.insteadOf", str(up))
    git(repo, "config", "protocol.ext.allow", "always")
    return repo


def test_barrier_control_the_poisoned_config_really_runs_a_command_without_protection(tmp_path):
    up, _ = upstream(tmp_path)
    marker = tmp_path / "MARKER-CONTROL"
    repo = poisoned(tmp_path, "control", up, marker)
    unprotected_git(repo, "fetch", str(up), "+refs/heads/main:refs/remotes/x/main")
    assert marker.exists()


@pytest.mark.parametrize("protocols", ["file", "https"])
def test_barrier_insteadof_ext_is_refused_by_safegit_and_the_ref_is_untouched(tmp_path, protocols):
    """With "file" a plain local path would be fetched (see the positive control); the poisoned rewrite is not."""
    up, _ = upstream(tmp_path)
    marker = tmp_path / f"MARKER-{protocols}"
    repo = poisoned(tmp_path, "poisoned", up, marker)
    result = safegit.run(["git", "-C", str(repo), "fetch", *safegit.FETCH_FLAGS, str(up),
                          "+refs/heads/main:refs/remotes/x/main"], env=safegit.env(protocols))
    assert result.returncode != 0
    assert not marker.exists()
    assert not has_ref(repo, "refs/remotes/x/main")


def test_barrier_positive_control_a_clean_repo_fetches_over_file(tmp_path):
    up, head = upstream(tmp_path)
    repo = new_repo(tmp_path / "clean")
    result = safegit.run(["git", "-C", str(repo), "fetch", *safegit.FETCH_FLAGS, str(up),
                          "+refs/heads/main:refs/remotes/x/main"], env=safegit.env("file"))
    assert result.returncode == 0
    assert git(repo, "rev-parse", "refs/remotes/x/main") == head
    assert not (repo / ".git" / "FETCH_HEAD").exists()


def test_barrier_hooks_do_not_run_even_with_a_local_hooks_path(tmp_path):
    up, head = upstream(tmp_path)
    repo = new_repo(tmp_path / "hooked")
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    marker = tmp_path / "MARKER-HOOK"
    script = hooks / "reference-transaction"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    git(repo, "config", "core.hooksPath", str(hooks))
    unprotected_git(repo, "fetch", str(up), "+refs/heads/main:refs/remotes/control/main")
    assert marker.exists(), "the control must prove the hook really runs"
    marker.unlink()
    result = safegit.run(["git", "-C", str(repo), "fetch", *safegit.FETCH_FLAGS, str(up),
                          "+refs/heads/main:refs/remotes/x/main"], env=safegit.env("file"))
    assert result.returncode == 0
    assert git(repo, "rev-parse", "refs/remotes/x/main") == head
    assert not marker.exists()
