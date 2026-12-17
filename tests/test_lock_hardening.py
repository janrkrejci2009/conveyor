"""`lock.ler_lock` beyond the acceptance tests of Guardas v31 11/11: the paths and shapes a hostile registry can take.

Every case is a `LockError` (never a hang, never another exception), and none reads a lock it should not.
"""

import json
import os
from pathlib import Path

import pytest

from conveyor import lock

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


def locked_for(body, tests_commit="a" * 40):
    return dict(GOOD, tests_commit=tests_commit, criterios_sha256=lock.acceptance_hash(body))


@pytest.mark.parametrize("body", [None, 5, b"ACCEPTANCE:\n- one"], ids=["none", "int", "bytes"])
def test_a_body_that_is_not_text_is_criterio_alterado(body):
    assert lock.comparar(locked_for(BODY), body, "") == ["criterio-alterado"]


def test_a_body_with_no_acceptance_section_is_criterio_alterado():
    assert lock.comparar(locked_for(BODY), "GOAL: g\n", "") == ["criterio-alterado"]


@pytest.mark.parametrize("tests", ["", "   ", None])
def test_an_empty_or_absent_tests_field_is_accepted(tests):
    assert lock.comparar(locked_for(BODY), BODY, tests) == []


@pytest.mark.parametrize("tests", ["A" * 40, "`" + "a" * 7 + "`", "a" * 40 + " tests/"])
def test_a_tests_field_that_names_the_lock_commit_is_accepted(tests):
    assert lock.comparar(locked_for(BODY), BODY, tests) == []


@pytest.mark.parametrize("tests", ["a" * 6, "b" * 40, "aaaaaab", "x"])
def test_a_tests_field_that_does_not_name_the_lock_commit_is_tests_reapontado(tests):
    assert lock.comparar(locked_for(BODY), BODY, tests) == ["tests-reapontado"]


def test_both_codes_come_in_order():
    assert lock.comparar(locked_for(BODY), "GOAL: g\n", "b" * 40) == ["criterio-alterado", "tests-reapontado"]
