import importlib.util
import json
import shlex
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent


def _load_plugin():
    spec = importlib.util.spec_from_file_location(
        "conveyor", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["conveyor"] = module
    spec.loader.exec_module(module)
    return module


plugin_module = _load_plugin()


def terminal_result(runner, args):
    """What the Hermes `terminal` tool returns for `args`, with `runner(argv, timeout)` as the shell."""
    done = runner(shlex.split(args["command"]), args["timeout"])
    return json.dumps({"output": done.stdout + done.stderr, "exit_code": done.returncode, "error": None})

ALL_SKILLS = ("implement", "review", "worker-contract")


class Home:
    """A Hermes home on disk. `add(name, ...)` writes one profile."""

    def __init__(self, root: Path):
        self.root = root

    def add(self, name, *, enabled=("conveyor",), disabled=(), auto_load=(), skills_disabled=(),
            installed=ALL_SKILLS, loadable=True, review_chain=None, config=True, model=None, provider=None, merge_enabled=None):
        directory = self.root if name == "default" else self.root / "profiles" / name
        plugin_dir = directory / "plugins" / "conveyor"
        for skill in installed:
            (plugin_dir / "skills" / skill).mkdir(parents=True, exist_ok=True)
            (plugin_dir / "skills" / skill / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        if loadable:
            plugin_dir.mkdir(parents=True, exist_ok=True)
            (plugin_dir / "plugin.yaml").write_text("name: conveyor\n", encoding="utf-8")
            (plugin_dir / "__init__.py").write_text("", encoding="utf-8")
        directory.mkdir(parents=True, exist_ok=True)
        if not config:
            return directory
        data = {
            "plugins": {"enabled": list(enabled), "disabled": list(disabled)},
            "skills": {"auto_load": list(auto_load), "disabled": list(skills_disabled)},
        }
        settings = {}
        if review_chain is not None:
            settings["review_chain"] = review_chain
        if merge_enabled is not None:
            settings["merge_enabled"] = merge_enabled
        if settings:
            data["plugins"]["entries"] = {"conveyor": {"settings": settings}}
        if model is not None:
            data["model"] = {"default": model, **({"provider": provider} if provider is not None else {})}
        with (directory / "config.yaml").open("w", encoding="utf-8") as stream:
            YAML(typ="safe").dump(data, stream)
        return directory


@pytest.fixture
def plugin():
    return plugin_module


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "hermes"
    root.mkdir()
    return Home(root)


@pytest.fixture(autouse=True)
def isolated_hermes_home(tmp_path, monkeypatch):
    """No test reads or writes the real Hermes home or acts as a Kanban worker."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "isolated-hermes"))
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    monkeypatch.delenv("HERMES_KANBAN_BOARD", raising=False)


@pytest.fixture
def terminal_reads(monkeypatch):
    """Let the worker hooks of a test keep reading cards through the test's fake terminal tool.

    The hooks read the card in process (`reader.db_runner`). Tests that script the card as the output of
    `hermes kanban show` bridge that runner to `ctx.dispatch_tool("terminal", ...)` for the length of each hook call."""
    reader, kanban = plugin_module.reader, plugin_module.kanban
    original = plugin_module.register

    def bridged(ctx):
        register_hook = ctx.register_hook

        def bridge(callback):
            def call(*args, **kwargs):
                def terminal(board, deadline, **options):
                    run = kanban.terminal_runner(ctx.dispatch_tool)
                    run.failure = ""
                    return run
                before, reader.db_runner = reader.db_runner, terminal
                try:
                    return callback(*args, **kwargs)
                finally:
                    reader.db_runner = before
            return call

        ctx.register_hook = lambda name, callback: register_hook(name, bridge(callback))
        try:
            return original(ctx)
        finally:
            ctx.register_hook = register_hook
    monkeypatch.setattr(plugin_module, "register", bridged)
