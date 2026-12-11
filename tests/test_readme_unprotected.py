"""Acceptance tests for "Portão sem proteção 2/2: documentar o merge de repo listado sem proteção".

Owned by the Architect; the developer must not change this file. Text checks only: the docs name the
setting, the three paths, the ci_policy record and its limit, and the exception never reads `rules`.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def text(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_the_setting_is_named_in_the_readme_the_merge_doc_and_the_changelog():
    for name in ("README.md", "docs/merge.md", "CHANGELOG.md"):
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
    assert "luna-cloud" not in doc and "Nov-Commerce" not in doc
