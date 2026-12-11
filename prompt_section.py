"""The role contract as a system prompt section.

conveyor registers one section, `conveyor-contract`. Its content is a callable `content(info) -> str`:
Hermes calls it once per session with one read-only mapping (the session info, with `profile_name`).
Inside a Kanban worker that has a conveyor role it returns the core of the role's contract, so the
worker has it even when its skills do not load. Anywhere else it returns "". When it cannot tell the
role or read the core, it returns a text that tells the worker to stop and block the card.

The core of each role is the text between the `prompt-core` markers of the role's SKILL.md: the
skills are the only source. The callable never raises.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

log = logging.getLogger("conveyor")

SECTION_ID = "conveyor-contract"
POSITION = "after_memory"
MAX_CHARS = 2000  # what Hermes accepts for the section; it drops a longer one with a warning
LIMIT = 1500  # what conveyor allows itself: the heading Hermes adds and a margin stay inside MAX_CHARS
WORKER_SOURCE = "kanban"
START = "<!-- prompt-core:start -->"
END = "<!-- prompt-core:end -->"
COMMON = "worker-contract"
ROLE_SKILLS = ("implement", "review")  # the value of each conveyor Role, which is also its skill name

FAIL_CLOSED = (
    "conveyor could not tell your role, so you have no contract.\n"
    "- Do not edit, create, delete or push anything.\n"
    "- Find your role: call `skill_view(\"conveyor:implement\")` or `skill_view(\"conveyor:review\")` "
    "(the profile that implements the card or the one that reviews it) and follow that skill and "
    "`conveyor:worker-contract`.\n"
    "- When the skill does not load, call `kanban_block` with `kind` `needs_input` and a reason that "
    "says the role contract is missing. Do not use `capability`: a goal_mode card cannot block with it "
    "and stays running. Do not call `kanban_complete`."
)


class BrokenCore(Exception):
    """A SKILL.md whose prompt-core block is missing, doubled, empty or unclosed."""


def core_of(skill: str, skills_dir: Path) -> str:
    """The text between the two marker lines of one skill, or BrokenCore."""
    try:
        text = (skills_dir / skill / "SKILL.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BrokenCore(f"{skill}: unreadable ({type(error).__name__})") from error
    lines = text.splitlines()
    starts = [index for index, line in enumerate(lines) if line.strip() == START]
    ends = [index for index, line in enumerate(lines) if line.strip() == END]
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise BrokenCore(f"{skill}: needs exactly one start marker line before one end marker line")
    core = "\n".join(lines[starts[0] + 1:ends[0]]).strip()
    if not core:
        raise BrokenCore(f"{skill}: the block is empty")
    if "<!--" in core or "-->" in core:
        raise BrokenCore(f"{skill}: the block holds a comment marker")
    return core


def check_config_shape(config: Any) -> None:
    """Raise ValueError when the parsed config.yaml hides `skills.auto_load` behind a shape Hermes cannot use.

    An absent key is a profile with no role. An explicit null, a `skills` that is not a mapping and a
    root that is not a mapping are a profile that cannot be read: the reader reports them as "no role".
    """
    if config is None:  # an empty file or one with comments only
        return
    if not isinstance(config, dict):
        raise ValueError("the config root is not a mapping")
    if "skills" not in config:
        return
    skills = config["skills"]
    if not isinstance(skills, dict):
        raise ValueError("skills is not a mapping")
    if "auto_load" in skills and not isinstance(skills["auto_load"], list):
        raise ValueError("skills.auto_load is not a list")


def contract_for(role_names: list[str], skills_dir: Path) -> str:
    """The common core plus the core of each role. Anything out of the limit is the fail-closed text."""
    try:
        parts = [core_of(COMMON, skills_dir)]
        parts.extend(core_of(name, skills_dir) for name in ROLE_SKILLS if name in role_names)
    except BrokenCore as error:
        log.warning("conveyor: the prompt section core is unusable (%s)", error)
        return FAIL_CLOSED
    text = "\n\n".join(parts)
    if len(text) > LIMIT:
        log.warning("conveyor: the prompt section core has %d characters, over the limit of %d", len(text), LIMIT)
        return FAIL_CLOSED
    return text


def content_for(session: Any, roles: Callable[[str], list], skills_dir: Path) -> Callable[[Mapping[str, Any]], str]:
    """The callable Hermes runs when it builds a session's prompt.

    `session` has session_source(), in_delegated_child() and fork_origin() (the plugin context);
    `roles(profile)` returns the conveyor roles of a profile and raises when it cannot read it."""

    def content(info: Mapping[str, Any]) -> str:
        try:
            if not os.environ.get("HERMES_KANBAN_TASK", "").strip():
                return ""
            if (session.session_source() != WORKER_SOURCE or session.in_delegated_child()
                    or session.fork_origin()):
                return ""
        except Exception as error:  # a card is in the environment, so the session may be its worker
            log.warning("conveyor: could not tell whether the prompt section applies (%s)", type(error).__name__)
            return FAIL_CLOSED
        try:
            profile = info["profile_name"]
            if not isinstance(profile, str) or not profile.strip():
                raise KeyError("profile_name")
            role_names = [role.value for role in roles(profile.strip())]
            if not role_names:
                return ""
            return contract_for(role_names, skills_dir)
        except Exception as error:
            log.warning("conveyor: could not read the role for the prompt section (%s)", type(error).__name__)
            return FAIL_CLOSED

    return content
