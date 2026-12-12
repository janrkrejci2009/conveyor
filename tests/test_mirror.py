"""Acceptance tests for mirror.py (Git blindado na fila 1/3).

The queue's mirror is a bare repository under <root>/plugin-data/conveyor/mirrors/<owner>/<name>.git. "GitHub" is a
bare repository in tmp_path: the tests swap `mirror.github_url` for its path and `safegit.NETWORK_PROTOCOL` for
"file". Production never puts "file" on the network side. HOME is temporary and PATH is a known list.
"""

import os
import subprocess
from pathlib import Path

import pytest

from conveyor import mirror, safegit

KNOWN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"


@pytest.fixture(autouse=True)
def known_environment(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", KNOWN_PATH)
    for name in [key for key in os.environ if key.startswith("GIT_")]:
        monkeypatch.delenv(name, raising=False)


def git(cwd, *args):
    """Test setup only: plain git, never through safegit."""
    env = {"PATH": KNOWN_PATH, "HOME": os.environ["HOME"], "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=env, check=True)
    return done.stdout.strip()


class Hub:
    """The stand-in for GitHub: a bare acme/shop with main (two commits), a feature branch and a tag."""

    def __init__(self, tmp_path):
        seed = tmp_path / "seed"
        seed.mkdir()
        git(seed, "init", "-q", "-b", "main")
        (seed / "a.txt").write_text("one\n")
        git(seed, "add", "a.txt")
        git(seed, "commit", "-q", "-m", "one")
        self.first = git(seed, "rev-parse", "HEAD")
        (seed / "b.txt").write_text("two\n")
        git(seed, "add", "b.txt")
        git(seed, "commit", "-q", "-m", "two")
        self.main = git(seed, "rev-parse", "HEAD")
        git(seed, "tag", "v1")
        git(seed, "checkout", "-q", "-b", "feature")
        (seed / "c.txt").write_text("three\n")
        git(seed, "add", "c.txt")
        git(seed, "commit", "-q", "-m", "three")
        self.feature = git(seed, "rev-parse", "HEAD")
        self.bare = tmp_path / "hub" / "acme" / "shop.git"
        self.bare.parent.mkdir(parents=True)
        git(tmp_path, "clone", "-q", "--bare", str(seed), str(self.bare))


@pytest.fixture
def hub(tmp_path, monkeypatch):
    found = Hub(tmp_path)
    monkeypatch.setattr(mirror, "github_url", lambda owner, name: str(tmp_path / "hub" / owner / f"{name}.git"))
    monkeypatch.setattr(safegit, "NETWORK_PROTOCOL", "file")
    return found


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "queue-root"
    folder.mkdir()
    return folder


def refs(repo):
    return git(repo, "--git-dir", str(repo), "for-each-ref", "--format=%(refname) %(objectname)").splitlines()


def is_commit(repo, sha):
    return subprocess.run(["git", "--git-dir", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
                          capture_output=True, env={"PATH": KNOWN_PATH, "HOME": os.environ["HOME"]}).returncode == 0


class Spy:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, *, env, stdin=None, text=True):
        self.calls.append((list(argv), dict(env)))
        return safegit.run(argv, env=env, stdin=stdin, text=text)


# --- path and url -------------------------------------------------------------------------------------------------

def test_path_is_under_the_plugin_data_of_the_root(root):
    assert mirror.path(root, "acme", "shop") == root / "plugin-data" / "conveyor" / "mirrors" / "acme" / "shop.git"


@pytest.mark.parametrize("owner,name", [("..", "shop"), ("acme", ".."), (".", "shop"), ("acme/x", "shop"),
                                        ("acme", "sh/op"), ("", "shop"), ("acme", ""), ("-acme", "shop"),
                                        ("acme", "shop\n")])
def test_path_refuses_a_name_outside_the_rule(root, owner, name):
    with pytest.raises(ValueError):
        mirror.path(root, owner, name)


def test_github_url_is_https_on_github():
    assert mirror.github_url("acme", "shop") == "https://github.com/acme/shop.git"


# --- ensure -------------------------------------------------------------------------------------------------------

def test_ensure_creates_a_bare_mirror_in_the_right_place(root):
    spy = Spy()
    found = mirror.ensure(spy, root, "acme", "shop")
    assert found == mirror.path(root, "acme", "shop")
    assert git(found, "--git-dir", str(found), "rev-parse", "--is-bare-repository") == "true"
    assert safegit.config_refusal(safegit.run, found) == ""
    assert spy.calls and all(argv[0] == "git" and "GIT_ALLOW_PROTOCOL" in env for argv, env in spy.calls)


def test_ensure_a_second_time_does_not_recreate_the_mirror(root, hub):
    first = mirror.ensure(safegit.run, root, "acme", "shop")
    assert mirror.fetch(safegit.run, first, "acme", "shop", ["+refs/heads/main:refs/heads/main"]) == 0
    before = refs(first)
    assert mirror.ensure(safegit.run, root, "acme", "shop") == first
    assert refs(first) == before == [f"refs/heads/main {hub.main}"]


def test_ensure_refuses_an_existing_mirror_with_a_key_outside_the_list(root, tmp_path):
    found = mirror.ensure(safegit.run, root, "acme", "shop")
    marker = tmp_path / "MARKER-MIRROR"
    git(found, "--git-dir", str(found), "config", "core.fsmonitor", f"touch {marker}")
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None
    assert not marker.exists()


def test_ensure_refuses_an_empty_directory_and_leaves_it_empty(root):
    target = mirror.path(root, "acme", "shop")
    target.mkdir(parents=True)
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None
    assert list(target.iterdir()) == []


def test_ensure_refuses_a_repository_that_is_not_bare(root):
    target = mirror.path(root, "acme", "shop")
    target.mkdir(parents=True)
    git(target, "init", "-q", "-b", "main")
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None


def test_ensure_does_not_discover_a_bare_repository_in_a_parent_directory(root):
    parent = mirror.path(root, "acme", "shop").parent
    parent.mkdir(parents=True)
    git(parent, "init", "-q", "--bare")
    (parent / "shop.git").mkdir()
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None
    assert list((parent / "shop.git").iterdir()) == []


def test_ensure_refuses_an_owner_folder_that_links_outside_the_root(root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    mirrors = root / "plugin-data" / "conveyor" / "mirrors"
    mirrors.mkdir(parents=True)
    (mirrors / "acme").symlink_to(outside, target_is_directory=True)
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None
    assert list(outside.iterdir()) == []


def test_ensure_refuses_a_mirror_that_links_to_a_bare_outside_the_root(root, tmp_path):
    outside = tmp_path / "outside.git"
    git(tmp_path, "init", "-q", "--bare", str(outside))
    target = mirror.path(root, "acme", "shop")
    target.parent.mkdir(parents=True)
    target.symlink_to(outside, target_is_directory=True)
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None


def test_ensure_refuses_a_mirrors_folder_that_links_outside_the_root(root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "plugin-data" / "conveyor").mkdir(parents=True)
    (root / "plugin-data" / "conveyor" / "mirrors").symlink_to(outside, target_is_directory=True)
    assert mirror.ensure(safegit.run, root, "acme", "shop") is None
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("owner,name", [("..", "shop"), ("acme", ".."), ("acme/x", "shop"), ("", "shop")])
def test_ensure_with_a_bad_name_is_none_and_creates_nothing(root, owner, name):
    assert mirror.ensure(safegit.run, root, owner, name) is None
    assert list(root.iterdir()) == []


# --- fetch --------------------------------------------------------------------------------------------------------

def test_fetch_brings_only_the_ordered_refspec_with_no_tags_and_no_fetch_head(root, hub):
    found = mirror.ensure(safegit.run, root, "acme", "shop")
    assert mirror.fetch(safegit.run, found, "acme", "shop", ["+refs/heads/main:refs/heads/main"]) == 0
    assert refs(found) == [f"refs/heads/main {hub.main}"]
    assert not (found / "FETCH_HEAD").exists()


def test_fetch_by_sha_into_an_empty_mirror_brings_both_commits_and_creates_no_ref(root, hub):
    found = mirror.ensure(safegit.run, root, "acme", "shop")
    assert mirror.fetch(safegit.run, found, "acme", "shop", [hub.first, hub.feature]) == 0
    assert is_commit(found, hub.first) and is_commit(found, hub.feature)
    assert refs(found) == []
    assert not (found / "FETCH_HEAD").exists()


def test_fetch_uses_the_flags_the_network_protocol_and_the_url_of_the_moment(root, hub):
    found = mirror.ensure(safegit.run, root, "acme", "shop")
    spy = Spy()
    assert mirror.fetch(spy, found, "acme", "shop", ["+refs/heads/main:refs/heads/main"]) == 0
    (argv, env), = spy.calls
    assert "fetch" in argv
    for flag in (*safegit.FETCH_FLAGS, "--refmap=", "--no-prune"):
        assert flag in argv
    assert argv[-2:] == [str(hub.bare), "+refs/heads/main:refs/heads/main"]
    assert env == safegit.env("file")


def test_fetch_from_a_missing_remote_is_not_zero(root, hub, monkeypatch, tmp_path):
    found = mirror.ensure(safegit.run, root, "acme", "shop")
    monkeypatch.setattr(mirror, "github_url", lambda owner, name: str(tmp_path / "missing" / f"{name}.git"))
    assert mirror.fetch(safegit.run, found, "acme", "shop", ["+refs/heads/main:refs/heads/main"]) != 0
    assert refs(found) == []


def test_fetch_with_the_production_protocol_refuses_a_local_path(root, hub, monkeypatch):
    monkeypatch.setattr(safegit, "NETWORK_PROTOCOL", "https")
    found = mirror.ensure(safegit.run, root, "acme", "shop")
    assert mirror.fetch(safegit.run, found, "acme", "shop", ["+refs/heads/main:refs/heads/main"]) != 0
    assert refs(found) == []
