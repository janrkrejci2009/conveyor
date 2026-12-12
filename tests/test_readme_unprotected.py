"""Acceptance tests for "Portão sem proteção 2/2: documentar o merge de repo listado sem proteção"
and "Dado real em teste 1/1: registrar a regra de teste de dado ausente no worker-contract".

Owned by the Architect; the developer must not change this file. Text checks only: the docs name the
setting, the three paths, the ci_policy record and its limit, and the exception never reads `rules`.
A check that real data is absent asserts the allowed shape (`acme/`) and never writes the real data.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def text(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_setting_is_named_in_the_install_doc_the_merge_doc_and_the_changelog():
    for name in ("docs/install.md", "docs/merge.md", "CHANGELOG.md"):
        assert "merge_unprotected_repos" in text(name), name


def test_the_merge_doc_says_ci_policy_records_the_decision_and_is_not_proof_of_authorship():
    lines = [line for line in text("docs/merge.md").splitlines() if "ci_policy" in line]
    assert any("decision" in line and "not proof" in line for line in lines), lines


def test_the_merge_doc_says_the_exception_path_never_reads_rules():
    doc = text("docs/merge.md")
    assert re.search(r"exception path never reads `rules/branches/main`", doc)
    assert re.search(r"Listed, `protected: false` \| `branches/main` only", doc)


def test_the_merge_doc_keeps_an_unlisted_unprotected_main_refused():
    row = [line for line in text("docs/merge.md").splitlines() if line.startswith("| Not listed, `protected: false`")]
    assert row and "refused" in row[0].lower() and "ci-not-enforced" in row[0]


def test_the_merge_doc_gives_the_config_example_with_fictitious_repos_only():
    doc = text("docs/merge.md")
    assert "merge_unprotected_repos '[\"acme/shop\"]'" in doc
    owners = example_repo_owners(doc)
    assert owners, "no example repository found in docs/merge.md"
    assert owners <= {"acme", "<owner>"}, sorted(owners - {"acme", "<owner>"})


def example_repo_owners(doc):
    """Owners of every `owner/repo` the doc gives as an example: URLs, API paths, config lists."""
    name = r"[A-Za-z0-9_.<>-]+"
    owners = set(re.findall(rf"github\.com/({name})/{name}", doc))
    owners |= set(re.findall(rf"\brepos/({name})/{name}", doc))
    for listed in re.findall(r"'\[([^\]]*)\]'", doc):
        owners |= set(re.findall(rf"\"({name})/{name}\"", listed))
    owners |= set(re.findall(rf"^\s*-\s+({name})/{name}\s*$", doc, re.M))
    owners |= set(re.findall(rf"^\s+({name})/{name}:\s*$", doc, re.M))
    return owners


def test_the_worker_contract_says_a_test_of_absent_real_data_never_writes_it():
    contract = text("skills/worker-contract/SKILL.md")
    section = contract.split("## Standing limits", 1)[1].split("\n## ", 1)[0]
    items = [line for line in section.splitlines() if line.startswith("- ")]
    rule = [line for line in items if "real data" in line and "absent" in line and "acme/" in line]
    assert len(rule) == 1, items
