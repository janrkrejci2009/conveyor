"""Failure cases of the `conveyor-contract` prompt section (card "Contrato no prompt 1/1").

The acceptance tests are in tests/test_prompt_section.py. These cover what they leave out: a broken
or oversized core, a profile that cannot be read, a context that raises, a registration that
fails, and the same section built twice.
"""

import logging
import shutil
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
START, END = "<!-- prompt-core:start -->", "<!-- prompt-core:end -->"


class Session:
    """The part of the plugin context the section reads; each member can be made to raise."""

    def __init__(self, source="kanban", delegated=False, fork="", raises=()):
        self.source, self.delegated, self.fork, self.raises = source, delegated, fork, raises

    def _read(self, name, value):
        if name in self.raises:
            raise RuntimeError(f"{name} failed")
        return value

    def session_source(self):
        return self._read("session_source", self.source)

    def in_delegated_child(self, *, include_subprocesses=False):
        return self._read("in_delegated_child", self.delegated)

    def fork_origin(self):
        return self._read("fork_origin", self.fork)


def info(profile="impl"):
    return types.MappingProxyType({"profile_name": profile})


def skills_copy(tmp_path):
    target = tmp_path / "skills"
    shutil.copytree(ROOT / "skills", target)
    return target


def rewrite(skills, skill, change):
    path = skills / skill / "SKILL.md"
    path.write_text(change(path.read_text(encoding="utf-8")), encoding="utf-8")


def content(plugin, roles, session=None, skills=ROOT / "skills"):
    return plugin.prompt_section.content_for(session or Session(), roles, skills)


@pytest.fixture
def card(monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_0000feed")


# --- the core of a skill ---------------------------------------------------------------------------

@pytest.mark.parametrize("change", [
    lambda text: text.replace(END, ""),
    lambda text: text.replace(START, ""),
    lambda text: text + f"\n{START}\nsecond block\n{END}\n",
    lambda text: text.replace(START, "@@", 1).replace(END, START, 1).replace("@@", END, 1),
    lambda text: text[:text.index(START)] + START + "\n\n" + END + text[text.index(END) + len(END):],
    lambda text: text.replace(END, "<!-- stray comment -->\n" + END),
], ids=["no-end", "no-start", "two-blocks", "end-first", "empty-block", "comment-inside"])
def test_a_broken_core_in_any_skill_gives_the_fail_closed_text(plugin, tmp_path, change):
    for skill in ("worker-contract", "implement"):
        skills = skills_copy(tmp_path / skill)
        rewrite(skills, skill, change)
        assert plugin.prompt_section.contract_for(["implement"], skills) == plugin.prompt_section.FAIL_CLOSED, skill


def test_a_missing_skill_file_gives_the_fail_closed_text(plugin, tmp_path):
    skills = skills_copy(tmp_path)
    (skills / "review" / "SKILL.md").unlink()
    assert plugin.prompt_section.contract_for(["review"], skills) == plugin.prompt_section.FAIL_CLOSED


def test_a_marker_that_is_not_alone_on_its_line_is_not_a_marker(plugin, tmp_path):
    skills = skills_copy(tmp_path)
    rewrite(skills, "implement", lambda text: text.replace(f"{START}\n", f"{START} trailing words\n"))
    assert plugin.prompt_section.contract_for(["implement"], skills) == plugin.prompt_section.FAIL_CLOSED


def test_a_core_over_the_limit_gives_the_fail_closed_text(plugin, tmp_path):
    skills = skills_copy(tmp_path)
    rewrite(skills, "implement", lambda text: text.replace(END, "x" * 1500 + "\n" + END))
    text = plugin.prompt_section.contract_for(["implement"], skills)
    assert text == plugin.prompt_section.FAIL_CLOSED and len(text) <= 1500


def test_the_fail_closed_text_fits_the_limit_and_stops_the_worker(plugin):
    text = plugin.prompt_section.FAIL_CLOSED.replace("`", "")
    assert len(text) <= 1500
    for phrase in ("Do not edit", "skill_view", "kanban_block", "capability"):
        assert phrase in text
    assert "kanban_request_review" not in text and "kanban_request_changes" not in text


def test_the_texts_a_role_can_get_never_hold_a_comment_marker_or_a_foreign_role(plugin):
    for roles, other in ((["implement"], "approved_head_sha"), (["review"], "metadata.acceptance")):
        text = plugin.prompt_section.contract_for(roles, ROOT / "skills")
        assert "<!--" not in text and "-->" not in text
        assert other not in text


# --- the callable never raises -----------------------------------------------------------------------

def test_a_profile_that_cannot_be_read_gives_the_fail_closed_text(plugin, card):
    def unreadable(profile):
        raise ValueError("config.yaml is not valid")

    assert content(plugin, unreadable)(info()) == plugin.prompt_section.FAIL_CLOSED


@pytest.mark.parametrize("session_info", [
    {}, {"profile_name": ""}, {"profile_name": "   "}, {"profile_name": None}, {"profile_name": 7},
], ids=["no-key", "empty", "blank", "none", "number"])
def test_session_info_with_no_usable_profile_name_gives_the_fail_closed_text(plugin, card, session_info):
    called = []
    section = content(plugin, lambda profile: called.append(profile) or [plugin.doctor.Role.IMPLEMENT])
    assert section(types.MappingProxyType(session_info)) == plugin.prompt_section.FAIL_CLOSED
    assert called == []


def test_session_info_that_is_not_a_mapping_gives_the_fail_closed_text(plugin, card):
    section = content(plugin, lambda profile: [plugin.doctor.Role.IMPLEMENT])
    assert section(None) == plugin.prompt_section.FAIL_CLOSED


@pytest.mark.parametrize("member", ["session_source", "in_delegated_child", "fork_origin"])
def test_a_context_that_raises_in_a_worker_card_gives_the_fail_closed_text(plugin, card, member):
    section = content(plugin, lambda profile: [plugin.doctor.Role.IMPLEMENT], Session(raises=(member,)))
    assert section(info()) == plugin.prompt_section.FAIL_CLOSED


@pytest.mark.parametrize("member", ["session_source", "in_delegated_child", "fork_origin"])
def test_a_context_that_raises_with_no_card_in_the_environment_gives_an_empty_section(plugin, monkeypatch, member):
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    section = content(plugin, lambda profile: [plugin.doctor.Role.IMPLEMENT], Session(raises=(member,)))
    assert section(info()) == ""


@pytest.mark.parametrize("value", ["", "   ", "\n"])
def test_a_blank_card_in_the_environment_is_no_card(plugin, monkeypatch, value):
    monkeypatch.setenv("HERMES_KANBAN_TASK", value)
    assert content(plugin, lambda profile: [plugin.doctor.Role.IMPLEMENT])(info()) == ""


def test_no_role_is_read_outside_a_worker(plugin, monkeypatch):
    """The worker check comes first: a chat session never reads a profile."""
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_0000feed")
    reads = []
    section = content(plugin, lambda profile: reads.append(profile) or [], Session(source="cli"))
    assert section(info()) == ""
    assert reads == []


def test_the_profile_name_is_stripped_before_the_role_is_read(plugin, card):
    reads = []
    section = content(plugin, lambda profile: reads.append(profile) or [plugin.doctor.Role.REVIEW])
    assert "approved_head_sha" in section(info("  rev  "))
    assert reads == ["rev"]


def test_the_same_section_built_twice_is_the_same_text(plugin, card):
    section = content(plugin, lambda profile: [plugin.doctor.Role.IMPLEMENT])
    assert section(info()) == section(info()) != ""


def test_a_failure_leaves_the_skill_files_as_they_were(plugin, card, tmp_path):
    skills = skills_copy(tmp_path)
    rewrite(skills, "implement", lambda text: text.replace(END, ""))
    before = (skills / "implement" / "SKILL.md").read_bytes()
    assert content(plugin, lambda profile: [plugin.doctor.Role.IMPLEMENT], skills=skills)(info()) \
        == plugin.prompt_section.FAIL_CLOSED
    assert (skills / "implement" / "SKILL.md").read_bytes() == before


def test_the_warning_of_a_broken_core_names_the_skill_and_no_text(plugin, caplog, tmp_path):
    skills = skills_copy(tmp_path)
    rewrite(skills, "implement", lambda text: text.replace(END, "secret-looking-words\n"))
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        plugin.prompt_section.contract_for(["implement"], skills)
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "implement" in message and "secret-looking-words" not in message


# --- registration that fails ----------------------------------------------------------------------------

class RefusingContext:
    """A Hermes whose register_system_prompt_section refuses the section."""

    def __init__(self, error):
        self.error, self.skills, self.hooks, self.cli = error, {}, {}, {}
        self.profile_name = "impl"

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def get_config(self, key, default=None):
        return default

    def dispatch_tool(self, name, args):
        return "{}"

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        raise self.error


@pytest.mark.parametrize("error", [ValueError("already registered"), TypeError("bad content")])
def test_a_hermes_that_refuses_the_section_keeps_everything_else_and_warns_once(plugin, caplog, error):
    ctx = RefusingContext(error)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        plugin.register(ctx)
    assert sorted(ctx.skills) == ["implement", "review", "worker-contract"]
    assert "pre_tool_call" in ctx.hooks and "conveyor" in ctx.cli
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name.startswith("conveyor")]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "prompt section" in message and type(error).__name__ in message
    assert str(error) not in message
