import importlib.util
import json
import os
import subprocess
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


def _load_fake_hermes():
    spec = importlib.util.spec_from_file_location("fake_hermes", ROOT / "tests" / "fake_hermes.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["fake_hermes"] = module
    spec.loader.exec_module(module)
    return module


fake_hermes = _load_fake_hermes()


class FakeHermes:
    """A `hermes` command on PATH that answers `kanban show` and `kanban set-model` from `board`, and logs each call."""

    def __init__(self, directory: Path, monkeypatch):
        self.board = fake_hermes.Board(directory / "kanban.db")
        self.log_path = directory / "calls.log"
        self.log_path.write_text("", encoding="utf-8")
        bin_dir = directory / "bin"
        bin_dir.mkdir()
        command = bin_dir / "hermes"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests" / "fake_hermes.py"}" "$@"\n', encoding="utf-8")
        command.chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_HERMES_DB", str(self.board.path))
        monkeypatch.setenv("FAKE_HERMES_LOG", str(self.log_path))
        monkeypatch.delenv(fake_hermes.MARKER, raising=False)
        self.monkeypatch = monkeypatch

    @property
    def calls(self) -> list[str]:
        return [line for line in self.log_path.read_text(encoding="utf-8").splitlines() if line]

    def fence_terminal(self, args) -> str:
        """The `terminal` tool of a worker: a shell whose children carry the fence marker, as Hermes sets it."""
        env = {**os.environ, fake_hermes.MARKER: str(self.board.path.parent)}
        done = subprocess.run(args["command"], shell=True, capture_output=True, text=True, env=env)
        return json.dumps({"output": done.stdout + done.stderr, "exit_code": done.returncode, "error": None})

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
def hermes(tmp_path, monkeypatch):
    """A fake `hermes` on PATH and the board behind it. Nothing in the test touches a real Kanban board."""
    directory = tmp_path / "fake-hermes"
    directory.mkdir()
    return FakeHermes(directory, monkeypatch)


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
