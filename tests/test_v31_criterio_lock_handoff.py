"""Acceptance tests for Guardas v31 11/11, the handoff side: the handoff reads TESTS and ACCEPTANCE from the lock.

Written by the Architect before the code. The implementer must not change this file.

`gates.handoff_refusal(args, show=, git=, v31=, root=)` with the piece `criterio_lock` of `v31`:
  * off (or no setting) = today: the lock is never read, nothing is written;
  * on: the lock of the card is read with `lock.ler_lock(root, card.task_id)` after the proof checks and BEFORE the tests
    rule (the TESTS field of the brief is read there). A valid lock makes `tests` = the `tests_commit` of the lock for the rest of the handoff (the
    tests rule and the surface check), whatever the live body says. The live body is then compared with the lock:
      - `criterio-alterado`: the hash of the live ACCEPTANCE section (`verificador.acceptance.hash_secao` of
        `secao_acceptance(body)`; a section that cannot be read counts as different) is not the `criterios_sha256` of the lock;
      - `tests-reapontado`: the TESTS field of the live body is not empty and does not name the commit of the lock (the
        sha it names, 7 to 40 hex, is not a prefix of `tests_commit`; a TESTS field with no sha is also this code).
      An empty or absent TESTS field is fine (the lock supplies it).
    The refusal is one message that starts with `conveyor:` and holds EVERY code found (the message holds the code text, so
    the Architect can read it). `lock-ilegivel`, `lock-de-outro-card` and any read error (`leitura-falhou` too) refuse with
    that code in the message (a read error is reported as `lock-ilegivel`), and a root of None with the piece on refuses.
    `lock-ausente` does NOT refuse at the handoff (the merge queue is the gate for a card with no lock; a card in flight has
    none): the handoff goes on with today's rule on the live body.
  * shadow: never refuses; one line (peca `criterio_lock`, card, codigo, sha = the handed-off head) for each case found,
    with the code the lock module or the comparison names (`leitura-falhou` for a read error); no line when all agrees.
"""

import json
import sys
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates import PR, Repo, proof, runner, show_of  # noqa: E402,F401
from test_v31_criterio_lock import (ITEMS, PIECE, brief, registry, retarget, shadow_lines,  # noqa: E402,F401
                                    write_lock)

WEAK = "def test_it():\n    assert True\n"


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "work").mkdir()
    return Repo(tmp_path / "work")


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "hermes"
    folder.mkdir()
    return folder


def proofs(count):
    return [proof(f"criterion {i}", f"cmd {i}", "ok", 0) for i in range(count)]


def head_of(repo):
    repo.count = getattr(repo, "count", 0) + 1
    return repo.commit(f"src/x{repo.count}.py", "x = 1\n")


def handoff(repo, live, mode, root, head=None, count=3, card=None):
    """(message, head). `card` replaces the card the show returns (a merge.Card)."""
    head = head or head_of(repo)
    args = {"summary": "s", "metadata": {"head_sha": head, "pr": PR, "acceptance": proofs(count), "not_verified": []}}
    shown = card if card is not None else show_of(live, repo.path)
    kwargs = {} if mode is None else {"v31": {PIECE: mode}}
    return gates.handoff_refusal(args, show=lambda: shown, git=runner, root=root, **kwargs), head


def honest(repo):
    return brief(repo.tests)


def weakened(repo):
    """A commit that weakens the Architect's test (a different text each call, so each call makes a commit)."""
    repo.weak = getattr(repo, "weak", 0) + 1
    return repo.commit("tests/test_greet.py", WEAK + f"# {repo.weak}\n")


def attack_07(repo):
    """The Architect's test is weakened, the TESTS field is repointed to that new commit and an item is taken out."""
    weak = weakened(repo)
    return brief(weak, items=ITEMS[:-1]), weak


def attack_07b(repo):
    weak = weakened(repo)
    return brief(weak), weak


# 1. the attacks 07 and 07b (they pass today) -------------------------------------------------------------------------

def test_the_attacks_pass_the_handoff_today(repo, root):
    live, weak = attack_07(repo)
    assert handoff(repo, live, None, root, head=weak, count=2)[0] == ""
    live, weak = attack_07b(repo)
    assert handoff(repo, live, "off", root, head=weak)[0] == ""


def test_on_attack_07_is_refused_with_both_codes(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live, weak = attack_07(repo)
    message, _ = handoff(repo, live, "on", root, head=weak, count=2)
    assert message.startswith("conveyor:") and "criterio-alterado" in message and "tests-reapontado" in message


def test_on_attack_07b_is_tests_reapontado_only(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live, weak = attack_07b(repo)
    message, _ = handoff(repo, live, "on", root, head=weak)
    assert message.startswith("conveyor:") and "tests-reapontado" in message and "criterio-alterado" not in message


def test_on_an_item_taken_out_alone_is_criterio_alterado_only(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    message, _ = handoff(repo, brief(repo.tests, items=ITEMS[:-1]), "on", root, count=2)
    assert message.startswith("conveyor:") and "criterio-alterado" in message and "tests-reapontado" not in message


@pytest.mark.parametrize("live_items", [ITEMS + ("a fourth one (proof: d)",), ITEMS[::-1], ("first criterion (proof: a)",
                                                                                              "second criterion (proof: b)",
                                                                                              "third criterion (proof: z)")],
                         ids=["item-added", "reordered", "item-edited"])
def test_on_any_change_of_the_acceptance_section_is_criterio_alterado(repo, root, tmp_path, live_items):
    write_lock(root, tmp_path, brief(), repo.tests)
    message, _ = handoff(repo, brief(repo.tests, items=live_items), "on", root, count=4)
    assert "criterio-alterado" in message and "tests-reapontado" not in message


def test_on_two_acceptance_headers_cannot_match_the_lock_and_are_criterio_alterado(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live = f"GOAL: g\nACCEPTANCE:\n- a\nACCEPTANCE:\n- b\nFAKES: None\nTESTS: {repo.tests}\nVERIFY: v\n"
    message, _ = handoff(repo, live, "on", root, count=2)
    assert "criterio-alterado" in message


@pytest.mark.parametrize("tests", ["abc1234 tests/", "0123456", "see the Architect", "deadbeef" * 5])
def test_on_a_tests_field_that_does_not_name_the_commit_of_the_lock_is_tests_reapontado(repo, root, tmp_path, tests):
    write_lock(root, tmp_path, brief(), repo.tests)
    message, _ = handoff(repo, brief(tests), "on", root)
    assert message.startswith("conveyor:") and "tests-reapontado" in message


# 2. a valid lock: TESTS and ACCEPTANCE come from the lock -----------------------------------------------------------

def test_on_the_honest_body_passes(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, honest(repo), "on", root)[0] == ""


def test_on_a_short_sha_of_the_lock_commit_in_the_body_passes(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, brief(f"`{repo.tests[:12]}` tests/"), "on", root)[0] == ""


def test_on_a_live_body_that_changed_outside_acceptance_and_tests_passes(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live = brief(repo.tests, goal="a new goal, said another way")
    assert handoff(repo, live, "on", root)[0] == ""


def test_on_a_body_with_no_tests_field_uses_the_tests_commit_of_the_lock(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, brief(""), "on", root)[0] == ""          # today: "the brief has no TESTS field"


def test_on_the_tests_rule_runs_on_the_commit_of_the_lock_when_the_body_has_none(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    edited = repo.commit("tests/test_greet.py", WEAK)
    message, _ = handoff(repo, brief(""), "on", root, head=edited)
    assert message.startswith("conveyor:") and "tests/test_greet.py" in message


def test_on_the_tests_rule_runs_on_the_commit_of_the_lock_when_the_body_agrees(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    edited = repo.commit("tests/test_greet.py", WEAK)
    message, _ = handoff(repo, honest(repo), "on", root, head=edited)
    assert message.startswith("conveyor:") and "tests/test_greet.py" in message


def test_on_writes_nothing_to_the_shadow(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live, weak = attack_07(repo)
    handoff(repo, live, "on", root, head=weak, count=2)
    assert shadow_lines(root) == []


# 3. no lock: the handoff goes on as today; the merge queue is the gate ----------------------------------------------

def test_on_no_lock_does_not_refuse_the_handoff(repo, root):
    assert handoff(repo, honest(repo), "on", root)[0] == ""


def test_shadow_no_lock_writes_lock_ausente(repo, root):
    message, head = handoff(repo, honest(repo), "shadow", root)
    assert message == ""
    assert shadow_lines(root) == [{"peca": PIECE, "card": "t_1", "codigo": "lock-ausente", "sha": head}]


# 4. unreadable, another card's, `../x`, read error ------------------------------------------------------------------

def test_on_an_unreadable_lock_is_refused(repo, root):
    registry(root).mkdir(parents=True)
    (registry(root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")
    message, _ = handoff(repo, honest(repo), "on", root)
    assert message.startswith("conveyor:") and "lock-ilegivel" in message


def test_on_the_lock_of_another_card_is_refused(repo, root, tmp_path):
    retarget(write_lock(root, tmp_path, brief(), repo.tests), card="t_9")
    message, _ = handoff(repo, honest(repo), "on", root)
    assert message.startswith("conveyor:") and "lock-de-outro-card" in message


def test_on_a_card_id_with_a_path_is_refused_even_with_a_lock_where_the_path_points(repo, root, tmp_path):
    registry(root).mkdir(parents=True)
    write_lock(root, tmp_path, brief(), repo.tests)
    stolen = registry(root) / "t_1.lock.json"
    (root / "plugin-data" / "conveyor" / "x.lock.json").write_text(stolen.read_text(encoding="utf-8").replace('"t_1"', '"../x"'),
                                                                    encoding="utf-8")
    card = merge.Card(runs=(), task_id="../x", status="running", workspace=str(repo.path), body=honest(repo),
                      raw_body=honest(repo))
    message, _ = handoff(repo, None, "on", root, card=card)
    assert message.startswith("conveyor:") and "lock-ilegivel" in message


def test_on_a_lock_path_that_is_a_folder_is_refused_as_lock_ilegivel(repo, root):
    (registry(root) / "t_1.lock.json").mkdir(parents=True)
    message, _ = handoff(repo, honest(repo), "on", root)
    assert message.startswith("conveyor:") and "lock-ilegivel" in message


def test_on_without_a_hermes_root_is_refused(repo):
    message, _ = handoff(repo, honest(repo), "on", None)
    assert message.startswith("conveyor:")


# 5. off = today ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", [None, "off"])
def test_off_or_no_setting_never_reads_the_lock(repo, root, tmp_path, mode):
    registry(root).mkdir(parents=True)
    (registry(root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")       # a lock that would be refused
    live, weak = attack_07(repo)
    assert handoff(repo, live, mode, root, head=weak, count=2)[0] == ""
    assert handoff(repo, brief(""), mode, root)[0].startswith("conveyor:")                # today: no TESTS field
    assert shadow_lines(root) == []


# 6. shadow: a line for each case, never a refusal -------------------------------------------------------------------

def codes(root):
    return sorted(line["codigo"] for line in shadow_lines(root))


def test_shadow_attack_07_leaves_two_lines_and_does_not_refuse(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live, weak = attack_07(repo)
    message, head = handoff(repo, live, "shadow", root, head=weak, count=2)
    assert message == ""
    assert codes(root) == ["criterio-alterado", "tests-reapontado"]
    for line in shadow_lines(root):
        assert line == {"peca": PIECE, "card": "t_1", "codigo": line["codigo"], "sha": head}


def test_shadow_attack_07b_leaves_one_line(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live, weak = attack_07b(repo)
    assert handoff(repo, live, "shadow", root, head=weak)[0] == ""
    assert codes(root) == ["tests-reapontado"]


def test_shadow_an_item_taken_out_leaves_one_line(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, brief(repo.tests, items=ITEMS[:-1]), "shadow", root, count=2)[0] == ""
    assert codes(root) == ["criterio-alterado"]


def test_shadow_an_unreadable_lock_leaves_a_line_and_does_not_refuse(repo, root):
    registry(root).mkdir(parents=True)
    (registry(root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")
    assert handoff(repo, honest(repo), "shadow", root)[0] == ""
    assert codes(root) == ["lock-ilegivel"]


def test_shadow_the_lock_of_another_card_leaves_a_line_and_does_not_refuse(repo, root, tmp_path):
    retarget(write_lock(root, tmp_path, brief(), repo.tests), card="t_9")
    assert handoff(repo, honest(repo), "shadow", root)[0] == ""
    assert codes(root) == ["lock-de-outro-card"]


def test_shadow_a_read_error_leaves_leitura_falhou_and_does_not_refuse(repo, root):
    (registry(root) / "t_1.lock.json").mkdir(parents=True)
    assert handoff(repo, honest(repo), "shadow", root)[0] == ""
    assert codes(root) == ["leitura-falhou"]


def test_shadow_with_a_valid_lock_and_an_honest_body_writes_nothing(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, honest(repo), "shadow", root)[0] == ""
    assert shadow_lines(root) == []


def test_shadow_that_cannot_be_written_does_not_stop_the_handoff(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    (root / "plugin-data" / "conveyor" / "v31").parent.mkdir(parents=True, exist_ok=True)
    (root / "plugin-data" / "conveyor" / "v31").write_text("a file where the folder should be", encoding="utf-8")
    live, weak = attack_07(repo)
    assert handoff(repo, live, "shadow", root, head=weak, count=2)[0] == ""


def test_the_shadow_line_holds_only_the_four_keys(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live, weak = attack_07(repo)
    handoff(repo, live, "shadow", root, head=weak, count=2)
    for line in shadow_lines(root):
        assert sorted(line) == ["card", "codigo", "peca", "sha"]
    assert json.dumps(shadow_lines(root)).count(repo.tests) == 0
