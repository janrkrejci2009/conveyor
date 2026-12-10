"""Rewrite GitHub pull request URLs in the body of a kanban comment into `owner/repo#number`.

The Hermes respawn guard holds a card out of the ready lane for 24 hours after a comment that holds a
pull request URL. A comment of a conveyor role never carries one: the URL becomes `owner/repo#number`.
"""

from __future__ import annotations

import re

# An exact copy of `_RESPAWN_GUARD_PR_URL_RE` in hermes_cli/kanban_db_respawn_guard.py of Hermes v1.0.0.
# No capture groups and no extra flag: the floor probe compares the pattern text and the flags with the tag's.
PR_URL_RE = re.compile(r"https?://github\.com/[^/\s]+/[^/\s]+/pull/\d+", re.IGNORECASE)


def _short(match: re.Match) -> str:
    parts = match.group(0).split("/")
    return f"{parts[3]}/{parts[4]}#{parts[6]}"


def rewrite(body) -> str | None:
    """The body with each pull request URL as `owner/repo#number`, or None when there is nothing to change."""
    if not isinstance(body, str) or not body:
        return None
    changed = PR_URL_RE.sub(_short, body)
    return changed if changed != body else None
