import importlib.util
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

ALL_SKILLS = ("implement", "review", "worker-contract")


class Home:
    """A Hermes home on disk. `add(name, ...)` writes one profile."""

    def __init__(self, root: Path):
        self.root = root

    def add(self, name, *, enabled=("conveyor",), disabled=(), auto_load=(), skills_disabled=(),
            installed=ALL_SKILLS, loadable=True, default_reviewer=None, config=True):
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
        if default_reviewer is not None:
            data["plugins"]["entries"] = {"conveyor": {"settings": {"default_reviewer": default_reviewer}}}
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
