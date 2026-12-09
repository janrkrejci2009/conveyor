"""The fence of `agent/delegation_context.py` in Hermes v0.23.6+2657, reduced to what the Kanban layer asks of it."""

import os
from pathlib import Path

DELEGATED_CHILD_ENV_MARKER = "HERMES_DELEGATED_CHILD_CONTEXT"


def kanban_path_is_fenced(path) -> bool:
    """Whether Kanban writes at `path` are denied for this process: only when the marker is in its environment."""
    marker = os.environ.get(DELEGATED_CHILD_ENV_MARKER, "")
    if not marker:
        return False
    if marker == "1":
        return True
    target = Path(path).expanduser().resolve()
    pinned = os.environ.get("HERMES_KANBAN_DB", "").strip()
    if pinned and target == Path(pinned).expanduser().resolve():
        return True
    try:
        target.relative_to(Path(marker).expanduser().resolve())
    except ValueError:
        return False
    return True
