"""conveyor: run software work through the Hermes Kanban with role skills."""

from __future__ import annotations

import os
from pathlib import Path

from . import doctor
from .reviewer import REVIEW_TOOL, route_review

SKILLS_DIR = Path(__file__).parent / "skills"


def skill_files() -> dict[str, Path]:
    return {
        child.name: child / "SKILL.md"
        for child in sorted(SKILLS_DIR.iterdir())
        if (child / "SKILL.md").is_file()
    }


def register(ctx) -> None:
    for name, path in skill_files().items():
        ctx.register_skill(name, path)

    def on_pre_tool_call(tool_name=None, args=None, **kwargs):
        if tool_name != REVIEW_TOOL:
            return None
        return route_review(
            tool_name, args,
            default_reviewer=ctx.get_config("default_reviewer", default=""),
            profile=ctx.profile_name,
            session_source=ctx.session_source(),
            own_task=os.environ.get("HERMES_KANBAN_TASK", ""),
        )

    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_cli_command(
        name="conveyor",
        help="Check the conveyor role profiles",
        setup_fn=doctor.setup_parser,
        handler_fn=doctor.handle,
    )
