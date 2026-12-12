"""Acceptance tests for "README: Contrato no prompt": docs/cards.md explains the conveyor-contract
system prompt section that prompt_section.py registers.

The numbers come from prompt_section.py, so the doc cannot drift from the code.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CARDS = (ROOT / "docs" / "cards.md").read_text(encoding="utf-8")
SUBSECTION = "### The contract in the system prompt"


def constants() -> dict:
    tree = ast.parse((ROOT / "prompt_section.py").read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, ast.Constant):
                found[node.targets[0].id] = node.value.value
    return found


def lines() -> list[str]:
    return CARDS.splitlines()


def subsection() -> str:
    all_lines = lines()
    assert SUBSECTION in all_lines, f"no '{SUBSECTION}' heading in docs/cards.md"
    start = all_lines.index(SUBSECTION) + 1
    body = []
    for line in all_lines[start:]:
        if line.startswith("## ") or line.startswith("### "):
            break
        body.append(line)
    text = "\n".join(body).strip()
    assert text, "the subsection is empty"
    return text


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_place():
    all_lines = lines()
    assert "## Choosing a method" in all_lines
    assert "## What a handoff carries" in all_lines
    assert all_lines.count(SUBSECTION) == 1, "exactly one subsection"
    method = all_lines.index("## Choosing a method")
    handoff = all_lines.index("## What a handoff carries")
    here = all_lines.index(SUBSECTION)
    assert method < here < handoff, "the subsection sits inside '## Choosing a method'"
    between = [line for line in all_lines[here + 1:handoff] if line.startswith("## ")]
    assert between == [], "no other '## ' heading between the subsection and '## What a handoff carries'"


def test_intro_unchanged():
    assert lines()[2] == "How to write a card, choose a method, and what a handoff carries."


def test_content():
    text = flat(subsection())
    consts = constants()
    assert consts["SECTION_ID"] == "conveyor-contract"
    assert f"`{consts['SECTION_ID']}`" in text, "names the section id"
    assert "prompt-core" in text, "names the prompt-core markers"
    assert "worker-contract" in text, "says the worker-contract skill feeds the section"
    assert "`skills.auto_load`" in text, "says the role comes from skills.auto_load"
    assert "`conveyor:implement`" in text and "`conveyor:review`" in text, "names both role skills"
    assert "Kanban" in text, "says it is for Kanban worker sessions"
    assert re.search(r"\bempty\b", text), "says other sessions get an empty section"


def test_fail_closed():
    text = flat(subsection())
    consts = constants()
    assert consts["LIMIT"] == 1500 and consts["MAX_CHARS"] == 2000
    assert re.search(rf"\b{consts['LIMIT']:,}\b|\b{consts['LIMIT']}\b", text), "states conveyor's own limit"
    assert re.search(rf"\b{consts['MAX_CHARS']:,}\b|\b{consts['MAX_CHARS']}\b", text), "states Hermes' cap"
    assert "`kanban_block`" in text, "says the worker is told to block"
    assert "`needs_input`" in text, "names the needs_input kind"
    assert not re.search(r"with (the kind )?`?capability`?", text), "never tells the worker to block with capability"
    assert re.search(r"change nothing|changes nothing|not change", text), "says the worker is told to change nothing"
    assert re.search(r"without (the|that) API|no such API|lacks the API|older Hermes", text), \
        "says what a Hermes without the API gets"
