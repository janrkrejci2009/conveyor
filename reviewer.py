"""Route `kanban_request_review` away from the implementer's own profile.

Hermes sends a review with no reviewer to the card's current assignee, which is
the implementer. A profile opts in by setting `default_reviewer`. In that
profile's Kanban worker sessions, a review call that names no reviewer gets the
default, and a review call that names the worker's own profile is refused.
"""

from __future__ import annotations

from typing import Any, Optional

REVIEW_TOOL = "kanban_request_review"
WORKER_SESSION = "kanban"


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _same(left: str, right: str) -> bool:
    return left.lower() == right.lower()


def route_review(tool_name: Any, args: Any, *, default_reviewer: Any, profile: Any, session_source: Any, own_task: Any = "") -> Optional[dict]:
    """Return a pre_tool_call directive, or None to leave the call as it is."""
    default, own = _text(default_reviewer), _text(profile)
    if tool_name != REVIEW_TOOL or not default or session_source != WORKER_SESSION:
        return None
    target = _text(args.get("task_id")) if isinstance(args, dict) else ""
    mine = _text(own_task)
    if target and mine and target != mine:
        return None
    named = _text(args.get("reviewer")) if isinstance(args, dict) else ""
    if named:
        if own and _same(named, own):
            return {
                "action": "block",
                "message": f"`{named}` implemented this card and cannot review it. "
                           "Call kanban_request_review again with no reviewer, or with the REVIEWER the brief names.",
            }
        return None
    if own and _same(default, own):
        return {
            "action": "block",
            "message": "default_reviewer names this same profile, so Hermes would send the review back to the implementer. "
                       "The operator must set plugins.entries.conveyor.settings.default_reviewer to a different profile.",
        }
    return {"action": "modify", "args": {"reviewer": default}}
