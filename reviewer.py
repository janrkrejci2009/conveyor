"""Fill the reviewer on `kanban_request_review` when the worker names none.

Hermes sends a review with no reviewer to the card's current assignee, which is
the implementer. The profile's `default_reviewer` setting closes that gap.
"""

from __future__ import annotations

from typing import Any, Optional

REVIEW_TOOL = "kanban_request_review"


def fill_reviewer(tool_name: Any, args: Any, default_reviewer: Any) -> Optional[dict]:
    """Return a pre_tool_call directive, or None to leave the call as it is."""
    if tool_name != REVIEW_TOOL:
        return None
    if isinstance(args, dict) and str(args.get("reviewer") or "").strip():
        return None
    reviewer = default_reviewer.strip() if isinstance(default_reviewer, str) else ""
    if not reviewer:
        return None
    return {"action": "modify", "args": {"reviewer": reviewer}}
