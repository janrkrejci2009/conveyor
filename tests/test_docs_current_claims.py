"""Acceptance tests for "Docs do conveyor 1/3: corrigir as frases desatualizadas".

Two claims of the docs no longer hold in the code:
- the install script is no longer proved on Hermes Agent 0.23.6: the floor is the `requires_hermes` of plugin.yaml;
- the worker hooks no longer read the card with `hermes kanban show --json` through the terminal tool: they read it
  in process (the board's SQLite file, read-only, with the deadline `READ_DEADLINE_SECONDS` of __init__.py).
Only the `kanban_task_claimed` hook and the merge pass still run `hermes kanban show --json`.
"""
import re
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
README = (ROOT / "README.md").read_text(encoding="utf-8")
INSTALL = (DOCS / "install.md").read_text(encoding="utf-8")
CHAIN = (DOCS / "review-chain.md").read_text(encoding="utf-8")
FLOOR = (DOCS / "hermes-floor.md").read_text(encoding="utf-8")
MANIFEST = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
DESCRIPTION = MANIFEST["description"]
FLOOR_VERSION = MANIFEST["requires_hermes"].lstrip(">=")
DEADLINE = re.search(r"^READ_DEADLINE_SECONDS = (\d+)(?:\.0)?$", (ROOT / "__init__.py").read_text(encoding="utf-8"),
                     re.M).group(1)


def section(text: str, title: str) -> str:
    assert f"\n## {title}\n" in text, f"no '## {title}' section"
    return text.split(f"\n## {title}\n")[1].split("\n## ")[0]


def sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.;])\s+(?=[A-Z`])", text) if part.strip()]


# 1. The install proof names the floor, not 0.23.6 ---------------------------------------------------

def test_no_0_23_6_in_readme_or_install():
    assert "0.23.6" not in README
    assert "0.23.6" not in INSTALL


def test_install_floor_install_doc_names_the_floor():
    proves = section(INSTALL, "What the install script proves")
    assert "`acceptance/fresh_install.sh`" in proves
    assert f"Hermes Agent {FLOOR_VERSION}" in proves, f"the section says the script ran on Hermes Agent {FLOOR_VERSION}"


def test_install_floor_readme_status_names_the_script_and_the_floor():
    status = section(README, "Status and limits")
    assert "`acceptance/fresh_install.sh`" in status
    line = [line for line in status.splitlines() if "`acceptance/fresh_install.sh`" in line]
    assert len(line) == 1 and f"Hermes Agent {FLOOR_VERSION}" in line[0], line


# 2. The worker hooks read the card in process ------------------------------------------------------

def test_review_chain_has_no_terminal_show():
    for gone in ("hermes kanban show", "hermes kanban --board", "through the terminal tool", "fake `terminal` tool"):
        assert gone not in CHAIN, gone


def test_review_chain_reads_in_process():
    completion = [line for line in CHAIN.splitlines() if line.startswith("- A `kanban_complete` by a worker on its own card")]
    assert len(completion) == 1, "one rule starts with the completion of a worker on its own card"
    assert "reads the card in process" in completion[0]
    assert "reads the card in process" in section(CHAIN, "What the relay guarantees")
    assert "SQLite" in CHAIN and "read-only" in CHAIN


def test_floor_doc_dispatch_row_has_no_show():
    rows = [line for line in FLOOR.splitlines() if line.startswith("| `dispatch_tool terminal` |")]
    assert len(rows) == 1
    assert "hermes kanban show" not in rows[0]


def test_floor_doc_probe_section_says_in_process():
    probe = section(FLOOR, "How the probe runs")
    assert "read the card in process" in probe, "the section says the handoff and completion hooks read the card in process"


# 3. The manifest description, the disclosure of the plugin ------------------------------------------

def test_manifest_only_the_claim_and_the_merge_pass_run_show():
    wrong = [sentence for sentence in sentences(DESCRIPTION) if "hermes kanban show" in sentence
             and not any(word in sentence for word in ("kanban_task_claimed", "merge pass", "the pass runs"))]
    assert wrong == [], wrong


def test_manifest_says_the_worker_hooks_read_in_process():
    assert "Every `hermes kanban` command a hook runs goes through the terminal tool" not in DESCRIPTION
    found = [sentence for sentence in sentences(DESCRIPTION) if "in process" in sentence and "SQLite" in sentence]
    assert len(found) >= 1, "one sentence says the hooks read the card in process from the SQLite file"
    assert any("read-only" in sentence and f"{DEADLINE} second" in sentence for sentence in found), found


def test_manifest_still_names_the_claim_fallback_timeout():
    timeout = re.search(r"^TIMEOUT_SECONDS = (\d+)$", (ROOT / "kanban.py").read_text(encoding="utf-8"), re.M).group(1)
    claim = [sentence for sentence in sentences(DESCRIPTION) if "kanban_task_claimed hook runs the same check" in sentence]
    assert len(claim) == 1 and f"{timeout} second" in claim[0], claim
