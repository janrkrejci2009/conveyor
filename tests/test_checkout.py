"""Acceptance tests for checkout.py (Git blindado na fila 2/3): the local checkout is synced through the queue's mirror.

The checkout's origin is `git@github.com:acme/shop.git`. "GitHub" is a bare repository in tmp_path: the tests swap
`mirror.github_url` for its path and `safegit.NETWORK_PROTOCOL` for "file". The queue's root is in tmp_path, HOME is
temporary and PATH is a known list. Setup uses plain git with no protection; the code under test uses `safegit`.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conveyor import checkout, mirror, safegit

KNOWN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
ORIGIN = "git@github.com:acme/shop.git"
PREFIX = "conveyor did not update the local checkout: "
DOCS = Path(__file__).resolve().parents[1] / "docs"


@pytest.fixture(autouse=True)
def known_environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", KNOWN_PATH)
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name, raising=False)
    return home


def setup_env():
    return {"PATH": KNOWN_PATH, "HOME": os.environ["HOME"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}


def git(cwd, *args):
    """Test setup only: plain git, never through safegit."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=setup_env(), check=True)
    return done.stdout.strip()


class Repo:
    """`hub` is GitHub's acme/shop; `seed` pushes to it; `checkout` is the local clone; the card's worktree hangs under it."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.hub = tmp_path / "hub" / "acme" / "shop.git"
        self.hub.parent.mkdir(parents=True)
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.hub))
        self.seed = tmp_path / "seed"
        self.seed.mkdir()
        git(self.seed, "init", "-q", "-b", "main")
        git(self.seed, "remote", "add", "origin", str(self.hub))
        (self.seed / "a.txt").write_text("one\n")
        git(self.seed, "add", "a.txt")
        git(self.seed, "commit", "-q", "-m", "one")
        git(self.seed, "push", "-q", "origin", "main")
        self.checkout = tmp_path / "checkout"
        git(tmp_path, "clone", "-q", str(self.hub), str(self.checkout))
        git(self.checkout, "remote", "set-url", "origin", ORIGIN)
        self.worktree = self.checkout / ".worktrees" / "t_1"
        git(self.checkout, "worktree", "add", "-q", "-b", "card", str(self.worktree))
        self.root = tmp_path / "queue-root"
        self.root.mkdir()
        self.mirror = mirror.path(self.root, "acme", "shop")

    def head(self):
        return git(self.checkout, "rev-parse", "HEAD")

    def hub_main(self):
        return git(self.hub, "--git-dir", str(self.hub), "rev-parse", "refs/heads/main")

    def remote_refs(self):
        return git(self.checkout, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes")

    def files(self):
        return sorted((p.name, p.read_text()) for p in self.checkout.iterdir() if p.is_file())

    def state(self):
        return self.head(), self.files(), self.remote_refs()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(mirror, "github_url", lambda owner, name: str(tmp_path / "hub" / owner / f"{name}.git"))
    monkeypatch.setattr(safegit, "NETWORK_PROTOCOL", "file")
    return Repo(tmp_path)


def merged_upstream(repo, name="b.txt"):
    (repo.seed / name).write_text("two\n")
    git(repo.seed, "add", name)
    git(repo.seed, "commit", "-q", "-m", "two")
    git(repo.seed, "push", "-q", "origin", "main")


def sync(repo, workspace=None, base="main", **kwargs):
    return checkout.sync(str(workspace or repo.worktree), "acme/shop", base, root=repo.root, **kwargs)


class Spy:
    """A runner that records every call and passes it to the real safegit.run."""

    def __init__(self, real=safegit.run):
        self.real, self.calls = real, []

    def __call__(self, argv, *, env, stdin=None, text=True):
        self.calls.append((list(argv), dict(env)))
        return self.real(argv, env=env, stdin=stdin, text=text)


# --- the nine behaviours of the old sync, on the new fixture -----------------------------------------------------

def test_a_clean_main_behind_origin_advances_by_fast_forward_through_the_mirror(repo):
    merged_upstream(repo)
    result = sync(repo)
    assert (result.status, result.ok) == ("updated", True)
    assert (repo.checkout / "b.txt").read_text() == "two\n"
    assert repo.head() == repo.hub_main()
    assert git(repo.checkout, "rev-parse", "refs/remotes/origin/main") == repo.hub_main()
    assert git(repo.checkout, "config", "--get", "remote.origin.url") == ORIGIN
    assert git(repo.mirror, "--git-dir", str(repo.mirror), "rev-parse", "refs/heads/main") == repo.hub_main()


def test_a_main_that_is_already_current_changes_nothing(repo):
    assert sync(repo).status == "current"


def test_a_dirty_main_is_left_alone_and_says_so(repo):
    merged_upstream(repo)
    (repo.checkout / "a.txt").write_text("edited\n")
    result = sync(repo)
    assert (result.status, result.ok) == ("dirty", False)
    assert (repo.checkout / "a.txt").read_text() == "edited\n"
    assert not (repo.checkout / "b.txt").exists()
    assert "uncommitted" in result.detail


def test_a_main_with_a_commit_of_its_own_is_left_alone(repo):
    merged_upstream(repo)
    (repo.checkout / "own.txt").write_text("mine\n")
    git(repo.checkout, "add", "own.txt")
    git(repo.checkout, "commit", "-q", "-m", "own")
    before = repo.head()
    result = sync(repo)
    assert (result.status, result.ok) == ("local-commits", False)
    assert repo.head() == before


def test_a_checkout_on_another_branch_is_left_alone(repo):
    merged_upstream(repo)
    git(repo.checkout, "checkout", "-q", "-b", "wip")
    result = sync(repo)
    assert (result.status, result.ok) == ("not-on-base", False)
    assert git(repo.checkout, "rev-parse", "--abbrev-ref", "HEAD") == "wip"


def test_a_checkout_of_another_repository_is_left_alone_and_the_mirror_is_not_created(repo):
    git(repo.checkout, "remote", "set-url", "origin", "git@github.com:acme/other.git")
    assert sync(repo).status == "wrong-remote"
    assert not repo.mirror.exists() and not os.path.lexists(repo.root / "plugin-data")


def test_a_workspace_that_is_gone_is_reported_without_git(repo, tmp_path):
    spy = Spy()
    assert sync(repo, tmp_path / "gone", run=spy).status == "no-workspace"
    assert spy.calls == []


def test_a_failing_fetch_is_reported_and_changes_nothing(repo):
    merged_upstream(repo)
    shutil.move(str(repo.hub), str(repo.tmp / "moved-away.git"))
    before = repo.state()
    result = sync(repo)
    assert (result.status, result.ok) == ("fetch-failed", False)
    assert repo.state() == before


def test_a_card_with_no_workspace_path_has_nothing_to_update(repo):
    assert checkout.sync("", "acme/shop", "main", root=repo.root).status == "no-workspace"


# --- a) the config of the checkout is checked before any write ---------------------------------------------------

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
    git(repo, "config", "remote.origin.uploadpack", f"touch {marker}; git-upload-pack")


VECTORS = [vector_insteadof_ext, vector_credential_helper, vector_fsmonitor, vector_include_path, vector_include_if,
           vector_filter_in_worktree_scope, vector_uploadpack]


@pytest.mark.parametrize("vector", VECTORS, ids=[v.__name__ for v in VECTORS])
def test_a_config_key_outside_the_list_is_unsafe_config_and_nothing_moves(repo, vector):
    merged_upstream(repo)
    marker = repo.tmp / "MARKER-SYNC"
    vector(repo.checkout, marker)
    before = repo.state()
    result = sync(repo)
    assert (result.status, result.ok) == ("unsafe-config", False)
    assert result.detail == f"{PREFIX}{safegit.REFUSAL}."
    assert not marker.exists()
    assert repo.state() == before
    assert not repo.mirror.exists()


# --- b) hooks of the checkout never run --------------------------------------------------------------------------

def test_hooks_of_the_checkout_do_not_run_during_an_update(repo):
    merged_upstream(repo)
    marker = repo.tmp / "MARKER-HOOK"
    hooks = repo.tmp / "hooks"
    hooks.mkdir()
    for name in ("reference-transaction", "post-merge"):
        script = hooks / name
        script.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
        script.chmod(0o755)
    git(repo.checkout, "config", "core.hooksPath", str(hooks))
    assert sync(repo).status == "updated"
    assert not marker.exists()
    git(repo.checkout, "update-ref", "refs/heads/probe", "HEAD")
    assert marker.exists(), "control: plain git runs the hook, so the test above is meaningful"


# --- c) and d) the identity of origin is the raw value -----------------------------------------------------------

@pytest.mark.parametrize("url", ["https://evil.example/acme/shop.git", "https://github.com.evil.example/acme/shop",
                                 "https://github.com/acme/shop//"])
def test_an_origin_that_is_not_the_repository_on_github_is_wrong_remote_and_fetches_nothing(repo, url):
    merged_upstream(repo)
    git(repo.checkout, "remote", "set-url", "origin", url)
    before = repo.state()
    assert sync(repo).status == "wrong-remote"
    assert repo.state() == before
    assert not repo.mirror.exists()


def test_two_origin_urls_are_wrong_remote(repo):
    merged_upstream(repo)
    git(repo.checkout, "config", "--add", "remote.origin.url", ORIGIN)
    assert sync(repo).status == "wrong-remote"
    assert not repo.mirror.exists()


def test_no_origin_url_is_wrong_remote(repo):
    merged_upstream(repo)
    git(repo.checkout, "config", "--unset-all", "remote.origin.url")
    assert sync(repo).status == "wrong-remote"
    assert not repo.mirror.exists()


@pytest.mark.parametrize("url", [ORIGIN, "ssh://git@github.com/acme/shop", "https://github.com/Acme/Shop/"])
def test_each_github_form_of_the_repository_is_accepted(repo, url):
    merged_upstream(repo)
    git(repo.checkout, "remote", "set-url", "origin", url)
    assert sync(repo).status == "updated"
    assert repo.head() == repo.hub_main()


def test_an_insteadof_that_would_rewrite_origin_is_unsafe_config(repo):
    merged_upstream(repo)
    git(repo.checkout, "config", f"url.{repo.hub}.insteadOf", "git@github.com:")
    before = repo.state()
    assert sync(repo).status == "unsafe-config"
    assert repo.state() == before


# --- e), f), g) the move itself ----------------------------------------------------------------------------------

def test_a_status_that_fails_is_status_failed_and_head_stays(repo):
    merged_upstream(repo)
    before = repo.head()

    def status_fails(argv, *, env, stdin=None, text=True):
        if "status" in argv:
            return safegit.Result(128, "", "")
        return safegit.run(argv, env=env, stdin=stdin, text=text)

    result = sync(repo, run=status_fails)
    assert (result.status, result.ok) == ("status-failed", False)
    assert result.detail.startswith(PREFIX)
    assert repo.head() == before


def test_an_ignored_file_in_the_way_of_a_new_file_is_ff_failed_and_kept(repo):
    git_dir = Path(git(repo.checkout, "rev-parse", "--absolute-git-dir"))
    (git_dir / "info").mkdir(exist_ok=True)
    (git_dir / "info" / "exclude").write_text("b.txt\n")
    (repo.checkout / "b.txt").write_text("local\n")
    merged_upstream(repo)
    before = repo.head()
    result = sync(repo)
    assert (result.status, result.ok) == ("ff-failed", False)
    assert (repo.checkout / "b.txt").read_text() == "local\n"
    assert repo.head() == before


def test_a_second_run_after_an_update_is_current_and_writes_no_reflog(repo):
    merged_upstream(repo)
    assert sync(repo).status == "updated"
    git_dir = Path(git(repo.checkout, "rev-parse", "--absolute-git-dir"))
    logs = [git_dir / "logs" / "HEAD", git_dir / "logs" / "refs" / "heads" / "main"]
    head, reflogs = repo.head(), [p.read_text() for p in logs]
    assert sync(repo).status == "current"
    assert repo.head() == head
    assert [p.read_text() for p in logs] == reflogs


# --- h) every git call goes through the runner, with a safe environment ------------------------------------------

def test_every_git_call_goes_through_the_runner_with_a_minimal_environment(repo, monkeypatch):
    merged_upstream(repo)
    monkeypatch.setenv("GH_TOKEN", "TOKEN-MARKER")
    spy = Spy()

    def bypass(*a, **k):
        raise AssertionError("safegit.run was called without the runner handed to sync")

    monkeypatch.setattr(safegit, "run", bypass)
    assert sync(repo, run=spy).status == "updated"
    assert spy.calls
    for argv, env in spy.calls:
        assert argv[0] == "git"
        assert "GIT_ALLOW_PROTOCOL" in env
        assert "GH_TOKEN" not in env and "TOKEN-MARKER" not in repr(env)
    discovery = [(argv, env) for argv, env in spy.calls if "--git-common-dir" in argv]
    assert discovery and discovery[0] == spy.calls[0]
    assert discovery[0][1]["GIT_ALLOW_PROTOCOL"] == "none"
    local = [(argv, env) for argv, env in spy.calls if "fetch" in argv and str(repo.checkout) in argv]
    assert len(local) == 1
    argv, env = local[0]
    assert env["GIT_ALLOW_PROTOCOL"] == "file"
    assert argv[-2:] == [str(repo.mirror), "+refs/heads/main:refs/remotes/origin/main"]
    options = argv[argv.index("fetch") + 1:-2]
    assert set(safegit.FETCH_FLAGS) | {"--refmap=", "--no-prune"} == set(options)


@pytest.mark.parametrize("base", ["-x", "main;x", "main/x", ""])
def test_a_base_outside_the_rule_is_not_on_base_without_any_git(repo, base):
    spy = Spy()
    assert sync(repo, base=base, run=spy).status == "not-on-base"
    assert spy.calls == []


# --- i), j) what is not a normal checkout or not a usable mirror -------------------------------------------------

def test_a_worktree_of_a_bare_repository_is_not_a_checkout(repo):
    bare = repo.tmp / "bare-clone.git"
    git(repo.tmp, "clone", "-q", "--bare", str(repo.hub), str(bare))
    git(bare, "--git-dir", str(bare), "remote", "set-url", "origin", ORIGIN)
    worktree = repo.tmp / "bare-worktree"
    git(bare, "--git-dir", str(bare), "worktree", "add", "-q", "-b", "card", str(worktree))
    assert sync(repo, worktree).status == "not-a-checkout"
    assert not repo.mirror.exists()


def test_a_mirror_path_taken_by_an_empty_folder_is_fetch_failed_and_the_checkout_stays(repo):
    merged_upstream(repo)
    repo.mirror.mkdir(parents=True)
    before = repo.state()
    assert sync(repo).status == "fetch-failed"
    assert repo.state() == before
    assert list(repo.mirror.iterdir()) == []


# --- the codes and the docs --------------------------------------------------------------------------------------

def test_the_codes_of_a_checkout_that_did_not_move():
    assert set(checkout.NOT_UPDATED) == {"no-workspace", "not-a-checkout", "unsafe-config", "wrong-remote",
                                         "fetch-failed", "not-on-base", "dirty", "local-commits", "status-failed",
                                         "ff-failed"}
    assert checkout.NOT_UPDATED["unsafe-config"] == safegit.REFUSAL


def test_the_docs_describe_the_sync_through_the_mirror_and_its_limit():
    text = (DOCS / "merge.md").read_text(encoding="utf-8")
    section = text.split("## The local checkout", 1)[1].split("\n## ", 1)[0]
    for code in checkout.NOT_UPDATED:
        assert f"`{code}`" in section
    assert "mirror" in section
    assert "git fetch origin <base>" not in section
    limits = (DOCS / "limits.md").read_text(encoding="utf-8")
    assert any("checkout" in line and "sandbox" in line for line in limits.splitlines())
