"""Acceptance tests for acceptance/smoke.sh, the throwaway-Hermes smoke test.

Each test copies acceptance/smoke.sh into a fresh git repository (the checkout the script
tests is the repository it lives in), puts a fake `hermes` first on PATH and runs the script.
The fake logs its argv, environment and working directory, imitates the Hermes commands the
smoke runs, and is steered by a mode.json file next to it (the script hands Hermes a cleared
environment, so the fake cannot be steered through variables). Every fake output carries
the marker SEGREDO-TESTE-123, which must never reach the script's stdout, stderr or --out file.
"""

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "acceptance" / "smoke.sh"
MARK = "SEGREDO-TESTE-123"
CARD = "t_0000abcd"
TRIO = ["developer", "qa-reviewer", "security-reviewer"]
STEPS = ["validate", "profiles", "install", "revision", "doctor", "board", "card", "dispatch"]
ALLOWED_ENV = {"PATH", "LANG", "HOME", "HERMES_HOME", "TMPDIR", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"}
GIT = shutil.which("git")

FAKE = r'''#!{python} -I
import json, os, pathlib, subprocess, sys, time
HERE = pathlib.Path(__file__).resolve().parent
MARK = "SEGREDO-TESTE-123"
mode = json.loads((HERE / "mode.json").read_text())
args = sys.argv[1:]
profile = "default"
if args[:1] == ["-p"]:
    profile, args = args[1], args[2:]
home = pathlib.Path(os.environ.get("HERMES_HOME", "/nonexistent-hermes-home"))
pdir = home if profile == "default" else home / "profiles" / profile
record = {"argv": sys.argv[1:], "profile": profile, "env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid()}

def log(extra=None):
    if extra:
        record.update(extra)
    with open(HERE / "calls.jsonl", "a") as f:
        f.write(json.dumps(record) + "\n")

print(MARK + " noise on stderr", file=sys.stderr)

def out(obj):
    print(json.dumps(obj, indent=2))

def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True)

if args == ["--version"]:
    log()
    print("Hermes Agent v9.9.9 (fake)")
    print("Install directory: " + mode["install"])
    sys.exit(0)
if args[:2] == ["profile", "create"]:
    log()
    (home / "profiles" / args[2]).mkdir(parents=True, exist_ok=True)
    print(MARK + " profile created")
    sys.exit(0)
if args[:2] == ["plugins", "validate"]:
    log()
    print(MARK + " Validation passed.")
    sys.exit(0)
if args[:2] == ["plugins", "enable"]:
    plugin = pdir / "plugins" / "conveyor"
    if mode.get("tamper") == profile:
        git("-C", str(plugin), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "commit", "-q", "--allow-empty", "-m", "tampered")
    head = git("-C", str(plugin), "rev-parse", "HEAD")
    log({"plugin_dir": str(plugin), "plugin_head": head.stdout.strip() if head.returncode == 0 else None})
    print(MARK + " Plugin conveyor enabled.")
    sys.exit(0)
if args[:2] == ["config", "set"]:
    log()
    sys.exit(0)
if args[:2] == ["conveyor", "doctor"]:
    log()
    if mode.get("hang") == "doctor":
        (HERE / "hang.pid").write_text(str(os.getpid()))
        time.sleep(300)
    if mode.get("fail") == "doctor":
        print(MARK + " doctor failed")
        sys.exit(1)
    roles = {"developer": "implement", "qa-reviewer": "review", "security-reviewer": "review"}
    if mode.get("drop_role"):
        roles.pop(mode["drop_role"])
    out([{"profile": p, "roles": [r], "ok": True, "findings": [], "detail": MARK} for p, r in roles.items()])
    sys.exit(0)
if args[:1] == ["kanban"]:
    rest = args[1:]
    board = None
    if rest[:1] == ["--board"]:
        board, rest = rest[1], rest[2:]
    log({"board": board})
    if rest[:2] == ["boards", "create"]:
        (home / "kanban" / "boards" / rest[2]).mkdir(parents=True, exist_ok=True)
        (home / "kanban" / "boards" / rest[2] / "kanban.db").write_text("")
        print(MARK + " Created board")
        sys.exit(0)
    if rest[:2] == ["boards", "list"]:
        smoke_db = "/elsewhere/kanban/boards/smoke/kanban.db" if mode.get("db_outside") else str(home / "kanban" / "boards" / "smoke" / "kanban.db")
        out([{"slug": "default", "db_path": str(home / "kanban.db"), "description": MARK},
             {"slug": "smoke", "db_path": smoke_db, "description": MARK}])
        sys.exit(0)
    if rest[:1] == ["create"]:
        out({"id": "t_0000abcd", "title": "smoke card", "assignee": "developer", "status": "ready", "body": MARK})
        sys.exit(0)
    if rest[:1] == ["dispatch"]:
        task = "t_ffff0000" if mode.get("dispatch_other") else "t_0000abcd"
        out({"reclaimed": 0, "promoted": 0, "spawned": [{"task_id": task, "assignee": "developer", "workspace": MARK}]})
        sys.exit(0)
    if rest[:1] == ["show"]:
        claimed = bool(mode.get("show_claimed"))
        out({"task": {"id": rest[1], "status": "running" if claimed else "ready", "assignee": "developer", "body": MARK},
             "runs": [{"id": 1, "profile": "developer", "status": "running"}] if claimed else [],
             "events": [{"kind": "created"}] + ([{"kind": "claimed"}, {"kind": "spawned"}] if claimed else []),
             "comments": [], "parents": [], "children": []})
        sys.exit(0)
    sys.exit(0)
log()
sys.exit(0)
'''


def git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run([GIT, "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                          cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout.strip()


class Smoke:
    def __init__(self, base: Path):
        if not SCRIPT.is_file():
            pytest.fail("acceptance/smoke.sh does not exist yet")
        self.base = base
        self.repo = base / "repo"
        (self.repo / "acceptance").mkdir(parents=True)
        shutil.copy2(SCRIPT, self.repo / "acceptance" / "smoke.sh")
        (self.repo / "plugin.yaml").write_text("name: conveyor\nversion: 0.0.0\n")
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "fixture")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.bin = base / "bin"
        self.bin.mkdir()
        fake = self.bin / "hermes"
        fake.write_text(FAKE.replace("{python}", sys.executable))
        fake.chmod(0o755)
        self.install = base / "install"
        self.install.mkdir()
        self.tmp = base / "tmp"
        self.tmp.mkdir()
        self.mode = {"install": str(self.install)}
        self.path = os.pathsep.join([str(self.bin), str(Path(GIT).parent), "/usr/bin", "/bin"])

    def env(self, **extra):
        env = {"PATH": self.path, "LANG": "en_US.UTF-8", "HOME": str(self.base / "realhome"),
               "TMPDIR": str(self.tmp),
               "HERMES_KANBAN_TASK": "t_99999999", "HERMES_KANBAN_BOARD": "default", "HERMES_PROFILE": "developer",
               "HERMES_INSTALL_ROOT": str(self.install), "OPENAI_API_KEY": MARK, "ANTHROPIC_API_KEY": MARK}
        env.update(extra)
        return env

    def start(self, *args, cwd=None, **extra):
        (self.bin / "mode.json").write_text(json.dumps(self.mode))
        return subprocess.Popen(["bash", str(self.repo / "acceptance" / "smoke.sh"), *args],
                                cwd=cwd or self.base, env=self.env(**extra),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def run(self, *args, cwd=None, **extra):
        proc = self.start(*args, cwd=cwd, **extra)
        stdout, stderr = proc.communicate(timeout=180)
        return proc.returncode, stdout, stderr

    def calls(self):
        log = self.bin / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def leftovers(self):
        return sorted(p.name for p in self.tmp.iterdir() if p.name.startswith("conveyor-smoke."))


@pytest.fixture
def smoke(tmp_path):
    return Smoke(tmp_path)


def kind(call):
    a = call["argv"]
    if a[:1] == ["-p"]:
        a = a[2:]
    if a[:1] == ["kanban"]:
        rest = a[1:]
        if rest[:1] == ["--board"]:
            rest = rest[2:]
        return "kanban " + " ".join(rest[:2] if rest[:1] == ["boards"] else rest[:1])
    return " ".join(a[:2])


def first(calls, name):
    names = [kind(c) for c in calls]
    assert name in names, f"no `{name}` call; calls were {names}"
    return names.index(name)


# --- the run that works -------------------------------------------------------------------

def test_good_run_prints_the_safe_summary_and_removes_the_root(smoke):
    code, stdout, stderr = smoke.run()
    assert code == 0, stderr
    lines = stdout.splitlines()
    assert f"sha: {smoke.head}" in lines
    assert "hermes: Hermes Agent v9.9.9 (fake)" in lines
    assert [l for l in lines if l.startswith("step ")] == [f"step {s}: 0" for s in STEPS]
    assert "roles: developer=implement qa-reviewer=review security-reviewer=review" in lines
    assert f"card: {CARD}" in lines
    assert lines[-1] == "SMOKE OK"
    assert MARK not in stdout and MARK not in stderr
    assert smoke.leftovers() == []


def test_steps_run_in_order_and_every_kanban_command_names_the_smoke_board(smoke):
    code, _, stderr = smoke.run()
    assert code == 0, stderr
    calls = smoke.calls()
    order = ["plugins validate", "profile create", "plugins enable", "conveyor doctor",
             "kanban boards create", "kanban boards list", "kanban create", "kanban dispatch", "kanban show"]
    positions = [first(calls, name) for name in order]
    assert positions == sorted(positions), [kind(c) for c in calls]
    board_created = first(calls, "kanban boards create")
    for call in calls[board_created + 1:]:
        if call["argv"][:1] == ["kanban"] and not kind(call).startswith("kanban boards"):
            assert call["argv"][1:3] == ["--board", "smoke"], call["argv"]
    create = next(c for c in calls if kind(c) == "kanban create")
    assert "--assignee" in create["argv"] and create["argv"][create["argv"].index("--assignee") + 1] == "developer"
    assert "--json" in create["argv"]
    dispatch = next(c for c in calls if kind(c) == "kanban dispatch")
    assert "--dry-run" in dispatch["argv"] and "--json" in dispatch["argv"]
    show = next(c for c in calls if kind(c) == "kanban show")
    assert CARD in show["argv"] and "--json" in show["argv"]
    doctor = next(c for c in calls if kind(c) == "conveyor doctor")
    assert all(p in doctor["argv"] for p in TRIO) and "--json" in doctor["argv"]


def test_profiles_are_the_synthetic_trio_and_the_plugin_is_never_installed_through_the_package_manager(smoke):
    code, _, stderr = smoke.run()
    assert code == 0, stderr
    calls = smoke.calls()
    created = [c["argv"] for c in calls if kind(c) == "profile create"]
    assert sorted(a[2] for a in created) == sorted(TRIO)
    for argv in created:
        assert "--no-alias" in argv and "--no-credentials" in argv
        assert "--clone" not in argv and "--clone-all" not in argv and not any(a.startswith("--profiles") for a in argv)
    assert not any(kind(c) == "plugins install" for c in calls)
    assert not any("architect" in " ".join(c["argv"]) for c in calls)
    enabled = sorted(c["profile"] for c in calls if kind(c) == "plugins enable")
    assert enabled == sorted(TRIO)


def test_each_profile_loads_the_plugin_at_the_checkout_commit(smoke):
    code, _, stderr = smoke.run()
    assert code == 0, stderr
    enables = [c for c in smoke.calls() if kind(c) == "plugins enable"]
    for call in enables:
        home = Path(call["env"]["HERMES_HOME"])
        assert Path(call["plugin_dir"]) == home / "profiles" / call["profile"] / "plugins" / "conveyor"
        assert call["plugin_head"] == smoke.head


def test_hermes_gets_only_the_allow_list_and_a_home_inside_one_throwaway_root(smoke):
    code, _, stderr = smoke.run()
    assert code == 0, stderr
    calls = smoke.calls()
    assert calls
    tmp = smoke.tmp.resolve()
    roots = set()
    for call in calls:
        env = call["env"]
        keys = {k for k in env if not k.startswith("__CF")}
        assert keys <= ALLOWED_ENV, sorted(keys - ALLOWED_ENV)
        assert MARK not in json.dumps(env)
        home = Path(env["HOME"]).resolve()
        hermes_home = Path(env["HERMES_HOME"]).resolve()
        rel = home.relative_to(tmp)
        assert rel.parts[0].startswith("conveyor-smoke.")
        root = tmp / rel.parts[0]
        assert hermes_home.is_relative_to(root) and Path(env["TMPDIR"]).resolve().is_relative_to(root)
        roots.add(root)
    assert len(roots) == 1


# --- a step fails -------------------------------------------------------------------------

def _fails_at(smoke, step):
    code, stdout, stderr = smoke.run()
    assert code == 1, (stdout, stderr)
    assert stdout.splitlines()[-1] == f"SMOKE FAIL at {step}"
    assert step in stderr
    assert MARK not in stdout and MARK not in stderr
    assert smoke.leftovers() == []


def test_doctor_exit_code_fails_the_smoke(smoke):
    smoke.mode["fail"] = "doctor"
    _fails_at(smoke, "doctor")


def test_doctor_json_without_a_role_fails_the_smoke(smoke):
    smoke.mode["drop_role"] = "security-reviewer"
    _fails_at(smoke, "doctor")


def test_plugin_at_another_commit_fails_the_smoke(smoke):
    smoke.mode["tamper"] = "qa-reviewer"
    _fails_at(smoke, "revision")


def test_smoke_board_database_outside_the_root_fails_the_smoke(smoke):
    smoke.mode["db_outside"] = True
    _fails_at(smoke, "board")


def test_dispatch_that_would_launch_another_card_fails_the_smoke(smoke):
    smoke.mode["dispatch_other"] = True
    _fails_at(smoke, "dispatch")


def test_card_claimed_after_the_dry_run_fails_the_smoke(smoke):
    smoke.mode["show_claimed"] = True
    _fails_at(smoke, "dispatch")


# --- pre-checks refuse before anything is created ----------------------------------------

def test_install_tree_with_a_dotenv_is_refused_before_profiles(smoke):
    (smoke.install / ".env").write_text(f"OPENAI_API_KEY={MARK}\n")
    code, stdout, stderr = smoke.run()
    assert code == 2, (stdout, stderr)
    assert not any(kind(c) in {"profile create", "plugins enable", "kanban boards create"} for c in smoke.calls())
    assert MARK not in stdout and MARK not in stderr
    assert smoke.leftovers() == []


@pytest.mark.parametrize("dirt", ["untracked", "modified"])
def test_dirty_checkout_is_refused_without_a_root_or_hermes_call(smoke, dirt):
    if dirt == "untracked":
        (smoke.repo / "new_file.txt").write_text("x")
    else:
        (smoke.repo / "plugin.yaml").write_text("name: changed\n")
    code, stdout, stderr = smoke.run()
    assert code == 2, (stdout, stderr)
    assert smoke.calls() == []
    assert smoke.leftovers() == []


def test_inherited_git_variables_and_another_cwd_do_not_change_the_checked_checkout(smoke):
    other = smoke.base / "other"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    (other / "a.txt").write_text("a")
    git(other, "add", ".")
    git(other, "commit", "-q", "-m", "other")
    (other / "untracked.txt").write_text("dirty")
    code, stdout, stderr = smoke.run(cwd=other, GIT_DIR=str(other / ".git"), GIT_WORK_TREE=str(other),
                                     GIT_INDEX_FILE=str(other / ".git" / "index"))
    assert code == 0, (stdout, stderr)
    assert f"sha: {smoke.head}" in stdout.splitlines()
    assert git(other, "rev-parse", "HEAD") != smoke.head


@pytest.mark.parametrize("case", ["existing", "symlink", "relative", "no_parent"])
def test_bad_out_path_is_refused_and_left_untouched(smoke, case):
    target = smoke.base / "out.txt"
    if case == "existing":
        target.write_text("keep me\n")
        arg = str(target)
    elif case == "symlink":
        (smoke.base / "elsewhere.txt").write_text("keep me\n")
        target.symlink_to(smoke.base / "elsewhere.txt")
        arg = str(target)
    elif case == "relative":
        arg = "out.txt"
    else:
        arg = str(smoke.base / "missing" / "out.txt")
    code, stdout, stderr = smoke.run("--out", arg)
    assert code == 2, (stdout, stderr)
    assert smoke.calls() == []
    assert smoke.leftovers() == []
    if case in ("existing", "symlink"):
        assert target.read_text() == "keep me\n"
    if case == "relative":
        assert not (smoke.base / "out.txt").exists()


def test_out_gets_the_same_summary_with_mode_600(smoke):
    target = smoke.base / "summary.txt"
    code, stdout, stderr = smoke.run("--out", str(target))
    assert code == 0, stderr
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    text = target.read_text()
    assert text == stdout
    assert "SMOKE OK" in text and f"sha: {smoke.head}" in text and MARK not in text


# --- cancellation ---------------------------------------------------------------------------

def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_sigterm_while_a_step_hangs_stops_the_step_removes_the_root_and_exits_143(smoke):
    smoke.mode["hang"] = "doctor"
    proc = smoke.start()
    pid_file = smoke.bin / "hang.pid"
    deadline = time.monotonic() + 120
    while not pid_file.exists():
        assert proc.poll() is None, proc.communicate()
        assert time.monotonic() < deadline, "the doctor step never started"
        time.sleep(0.1)
    time.sleep(0.3)
    hung = int(pid_file.read_text())
    assert smoke.leftovers(), "the root should exist while the step runs"
    proc.send_signal(signal.SIGTERM)
    try:
        proc.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        os.kill(hung, signal.SIGKILL)
        pytest.fail("smoke.sh did not stop within 15 s of SIGTERM")
    assert proc.returncode == 143
    gone = time.monotonic() + 3
    while _alive(hung) and time.monotonic() < gone:
        time.sleep(0.1)
    if _alive(hung):
        os.kill(hung, signal.SIGKILL)
        pytest.fail("the hung step is still running after smoke.sh exited")
    assert smoke.leftovers() == []
