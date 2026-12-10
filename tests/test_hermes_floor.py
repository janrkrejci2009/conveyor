"""The refusals of the floor probe that guard the real Hermes home, its preparation and a failure midway.

No Hermes import and no network. acceptance/floor_probe.py is run as a separate process, never
imported: its environment refusal happens before it imports anything of Hermes. The tests of
floor_probe.sh's preparation run a copy of the probe, committed in a throwaway git repository, with
fake git, uv and Python 3.14 first on PATH: the fakes record the variables and arguments each call
received, and the fake Python prints a summary instead of loading Hermes.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "floor_probe.sh"
PROBE = ROOT / "acceptance" / "floor_probe.py"
GIT = shutil.which("git")
V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
CHECKS = ["register", "veto", "handoff", "session_source", "claim", "dispatch", "kanban_db"]


def git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    return subprocess.run([GIT, "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@invalid", *args],
                          capture_output=True, text=True, check=True, env=env)


@pytest.fixture
def fake_hermes_repo(tmp_path):
    repo = tmp_path / "fake-hermes"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("fake\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "fake")
    return repo


def run_script(home, tmpdir, *args, path=None):
    env = {"PATH": path or os.environ["PATH"], "HOME": str(home), "TMPDIR": str(tmpdir)}
    return subprocess.run([str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=1200, cwd=home)


def test_a_tmpdir_inside_the_hermes_home_is_refused_before_anything_is_created(tmp_path, fake_hermes_repo):
    tmpdir = tmp_path / ".hermes" / "profiles" / "worker" / "cache"
    tmpdir.mkdir(parents=True)
    done = run_script(tmp_path, tmpdir, "--hermes-repo", str(fake_hermes_repo), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert "TMPDIR" in done.stderr
    assert list(tmpdir.iterdir()) == []


def test_a_clone_without_the_tag_is_refused_and_named_with_the_expected_commit(tmp_path, fake_hermes_repo):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    done = run_script(tmp_path, tmpdir, "--hermes-repo", str(fake_hermes_repo), "v1.0.0")
    assert done.returncode == 2, done.stdout + done.stderr
    assert V100 in done.stderr
    assert list(tmpdir.iterdir()) == []


@pytest.mark.parametrize("args", [[], ["v1.0.0"], ["--hermes-repo"], ["--hermes-repo", "x", "v1.0.0", "v0.23.5"],
                                  ["--hermes-repo", "x", "--unknown", "v1.0.0"], ["--hermes-repo", "", "v1.0.0"]])
def test_missing_or_malformed_arguments_exit_2_and_create_nothing(tmp_path, args):
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir()
    done = run_script(tmp_path, tmpdir, *args)
    assert done.returncode == 2, done.stdout + done.stderr
    assert done.stdout == ""
    assert list(tmpdir.iterdir()) == []


def probe_env(root, **changes):
    env = {"PATH": os.environ["PATH"], "HOME": str(root / "user"), "HERMES_HOME": str(root / "home"),
           "XDG_CONFIG_HOME": str(root / "xdg"), "XDG_CACHE_HOME": str(root / "xdg"), "XDG_DATA_HOME": str(root / "xdg"),
           "TMPDIR": str(root / "tmp")}
    env.update(changes)
    return {name: value for name, value in env.items() if value is not None}


def run_probe(root, env):
    args = ["--root", str(root), "--tag", "v1.0.0", "--tag-commit", V100, "--conveyor", str(ROOT),
            "--conveyor-commit", "0" * 40]
    return subprocess.run([sys.executable, "-I", str(PROBE), *args], capture_output=True, text=True, env=env,
                          timeout=60, cwd=root)


@pytest.mark.parametrize("changes", [
    {"HOME": None},
    {"HERMES_HOME": "/"},
    {"TMPDIR": "OUTSIDE"},
    {"XDG_CACHE_HOME": None},
    {"HERMES_KANBAN_TASK": "t_0000abcd"},
])
def test_the_probe_refuses_an_environment_that_reaches_outside_its_root(tmp_path, changes):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    changes = {name: (str(outside) if value == "OUTSIDE" else value) for name, value in changes.items()}
    done = run_probe(root, probe_env(root, **changes))
    assert done.returncode == 2, done.stdout + done.stderr
    assert done.stdout == ""
    assert list(root.iterdir()) == [] and list(outside.iterdir()) == []


# --- floor_probe.sh with fake git, uv and Python ---------------------------------------------------

SECRETS = {
    "UV_INDEX_FLOORQA_PASSWORD": "synthetic-password",
    "UV_INDEX_URL": "https://floorqa.example.invalid/simple",
    "UV_PUBLISH_TOKEN": "synthetic-token",
    "GH_TOKEN": "synthetic-token",
    "GITHUB_TOKEN": "synthetic-token",
    "GIT_ASKPASS": "/bin/echo",
    "SSH_AUTH_SOCK": "/nonexistent/agent.sock",
    "NETRC": "/nonexistent/netrc",
    "HTTPS_PROXY": "http://proxy.example.invalid:3128",
    "AWS_SECRET_ACCESS_KEY": "synthetic-secret",
    "HERMES_KANBAN_TASK": "t_0000abcd",
}

FAKE_GIT = """#!/bin/sh
for arg in "$@"; do
\tcase "$arg" in
\t'refs/tags/v1.0.0^{{commit}}') echo {v100}; exit 0 ;;
\tclone | checkout)
\t\tenv >"{log}/git-$arg.$$.env"
\t\tif [ "$arg" = clone ]; then for last in "$@"; do :; done; mkdir -p "$last"; printf '[tool.uv]\\n' >"$last/pyproject.toml"; fi
\t\texit 0 ;;
\tesac
done
exec {git} "$@"
"""

FAKE_UV = """#!/bin/sh
name="$1-$2"
env >"{log}/uv-$name.$$.env"
pwd >"{log}/uv-$name.$$.pwd"
case "$1 $2" in
'python dir') echo "{pydir}" ;;
'cache dir') echo "{cache}" ;;
'python install') exit 0 ;;
'python find') echo "{found}" ;;
'pip install') exit {pip_exit} ;;
venv*)
\tfor last in "$@"; do :; done
\tmkdir -p "$last/bin"
\tln -s "{venv_target}" "$last/bin/python" ;;
*) exit 1 ;;
esac
"""

FAKE_PYTHON = """#!/bin/sh
env >"{log}/python.$$.env"
echo "$2" >"{log}/python-probe-path"
cp "$2" "{log}/python-probe-ran.py"
echo '{{"tag": "v1.0.0", "result": "ok", "fake": true}}'
"""


class Fakes:
    """A synthetic HOME, a throwaway conveyor repository with the probe committed, and fake tools."""

    def __init__(self, tmp_path, **behaviour):
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.home.mkdir(exist_ok=True)
        self.log = tmp_path / "log"
        self.log.mkdir()
        self.tmpdir = tmp_path / "tmpdir"
        self.tmpdir.mkdir()
        self.hermes_repo = tmp_path / "hermes-clone"
        self.hermes_repo.mkdir()
        self.pydir = tmp_path / "uv-python"
        self.interpreter = self.pydir / "cpython-3.14.0-fake" / "bin" / "python3.14"
        self.interpreter.parent.mkdir(parents=True)
        self.write(self.interpreter, FAKE_PYTHON.format(log=self.log))
        self.repo = tmp_path / "conveyor"
        (self.repo / "acceptance").mkdir(parents=True)
        for path in (SCRIPT, PROBE):
            shutil.copy2(path, self.repo / "acceptance" / path.name)
        git(self.repo, "init", "-q")
        git(self.repo, "add", "acceptance")
        git(self.repo, "commit", "-q", "-m", "probe")
        self.commit = git(self.repo, "rev-parse", "HEAD").stdout.strip()
        settings = {"pydir": self.pydir, "cache": tmp_path / "uv-cache", "found": self.interpreter,
                    "venv_target": self.interpreter, "pip_exit": 0}
        settings.update(behaviour)
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.write(self.bin / "git", FAKE_GIT.format(log=self.log, git=GIT, v100=V100))
        self.write(self.bin / "uv", FAKE_UV.format(log=self.log, **settings))

    @staticmethod
    def write(path, text):
        path.write_text(text)
        path.chmod(0o700)

    def run(self, **extra):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "TMPDIR": str(self.tmpdir), **extra}
        script = self.repo / "acceptance" / "floor_probe.sh"
        return subprocess.run([str(script), "--hermes-repo", str(self.hermes_repo), "v1.0.0"], capture_output=True,
                              text=True, env=env, timeout=120, cwd=self.tmp)

    def calls(self, prefix):
        return sorted(self.log.glob(f"{prefix}*.env"))

    @staticmethod
    def variables(path):
        return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


def test_the_preparation_and_the_proof_see_no_credential_and_no_config_of_the_user(tmp_path):
    fakes = Fakes(tmp_path)
    done = fakes.run(**SECRETS, GIT_CONFIG_GLOBAL=str(tmp_path / "user.gitconfig"), XDG_CONFIG_HOME=str(tmp_path))
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(done.stdout)["fake"] is True
    network = fakes.calls("uv-python-install") + fakes.calls("uv-python-find") + fakes.calls("uv-venv") + \
        fakes.calls("uv-pip-install") + fakes.calls("git-clone") + fakes.calls("git-checkout")
    assert len(network) == 6, [path.name for path in fakes.log.iterdir()]
    for path in network + fakes.calls("python") + fakes.calls("uv-python-dir") + fakes.calls("uv-cache-dir"):
        seen = Fakes.variables(path)
        leaked = sorted(set(SECRETS) & set(seen))
        assert leaked == [], f"{path.name} received {leaked}"
        assert seen.get("XDG_CONFIG_HOME") != str(tmp_path), f"{path.name} received the caller's XDG_CONFIG_HOME"
    for path in network + fakes.calls("python"):
        seen = Fakes.variables(path)
        assert Path(seen["HOME"]).parent.parent == fakes.tmpdir.resolve(), f"{path.name} HOME is outside the root"
        assert Path(seen["HOME"]).parent.name.startswith("floor-probe.")
    for path in fakes.calls("uv-"):
        seen = Fakes.variables(path)
        if path.name.startswith("uv-pip-install"):
            # The install reads the tag's [tool.uv] from the checkout, and no user config: HOME is in the root.
            assert "XDG_CONFIG_HOME" not in seen and "XDG_CONFIG_DIRS" not in seen and "UV_CONFIG_FILE" not in seen
            where = Path(path.with_suffix(".pwd").read_text().strip())
            assert where.name == "hermes" and where.parent.name.startswith("floor-probe."), where
        else:
            assert seen.get("UV_NO_CONFIG") == "1", f"{path.name} may read the user's uv config"
    for path in fakes.calls("uv-python-install") + fakes.calls("uv-python-find") + fakes.calls("uv-venv"):
        assert Fakes.variables(path).get("UV_MANAGED_PYTHON") == "1"
    for path in fakes.calls("git-"):
        seen = Fakes.variables(path)
        assert seen.get("GIT_CONFIG_GLOBAL") == os.devnull and seen.get("GIT_CONFIG_NOSYSTEM") == "1"
    assert list(fakes.tmpdir.iterdir()) == []


def test_the_probe_that_runs_is_the_copy_of_the_commit_the_summary_names(tmp_path):
    fakes = Fakes(tmp_path)
    done = fakes.run()
    assert done.returncode == 0, done.stdout + done.stderr
    ran = Path((fakes.log / "python-probe-path").read_text().strip())
    assert ran.name == "floor_probe.py" and ran.parent.parent.name == "conveyor"
    assert ran.parent.parent.parent.parent == fakes.tmpdir.resolve(), "the probe did not run from the copy in the root"
    committed = git(fakes.repo, "show", f"{fakes.commit}:acceptance/floor_probe.py").stdout
    assert (fakes.log / "python-probe-ran.py").read_text() == committed


@pytest.mark.parametrize("changed", ["floor_probe.py", "floor_probe.sh"])
def test_a_local_change_to_the_probe_is_refused_before_anything_is_created(tmp_path, changed):
    fakes = Fakes(tmp_path)
    path = fakes.repo / "acceptance" / changed
    path.write_text(path.read_text() + "\n# a local change that is not in the commit\n")
    done = fakes.run()
    assert done.returncode == 2, done.stdout + done.stderr
    assert done.stdout == ""
    assert "differs from the commit" in done.stderr and fakes.commit in done.stderr
    assert list(fakes.tmpdir.iterdir()) == []
    assert not (fakes.log / "python-probe-path").exists() and fakes.calls("uv-python-install") == []


def test_an_untracked_probe_file_is_refused(tmp_path):
    fakes = Fakes(tmp_path)
    git(fakes.repo, "rm", "-q", "--cached", "acceptance/floor_probe.py")
    git(fakes.repo, "commit", "-q", "-m", "drop the probe from the commit")
    done = fakes.run()
    assert done.returncode == 2, done.stdout + done.stderr
    assert list(fakes.tmpdir.iterdir()) == []


@pytest.mark.parametrize("where", ["pydir", "cache"])
def test_a_uv_directory_inside_the_hermes_home_is_refused_before_anything_is_created(tmp_path, where):
    inside = tmp_path / "home" / ".hermes" / "tools" / where
    fakes = Fakes(tmp_path, **{where: inside})
    done = fakes.run()
    assert done.returncode == 2, done.stdout + done.stderr
    assert ".hermes" in done.stderr
    assert list(fakes.tmpdir.iterdir()) == []
    assert fakes.calls("uv-python-install") == []


def hermes_interpreter(tmp_path):
    """A Python inside the synthetic Hermes home, and a link to it from inside uv's managed directory."""
    target = tmp_path / "home" / ".hermes" / "tools" / "python-3.14" / "bin" / "python3.14"
    target.parent.mkdir(parents=True)
    target.write_text("#!/bin/sh\necho ran >\"$0.ran\"\n")
    target.chmod(0o700)
    link = tmp_path / "uv-python" / "cpython-3.14-link" / "bin" / "python3.14"
    return target, link


@pytest.mark.parametrize("case", ["outside the managed directory", "a managed link into the Hermes home"])
def test_an_interpreter_that_is_not_a_managed_python_outside_hermes_is_never_linked_or_run(tmp_path, case):
    target, link = hermes_interpreter(tmp_path)
    found = target if case == "outside the managed directory" else link
    fakes = Fakes(tmp_path, found=found)
    if found == link:
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
    done = fakes.run()
    assert done.returncode == 1, done.stdout + done.stderr
    summary = json.loads(done.stdout)
    assert summary["result"] == "fail"
    assert "managed" in summary["checks"]["register"]["detail"]
    assert fakes.calls("uv-venv") == [], "the virtual environment was created on the refused interpreter"
    assert not Path(f"{target}.ran").exists(), "the refused interpreter was run"
    assert list(fakes.tmpdir.iterdir()) == []


def test_an_environment_python_that_resolves_elsewhere_is_never_run(tmp_path):
    target, _ = hermes_interpreter(tmp_path)
    fakes = Fakes(tmp_path, venv_target=target)
    done = fakes.run()
    assert done.returncode == 1, done.stdout + done.stderr
    assert "does not resolve to the validated interpreter" in json.loads(done.stdout)["checks"]["claim"]["detail"]
    assert not Path(f"{target}.ran").exists() and fakes.calls("git-clone") == []
    assert list(fakes.tmpdir.iterdir()) == []


def test_a_failed_preparation_reports_fail_exits_1_and_removes_the_root(tmp_path):
    """uv fails after the clone: the summary says fail for every check, and the throwaway root is gone."""
    fakes = Fakes(tmp_path, pip_exit=1)
    done = fakes.run()
    assert done.returncode == 1, done.stdout + done.stderr
    summary = json.loads(done.stdout)
    assert summary["result"] == "fail" and summary["tag_commit"] == V100 and summary["conveyor_commit"] == fakes.commit
    assert sorted(summary["checks"]) == sorted(CHECKS)
    assert all(check["status"] == "fail" for check in summary["checks"].values())
    assert fakes.calls("git-clone") and not (fakes.log / "python-probe-path").exists()
    assert list(fakes.tmpdir.iterdir()) == []
