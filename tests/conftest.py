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


@pytest.fixture
def plugin():
    return plugin_module


@pytest.fixture
def home(tmp_path):
    """Build a Hermes home on disk. `add(name, ...)` writes one profile."""
    root = tmp_path / "hermes"
    root.mkdir()

    def add(name, *, enabled=("conveyor",), disabled=(), auto_load=(), skills_disabled=(),
            installed=ALL_SKILLS, default_reviewer=None, config=True):
        directory = root if name == "default" else root / "profiles" / name
        directory.mkdir(parents=True, exist_ok=True)
        for skill in installed:
            skill_dir = directory / "plugins" / "conveyor" / "skills" / skill
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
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

    add.root = root
    return add
