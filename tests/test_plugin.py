import re
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor.reviewer import route_review

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
SKILL_DIRS = sorted(path.parent for path in (ROOT / "skills").glob("*/SKILL.md"))
PROSE = sorted([*ROOT.glob("*.md"), *(ROOT / "skills").rglob("*.md")])

FILL = {"action": "modify", "args": {"reviewer": "rev"}}
REFUSE = {
    "action": "block",
    "message": "`IMPL` implemented this card and cannot review it. "
               "Call kanban_request_review again with no reviewer, or with the REVIEWER the brief names.",
}
SAME = {
    "action": "block",
    "message": "default_reviewer names this same profile, so Hermes would send the review back to the implementer. "
               "The operator must set plugins.entries.conveyor.settings.default_reviewer to a different profile.",
}


class FakeContext:
    def __init__(self, settings=None, profile_name="impl", source="kanban"):
        self.settings = settings or {}
        self.profile_name = profile_name
        self.source = source
        self.skills, self.hooks, self.cli = {}, {}, {}

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return self.source


def test_register_exposes_the_three_skills_the_hook_and_the_command(plugin):
    ctx = FakeContext()
    plugin.register(ctx)
    assert sorted(ctx.skills) == ["implement", "review", "worker-contract"]
    assert all(path.is_file() for path in ctx.skills.values())
    assert sorted(ctx.hooks) == MANIFEST["provides_hooks"] == ["pre_tool_call"]
    assert sorted(ctx.cli) == ["conveyor"]


def test_registered_hook_reads_setting_profile_and_session_at_call_time(plugin):
    ctx = FakeContext()
    plugin.register(ctx)
    hook = ctx.hooks["pre_tool_call"]
    call = {"tool_name": "kanban_request_review", "args": {"summary": "s"}, "task_id": "t"}
    assert hook(**call) is None
    ctx.settings["default_reviewer"] = "rev"
    assert hook(**call) == FILL
    ctx.source = "cli"
    assert hook(**call) is None
    ctx.source = "kanban"
    assert hook(tool_name="kanban_complete", args={"summary": "s"}) is None


@pytest.mark.parametrize(
    "tool, args, default, profile, source, expected",
    [
        ("kanban_request_review", {"summary": "s"}, "rev", "impl", "kanban", FILL),
        ("kanban_request_review", {"reviewer": "  "}, " rev ", "impl", "kanban", FILL),
        ("kanban_request_review", None, "rev", "impl", "kanban", FILL),
        ("kanban_request_review", {"reviewer": "qa"}, "rev", "impl", "kanban", None),
        ("kanban_request_review", {"reviewer": "IMPL"}, "rev", "impl", "kanban", REFUSE),
        ("kanban_request_review", {"reviewer": "impl"}, "", "impl", "kanban", None),
        ("kanban_request_review", {"summary": "s"}, "", "impl", "kanban", None),
        ("kanban_request_review", {"summary": "s"}, None, "impl", "kanban", None),
        ("kanban_request_review", {"summary": "s"}, "Impl", "impl", "kanban", SAME),
        ("kanban_request_review", {"summary": "s"}, "rev", "impl", "cli", None),
        ("kanban_request_review", {"summary": "s"}, "rev", "impl", "", None),
        ("kanban_complete", {"summary": "s"}, "rev", "impl", "kanban", None),
    ],
)
def test_route_review(tool, args, default, profile, source, expected):
    assert route_review(tool, args, default_reviewer=default, profile=profile, session_source=source) == expected


@pytest.mark.parametrize(
    "args, own_task, expected",
    [
        ({"task_id": "t2", "summary": "s"}, "t1", None),
        ({"task_id": "t1", "summary": "s"}, "t1", FILL),
        ({"task_id": "t2", "summary": "s"}, "", FILL),
        ({"summary": "s"}, "t1", FILL),
        ({"task_id": "t2", "reviewer": "IMPL"}, "t1", None),
    ],
)
def test_route_review_leaves_another_card_alone(args, own_task, expected):
    result = route_review("kanban_request_review", args, default_reviewer="rev", profile="impl",
                          session_source="kanban", own_task=own_task)
    assert result == expected


def test_default_reviewer_equal_to_own_profile_blocks_a_call_with_no_reviewer():
    result = route_review("kanban_request_review", {"summary": "s"}, default_reviewer="IMPL", profile="impl",
                          session_source="kanban", own_task="t1")
    assert result == SAME


def test_registered_hook_passes_the_worker_card_from_the_environment(plugin, monkeypatch):
    ctx = FakeContext(settings={"default_reviewer": "rev"})
    plugin.register(ctx)
    hook = ctx.hooks["pre_tool_call"]
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t1")
    assert hook(tool_name="kanban_request_review", args={"task_id": "t2"}) is None
    assert hook(tool_name="kanban_request_review", args={"task_id": "t1"}) == FILL
    monkeypatch.delenv("HERMES_KANBAN_TASK")
    assert hook(tool_name="kanban_request_review", args={"task_id": "t2"}) == FILL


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


def test_readme_documents_every_doctor_finding_code():
    source = (ROOT / "doctor.py").read_text(encoding="utf-8")
    emitted = set(re.findall(r'(?:error\(|Finding\(Level\.\w+,\s*)"([a-z-]+)"', source))
    documented = set(re.findall(r"^\| `([a-z-]+)` \| (?:error|warning) \|", (ROOT / "README.md").read_text(encoding="utf-8"), re.M))
    assert emitted == documented
