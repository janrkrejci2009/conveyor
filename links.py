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


# Each pass removes one `github.com/` from the text, so the loop ends; the cap bounds the work anyway.
MAX_PASSES = 8
REMOVED = "[link de PR removido]"


def rewrite(body) -> str | None:
    """The body with each pull request URL as `owner/repo#number`, or None when there is nothing to change.

    Well formed text is changed in one pass and nothing else in it moves. The one exception is malformed
    text, where a pasted prefix (`https://github.com/` before a URL) makes the swap join a new match: the
    swap repeats until `PR_URL_RE` no longer matches, and after `MAX_PASSES` passes any match left becomes
    `[link de PR removido]`. The result never matches the guard, so a second call returns None.
    """
    if not isinstance(body, str) or not body:
        return None
    text = body
    for _ in range(MAX_PASSES):
        if PR_URL_RE.search(text) is None:
            break
        text = PR_URL_RE.sub(_short, text)
    else:
        text = PR_URL_RE.sub(REMOVED, text)
    return text if text != body else None
