"""Acceptance tests for "README: Leitura em processo": the README says how the worker hooks read the card."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
HOOK_BULLET_START = "- In a Kanban worker session, on the worker's own card, conveyor's hooks"


def section(title: str) -> str:
    assert f"\n## {title}\n" in README, f"the README has a '## {title}' section"
    return README.split(f"\n## {title}\n")[1].split("\n## ")[0]


def bullets(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("- ")]


def hook_bullet() -> str:
    found = [line for line in bullets(section("What conveyor does on your machine"))
             if line.startswith(HOOK_BULLET_START)]
    assert len(found) == 1, "exactly one bullet of 'What conveyor does on your machine' starts with the hook sentence"
    return found[0]


def test_the_hook_bullet_says_the_card_is_read_in_process_from_the_board_file_read_only():
    bullet = hook_bullet()
    for phrase in ("in process", "SQLite", "read-only", "`kanban_request_review`", "`kanban_request_changes`",
                   "`kanban_complete`"):
        assert phrase in bullet, phrase
    for gone in ("`terminal` tool", "12 second", "`hermes kanban show --json`", "ctx.dispatch_tool"):
        assert gone not in bullet, gone


def test_the_hook_bullet_deadline_agrees_with_the_code():
    match = re.search(r"\ba (\d+) second deadline\b", hook_bullet())
    assert match, "the hook bullet says 'a <n> second deadline'"
    code = re.search(r"^READ_DEADLINE_SECONDS = (\d+)(?:\.0)?$", (ROOT / "__init__.py").read_text(encoding="utf-8"), re.M)
    assert code, "__init__.py sets READ_DEADLINE_SECONDS"
    assert match.group(1) == code.group(1)
    assert "one hook call" in hook_bullet() or "each hook call" in hook_bullet()


def test_the_readme_names_the_deadline_refusal():
    assert "conveyor: could not read the card (deadline)" in README


def test_the_limits_state_the_hook_timeout_premise_and_drop_the_terminal_limits():
    limits = bullets(section("Limits of version 0.1"))
    premise = [line for line in limits
               if "`plugins.hook_callback_timeout`" in line and "30 seconds or more" in line]
    assert len(premise) == 1, "one limit states that plugins.hook_callback_timeout must be 30 seconds or more"
    assert "such as a container backend, cannot read its card" not in README
    assert "The handoff check runs `show` and a few `git` commands" not in README
