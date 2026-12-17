"""Acceptance tests for Guardas v31 11/11 (the module `lock` and the fixed texts): read TESTS and ACCEPTANCE from the lock.

Written by the Architect before the code. The implementer must not change this file.

The piece is `criterio_lock` of the `v31` setting. The new module `conveyor/lock.py` has `ler_lock(raiz_hermes, card) -> dict`
and the error `LockError(Exception)` with the attribute `code`. The lock lives in the folder of the registry,
`<hermes root>/plugin-data/conveyor/criterios/<card>.lock.json` (the file name of the real `registrar` of the plan
"Critério v31" and of `tests/verificador/helper_lock.py`: `<card>.lock.json`, mode 0444).

`ler_lock` rules (every refusal is a `LockError`, never another exception; the text of the error is fixed and holds no path):
  * the card id must fully match `[A-Za-z0-9][A-Za-z0-9_.-]*` (`re.fullmatch`: a trailing newline is not accepted); any
    other value, a non-string included, is `lock-ilegivel`, decided BEFORE any file is touched (`../x` never opens a file);
  * no file (or no registry folder) = `lock-ausente`;
  * a file that is a symbolic link, that is not JSON, that is not an object, or that lacks or mistypes a field of D9 of the
    plan A (`card`, `tests_commit`, `manifesto_sha256`, `criterios_sha256`, `criterios_formato`) = `lock-ilegivel`;
    `tests_commit` is 40 lowercase hex, both `*_sha256` are 64 lowercase hex, `criterios_formato` is `secao-v2`;
  * a valid lock whose `card` field is another card's (a string that is not this card's id, `../x` included) =
    `lock-de-outro-card`;
  * an OS read error that is not "no such file" (the lock path is a folder, for one) = `leitura-falhou`.
The result is the lock as a dict, with every key it has (the D9 fields and the others).
"""

import importlib
import json
import re
import sys
import tempfile
from pathlib import Path

import pytest

from conveyor import merge

sys.path.insert(0, str(Path(__file__).resolve().parent / "verificador"))
import helper_lock as h  # noqa: E402


class _Lazy:
    """`conveyor.lock`, imported when a test first uses it (the module does not exist yet when the tests are written,
    and pytest must still be able to collect every file)."""

    def __getattr__(self, name):
        return getattr(importlib.import_module("conveyor.lock"), name)


lock = _Lazy()

PIECE = "criterio_lock"
CARD = "t_1"
ITEMS = ("first criterion (proof: a)", "second criterion (proof: b)", "third criterion (proof: c)")
D9 = ("card", "tests_commit", "manifesto_sha256", "criterios_sha256", "criterios_formato")
TEXTS = {
    "criterio-alterado": "O ACCEPTANCE do card não é o do critério registrado; um humano decide.",
    "tests-reapontado": "O campo TESTS do card não nomeia o commit do critério registrado; um humano decide.",
    "lock-ausente": "O card não tem critério registrado; registre o critério antes do merge.",
    "lock-ilegivel": "O critério registrado do card não pôde ser lido com segurança; um humano decide.",
    "lock-de-outro-card": "O critério registrado achado não é o deste card; um humano decide.",
}


def brief(tests="", items=ITEMS, goal="x"):
    """A brief; the live body of the tests. `tests` empty leaves the TESTS line out."""
    field = f"TESTS: {tests}\n" if tests else ""
    return (f"GOAL: {goal}\nSCOPE: s\nOUT OF SCOPE: o\nACCEPTANCE:\n" + "\n".join(f"- {item}" for item in items) +
            f"\nFAKES: None\n{field}VERIFY: v\n")


def registry(root):
    return Path(root) / "plugin-data" / "conveyor" / "criterios"


def write_lock(root, scratch, body, tests_commit, card=CARD):
    """The lock of `card` in the registry of `root`, written by `helper_lock.montar_lock` (the layout of plan A).

    The manifest of the lock is built from `body` (so `criterios_sha256` is the hash of its ACCEPTANCE section) in a small
    scratch repository; `tests_commit` is the sha the lock names as the Architect's tests commit.
    """
    mini = h.novo_repo(Path(tempfile.mkdtemp(dir=str(scratch))))
    h.escrever(mini, "tests/test_x.py", "def test_x():\n    pass\n")
    h.montar_manifesto(mini, card, body, ["tests/test_x.py"], ["tests/test_x.py::test_x"])
    tip = h.commit(mini, "tests and manifest")
    return h.montar_lock(registry(root), card, mini, tip, tests_commit=tests_commit)


def retarget(path, **fields):
    """Rewrite the fields of a lock file (a field set to None is removed). The file keeps being a valid JSON object."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    for key, value in fields.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    path.chmod(0o644)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path


def shadow_lines(root):
    path = Path(root) / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


SHA_T = "a" * 40


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "hermes"
    folder.mkdir()
    return folder


def refused(root, card=CARD):
    with pytest.raises(lock.LockError) as caught:
        lock.ler_lock(root, card)
    return caught.value


# 1. a valid lock is read as it is ----------------------------------------------------------------------------------

def test_a_valid_lock_is_read_as_a_dict_with_every_key(root, tmp_path):
    path = write_lock(root, tmp_path, brief(), SHA_T)
    assert path.name == "t_1.lock.json" and path.parent == registry(root)
    data = lock.ler_lock(root, CARD)
    assert data == json.loads(path.read_text(encoding="utf-8"))
    assert data["card"] == CARD and data["tests_commit"] == SHA_T and data["criterios_formato"] == "secao-v2"
    assert all(key in data for key in D9) and "relacoes" in data


def test_the_root_may_be_a_string(root, tmp_path):
    write_lock(root, tmp_path, brief(), SHA_T)
    assert lock.ler_lock(str(root), CARD)["card"] == CARD


def test_lock_error_is_an_exception_with_a_code():
    assert issubclass(lock.LockError, Exception)


# 2. absent ----------------------------------------------------------------------------------------------------------

def test_no_registry_folder_is_lock_ausente(root):
    assert refused(root).code == "lock-ausente"


def test_a_registry_without_the_file_of_the_card_is_lock_ausente(root, tmp_path):
    write_lock(root, tmp_path, brief(), SHA_T, card="t_2")
    assert refused(root).code == "lock-ausente"


# 3. unreadable ------------------------------------------------------------------------------------------------------

def test_a_lock_that_is_not_json_is_lock_ilegivel(root):
    registry(root).mkdir(parents=True)
    (registry(root) / "t_1.lock.json").write_text("{not json", encoding="utf-8")
    assert refused(root).code == "lock-ilegivel"


@pytest.mark.parametrize("text", ["[]", "\"t_1\"", "null", "3", "", "\ufeff{}"], ids=["list", "str", "null", "int", "empty", "bom"])
def test_a_lock_that_is_not_a_json_object_is_lock_ilegivel(root, text):
    registry(root).mkdir(parents=True)
    (registry(root) / "t_1.lock.json").write_text(text, encoding="utf-8")
    assert refused(root).code == "lock-ilegivel"


@pytest.mark.parametrize("field", D9)
def test_a_lock_without_a_field_of_d9_is_lock_ilegivel(root, tmp_path, field):
    retarget(write_lock(root, tmp_path, brief(), SHA_T), **{field: None})
    assert refused(root).code == "lock-ilegivel"


@pytest.mark.parametrize("field, value", [
    ("tests_commit", 7), ("tests_commit", "abc1234"), ("tests_commit", "A" * 40), ("tests_commit", "g" * 40),
    ("tests_commit", "a" * 41), ("tests_commit", ["a" * 40]),
    ("manifesto_sha256", "abc"), ("manifesto_sha256", "F" * 64), ("manifesto_sha256", 7),
    ("criterios_sha256", "abc"), ("criterios_sha256", "G" * 64), ("criterios_sha256", None),
    ("criterios_formato", "secao-v1"), ("criterios_formato", 2), ("criterios_formato", ["secao-v2"]),
    ("card", 5), ("card", None), ("card", ["t_1"]),
])
def test_a_lock_with_a_mistyped_field_is_lock_ilegivel(root, tmp_path, field, value):
    path = write_lock(root, tmp_path, brief(), SHA_T)
    data = json.loads(path.read_text(encoding="utf-8"))
    data[field] = value
    path.chmod(0o644)
    path.write_text(json.dumps(data), encoding="utf-8")
    assert refused(root).code == "lock-ilegivel"


def test_a_symbolic_link_for_a_lock_is_lock_ilegivel(root, tmp_path):
    real = write_lock(root, tmp_path, brief(), SHA_T)
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text(real.read_text(encoding="utf-8"), encoding="utf-8")
    real.chmod(0o644)
    real.unlink()
    real.symlink_to(elsewhere)
    assert refused(root).code == "lock-ilegivel"


def test_a_lock_path_that_is_a_folder_is_leitura_falhou(root):
    (registry(root) / "t_1.lock.json").mkdir(parents=True)
    assert refused(root).code == "leitura-falhou"


# 4. another card's lock ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("other", ["t_9", "../x", "T_1", "t_1 ", "x/y", ""])
def test_a_valid_lock_of_another_card_is_lock_de_outro_card(root, tmp_path, other):
    retarget(write_lock(root, tmp_path, brief(), SHA_T), card=other)
    assert refused(root).code == "lock-de-outro-card"


# 5. the id of the card ----------------------------------------------------------------------------------------------

HOSTILE = ["../x", "..", ".", "a/b", "", "-a", "a b", "t_1\n", "t_1/", "x/../../y", "\u00e9", "/etc/passwd", "t_1\x00", None, 5,
           b"t_1"]


@pytest.mark.parametrize("card", HOSTILE, ids=[repr(c) for c in HOSTILE])
def test_a_hostile_card_id_is_lock_ilegivel_and_no_file_is_opened(root, tmp_path, card):
    # A perfectly valid lock sits where the path `criterios/../x.lock.json` points: it must never be read.
    (registry(root)).mkdir(parents=True)
    (root / "plugin-data" / "conveyor" / "x.lock.json").write_text(json.dumps({
        "card": "../x", "tests_commit": SHA_T, "manifesto_sha256": "b" * 64, "criterios_sha256": "c" * 64,
        "criterios_formato": "secao-v2"}), encoding="utf-8")
    assert refused(root, card).code == "lock-ilegivel"


def test_an_id_with_dots_and_dashes_inside_is_a_valid_id(root, tmp_path):
    write_lock(root, tmp_path, brief(), SHA_T, card="t-1.a_b")
    assert lock.ler_lock(root, "t-1.a_b")["card"] == "t-1.a_b"


# 6. the error says nothing of the paths -----------------------------------------------------------------------------

def test_the_text_of_the_error_holds_no_path_and_no_sha(root, tmp_path):
    write_lock(root, tmp_path, brief(), SHA_T, card="t_2")
    for error in (refused(root), refused(root, "../x")):
        text = str(error)
        assert "/" not in text and str(root) not in text and str(tmp_path) not in text
        assert not re.search(r"[0-9a-f]{7,}", text.lower())


# 7. the fixed texts of the codes (merge.REASONS) --------------------------------------------------------------------

@pytest.mark.parametrize("code", sorted(TEXTS))
def test_the_code_has_its_fixed_text_in_reasons_with_no_path_sha_or_repository(code):
    assert merge.REASONS[code] == TEXTS[code]
    text = merge.REASONS[code]
    assert re.fullmatch(r"[a-z]+(-[a-z]+)*", code)
    assert "/" not in text and not re.search(r"[0-9a-fA-F]{7,}", text)
    assert "github" not in text.lower() and "acme" not in text.lower()
