"""Acceptance tests for Guardas v31 4/11 (handoff side): the handoff counts ACCEPTANCE by the v2 section.

Written by the Architect before the code. The implementer must not change this file. The piece is
`handoff_acceptance_v2` of the `v31` setting: off = today, shadow = one shadow line per refusal that would have
happened (and the v1/v2 count difference) without refusing, on = refuse.
Shadow codes written by the handoff: `acceptance-diverge` (proofs differ from the v2 count), `acceptance-ilegivel`
(two ACCEPTANCE headers) and `contagem-v1-v2` (the v1 count of `gates.criteria` differs from the v2 count).
"""

import ast
import json
import sys
from pathlib import Path

import pytest

from conftest import ROOT
from conveyor import gates

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates import PR, Repo, proof, runner, show_of, worker, request_review  # noqa: E402,F401

PIECE = "handoff_acceptance_v2"
HEAD = "a" * 40


def v31(mode):
    return {PIECE: mode}


def brief(lines, tests="abc1234", extra_before=""):
    return (f"GOAL: g\nSCOPE: s\nOUT OF SCOPE: o\n{extra_before}ACCEPTANCE:\n" + "\n".join(lines) +
            f"\nFAKES: none\nTESTS: {tests}\nVERIFY: v\n")


PLAIN2 = ["- first (proof: a)", "- second (proof: b)"]
# v1 stops at `- CSV: x` (it reads it as a field); v2 counts it: v1 = 1, v2 = 3.
CSV3 = ["- first (proof: a)", "- CSV: x", "- third (proof: c)"]
INDENTED2 = ["- first (proof: a)", "    - nested (proof: b)"]
TWO_HEADERS = "GOAL: g\nACCEPTANCE:\n- a\nACCEPTANCE:\n- b\nFAKES: none\nTESTS: abc1234\nVERIFY: v\n"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "work").mkdir()
    return Repo(tmp_path / "work")


def proofs(count):
    return [proof(f"criterion {i}", f"cmd {i}", "ok", 0) for i in range(count)]


def call(repo, body, count, mode=None, root=None, head=None):
    repo.count = getattr(repo, "count", 0) + 1
    head = head or repo.commit(f"src/x{repo.count}.py", "x = 1\n")
    body = body.replace("abc1234", repo.tests)
    args = {"summary": "s", "metadata": {"head_sha": head, "pr": PR, "acceptance": proofs(count), "not_verified": []}}
    kwargs = {} if mode is None else {"v31": v31(mode), "root": root}
    return gates.handoff_refusal(args, show=lambda: show_of(body, repo.path), git=runner, **kwargs), head


def shadow_lines(root):
    path = Path(root) / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# 1. item indentado e `- CSV:` contam e exigem prova; dois cabeçalhos = recusa; prova a mais = recusa (on) -----

def test_on_a_csv_line_counts_as_a_criterion_and_needs_its_proof(repo, tmp_path):
    message, _ = call(repo, brief(CSV3), 1, "on", tmp_path)
    assert message.startswith("conveyor:") and "ACCEPTANCE" in message and "3" in message


def test_on_a_csv_line_with_its_proof_passes(repo, tmp_path):
    assert call(repo, brief(CSV3), 3, "on", tmp_path)[0] == ""


def test_on_an_indented_item_counts_as_a_criterion_and_needs_its_proof(repo, tmp_path):
    assert "ACCEPTANCE" in call(repo, brief(INDENTED2), 1, "on", tmp_path)[0]
    assert call(repo, brief(INDENTED2), 2, "on", tmp_path)[0] == ""


def test_on_two_acceptance_headers_are_refused(repo, tmp_path):
    message, _ = call(repo, TWO_HEADERS, 2, "on", tmp_path)
    assert message.startswith("conveyor:") and "ACCEPTANCE" in message


def test_on_more_proofs_than_criteria_is_refused_and_equal_passes(repo, tmp_path):
    message, _ = call(repo, brief(PLAIN2), 3, "on", tmp_path)
    assert message.startswith("conveyor:") and "ACCEPTANCE" in message and "3" in message and "2" in message
    assert call(repo, brief(PLAIN2), 2, "on", tmp_path)[0] == ""


def test_on_fewer_proofs_than_criteria_is_still_refused(repo, tmp_path):
    assert "ACCEPTANCE" in call(repo, brief(PLAIN2), 1, "on", tmp_path)[0]


def test_on_writes_nothing_to_the_shadow(repo, tmp_path):
    call(repo, brief(CSV3), 1, "on", tmp_path)
    assert shadow_lines(tmp_path) == []


# 5. off = today -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", [None, "off"])
def test_off_or_no_setting_keeps_todays_behaviour_and_writes_nothing(repo, tmp_path, mode):
    assert call(repo, brief(CSV3), 1, mode, tmp_path)[0] == ""          # v1 counts 1 and one proof is enough
    assert call(repo, brief(PLAIN2), 3, mode, tmp_path)[0] == ""        # more proofs than criteria pass today
    assert call(repo, TWO_HEADERS, 2, mode, tmp_path)[0] == ""
    assert shadow_lines(tmp_path) == []


# 5. shadow: lines, no refusal ----------------------------------------------------------------------------------

def test_shadow_does_not_refuse_and_writes_one_line_per_would_be_refusal(repo, tmp_path):
    message, head = call(repo, brief(CSV3), 1, "shadow", tmp_path)
    assert message == ""
    lines = shadow_lines(tmp_path)
    assert sorted(line["codigo"] for line in lines) == ["acceptance-diverge", "contagem-v1-v2"]
    for line in lines:
        assert line == {"peca": PIECE, "card": "t_1", "codigo": line["codigo"], "sha": head}


def test_shadow_writes_a_line_for_a_proof_too_many(repo, tmp_path):
    assert call(repo, brief(PLAIN2), 3, "shadow", tmp_path)[0] == ""
    assert [line["codigo"] for line in shadow_lines(tmp_path)] == ["acceptance-diverge"]


def test_shadow_writes_a_line_for_two_headers_and_does_not_refuse(repo, tmp_path):
    assert call(repo, TWO_HEADERS, 2, "shadow", tmp_path)[0] == ""
    assert [line["codigo"] for line in shadow_lines(tmp_path)] == ["acceptance-ilegivel"]


def test_shadow_writes_nothing_when_v1_and_v2_agree_with_the_proofs(repo, tmp_path):
    assert call(repo, brief(PLAIN2), 2, "shadow", tmp_path)[0] == ""
    assert shadow_lines(tmp_path) == []


def test_shadow_keeps_refusing_what_today_refuses(repo, tmp_path):
    message, _ = call(repo, brief(PLAIN2), 1, "shadow", tmp_path)
    assert "ACCEPTANCE" in message and "proves 1" in message


def test_shadow_without_a_root_does_not_fail(repo):
    assert call(repo, brief(CSV3), 1, "shadow", None)[0] == ""


# the shadow never carries the card text -------------------------------------------------------------------------

def test_the_shadow_lines_hold_no_criterion_text(repo, tmp_path):
    call(repo, brief(CSV3), 1, "shadow", tmp_path)
    raw = (Path(tmp_path) / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl").read_text(encoding="utf-8")
    assert "first" not in raw and "CSV" not in raw


# 6. the import of acceptance.py: pure functions only -------------------------------------------------------------

def _imports(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(("." * node.level) + (node.module or ""))
            found.update(alias.name for alias in node.names)
    return found


def test_gates_imports_the_verifier_acceptance_module_and_does_not_copy_it():
    assert any("acceptance" in name for name in _imports(ROOT / "gates.py"))
    source = (ROOT / "gates.py").read_text(encoding="utf-8")
    assert "def secao_acceptance" not in source and "def itens_da_secao" not in source


def test_the_verifier_module_stays_free_of_processes_and_the_system():
    assert _imports(ROOT / "verificador" / "acceptance.py") <= {"__future__", "annotations", "hashlib", "re", "typing",
                                                                 "List"}


# the hook passes the config of the piece to the gate ------------------------------------------------------------

def test_the_hook_refuses_with_the_piece_on_and_lets_it_through_with_it_off(worker, repo):
    head = repo.commit("src/greet.py", "print('Hello')\n")
    body = brief(CSV3, tests=repo.tests)
    ctx = worker(body, v31=v31("on"))
    args = {"summary": "s", "metadata": {"head_sha": head, "pr": PR, "acceptance": proofs(1), "not_verified": []}}
    directive = ctx.hooks["pre_tool_call"](tool_name="kanban_request_review", args=args)
    assert directive["action"] == "block" and "ACCEPTANCE" in directive["message"]
    off = worker(body, v31=v31("off"))
    assert request_review(off, head, acceptance=proofs(1))["action"] == "modify"


def test_the_hook_in_shadow_writes_the_line_under_the_hermes_home(worker, repo, home):
    head = repo.commit("src/greet.py", "print('Hello')\n")
    ctx = worker(brief(CSV3, tests=repo.tests), v31=v31("shadow"))
    args = {"summary": "s", "metadata": {"head_sha": head, "pr": PR, "acceptance": proofs(1), "not_verified": []}}
    directive = ctx.hooks["pre_tool_call"](tool_name="kanban_request_review", args=args)
    assert directive["action"] == "modify"
    assert sorted(line["codigo"] for line in shadow_lines(home.root)) == ["acceptance-diverge", "contagem-v1-v2"]

