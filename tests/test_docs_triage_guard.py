"""Acceptance tests for "Docs do conveyor 2/3: documentar a guarda da Triage".

triage_guard.py keeps a conveyor role's repeated `kanban_block` out of `triage` (Hermes routes a card blocked again
with the same kind to `triage`, and nothing in the factory takes it out). Today only docs/upstream.md says so.
The README, docs/concepts.md, docs/reference.md and the disclosure in plugin.yaml must say it too.
"""
import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
README = (ROOT / "README.md").read_text(encoding="utf-8")
CONCEPTS = (DOCS / "concepts.md").read_text(encoding="utf-8")
REFERENCE = (DOCS / "reference.md").read_text(encoding="utf-8")
DESCRIPTION = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))["description"]
_PREFIX = re.search(r'^PREFIX = "([^"]+)"$', (ROOT / "triage_guard.py").read_text(encoding="utf-8"), re.M)
PREFIX = _PREFIX.group(1).strip() if _PREFIX else "<PREFIX of triage_guard.py>"


def section(text: str, title: str) -> str:
    assert f"\n## {title}\n" in text, f"no '## {title}' section"
    return text.split(f"\n## {title}\n")[1].split("\n## ")[0]


def lines_with(text: str, *words: str) -> list[str]:
    return [line for line in text.splitlines() if all(word in line for word in words)]


def triage_bullets() -> list[str]:
    return [line for line in section(REFERENCE, "What conveyor does on your machine").splitlines()
            if line.startswith("- ") and "`triage`" in line]


def test_readme_names_the_triage_guard():
    assert lines_with(README, "`kanban_block`", "`triage`"), "a README line names `kanban_block` and `triage`"
    assert lines_with(README, "`triage`", "](docs/reference.md"), "that README text links to docs/reference.md"


def test_concepts_names_the_triage_guard():
    assert lines_with(CONCEPTS, "`kanban_block`", "`triage`"), "a line of docs/concepts.md names `kanban_block` and `triage`"


def test_reference_machine_section_has_one_triage_bullet():
    bullets = triage_bullets()
    assert len(bullets) == 1, bullets
    for words in ("`kanban_block`", "`needs_input`", "`capability`", "goal_mode", "`kanban_db.block_task`",
                  f"`{PREFIX}`", "implement", "review"):
        assert words in bullets[0], words


def test_reference_bullet_says_who_keeps_hermes_loop_breaker():
    bullets = triage_bullets()
    assert len(bullets) == 1, bullets
    assert "`hermes kanban block`" in bullets[0], "the bullet says the CLI still reaches triage"
    assert "](upstream.md#" in bullets[0], "the bullet links to the upstream gap"


def test_manifest_discloses_the_triage_guard():
    sentences = [part for part in re.split(r"(?<=[.;])\s+(?=[A-Z`])", DESCRIPTION) if "triage" in part]
    assert sentences, "the plugin.yaml description names the triage guard"
    text = " ".join(sentences)
    for words in ("kanban_block", "kanban_db.block_task", "needs_input", "capability", "goal_mode"):
        assert words in text, words
