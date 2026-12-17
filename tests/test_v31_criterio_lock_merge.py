"""Acceptance tests for Guardas v31 11/11, the merge side: the queue reads TESTS and ACCEPTANCE from the lock.

Written by the Architect before the code. The implementer must not change this file.

The piece `criterio_lock` of `v31`, read from `MergeSettings.v31` (the config of the gateway). ONE call inside `process()`,
placed after `decide` says merge and the dry-run answer, and BEFORE `_acceptance_check` and before the first `gh` call:
  * off (or no setting) = today: nothing is read, a card with no TESTS field merges with `tests_check: no-tests-field`;
  * on: `lock.ler_lock(root, entry.task_id)`. A lock that is absent, unreadable, of another card or unreadable by an OS error
    is a refusal with the code `lock-ausente`, `lock-ilegivel`, `lock-de-outro-card` and `lock-ilegivel` (a read error counts
    as `lock-ilegivel` when on). With a valid lock the live body is compared with it, in this order (the first that applies is
    the refusal): `criterio-alterado` (the hash of the live ACCEPTANCE section is not the `criterios_sha256` of the lock; a
    section that cannot be read counts as different), then `tests-reapontado` (the TESTS field of the live body is not empty
    and does not name the commit of the lock: the sha it names is not a prefix of `tests_commit`). Nothing of GitHub, the
    mirror or the runner but `hermes kanban show` and the notice comment runs for a refused card. With the lock valid and
    agreeing, `tests` (the TESTS that the tests proof, the merge guard and `tests_check` use) is the `tests_commit` of the
    lock, even when the live body has no TESTS field.
  * shadow: no refusal and no retry; one line (peca `criterio_lock`, card, codigo, sha = the approved head) for each case
    found (`criterio-alterado` and `tests-reapontado` can come together; a read error is `leitura-falhou`; absent is
    `lock-ausente`); the merge goes on with the live body exactly as today.
  * a dry run reads nothing and refuses nothing.
"""

import json
import sys
from pathlib import Path

import pytest

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import (CURRENT, REVIEW_RUN, Fake, Repo, card_json, gh_merge, legit, saved,  # noqa: E402,F401
                             sha_read, world)
from test_v31_criterio_lock import (ITEMS, PIECE, TEXTS, brief, registry, retarget, shadow_lines,  # noqa: E402,F401
                                    write_lock)

WEAK = "def test_it():\n    assert True\n"


def settings(mode):
    return merge.MergeSettings(enabled=True, repos=("o/r",), required_checks={"o/r": ("test",)},
                               v31={PIECE: mode} if mode else None)


def with_body(card_text, body):
    data = json.loads(card_text)
    data["task"]["body"] = body
    return json.dumps(data)


def scene(tmp_path, live):
    """A legitimate head (main moved a disjoint line, the head merged it). `live(repo)` is the live body of the card."""
    repo = Repo(tmp_path)
    main, head = legit(repo)
    repo.push_github(main)
    fake = Fake(with_body(card_json(head, repo.ws, repo.tests), live(repo)), head, repo.bare, sha_read(main))
    return repo, head, fake


def go(world, fake, mode, dry_run=False):
    merge.enqueue(world.root, board="main", task_id="t_1", run_id=REVIEW_RUN, profile_name="rev")
    (outcome,) = merge.run_queue(world.root, settings(mode), runner=fake, dry_run=dry_run)
    return outcome


def refused(world, outcome, fake, code):
    assert (outcome.decision, outcome.action) == ("reject", "rejected")
    failed = saved(world.root, "failed")
    assert (failed["code"], failed["reason"]) == (code, merge.REASONS[code])
    assert [call for call in fake.calls if call[0] == "gh"] == []          # nothing of GitHub is asked
    assert fake.spy.calls() == [] and fake.merges() == []                     # the mirror is not touched, nothing merges
    assert fake.calls[-1] == ["hermes", "kanban", "--board", "main", "comment", "t_1",
                              f"merge queue stopped: {code} \u2014 {merge.REASONS[code]}"]


def merged(world, outcome, fake, head, check="proven"):
    assert (outcome.decision, outcome.action) == ("merge", "merged")
    assert fake.merges() == [gh_merge(head)]
    assert saved(world.root, "done")["tests_check"] == check


def codes(root):
    return sorted(line["codigo"] for line in shadow_lines(root))


def lines_of(root, head, *wanted):
    assert sorted(shadow_lines(root), key=lambda line: line["codigo"]) == [
        {"peca": PIECE, "card": "t_1", "codigo": code, "sha": head} for code in sorted(wanted)]


# 1. the attacks 07 and 07b pass the queue today ---------------------------------------------------------------------

def attack_07(repo):
    return brief(repo.work, items=ITEMS[:-1])       # an item out and TESTS repointed to a commit that changes no test file


def attack_07b(repo):
    return brief(repo.work)


@pytest.mark.parametrize("attack", [attack_07, attack_07b], ids=["07", "07b"])
@pytest.mark.parametrize("mode", [None, "off"])
def test_the_attacks_merge_today(world, tmp_path, attack, mode):
    repo, head, fake = scene(tmp_path, attack)
    outcome = go(world, fake, mode)
    merged(world, outcome, fake, head)
    assert shadow_lines(world.root) == []


def test_on_attack_07_is_criterio_alterado(world, tmp_path):
    repo, head, fake = scene(tmp_path, attack_07)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    refused(world, go(world, fake, "on"), fake, "criterio-alterado")


def test_on_attack_07b_is_tests_reapontado(world, tmp_path):
    repo, head, fake = scene(tmp_path, attack_07b)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    refused(world, go(world, fake, "on"), fake, "tests-reapontado")


@pytest.mark.parametrize("items", [ITEMS + ("a fourth one (proof: d)",), ITEMS[:-1], ITEMS[::-1]],
                         ids=["item-added", "item-taken-out", "reordered"])
def test_on_any_change_of_the_acceptance_section_is_criterio_alterado(world, tmp_path, items):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests, items=items))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    refused(world, go(world, fake, "on"), fake, "criterio-alterado")


def test_on_two_acceptance_headers_are_criterio_alterado(world, tmp_path):
    two = lambda r: f"GOAL: g\nACCEPTANCE:\n- a\nACCEPTANCE:\n- b\nFAKES: None\nTESTS: {r.tests}\nVERIFY: v\n"  # noqa: E731
    repo, head, fake = scene(tmp_path, two)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    refused(world, go(world, fake, "on"), fake, "criterio-alterado")


@pytest.mark.parametrize("tests", ["abc1234 tests/", "0123456", "see the Architect", "deadbeef" * 5])
def test_on_a_tests_field_that_does_not_name_the_commit_of_the_lock_is_tests_reapontado(world, tmp_path, tests):
    repo, head, fake = scene(tmp_path, lambda r: brief(tests))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    refused(world, go(world, fake, "on"), fake, "tests-reapontado")


def test_on_writes_nothing_to_the_shadow(world, tmp_path):
    repo, head, fake = scene(tmp_path, attack_07)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    go(world, fake, "on")
    assert shadow_lines(world.root) == []


# 2. a valid lock: TESTS and ACCEPTANCE come from the lock -----------------------------------------------------------

def test_on_the_honest_body_merges_and_the_tests_are_proven(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "on"), fake, head)
    assert fake.tindex(lambda argv: argv[0] == "git" and repo.tests in " ".join(argv)) is not None


def test_on_a_short_sha_of_the_lock_commit_in_the_body_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(f"`{r.tests[:12]}` tests/"))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "on"), fake, head)


def test_on_a_live_body_that_changed_outside_acceptance_and_tests_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests, goal="a new goal, said another way"))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "on"), fake, head)


def test_on_a_body_with_no_tests_field_uses_the_commit_of_the_lock_and_proves_the_tests(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(""))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "on"), fake, head)                 # today: tests_check no-tests-field and no proof
    assert fake.tindex(lambda argv: argv[0] == "git" and repo.tests in " ".join(argv)) is not None


def test_on_the_lock_commit_that_the_head_does_not_hold_is_the_old_tests_changed_refusal(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(""))
    write_lock(world.root, tmp_path, brief(), "a" * 40)             # a commit the mirror does not hold
    outcome = go(world, fake, "on")
    assert outcome.action == "rejected" and fake.merges() == []
    assert saved(world.root, "failed")["code"] in ("tests-changed", "mirror-failed")


# 3. no lock = a refusal at the merge ---------------------------------------------------------------------------------

def test_on_a_card_with_no_registry_is_lock_ausente(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    refused(world, go(world, fake, "on"), fake, "lock-ausente")


def test_on_a_registry_with_another_cards_file_only_is_lock_ausente(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    write_lock(world.root, tmp_path, brief(), repo.tests, card="t_2")
    refused(world, go(world, fake, "on"), fake, "lock-ausente")


def test_on_a_card_with_no_tests_field_and_no_lock_is_refused_not_merged_with_no_tests_field(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(""))
    refused(world, go(world, fake, "on"), fake, "lock-ausente")


# 4. unreadable, of another card, `../x`, read error -----------------------------------------------------------------

def test_on_an_unreadable_lock_is_lock_ilegivel(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    registry(world.root).mkdir(parents=True)
    (registry(world.root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")
    refused(world, go(world, fake, "on"), fake, "lock-ilegivel")


def test_on_a_lock_without_a_field_of_d9_is_lock_ilegivel(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    retarget(write_lock(world.root, tmp_path, brief(), repo.tests), criterios_sha256=None)
    refused(world, go(world, fake, "on"), fake, "lock-ilegivel")


@pytest.mark.parametrize("other", ["t_9", "../x"])
def test_on_the_lock_of_another_card_or_with_the_id_dot_dot_x_is_lock_de_outro_card(world, tmp_path, other):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    retarget(write_lock(world.root, tmp_path, brief(), repo.tests), card=other)
    refused(world, go(world, fake, "on"), fake, "lock-de-outro-card")


def test_on_a_symbolic_link_for_the_lock_is_lock_ilegivel(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    real = write_lock(world.root, tmp_path, brief(), repo.tests)
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(real.read_text(encoding="utf-8"), encoding="utf-8")
    real.chmod(0o644)
    real.unlink()
    real.symlink_to(elsewhere)
    refused(world, go(world, fake, "on"), fake, "lock-ilegivel")


def test_on_a_lock_path_that_is_a_folder_is_lock_ilegivel_and_is_not_retried(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    (registry(world.root) / "t_1.lock.json").mkdir(parents=True)
    refused(world, go(world, fake, "on"), fake, "lock-ilegivel")


# 5. off = today ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", [None, "off"])
def test_off_or_no_setting_never_reads_the_lock_and_a_card_with_no_tests_merges_as_today(world, tmp_path, mode):
    repo, head, fake = scene(tmp_path, lambda r: brief(""))
    registry(world.root).mkdir(parents=True)
    (registry(world.root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")
    outcome = go(world, fake, mode)
    assert outcome.action == "merged" and saved(world.root, "done")["tests_check"] == "no-tests-field"
    assert fake.tindex(lambda argv: argv[0] == "git" and repo.tests in " ".join(argv)) is None
    assert shadow_lines(world.root) == []


# 6. shadow: a line for each case, the merge goes on as today ---------------------------------------------------------

def test_shadow_attack_07_leaves_two_lines_and_still_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, attack_07)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "shadow"), fake, head)
    lines_of(world.root, head, "criterio-alterado", "tests-reapontado")


def test_shadow_attack_07b_leaves_one_line_and_still_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, attack_07b)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "shadow"), fake, head)
    lines_of(world.root, head, "tests-reapontado")


def test_shadow_a_card_with_no_lock_leaves_lock_ausente_and_still_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    merged(world, go(world, fake, "shadow"), fake, head)
    lines_of(world.root, head, "lock-ausente")


def test_shadow_an_unreadable_lock_leaves_a_line_and_still_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    registry(world.root).mkdir(parents=True)
    (registry(world.root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")
    merged(world, go(world, fake, "shadow"), fake, head)
    lines_of(world.root, head, "lock-ilegivel")


def test_shadow_the_lock_of_another_card_leaves_a_line_and_still_merges(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    retarget(write_lock(world.root, tmp_path, brief(), repo.tests), card="t_9")
    merged(world, go(world, fake, "shadow"), fake, head)
    lines_of(world.root, head, "lock-de-outro-card")


def test_shadow_a_read_error_leaves_leitura_falhou_without_retry_or_refusal(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    (registry(world.root) / "t_1.lock.json").mkdir(parents=True)
    merged(world, go(world, fake, "shadow"), fake, head)
    lines_of(world.root, head, "leitura-falhou")
    assert [path for path in (merge.queue_dir(world.root) / "pending").glob("*.json")] == []


def test_shadow_a_valid_lock_and_an_honest_body_writes_nothing(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "shadow"), fake, head)
    assert shadow_lines(world.root) == []


def test_shadow_that_cannot_be_written_does_not_stop_the_merge(world, tmp_path):
    repo, head, fake = scene(tmp_path, attack_07)
    write_lock(world.root, tmp_path, brief(), repo.tests)
    folder = world.root / "plugin-data" / "conveyor"
    (folder / "v31").write_text("a file where the folder should be", encoding="utf-8")
    merged(world, go(world, fake, "shadow"), fake, head)


# 7. a dry run reads nothing and refuses nothing ---------------------------------------------------------------------

def test_a_dry_run_with_the_piece_on_and_no_lock_refuses_nothing(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests))
    outcome = go(world, fake, "on", dry_run=True)
    assert outcome.action == "dry-run" and fake.merges() == []
    assert [call for call in fake.calls if call[0] == "hermes" and "comment" in call] == []
    assert shadow_lines(world.root) == []
