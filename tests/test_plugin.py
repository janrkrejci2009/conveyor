import re
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor.reviewer import fill_reviewer

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
SKILL_DIRS = sorted(path.parent for path in (ROOT / "skills").glob("*/SKILL.md"))
PROSE = sorted([*ROOT.glob("*.md"), *(ROOT / "skills").rglob("*.md")])


class FakeContext:
    def __init__(self, settings=None):
        self.settings = settings or {}
        self.skills, self.hooks, self.cli = {}, {}, {}

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def get_config(self, key, default=None):
        return self.settings.get(key, default)


def test_register_exposes_the_three_skills_the_hook_and_the_command(plugin):
    ctx = FakeContext()
    plugin.register(ctx)
    assert sorted(ctx.skills) == ["implement", "review", "worker-contract"]
    assert all(path.is_file() for path in ctx.skills.values())
    assert sorted(ctx.hooks) == MANIFEST["provides_hooks"] == ["pre_tool_call"]
    assert sorted(ctx.cli) == ["conveyor"]


def test_registered_hook_reads_the_profile_setting_at_call_time(plugin):
    ctx = FakeContext()
    plugin.register(ctx)
    hook = ctx.hooks["pre_tool_call"]
    assert hook(tool_name="kanban_request_review", args={"summary": "s"}, task_id="t") is None
    ctx.settings["default_reviewer"] = "rev"
    assert hook(tool_name="kanban_request_review", args={"summary": "s"}, task_id="t") == {
        "action": "modify", "args": {"reviewer": "rev"},
    }


@pytest.mark.parametrize(
    "tool, args, default, expected",
    [
        ("kanban_request_review", {"summary": "s"}, "rev", {"action": "modify", "args": {"reviewer": "rev"}}),
        ("kanban_request_review", {"reviewer": "  "}, " rev ", {"action": "modify", "args": {"reviewer": "rev"}}),
        ("kanban_request_review", None, "rev", {"action": "modify", "args": {"reviewer": "rev"}}),
        ("kanban_request_review", {"reviewer": "qa"}, "rev", None),
        ("kanban_request_review", {"summary": "s"}, "", None),
        ("kanban_request_review", {"summary": "s"}, None, None),
        ("kanban_complete", {"summary": "s"}, "rev", None),
    ],
)
def test_fill_reviewer(tool, args, default, expected):
    assert fill_reviewer(tool, args, default) == expected


def frontmatter(skill_dir):
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    return YAML(typ="safe").load(text.split("---")[1])


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=lambda path: path.name)
def test_skill_frontmatter_fits_the_hermes_index(skill_dir):
    meta = frontmatter(skill_dir)
    assert meta["name"] == skill_dir.name
    assert meta["description"].startswith("Use when ")
    assert len(meta["description"]) <= 60


@pytest.mark.parametrize("path", PROSE, ids=lambda path: str(path.relative_to(ROOT)))
def test_prose_points_only_at_files_and_skills_that_exist(path):
    text = path.read_text(encoding="utf-8")
    skills = {directory.name for directory in SKILL_DIRS}
    assert set(re.findall(r"conveyor:([a-z-]+)", text)) <= skills
    if path.name == "SKILL.md":
        for reference in re.findall(r"references/[\w.-]+", text):
            assert (path.parent / reference).is_file(), reference


@pytest.mark.parametrize("path", PROSE, ids=lambda path: str(path.relative_to(ROOT)))
def test_prose_uses_plain_punctuation(path):
    text = path.read_text(encoding="utf-8")
    assert re.findall(r"[\u2013\u2014\u2018\u2019\u201c\u201d]", text) == []
