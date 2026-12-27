"""The in-process half of acceptance/floor_probe.sh: load conveyor in a Hermes release and watch it act.

Run only by floor_probe.sh, with the Python of the throwaway virtual environment that holds the Hermes
checkout of the tag, in an environment whose HOME, HERMES_HOME, XDG and TMPDIR all point inside the
throwaway root. Never imported by the unit suite. No model, no gateway, no network, no credential.

Every check drives the real Hermes code of the tag: the plugin manager, the tool dispatcher with its
pre_tool_call and post_tool_call hooks, the Kanban session policy, the system prompt section renderer
and the Kanban database with its lifecycle hooks. Only the final handlers of five tools are replaced by recording fakes:
kanban_request_review, kanban_request_changes, kanban_complete, kanban_comment and terminal. The fake terminal answers
`hermes kanban --board <board> show <card> --json` with the output of the tag's own `show --json`, run
in this process, and starts no process.

With --expect-reject the probe runs against a release below the floor instead: conveyor is enabled in
plugins.enabled and offered to the tag's own plugin loader, which must list it disabled with the version
diagnostic, before it imports the module and before anything is registered. The summary then has "mode",
"reject" and "result" instead of the checks.

Prints one JSON summary on stdout. Exit 0 when every check is ok, 1 when one fails, 2 when the
environment is refused before anything is written.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import io
import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import traceback
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

CHECKS = ("register", "veto", "handoff", "session_source", "claim", "dispatch", "kanban_db", "prompt_section")
SKILLS = ("implement", "review", "worker-contract")
SECTION = "conveyor-contract"
BOARD = "floor-probe"
IMPLEMENTER = "developer"
CHAIN = ("qa-reviewer", "security-reviewer")
MODEL = "floor-probe-model"
ESCALATED = "floor-probe-escalated"
PROVIDER = "custom"
FLOOR = ">=1.0.0"  # the requires_hermes of plugin.yaml; a release below it must refuse conveyor
CRITERION = "the synthetic check passes"
RELAY_PREFIX = "conveyor: approved by"
COMMENT_URL = "https://github.com/floor-owner/floor-repo/pull/7"
COMMENT_BODY = f"synthetic note, the change is in {COMMENT_URL} for review"
COMMENT_REWRITTEN = "synthetic note, the change is in floor-owner/floor-repo#7 for review"
ENV_UNDER_ROOT = ("HOME", "HERMES_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "TMPDIR")

log = logging.getLogger("floor_probe")


class Failed(Exception):
    """A check that did not hold. The message is the detail: names, counts and statuses only."""


def expect(condition, message: str) -> None:
    if not condition:
        raise Failed(message)


def inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def refuse_environment(root: Path) -> str:
    """Why the environment may not be used, or "": every home the probe or Hermes writes is under root."""
    if not root.is_dir():
        return "the root is not a directory"
    for name in ENV_UNDER_ROOT:
        value = os.environ.get(name, "")
        if not value or not inside(Path(value), root):
            return f"{name} is not inside the root"
    leaked = sorted(name for name in os.environ if name.startswith("HERMES_KANBAN_"))
    if leaked:
        return f"{len(leaked)} HERMES_KANBAN_ variables were inherited"
    return ""


# --- fixture -----------------------------------------------------------------------------------

def dump_yaml(path: Path, data: dict) -> None:
    from ruamel.yaml import YAML
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        YAML(typ="safe").dump(data, stream)


def profile_config(skills: tuple, chain: tuple = ()) -> dict:
    settings: dict = {"merge_enabled": False}
    if chain:
        settings["review_chain"] = list(chain)
    return {
        "model": {"default": MODEL, "provider": PROVIDER},
        "plugins": {"enabled": ["conveyor"], "entries": {"conveyor": {"settings": settings}}},
        "skills": {"auto_load": [f"conveyor:{skill}" for skill in skills]},
    }


def git(workspace: Path, *args: str) -> str:
    env = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "TMPDIR": os.environ["TMPDIR"]}
    done = subprocess.run(["git", "-C", str(workspace), "-c", "user.name=floor-probe", "-c",
                           "user.email=floor-probe@invalid", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, env=env, check=False, timeout=30)
    if done.returncode != 0:
        raise Failed(f"git {args[0]} failed in the fixture workspace with exit code {done.returncode}")
    return done.stdout.strip()


def write_fixture(root: Path, home: Path, conveyor: Path) -> dict:
    """The throwaway Hermes home: the default profile, three role profiles, the plugin, a board, a card repo."""
    dump_yaml(home / "config.yaml", profile_config(()))
    shutil.copytree(conveyor, home / "plugins" / "conveyor")
    roles = {IMPLEMENTER: (("worker-contract", "implement"), CHAIN)}
    roles.update({name: (("worker-contract", "review"), ()) for name in CHAIN})
    for name, (skills, chain) in roles.items():
        directory = home / "profiles" / name
        dump_yaml(directory / "config.yaml", profile_config(skills, chain))
        shutil.copytree(conveyor, directory / "plugins" / "conveyor")
    workspace = root / "workspace"
    workspace.mkdir()
    git(workspace, "init", "-q", "-b", "main")
    (workspace / "tests").mkdir()
    (workspace / "tests" / "test_synthetic.py").write_text("def test_synthetic():\n    assert True\n", encoding="utf-8")
    git(workspace, "add", "tests")
    git(workspace, "commit", "-q", "-m", "synthetic tests")
    tests = git(workspace, "rev-parse", "HEAD")
    (workspace / "synthetic.txt").write_text("synthetic\n", encoding="utf-8")
    git(workspace, "add", "synthetic.txt")
    git(workspace, "commit", "-q", "-m", "synthetic change")
    head = git(workspace, "rev-parse", "HEAD")
    return {"workspace": workspace, "tests": tests, "head": head}


# --- Hermes helpers ----------------------------------------------------------------------------

@contextlib.contextmanager
def hermes_home(path: Path):
    """Run as the process of one profile: Hermes and conveyor both read HERMES_HOME."""
    before = os.environ.get("HERMES_HOME")
    os.environ["HERMES_HOME"] = str(path)
    try:
        yield
    finally:
        os.environ["HERMES_HOME"] = before or ""


@contextlib.contextmanager
def worker_env(task_id: str, run_id: int):
    """The synthetic HERMES_KANBAN_* a dispatcher gives a worker, set only for one scenario."""
    names = {"HERMES_KANBAN_TASK": task_id, "HERMES_KANBAN_BOARD": BOARD, "HERMES_KANBAN_RUN_ID": str(run_id)}
    os.environ.update(names)
    try:
        yield
    finally:
        for name in names:
            os.environ.pop(name, None)


class Spy:
    """Counts the deliveries of conveyor's own hook callbacks, and calls them unchanged."""

    def __init__(self):
        self.counts: dict[str, int] = {}
        self.wrapped: set[int] = set()

    def count(self, hook: str) -> int:
        return self.counts.get(hook, 0)

    def instrument(self, manager) -> None:
        for hook, callbacks in manager._hooks.items():
            for index, callback in enumerate(list(callbacks)):
                module = getattr(callback, "__module__", "") or ""
                if id(callback) in self.wrapped or not module.startswith("hermes_plugins.conveyor"):
                    continue
                spied = self._wrap(hook, callback)
                callbacks[index] = spied
                self.wrapped.add(id(spied))
                owners = getattr(manager, "_hook_owners", None)
                if isinstance(owners, dict) and (hook, id(callback)) in owners:
                    owners[(hook, id(spied))] = owners[(hook, id(callback))]

    def _wrap(self, hook: str, callback):
        @functools.wraps(callback)
        def spied(*args, **kwargs):
            self.counts[hook] = self.counts.get(hook, 0) + 1
            return callback(*args, **kwargs)
        return spied


def load_manager(spy: Spy):
    from hermes_cli.plugins import get_plugin_manager
    manager = get_plugin_manager()
    manager.discover_and_load()
    spy.instrument(manager)
    return manager


def conveyor_context(manager):
    """A PluginContext of the tag for conveyor's manifest: the object conveyor's register() received."""
    from hermes_cli.plugins_context import PluginContext
    loaded = manager._plugins.get("conveyor")
    expect(loaded is not None and loaded.enabled, "conveyor is not loaded in this profile")
    return PluginContext(loaded.manifest, manager)


class Fakes:
    """Recording final handlers for five tools. The dispatcher and the hooks around them stay the tag's."""

    TOOLS = ("kanban_request_review", "kanban_request_changes", "kanban_complete", "kanban_comment", "terminal")

    def __init__(self):
        self.calls: dict[str, list] = {name: [] for name in self.TOOLS}
        self.originals: dict = {}
        self.on_entry: dict = {}  # tool name -> callable(args), run when the final handler is entered
        self.refusals: dict[str, str] = {}  # tool name -> the error the final handler answers instead of ok

    def install(self) -> None:
        import tools.kanban_tools  # noqa: F401  registers the kanban tools
        import tools.terminal_tool  # noqa: F401  registers the terminal tool
        from tools.registry import registry
        for name in self.TOOLS:
            entry = registry.get_entry(name)
            expect(entry is not None, f"the tag registers no {name} tool")
            self.originals[name] = entry.handler
            entry.handler = self._handler(name)

    def _handler(self, name: str):
        def handle(args, **kwargs):
            self.calls[name].append(json.loads(json.dumps(args, default=str)))
            if name in self.on_entry:
                self.on_entry[name](args)
            if name == "terminal":
                return terminal_answer(args)
            if name in self.refusals:  # the shape of the tag's tool_error
                return json.dumps({"error": self.refusals[name]})
            return json.dumps({"ok": True, "task_id": args.get("task_id"), "fake": name})
        return handle

    def count(self, name: str) -> int:
        return len(self.calls[name])


def terminal_answer(args: dict) -> str:
    """The fake terminal: `hermes kanban --board B show T --json` runs the tag's show in process; else 127."""
    try:
        argv = shlex.split(args.get("command") or "")
    except ValueError:
        argv = []
    if len(argv) == 7 and argv[:3] == ["hermes", "kanban", "--board"] and argv[4] == "show" and argv[6] == "--json":
        from hermes_cli import kanban as kanban_cli
        from hermes_cli import kanban_db as kb
        out = io.StringIO()
        with kb.scoped_current_board(argv[3]), contextlib.redirect_stdout(out):
            code = kanban_cli._cmd_show(argparse.Namespace(task_id=argv[5], json=True, state_type=None,
                                                           state_name=None))
        return json.dumps({"output": out.getvalue(), "exit_code": code, "error": None})
    return json.dumps({"output": "", "exit_code": 127, "error": "the fake terminal runs no other command"})


def kanban_policy(task, profile_dir: Path):
    """The tag's Kanban worker policy for a claimed run, with a test authority and a synthetic model id."""
    from gateway.session_contract import SessionActor
    from gateway.session_kanban import build_kanban_policy
    authority = SimpleNamespace(profile_id=str(profile_dir))
    connection = SimpleNamespace(authority=authority, native_owner=True,
                                 actor=SessionActor("owner", str(profile_dir), frozenset({"session:create"}), "transport"))
    params = {"board": BOARD, "task_id": task.id, "run_id": task.current_run_id, "claim_lock": task.claim_lock}
    config = {"model": {"default": MODEL, "provider": PROVIDER}, "platform_toolsets": {"cli": ["terminal", "file"]}}
    policy, _secrets = build_kanban_policy(connection, params, config)
    expect(policy.source == "kanban", f"the policy source is {policy.source!r}, not 'kanban'")
    return policy, authority


def empty_reject() -> dict:
    """The reject section before the loader was asked anything: nothing known, nothing registered."""
    return {"enabled_in_config": False, "listed": False, "enabled": None, "error": "", "module_imported": None,
            "registered": {"hooks": [], "cli_commands": [], "skills": []}}


def read_yaml(path: Path):
    from ruamel.yaml import YAML
    try:
        return YAML(typ="safe").load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --- the probe ---------------------------------------------------------------------------------

class Probe:
    def __init__(self, root: Path, tag: str, tag_commit: str, conveyor: Path):
        self.root, self.tag, self.tag_commit, self.conveyor = root, tag, tag_commit, conveyor
        self.home = Path(os.environ["HERMES_HOME"])
        self.checks: dict[str, dict] = {}
        self.spy = Spy()
        self.fakes = Fakes()
        self.state: dict = {}
        self.runtime = {"base_version": "unknown", "commit": "unknown", "module_origin": "unknown"}
        self.origin: Path | None = None

    def record(self, name: str, work) -> None:
        try:
            detail = work()
            self.checks[name] = {"status": "ok", "detail": detail}
        except Failed as failure:
            self.checks[name] = {"status": "fail", "detail": str(failure)}
        except Exception as error:  # a Hermes API that changed shape is a failed check, never a crash
            frame = traceback.extract_tb(error.__traceback__)[-1]
            where = f"{Path(frame.filename).name}:{frame.lineno}"
            self.checks[name] = {"status": "fail", "detail": f"{type(error).__name__} at {where}"}

    def needs(self, *names: str) -> None:
        missing = [name for name in names if self.checks.get(name, {}).get("status") != "ok"]
        expect(not missing, f"depends on the check {', '.join(missing)}, which failed")

    def run(self) -> dict:
        self.read_identity()
        self.fixture = write_fixture(self.root, self.home, self.conveyor)
        with hermes_home(self.home):
            from hermes_cli import kanban_db as kb
            kb.create_board(BOARD)
            kb.set_current_board(BOARD)
            self.fakes.install()
        self.record("register", self.check_register)
        self.record("claim", self.check_claim_implementer)
        self.record("prompt_section", self.check_prompt_section)  # while the implementer's run is the card's running run
        self.record("handoff", self.check_handoff)
        self.record("claim", self.check_claim_review)
        self.record("veto", self.check_veto)
        self.record("session_source", self.check_session_source)
        self.record("dispatch", self.check_dispatch)
        self.record("kanban_db", self.check_kanban_db)
        checks = {name: self.checks[name] for name in CHECKS}
        result = "ok" if all(check["status"] == "ok" for check in checks.values()) else "fail"
        return {"runtime": self.runtime, "checks": checks, "result": result}

    # expect-reject ---------------------------------------------------------------------------
    def run_reject(self) -> dict:
        """Offer conveyor, enabled in plugins.enabled, to a release below the floor: it must be left out."""
        self.read_identity()
        reject = empty_reject()
        detail = ""
        try:
            detail = self.check_reject(reject)
        except Failed as failure:
            detail = str(failure)
        except Exception as error:  # a Hermes API that changed shape is a failed check, never a crash
            frame = traceback.extract_tb(error.__traceback__)[-1]
            detail = f"{type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}"
        if detail:
            reject["detail"] = detail
        return {"runtime": self.runtime, "reject": reject, "result": "fail" if detail else "ok"}

    def check_reject(self, reject: dict) -> str:
        """Fill `reject` with what the tag's loader did; return "" when it refused cleanly, else why not."""
        refusal = self.identity_refusal()
        if refusal:
            return refusal
        dump_yaml(self.home / "config.yaml", profile_config(()))
        shutil.copytree(self.conveyor, self.home / "plugins" / "conveyor")
        config = read_yaml(self.home / "config.yaml")
        enabled = ((config.get("plugins") or {}).get("enabled") or []) if isinstance(config, dict) else []
        reject["enabled_in_config"] = "conveyor" in enabled
        expect(reject["enabled_in_config"], "conveyor is not in plugins.enabled of the throwaway config")
        with hermes_home(self.home):
            from hermes_cli.plugins import get_plugin_manager
            manager = get_plugin_manager()
            manager.discover_and_load()
            listed = [item for item in manager.list_plugins() if item["name"] == "conveyor"]
            reject["listed"] = len(listed) >= 1
            reject["module_imported"] = self.conveyor_module_imported()
            reject["registered"] = self.conveyor_registrations(manager)
            if len(listed) != 1:
                return f"list_plugins() shows conveyor {len(listed)} times"
            reject["enabled"] = listed[0]["enabled"] is True
            want = f"requires hermes {FLOOR}, running {self.tag.removeprefix('v')}"
            error = str(listed[0]["error"] or "")
            # Published as the tag wrote it only when it is the diagnostic the card expects: any other error
            # could carry a path of the machine, so only its size is kept.
            reject["error"] = error if want in error else f"<{len(error)} characters, not the version diagnostic>"
        if reject["enabled"]:
            return "list_plugins() shows conveyor enabled"
        if want not in error:
            return f"the error of conveyor in list_plugins() is not the version diagnostic ({len(error)} characters)"
        if reject["module_imported"]:
            return "the conveyor module is in sys.modules: the version gate did not run before the import"
        if any(reject["registered"].values()):
            counts = {kind: len(names) for kind, names in reject["registered"].items()}
            return f"conveyor registered something in a release below the floor: {counts}"
        return ""

    def conveyor_module_imported(self) -> bool:
        """True when any loaded module is conveyor's, by its Hermes module name or by the file it came from."""
        for name, module in list(sys.modules.items()):
            if name == "hermes_plugins.conveyor" or name.startswith("hermes_plugins.conveyor."):
                return True
            origin = getattr(module, "__file__", None)
            if isinstance(origin, str) and inside(Path(origin), self.home / "plugins" / "conveyor"):
                return True
        return False

    def conveyor_registrations(self, manager) -> dict:
        """The hooks, CLI commands and skills the manager holds for conveyor, read from the manager's own tables."""
        hooks = sorted(hook for hook, callbacks in manager._hooks.items()
                       if any((getattr(cb, "__module__", "") or "").startswith("hermes_plugins.conveyor") for cb in callbacks))
        loaded = manager._plugins.get("conveyor")
        hooks = sorted(set(hooks) | set(getattr(loaded, "hooks_registered", None) or ()))
        commands = sorted(name for name, entry in manager._cli_commands.items()
                          if name == "conveyor" or (isinstance(entry, dict) and entry.get("plugin") == "conveyor"))
        skills = sorted(name for name in manager._plugin_skills if name.startswith("conveyor:"))
        return {"hooks": hooks, "cli_commands": commands, "skills": skills}

    def read_identity(self) -> None:
        import hermes_cli
        from hermes_cli.version_info import get_version_info
        info = get_version_info()
        self.origin = Path(hermes_cli.__file__).resolve().parent.parent
        # Checked with the resolved path; published relative to the throwaway root, so the summary carries
        # no path of the machine it ran on.
        published = "outside the throwaway root"
        if inside(self.origin, self.root):
            published = "<root>/" + self.origin.relative_to(self.root.resolve()).as_posix()
        self.runtime = {"base_version": info.base_version, "commit": info.commit, "module_origin": published}

    def identity_refusal(self) -> str:
        want = self.tag.removeprefix("v")
        if self.runtime["base_version"] != want:
            return f"the runtime reports base_version {self.runtime['base_version']}, not {want}"
        if self.runtime["commit"] != self.tag_commit:
            return f"the runtime reports commit {self.runtime['commit']}, not {self.tag_commit}"
        if self.origin is None or not inside(self.origin, self.root / "hermes"):
            return "the Hermes modules do not come from the throwaway checkout"
        return ""

    # register --------------------------------------------------------------------------------
    def check_register(self) -> str:
        refusal = self.identity_refusal()
        expect(not refusal, refusal)
        from ruamel.yaml import YAML
        declared = YAML(typ="safe").load((self.conveyor / "plugin.yaml").read_text(encoding="utf-8"))["provides_hooks"]
        with hermes_home(self.home):
            manager = load_manager(self.spy)
            listed = [item for item in manager.list_plugins() if item["name"] == "conveyor"]
            expect(len(listed) == 1, f"list_plugins() shows conveyor {len(listed)} times")
            expect(listed[0]["enabled"] is True and not listed[0]["error"], "list_plugins() shows conveyor disabled or failed")
            loaded = manager._plugins["conveyor"]
            expect(sorted(loaded.hooks_registered) == sorted(declared),
                   f"conveyor registered {len(loaded.hooks_registered)} hooks; provides_hooks declares {len(declared)}")
            for hook in declared:
                owned = [cb for cb in manager._hooks.get(hook, []) if (cb.__module__ or "").startswith("hermes_plugins.conveyor")]
                expect(len(owned) == 1, f"the manager holds {len(owned)} conveyor callbacks for {hook}")
            command = manager._cli_commands.get("conveyor")
            expect(command is not None and command.get("plugin") == "conveyor", "the CLI command conveyor is not registered")
            for skill in SKILLS:
                found = manager.find_plugin_skill(f"conveyor:{skill}")
                expect(found is not None and inside(Path(found), self.home / "plugins" / "conveyor"),
                       f"the skill conveyor:{skill} is not registered from the copy in the root")
            origin = Path(loaded.module.__file__)
            expect(inside(origin, self.home / "plugins" / "conveyor"), "the conveyor module does not come from the copy in the root")
        return (f"conveyor enabled in list_plugins(); {len(declared)} hooks, the CLI command conveyor and "
                f"{len(SKILLS)} skills registered; module from the root copy; runtime {self.runtime['base_version']} "
                f"at {self.runtime['commit'][:12]}")

    # claim -----------------------------------------------------------------------------------
    def check_claim_implementer(self) -> str:
        self.needs("register")
        from hermes_cli import kanban_db as kb
        from hermes_cli import kanban_db_connect as kbc
        body = (f"GOAL: a synthetic card of the floor probe.\nACCEPTANCE:\n- {CRITERION}\n"
                f"TESTS: {self.fixture['tests']}\n")
        with hermes_home(self.home):
            with closing(kbc.connect(board=BOARD)) as conn:
                task_id = kb.create_task(conn, title="floor probe card", body=body, assignee=IMPLEMENTER,
                                         workspace_kind="dir", workspace_path=str(self.fixture["workspace"]))
            escalation = self.home / "plugin-data" / "conveyor" / "escalations" / f"{BOARD}--{task_id}.json"
            escalation.parent.mkdir(parents=True, exist_ok=True)
            escalation.write_text(json.dumps({"model": ESCALATED, "provider": PROVIDER}), encoding="utf-8")
            before = self.spy.count("kanban_task_claimed")
            with closing(kbc.connect(board=BOARD)) as conn:
                kb.recompute_ready(conn)
                claimed = kb.claim_task(conn, task_id)
                expect(claimed is not None and claimed.status == "running", "claim_task did not claim the card")
                fired = self.spy.count("kanban_task_claimed") - before
                expect(fired == 1, f"kanban_task_claimed reached conveyor {fired} times on claim_task")
                again = kb.get_task(conn, task_id)
            expect(again.model_override == ESCALATED and again.provider_override == PROVIDER,
                   "the model override read back from the board is not the prepared escalation model")
        self.state.update(task=task_id, implementer_run=claimed)
        return "claim_task fired kanban_task_claimed once; the override read back from the board is the escalation model"

    def check_claim_review(self) -> str:
        first = self.checks["claim"]
        if first["status"] != "ok":
            return self._keep_failure("claim", first)
        try:
            self.needs("handoff")
            from hermes_cli import kanban_db as kb
            from hermes_cli import kanban_db_connect as kbc
            task_id = self.state["task"]
            with hermes_home(self.home), closing(kbc.connect(board=BOARD)) as conn:
                expect(kb.get_task(conn, task_id).status == "review", "the card is not in review before claim_review_task")
                before = self.spy.count("kanban_task_claimed")
                claimed = kb.claim_review_task(conn, task_id)
                expect(claimed is not None and claimed.status == "running", "claim_review_task did not claim the card")
                expect(kb._retry_status_for_run(conn, task_id, claimed.current_run_id) == "review",
                       "the new run was not claimed from review")
                fired = self.spy.count("kanban_task_claimed") - before
                expect(fired == 0, f"claim_review_task fired kanban_task_claimed {fired} times")
            self.state["review_run"] = claimed
        except Failed as failure:
            raise Failed(f"{first['detail']}; then: {failure}") from failure
        return f"{first['detail']}; claim_review_task claimed the card from review and fired kanban_task_claimed 0 times"

    def _keep_failure(self, name: str, check: dict):
        raise Failed(check["detail"])

    def comment_reaches_handler_rewritten(self, task_id: str) -> None:
        """A kanban_comment with a pull request URL, dispatched inside a Kanban policy, reaches the final handler rewritten.

        The dispatcher of the tag swaps the arguments for the modified ones before the handler, so the body the
        fake recorded is the final one."""
        from tools.calls import handle_function_call
        before = self.fakes.count("kanban_comment")
        answer = json.loads(handle_function_call("kanban_comment", {"task_id": task_id, "body": COMMENT_BODY}))
        ran = self.fakes.count("kanban_comment") - before
        expect(ran == 1 and answer.get("ok") is True, f"the comment handler ran {ran} times and the caller got no ok")
        received = self.fakes.calls["kanban_comment"][-1]
        expect(received.get("body") == COMMENT_REWRITTEN, "the comment handler did not receive the body with owner/repo#number")
        expect(received.get("task_id") == task_id, "the comment handler did not receive the task_id unchanged")

    # handoff ---------------------------------------------------------------------------------
    def check_handoff(self) -> str:
        """One real dispatch refused by the handler, then the same one accepted: the chain file follows the answer."""
        self.needs("claim")
        from gateway.session_policy import policy_scope
        from tools.calls import handle_function_call
        from hermes_cli import kanban_db as kb
        from hermes_cli import kanban_db_connect as kbc
        task = self.state["implementer_run"]
        profile = self.home / "profiles" / IMPLEMENTER
        metadata = {"head_sha": self.fixture["head"], "pr": "https://github.com/acme/shop/pull/1",
                    "acceptance": [{"criterion": CRITERION, "command": "true", "exit_code": 0, "output": "ok"}]}
        args = {"task_id": task.id, "summary": "synthetic handoff", "metadata": metadata}
        chain_file = self.home / "plugin-data" / "conveyor" / "chains" / f"{BOARD}--{task.id}.json"
        at_entry: list[bool] = []
        comments: list[int] = []

        def override() -> str:
            with hermes_home(self.home), closing(kbc.connect(board=BOARD)) as conn:
                return kb.get_task(conn, task.id).model_override

        def handoff() -> dict:
            with hermes_home(profile):
                load_manager(self.spy)
                policy, authority = kanban_policy(task, profile)
                with worker_env(task.id, task.current_run_id), policy_scope(policy, authority=authority):
                    self.comment_reaches_handler_rewritten(task.id)
                    comments.append(self.fakes.count("kanban_comment"))
                    return json.loads(handle_function_call("kanban_request_review", json.loads(json.dumps(args))))

        expect(not chain_file.exists(), "a chain file for the card exists before the handoff")
        before = self.fakes.count("kanban_request_review")
        shows = self.fakes.count("terminal")
        self.fakes.on_entry["kanban_request_review"] = lambda _args: at_entry.append(chain_file.exists())
        self.fakes.refusals["kanban_request_review"] = "synthetic refusal of the floor probe"
        try:
            refused = handoff()
            after_refusal = chain_file.exists()
            kept = override()
            del self.fakes.refusals["kanban_request_review"]
            accepted = handoff()
        finally:
            self.fakes.on_entry.pop("kanban_request_review", None)
            self.fakes.refusals.pop("kanban_request_review", None)
        ran = self.fakes.count("kanban_request_review") - before
        expect(ran == 2, f"the review handler ran {ran} times for one refused and one accepted handoff; result "
                         f"categories {'error' if 'error' in refused else 'ok'}, {'error' if 'error' in accepted else 'ok'}")
        expect(at_entry == [False, False], f"the chain file existed when the handler was entered: {at_entry}")
        expect("error" in refused and refused.get("ok") is not True, "the refused handoff did not reach the caller as an error")
        expect(not after_refusal, "conveyor wrote the chain file after a refused handoff")
        expect(kept == ESCALATED, "conveyor cleared the escalation model after a refused handoff")
        expect(accepted.get("ok") is True, "the accepted handoff did not reach the caller as ok")
        for received in self.fakes.calls["kanban_request_review"][-2:]:
            expect(received.get("reviewer") == CHAIN[0], "the handler did not receive the first reviewer of the chain")
            pinned = (received.get("metadata") or {}).get("conveyor_required")
            expect(pinned == {"chain": list(CHAIN), "head_sha": self.fixture["head"]},
                   "the handler did not receive metadata.conveyor_required with the chain and the commit")
        expect(self.fakes.count("terminal") == shows, "the handoff gate read the card through the terminal tool")
        stored = read_json(chain_file)
        expect(isinstance(stored, dict) and stored.get("chain") == list(CHAIN) and stored.get("head_sha") == self.fixture["head"],
               "no chain file for the card under plugin-data/conveyor/chains after the accepted handoff")
        received = self.fakes.calls["kanban_request_review"][-1]
        cleared = override()
        with hermes_home(self.home), closing(kbc.connect(board=BOARD)) as conn:
            # The fake accepted the handoff; the board takes the same transition the real handler makes.
            moved = kb.request_review(conn, task.id, summary="synthetic handoff", metadata=received.get("metadata"),
                                      reviewer=received.get("reviewer"), expected_run_id=task.current_run_id)
        expect(moved, "the board refused the review transition with the modified arguments")
        expect(not cleared, "the escalation model was not cleared after the accepted handoff")
        expect(len(comments) == 2, f"the comment was dispatched {len(comments)} times before the handoffs")
        return ("the handler received reviewer=first of review_chain and metadata.conveyor_required; it was entered "
                "with no chain file both times; the refused result left no chain file and kept the escalation model; "
                "the accepted result wrote the chain file and cleared the escalation model; before each handoff, inside "
                "the implementer's policy, a kanban_comment with a pull request URL reached the handler rewritten to owner/repo#number")

    # veto and session_source -----------------------------------------------------------------
    def check_veto(self) -> str:
        self.needs("claim")
        from gateway.session_policy import policy_scope
        from tools.calls import handle_function_call
        task = self.state["review_run"]
        profile = self.home / "profiles" / CHAIN[0]
        args = {"task_id": task.id, "summary": "a reviewer that requests review"}
        with hermes_home(profile):
            load_manager(self.spy)
            policy, authority = kanban_policy(task, profile)
            self.state["reviewer_policy"] = (policy, authority, profile)
            before = self.fakes.count("kanban_request_review")
            with worker_env(task.id, task.current_run_id):
                with policy_scope(policy, authority=authority):
                    refused = json.loads(handle_function_call("kanban_request_review", dict(args)))
                ran_inside = self.fakes.count("kanban_request_review") - before
                outside = json.loads(handle_function_call("kanban_request_review", dict(args)))
                ran_outside = self.fakes.count("kanban_request_review") - before - ran_inside
                with policy_scope(policy, authority=authority):
                    self.comment_reaches_handler_rewritten(task.id)
            guard_detail = self.guard_matches_links()
        expect(ran_inside == 0, f"the review handler ran {ran_inside} times inside the reviewer's policy")
        message = refused.get("error") or ""
        expect(f"{CHAIN[0]} reviews cards and never requests review" in message,
               "the caller did not receive the reviewer-role refusal")
        expect(ran_outside == 1 and outside.get("ok") is True,
               f"outside the policy the review handler ran {ran_outside} times")
        return ("inside the reviewer's Kanban policy the reviewer-role refusal reached the caller and the handler did not run; outside it the handler ran once; "
                f"inside it a kanban_comment with a pull request URL reached the handler rewritten to owner/repo#number, and {guard_detail}")

    def guard_matches_links(self) -> str:
        """The tag's respawn guard does not match the rewritten comment, and its regex is conveyor's, pattern and flags."""
        from hermes_cli.kanban_db_respawn_guard import _RESPAWN_GUARD_PR_URL_RE as guard
        from hermes_cli.plugins import get_plugin_manager
        module = get_plugin_manager()._plugins["conveyor"].module
        links = sys.modules.get(f"{module.__name__}.links")
        expect(links is not None, "the conveyor links module is not loaded")
        expect(guard.search(COMMENT_BODY) is not None, "the respawn guard of the tag does not match the original comment")
        expect(guard.search(COMMENT_REWRITTEN) is None, "the respawn guard of the tag still matches the rewritten comment")
        expect(links.PR_URL_RE.pattern == guard.pattern and links.PR_URL_RE.flags == guard.flags,
               "links.PR_URL_RE is not the respawn guard regex of the tag")
        return "the respawn guard of the tag matched the original comment and not the rewritten one, and its regex has the same pattern and flags as links.PR_URL_RE"

    def check_session_source(self) -> str:
        self.needs("veto")
        from gateway.session_policy import policy_scope
        policy, authority, profile = self.state["reviewer_policy"]
        with hermes_home(profile):
            ctx = conveyor_context(load_manager(self.spy))
            with policy_scope(policy, authority=authority):
                inside_scope = ctx.session_source()
            outside_scope = ctx.session_source()
        expect(inside_scope == "kanban", f"ctx.session_source() is {inside_scope!r} inside the policy scope")
        expect(outside_scope != "kanban", "ctx.session_source() is 'kanban' outside the policy scope")
        return f"ctx.session_source() is 'kanban' inside policy_scope and {outside_scope!r} outside"

    # prompt section -------------------------------------------------------------------------
    def check_prompt_section(self) -> str:
        """The section is rendered the way the tag's worker renders it, in a worker and nowhere else.

        The tag's worker builds its prompt inside policy_scope (agent/managed_worker.py:442, the agent is
        built and run_worker_turns runs at :473-486), through _frozen_plugin_prompt_sections
        (agent/system_prompt.py:119), which calls render_system_prompt_sections
        (hermes_cli/plugins.py:1163, called at agent/system_prompt.py:132) with the session info.
        The probe calls that same function, in the same scope, for the implementer profile."""
        self.needs("claim")
        from gateway.session_policy import policy_scope
        from agent.system_prompt import _frozen_plugin_prompt_sections
        task = self.state["implementer_run"]
        profile = self.home / "profiles" / IMPLEMENTER
        warnings = _WarningCounter()

        def render() -> tuple:
            agent = SimpleNamespace(session_id="floor-probe-session", model=MODEL, provider=PROVIDER, platform="kanban")
            return tuple(section for section in _frozen_plugin_prompt_sections(agent) if section.id == SECTION)

        logging.getLogger().addHandler(warnings)
        try:
            with hermes_home(profile):
                ctx = conveyor_context(load_manager(self.spy))
                policy, authority = kanban_policy(task, profile)
                with worker_env(task.id, task.current_run_id), policy_scope(policy, authority=authority):
                    source = ctx.session_source()
                    expect(source == "kanban",
                           f"ctx.session_source() is {source!r} where the worker builds its prompt, not 'kanban': "
                           f"the section would be empty for every worker")
                    inside = render()
                with policy_scope(policy, authority=authority):
                    without_card = render()
                with worker_env(task.id, task.current_run_id):
                    without_policy = render()
        finally:
            logging.getLogger().removeHandler(warnings)
        expect(len(inside) == 1, f"the worker's prompt has {len(inside)} conveyor-contract sections; "
                                 f"{warnings.count} Hermes warnings while rendering")
        found = inside[0]
        text = found.content
        expect(found.plugin == "conveyor" and found.position == "after_memory",
               f"the section came from plugin {found.plugin!r} at position {found.position!r}")
        for phrase in ("conveyor:worker-contract", "conveyor:implement", "kanban_request_review", "metadata.acceptance"):
            expect(phrase in text, f"the implementer's section does not hold {phrase}")
        for phrase in ("approved_head_sha", "could not tell your role"):
            expect(phrase not in text, f"the implementer's section holds {phrase}")
        expect(not without_card, "the section was rendered in a session with no HERMES_KANBAN_TASK")
        expect(not without_policy, "the section was rendered outside the Kanban policy scope")
        return (f"ctx.session_source() is 'kanban' where the worker builds its prompt; render_system_prompt_sections "
                f"returned the conveyor-contract section for the implementer ({len(text)} characters, after_memory); "
                f"it was absent with no card in the environment and outside the policy scope")

    # dispatch --------------------------------------------------------------------------------
    def check_dispatch(self) -> str:
        self.needs("handoff", "veto")
        from gateway.session_policy import policy_scope
        from tools.calls import handle_function_call
        task = self.state["review_run"]
        policy, authority, profile = self.state["reviewer_policy"]
        counts = lambda: (self.spy.count("pre_tool_call"), self.spy.count("post_tool_call"))  # noqa: E731
        with hermes_home(profile):
            ctx = conveyor_context(load_manager(self.spy))
            hooks = counts()
            terminals = self.fakes.count("terminal")
            answer = json.loads(ctx.dispatch_tool("terminal", {"command": "true", "timeout": 5}))
            expect(self.fakes.count("terminal") == terminals + 1 and answer.get("exit_code") == 127,
                   "ctx.dispatch_tool('terminal') did not reach the terminal handler")
            expect(counts() == hooks, f"ctx.dispatch_tool re-entered conveyor's hooks: pre/post {hooks} -> {counts()}")
            approval = {"task_id": task.id, "summary": "synthetic approval",
                        "metadata": {"review_outcome": "approved", "approved_head_sha": self.fixture["head"]}}
            hooks = counts()
            terminals = self.fakes.count("terminal")
            changes = self.fakes.count("kanban_request_changes")
            completes = self.fakes.count("kanban_complete")
            with worker_env(task.id, task.current_run_id), policy_scope(policy, authority=authority):
                result = json.loads(handle_function_call("kanban_complete", approval))
        expect(self.fakes.count("kanban_complete") == completes, "the completion handler ran; conveyor should relay instead")
        expect(self.fakes.count("terminal") == terminals, "the completion read the card through the terminal tool")
        expect(self.fakes.count("kanban_request_changes") == changes + 1,
               f"the relay reached kanban_request_changes {self.fakes.count('kanban_request_changes') - changes} times")
        relay = self.fakes.calls["kanban_request_changes"][-1]
        expect(relay.get("task_id") == task.id and str(relay.get("reason", "")).lower().startswith(RELAY_PREFIX),
               "the relay did not carry the card and the relay reason")
        expect("returned the card to the implementer" in (result.get("error") or ""),
               "the reviewer did not receive the relay message")
        delta = (counts()[0] - hooks[0], counts()[1] - hooks[1])
        expect(delta == (1, 1), f"conveyor's pre/post_tool_call ran {delta} times for one kanban_complete")
        gh_calls = self.root / "gh-calls"
        expect(not gh_calls.exists(), "the fake gh was called")
        return ("ctx.dispatch_tool('terminal') and the kanban_request_changes relay reached the fake handlers; "
                "conveyor's pre/post_tool_call ran once each for the kanban_complete and never for the dispatched tools; gh was not called")

    # kanban_db -------------------------------------------------------------------------------
    def check_kanban_db(self) -> str:
        self.needs("register", "claim")
        with hermes_home(self.home):
            from hermes_cli.plugins import get_plugin_manager
            from hermes_cli import kanban_db as kb
            from hermes_cli import kanban_db_connect as kbc
            module = get_plugin_manager()._plugins["conveyor"].module
            escalation = sys.modules.get(f"{module.__name__}.escalation")
            expect(escalation is not None, "the conveyor escalation module is not loaded")
            view = escalation.kanban_cards().view(BOARD, self.state["task"])
            expect(view is not None, "escalation.kanban_cards() did not find the card on the board slug")
            for imported in ("hermes_cli.kanban_db", "hermes_cli.kanban_db_connect"):
                origin = Path(sys.modules[imported].__file__)
                expect(inside(origin, self.root / "hermes"), f"{imported} does not come from the throwaway checkout")
            with closing(kbc.connect(board=BOARD)) as conn:
                task = kb.get_task(conn, self.state["task"])
                opened = Path(conn.execute("PRAGMA database_list").fetchone()[2])
            board_file = kb.kanban_db_path(board=BOARD)
            expect(opened.resolve() == board_file.resolve() and inside(board_file, self.home),
                   "connect(board=<slug>) did not open the temporary board's file under the root")
            expect((view.status, view.assignee) == (task.status, task.assignee),
                   "the card read by conveyor differs from the board")
            expect(kb.get_current_board() == BOARD, "the temporary board is not the active board")
            key = "conveyor:improvement:floor-probe:2000-01-01"
            with closing(kbc.connect(board=BOARD)) as conn, kb.write_txn(conn):
                created = kb.create_task(conn, title="Synthetic improvement probe", body="Synthetic body",
                                         assignee=IMPLEMENTER, priority=-1, workspace_kind="scratch",
                                         created_by="conveyor", idempotency_key=key)
            with closing(kbc.connect(board=BOARD)) as conn:
                written = kb.get_task(conn, created)
            expect(written is not None and (written.status, written.priority, written.idempotency_key) ==
                   ("ready", -1, key), "nested create_task did not commit the expected card")
        return ("escalation.kanban_cards() read the card by the active board slug through the tag's kanban_db; "
                "create_task nested inside write_txn committed a card on the temporary board")


class _WarningCounter(logging.Handler):
    """Counts the warnings Hermes logs while a section renders. Keeps no message: only the number."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.count = 0

    def emit(self, record) -> None:
        self.count += 1


def failed_reject(detail: str) -> dict:
    return {**empty_reject(), "detail": detail}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--tag-commit", required=True)
    parser.add_argument("--conveyor", required=True)
    parser.add_argument("--conveyor-commit", required=True)
    parser.add_argument("--expect-reject", action="store_true")
    options = parser.parse_args(argv)
    root = Path(options.root)
    summary = {"mode": "expect-reject"} if options.expect_reject else {}
    summary |= {"tag": options.tag, "tag_commit": options.tag_commit, "conveyor_commit": options.conveyor_commit,
               "python": ".".join(str(part) for part in sys.version_info[:3])}
    refusal = refuse_environment(root)
    if refusal:
        print(f"floor_probe.py: refused: {refusal}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    real_stdout = sys.stdout
    try:
        with contextlib.redirect_stdout(sys.stderr):  # nothing Hermes prints reaches the summary
            probe = Probe(root, options.tag, options.tag_commit, Path(options.conveyor))
            summary.update(probe.run_reject() if options.expect_reject else probe.run())
    except Exception as error:
        frame = traceback.extract_tb(error.__traceback__)[-1]
        traceback.print_exc(file=sys.stderr)
        detail = f"the probe stopped: {type(error).__name__} at {Path(frame.filename).name}:{frame.lineno}"
        summary.setdefault("runtime", {"base_version": "unknown", "commit": "unknown", "module_origin": "unknown"})
        if options.expect_reject:
            summary["reject"] = failed_reject(detail)
        else:
            summary["checks"] = {name: {"status": "fail", "detail": detail} for name in CHECKS}
        summary["result"] = "fail"
    print(json.dumps(summary, sort_keys=False), file=real_stdout)
    return 0 if summary["result"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
