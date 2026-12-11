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
    for name in ("HERMES_KANBAN_HOME", "HERMES_KANBAN_DB", "HERMES_KANBAN_RUN_ID", "HERMES_KANBAN_TASK", "HERMES_KANBAN_BOARD"):
        monkeypatch.delenv(name, raising=False)


def _card_reads_of(ctx):
    """How a fake worker context answers a card read: its `read(argv, timeout)`, or its `cards` (task id -> show JSON)."""
    read = getattr(ctx, "read", None)
    if callable(read):
        return read
    cards = getattr(ctx, "cards", None)
    if not isinstance(cards, dict):
        return None

    def from_cards(argv, timeout=0):
        found = cards.get(argv[5])
        if found is None:
            return plugin_module.merge.CommandResult(1, "", f"no such task: {argv[5]}")
        return plugin_module.merge.CommandResult(0, found, "")
    return from_cards


@pytest.fixture(autouse=True)
def hooks_read_the_fake_card(monkeypatch):
    """The worker hooks read their card in process (`reader.db_runner`), never through the terminal tool.

    The tests of the hook logic put a fake where that runner is: after `plugin.register(ctx)`, a context that has a
    `read(argv, timeout)` or a `cards` dict answers the hooks' reads. It records no failure. The real reader, with
    a synthetic SQLite board and the deadline, is proved in test_inprocess_hooks.py."""
    register = plugin_module.register

    def registered(ctx):
        register(ctx)
        read = _card_reads_of(ctx)
        if read is None:
            return

        def factory(board, deadline, **options):
            def runner(argv, timeout=0):
                return read(argv, timeout)
            runner.failure = ""
            return runner
        monkeypatch.setattr(plugin_module.reader, "db_runner", factory)
    monkeypatch.setattr(plugin_module, "register", registered)
