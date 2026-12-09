import importlib.util
import sys
import threading
import time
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


def _load_world():
    spec = importlib.util.spec_from_file_location("world", ROOT / "tests" / "world.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["world"] = module
    spec.loader.exec_module(module)
    return module


world = _load_world()
STUB = ROOT / "tests" / "hermes_stub"
STUB_PACKAGES = ("hermes_cli", "agent")


def _stub_module(name):
    return name in STUB_PACKAGES or name.startswith(tuple(f"{package}." for package in STUB_PACKAGES))


ALL_SKILLS = ("implement", "review", "worker-contract")


class Home:
    """A Hermes home on disk. `add(name, ...)` writes one profile."""

    def __init__(self, root: Path):
        self.root = root

    def add(self, name, *, enabled=("conveyor",), disabled=(), auto_load=(), skills_disabled=(),
            installed=ALL_SKILLS, loadable=True, review_chain=None, config=True, model=None, provider=None,
            review_model=None):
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
        if review_model is not None:
            settings["review_model"] = review_model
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
def stub(monkeypatch):
    """The stand-in Kanban layer in `tests/hermes_stub` is what `import hermes_cli` finds, and no real one is."""
    for name in [name for name in sys.modules if _stub_module(name)]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.syspath_prepend(str(STUB))
    monkeypatch.delenv(world.MARKER, raising=False)
    before = set(sys.modules)
    yield
    for name in set(sys.modules) - before:
        if _stub_module(name):
            del sys.modules[name]


@pytest.fixture
def board(stub, tmp_path, monkeypatch):
    """A board whose database the hooks reach through the stand-in Kanban layer.

    The environment is a worker's: `HERMES_KANBAN_DB` pins the board, and the fence marker is not set,
    as in the process of a real worker. Nothing in the test touches a real Kanban board.
    """
    kanban = world.Board(tmp_path / "kanban" / "kanban.db")
    monkeypatch.setenv("HERMES_KANBAN_DB", str(kanban.path))
    monkeypatch.setenv("HERMES_KANBAN_HOME", str(tmp_path / "kanban-home"))
    return kanban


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


@pytest.fixture(autouse=True)
def settle_board_threads():
    """A hook call that gave up on a locked board leaves a thread that ends when the database answers."""
    yield
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and any(
            thread.name in ("conveyor-board", "conveyor-comment") and thread.is_alive()
            for thread in threading.enumerate()):
        time.sleep(0.02)
