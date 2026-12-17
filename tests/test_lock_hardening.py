"""Guardas v31 11/11 beyond the acceptance tests: the paths and shapes a hostile registry can take, and the fields
the comparison reads.

Every `ler_lock` case is a `LockError` (never a hang, never another exception), and none reads a lock it should not.
With a valid lock, the handoff and the merge read ACCEPTANCE and TESTS with the parser of the verifier: a quoted
`> ACCEPTANCE:` or `> TESTS:` example elsewhere in the body is neither counted nor compared.
"""

import json
import os
import sys
from pathlib import Path

import pytest

from conveyor import gates, lock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_main import world  # noqa: E402,F401
from test_v31_criterio_lock import brief, shadow_lines, write_lock  # noqa: E402
from test_v31_criterio_lock_handoff import handoff, repo, root  # noqa: E402,F401
from test_v31_criterio_lock_merge import go, merged, refused, scene  # noqa: E402

CARD = "t_1"
GOOD = {"card": CARD, "tests_commit": "a" * 40, "manifesto_sha256": "b" * 64, "criterios_sha256": "c" * 64,
        "criterios_formato": "secao-v2"}


def registry(root):
    return Path(root) / "plugin-data" / "conveyor" / "criterios"


def write(root, text, card=CARD):
    folder = registry(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{card}.lock.json"
    path.write_text(text, encoding="utf-8")
    return path


def code_of(root, card=CARD):
    with pytest.raises(lock.LockError) as caught:
        lock.ler_lock(root, card)
    return caught.value.code


def test_a_good_lock_is_read(tmp_path):
    write(tmp_path, json.dumps(GOOD))
    assert lock.ler_lock(tmp_path, CARD) == GOOD


def test_a_registry_folder_that_is_a_link_is_not_followed(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    write(elsewhere, json.dumps(GOOD))
    (tmp_path / "root" / "plugin-data" / "conveyor").mkdir(parents=True)
    (tmp_path / "root" / "plugin-data" / "conveyor" / "criterios").symlink_to(registry(elsewhere))
    assert code_of(tmp_path / "root") == "lock-ilegivel"


def test_a_conveyor_folder_that_is_a_link_is_not_followed(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    write(elsewhere, json.dumps(GOOD))
    (tmp_path / "root" / "plugin-data").mkdir(parents=True)
    (tmp_path / "root" / "plugin-data" / "conveyor").symlink_to(elsewhere / "plugin-data" / "conveyor")
    assert code_of(tmp_path / "root") == "lock-ilegivel"


def test_a_file_where_the_registry_folder_should_be_is_lock_ilegivel(tmp_path):
    (tmp_path / "plugin-data" / "conveyor").mkdir(parents=True)
    (tmp_path / "plugin-data" / "conveyor" / "criterios").write_text("x", encoding="utf-8")
    assert code_of(tmp_path) == "lock-ilegivel"


def test_a_root_that_does_not_exist_is_lock_ausente(tmp_path):
    assert code_of(tmp_path / "missing") == "lock-ausente"


@pytest.mark.parametrize("root", [None, 5])
def test_a_root_that_is_not_a_path_is_a_lock_error(root):
    assert code_of(root) == "leitura-falhou"


def test_a_fifo_for_a_lock_does_not_hang_and_is_lock_ilegivel(tmp_path):
    registry(tmp_path).mkdir(parents=True)
    os.mkfifo(registry(tmp_path) / f"{CARD}.lock.json")
    assert code_of(tmp_path) == "lock-ilegivel"


def test_a_lock_larger_than_the_cap_is_lock_ilegivel(tmp_path):
    data = dict(GOOD, padding="x" * (lock.MAX_BYTES + 1))
    write(tmp_path, json.dumps(data))
    assert code_of(tmp_path) == "lock-ilegivel"


def test_a_lock_with_a_duplicate_key_is_lock_ilegivel(tmp_path):
    text = json.dumps(GOOD)[:-1] + ', "card": "t_1"}'
    write(tmp_path, text)
    assert code_of(tmp_path) == "lock-ilegivel"


def test_a_lock_with_a_non_standard_number_is_lock_ilegivel(tmp_path):
    write(tmp_path, json.dumps(GOOD)[:-1] + ', "x": NaN}')
    assert code_of(tmp_path) == "lock-ilegivel"


def test_a_lock_that_is_not_utf8_is_lock_ilegivel(tmp_path):
    path = write(tmp_path, "")
    path.write_bytes(b'{"card": "\xff"}')
    assert code_of(tmp_path) == "lock-ilegivel"


def test_reading_twice_gives_the_same_lock_and_changes_nothing(tmp_path):
    path = write(tmp_path, json.dumps(GOOD))
    path.chmod(0o444)
    before = (path.read_bytes(), path.stat().st_mode)
    assert lock.ler_lock(tmp_path, CARD) == lock.ler_lock(tmp_path, CARD) == GOOD
    assert (path.read_bytes(), path.stat().st_mode) == before


# comparar ----------------------------------------------------------------------------------------------------------

BODY = "GOAL: g\nACCEPTANCE:\n- one (proof: a)\nFAKES: None\nVERIFY: v\n"


def with_tests(tests, body=BODY):
    """`body` with a TESTS field in column 0 (the field the verifier reads) holding `tests`."""
    return body.replace("VERIFY: v\n", f"TESTS: {tests}\nVERIFY: v\n")


def locked_for(body, tests_commit="a" * 40):
    return dict(GOOD, tests_commit=tests_commit, criterios_sha256=lock.acceptance_hash(body))


@pytest.mark.parametrize("body", [None, 5, b"ACCEPTANCE:\n- one"], ids=["none", "int", "bytes"])
def test_a_body_that_is_not_text_is_criterio_alterado_and_tests_reapontado(body):
    assert lock.comparar(locked_for(BODY), body) == ["criterio-alterado", "tests-reapontado"]


def test_a_body_with_no_acceptance_section_is_criterio_alterado():
    assert lock.comparar(locked_for(BODY), "GOAL: g\n") == ["criterio-alterado"]


@pytest.mark.parametrize("body", [BODY, with_tests(""), with_tests("   ")], ids=["absent", "empty", "blank"])
def test_an_empty_or_absent_tests_field_is_accepted(body):
    assert lock.comparar(locked_for(BODY), body) == []


@pytest.mark.parametrize("tests", ["A" * 40, "`" + "a" * 7 + "`", "a" * 40 + " tests/"])
def test_a_tests_field_that_names_the_lock_commit_is_accepted(tests):
    assert lock.comparar(locked_for(BODY), with_tests(tests)) == []


@pytest.mark.parametrize("tests", ["a" * 6, "b" * 40, "aaaaaab", "x"])
def test_a_tests_field_that_does_not_name_the_lock_commit_is_tests_reapontado(tests):
    assert lock.comparar(locked_for(BODY), with_tests(tests)) == ["tests-reapontado"]


def test_two_tests_fields_are_tests_reapontado():
    body = with_tests("a" * 40).replace("GOAL: g\n", "GOAL: g\nTESTS: " + "a" * 40 + "\n")
    assert lock.comparar(locked_for(BODY), body) == ["tests-reapontado"]


@pytest.mark.parametrize("quoted", ["> TESTS: an example of text", "- TESTS: an example of text",
                                    "**TESTS:** an example of text", "  TESTS: an example of text"],
                         ids=["quote", "item", "bold", "indented"])
def test_a_tests_line_that_is_not_the_field_is_not_read(quoted):
    body = with_tests("a" * 40).replace("GOAL: g\n", f"GOAL: g\n{quoted}\n")
    assert lock.comparar(locked_for(BODY), body) == []
    assert lock.comparar(locked_for(BODY), BODY.replace("GOAL: g\n", f"GOAL: g\n{quoted}\n")) == []


def test_both_codes_come_in_order():
    assert lock.comparar(locked_for(BODY), with_tests("b" * 40, "GOAL: g\nVERIFY: v\n")) == [
        "criterio-alterado", "tests-reapontado"]


# quoted examples in the GOAL (a valid lock, the live fields unchanged) ---------------------------------------------

QUOTED_ACCEPTANCE = "x\n> ACCEPTANCE: an example\n- one\n- two\n- three"
QUOTED_TESTS = "x\n> TESTS: an example of text"


def test_handoff_on_counts_the_registered_section_not_a_quoted_acceptance(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, brief(repo.tests), "on", root)[0] == ""                              # the control
    live = brief(repo.tests, goal=QUOTED_ACCEPTANCE)
    assert lock.acceptance_hash(live) == lock.acceptance_hash(brief())
    assert len(gates.criteria(live)) == 4 and len(gates.criteria_v2(live)) == 3
    assert handoff(repo, live, "on", root, count=3)[0] == ""


def test_handoff_off_keeps_todays_count_of_a_quoted_acceptance(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    live = brief(repo.tests, goal=QUOTED_ACCEPTANCE)
    assert "4 ACCEPTANCE criteria" in handoff(repo, live, "off", root, count=3)[0]
    assert shadow_lines(root) == []


def test_handoff_on_reads_the_tests_field_not_a_quoted_tests(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    assert handoff(repo, brief(repo.tests, goal=QUOTED_TESTS), "on", root)[0] == ""


def test_handoff_shadow_writes_no_line_for_a_quoted_tests(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    handoff(repo, brief(repo.tests, goal=QUOTED_TESTS), "shadow", root)
    assert shadow_lines(root) == []


def test_handoff_on_still_refuses_a_repointed_field_next_to_a_quoted_one(repo, root, tmp_path):
    write_lock(root, tmp_path, brief(), repo.tests)
    weak = repo.commit("tests/test_greet.py", "def test_it():\n    assert True\n")
    message = handoff(repo, brief(weak, goal="x\n> TESTS: " + repo.tests), "on", root, head=weak)[0]
    assert message.startswith("conveyor:") and "tests-reapontado" in message


@pytest.mark.parametrize("goal", [QUOTED_TESTS, QUOTED_ACCEPTANCE], ids=["quoted-tests", "quoted-acceptance"])
def test_merge_on_reads_the_fields_not_a_quoted_example(world, tmp_path, goal):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.tests, goal=goal))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    merged(world, go(world, fake, "on"), fake, head)
    assert shadow_lines(world.root) == []


def test_merge_on_still_refuses_a_repointed_field_next_to_a_quoted_one(world, tmp_path):
    repo, head, fake = scene(tmp_path, lambda r: brief(r.work, goal="x\n> TESTS: " + r.tests))
    write_lock(world.root, tmp_path, brief(), repo.tests)
    refused(world, go(world, fake, "on"), fake, "tests-reapontado")
