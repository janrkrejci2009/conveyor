# Acceptance tests frozen by the Architect for card t_eeb2a868 (TESTS recommitted with the test_chain fix).
"""Acceptance tests for "Contrato no prompt 1/1": the role contract as a system prompt section.

conveyor registers one section, `conveyor-contract`, through `ctx.register_system_prompt_section`.
Its content is a callable `content(info) -> str` that Hermes calls with one read-only mapping (the
session info, with `profile_name`). Inside a Kanban worker it returns the core of the worker's role
contract, taken only from the `<!-- prompt-core:start -->` / `<!-- prompt-core:end -->` blocks of the
three SKILL.md files; anywhere else it returns "". It never raises: an internal error returns the
fail-closed text.
"""

import importlib.util
import logging
import re
import shutil
import sys
import types
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
SECTION_ID = "conveyor-contract"
LIMIT = 1500
MAX_CHARS = 2000
IMPLEMENTER = ("conveyor:implement", "conveyor:worker-contract")
REVIEWER = ("conveyor:review", "conveyor:worker-contract")
BOTH = ("conveyor:implement", "conveyor:review", "conveyor:worker-contract")
BLOCK = re.compile(r"<!-- prompt-core:start -->\n(.*?)\n<!-- prompt-core:end -->", re.DOTALL)


class SectionContext:
    """The PluginContext surface conveyor's register() uses, plus the prompt-section registration."""

    def __init__(self, profile_name="impl", source="kanban", delegated=False, fork=""):
        self.profile_name = profile_name
        self.source, self.delegated, self.fork = source, delegated, fork
        self.skills, self.hooks, self.cli, self.sections = {}, {}, {}, {}

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def get_config(self, key, default=None):
        return default

    def session_source(self):
        return self.source

    def in_delegated_child(self, *, include_subprocesses=False):
        return self.delegated

    def fork_origin(self):
        return self.fork

    def dispatch_tool(self, name, args):
        return "{}"

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        assert id not in self.sections, "the section is registered once"
        self.sections[id] = {"content": content, "position": position, "max_chars": max_chars}


class NoSectionContext(SectionContext):
    """A Hermes older than 1.0: the context has no register_system_prompt_section."""

    def __getattribute__(self, name):
        if name == "register_system_prompt_section":
            raise AttributeError(name)
        return super().__getattribute__(name)


def plain(text: str) -> str:
    return text.replace("`", "")


def blocks(skill: str) -> list:
    return BLOCK.findall((ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8"))


@pytest.fixture
def worker(home, monkeypatch):
    """A Hermes home with an implementer, a reviewer, a profile with both roles and one with none, as a Kanban worker."""
    home.add("impl", auto_load=IMPLEMENTER)
    home.add("rev", auto_load=REVIEWER)
    home.add("both", auto_load=BOTH)
    home.add("architect", auto_load=())
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_0000feed")
    return home


def section(module, ctx=None):
    ctx = ctx or SectionContext()
    module.register(ctx)
    assert SECTION_ID in ctx.sections, "register() must register the conveyor-contract section"
    return ctx.sections[SECTION_ID]


def render(module, profile, ctx=None):
    entry = section(module, ctx)
    return entry["content"](types.MappingProxyType({"profile_name": profile, "session_id": "s-test"}))


# --- registration ---------------------------------------------------------------------------------

def test_register_adds_one_bounded_section_after_memory(plugin):
    entry = section(plugin)
    assert callable(entry["content"])
    assert entry["position"] == "after_memory"
    assert entry["max_chars"] == MAX_CHARS


def test_register_without_the_section_api_keeps_everything_else_and_warns(plugin, caplog):
    ctx = NoSectionContext()
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        plugin.register(ctx)
    assert sorted(ctx.skills) == ["implement", "review", "worker-contract"]
    assert "pre_tool_call" in ctx.hooks
    assert "conveyor" in ctx.cli
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("conveyor")]
    assert len(warnings) == 1
    assert "prompt section" in warnings[0].getMessage()


def test_the_manifest_discloses_the_prompt_section():
    manifest = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    assert "system prompt section" in manifest["description"]


# --- one source: the marker blocks of the skills ----------------------------------------------------

def test_each_role_skill_has_exactly_one_marker_block():
    for skill in ("worker-contract", "implement", "review"):
        found = blocks(skill)
        assert len(found) == 1, f"skills/{skill}/SKILL.md must hold exactly one prompt-core block"
        assert found[0].strip(), f"the prompt-core block of {skill} is empty"


def test_the_implementer_gets_the_common_block_and_its_role_block_and_no_marker(plugin, worker):
    text = render(plugin, "impl")
    assert blocks("worker-contract")[0].strip() in text
    assert blocks("implement")[0].strip() in text
    assert blocks("review")[0].strip() not in text
    assert "prompt-core" not in text and "<!--" not in text


def test_the_reviewer_gets_the_common_block_and_its_role_block(plugin, worker):
    text = render(plugin, "rev")
    assert blocks("worker-contract")[0].strip() in text
    assert blocks("review")[0].strip() in text
    assert blocks("implement")[0].strip() not in text
    assert "prompt-core" not in text and "<!--" not in text


# --- what the contract says -------------------------------------------------------------------------

def test_the_implementer_text_carries_the_handoff_rule_and_the_limits(plugin, worker):
    text = plain(render(plugin, "impl"))
    for phrase in ("kanban_request_review", "kanban_complete", "kanban_block",
                   "never call kanban_complete; end with kanban_request_review; kanban_block if you cannot",
                   "metadata.acceptance", "head_sha", "TESTS", "skill_view", "conveyor:implement",
                   "conveyor:worker-contract"):
        assert phrase in text, f"the implementer contract misses {phrase!r}"
    assert "approved_head_sha" not in text


def test_the_reviewer_text_carries_the_verdict_calls_and_the_third_return(plugin, worker):
    text = plain(render(plugin, "rev"))
    for phrase in ("kanban_complete", "review_outcome", "approved_head_sha", "kanban_request_changes",
                   "kanban_block", "needs_input", "skill_view", "conveyor:review"):
        assert phrase in text, f"the reviewer contract misses {phrase!r}"
    assert "never call kanban_request_review" in text.lower()


def test_every_text_fits_the_limit_with_the_heading(plugin, worker, home):
    texts = {profile: render(plugin, profile) for profile in ("impl", "rev", "both", "ghost")}
    for profile, text in texts.items():
        assert text, f"{profile} got an empty section"
        assert len(text) <= LIMIT, f"{profile}: {len(text)} chars > {LIMIT}"
        assert len(f"## Plugin Context: {SECTION_ID}\n" + text) <= MAX_CHARS


# --- who gets the section ---------------------------------------------------------------------------

@pytest.mark.parametrize("ctx", [
    SectionContext(source="cli"),
    SectionContext(source=""),
    SectionContext(delegated=True),
    SectionContext(fork="background_review"),
], ids=["cli-session", "no-session", "delegated-child", "detached-fork"])
def test_outside_a_kanban_worker_the_section_is_empty(plugin, worker, ctx):
    assert render(plugin, "impl", ctx) == ""


def test_without_a_kanban_card_in_the_environment_the_section_is_empty(plugin, worker, monkeypatch):
    monkeypatch.delenv("HERMES_KANBAN_TASK")
    assert render(plugin, "impl") == ""


def test_a_worker_profile_with_no_role_gets_an_empty_section(plugin, worker):
    assert render(plugin, "architect") == ""


# --- fail closed --------------------------------------------------------------------------------------

def fail_closed(plugin):
    """The text for a worker whose role cannot be read: its profile has no config.yaml."""
    return render(plugin, "ghost")


def test_a_worker_whose_role_cannot_be_read_is_told_to_stop_and_block(plugin, worker):
    text = plain(fail_closed(plugin))
    for phrase in ("skill_view", "kanban_block", "capability"):
        assert phrase in text, f"the fail-closed text misses {phrase!r}"
    assert "kanban_request_review" not in text and "kanban_request_changes" not in text


def test_session_info_without_a_profile_name_fails_closed_without_raising(plugin, worker):
    content = section(plugin)["content"]
    assert content(types.MappingProxyType({})) == fail_closed(plugin)


def test_a_profile_with_both_roles_gets_both_blocks_or_the_fail_closed_text(plugin, worker):
    text = render(plugin, "both")
    both = (blocks("worker-contract")[0].strip() in text and blocks("implement")[0].strip() in text
            and blocks("review")[0].strip() in text)
    assert both or text == fail_closed(plugin)
    assert len(text) <= LIMIT


def test_a_skill_with_a_broken_marker_gives_the_fail_closed_text(plugin, worker, tmp_path):
    copy = tmp_path / "conveyor_mutant"
    shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git", ".worktrees", "__pycache__", "tests"))
    skill = copy / "skills" / "implement" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8").replace("<!-- prompt-core:end -->", ""), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("conveyor_mutant", copy / "__init__.py",
                                                  submodule_search_locations=[str(copy)])
    mutant = importlib.util.module_from_spec(spec)
    sys.modules["conveyor_mutant"] = mutant
    try:
        spec.loader.exec_module(mutant)
        assert render(mutant, "impl") == fail_closed(plugin)
    finally:
        for name in [name for name in sys.modules if name == "conveyor_mutant" or name.startswith("conveyor_mutant.")]:
            del sys.modules[name]
