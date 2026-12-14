"""Failure cases of the frozen-surface check of the handoff (Guardas v31 6/11) that the acceptance tests leave out.

Written by the implementer. Every scenario runs the real git in a throwaway repository under `tmp_path`. No real data.
"""

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import GIT_ENV, git, runner  # noqa: E402
from test_gates_three_way_surface import (  # noqa: E402
    BRIEF, CARD, DROP_ONE, PIECE, TOX, SWorld, handoff, refused, shadow_lines, verdict)


@pytest.fixture
def world(tmp_path):
    return SWorld(tmp_path / "repo")


def check(world, head, mode="on", report=None, **options):
    options.setdefault("local_main", True)
    surface = {"card": CARD, "mode": mode}
    if report is not None:
        surface["report"] = report
    return gates.tests_refusal(runner, str(world.path), world.tests, head, surface=surface, **options)


def snapshot(world):
    refs = git(world.path, "for-each-ref", "--format=%(refname) %(objectname)")
    status = git(world.path, "status", "--porcelain", "--untracked-files=all")
    return refs, status


# A surface file the head deletes, or whose mode the head changes, is a change of the surface.

def test_deleting_a_surface_file_of_main_is_refused(world):
    git(world.path, "rm", "-q", "pyproject.toml")
    head = world.commit_all("drop pyproject")
    assert refused(check(world, head), "pyproject.toml")


def listing_pyproject(tmp_path):
    """A world whose manifest also lists pyproject.toml, a surface file of main that T leaves as it is.

    The old rule (the files of T) does not watch it, so only the surface rule judges it, by blob.
    """
    text = json.dumps({"versao": 1, "card": CARD, "arquivos": {
        "pyproject.toml": {"modo": "100644", "sha256": "0" * 64}, TOX: {"modo": "100644", "sha256": "0" * 64}}})
    return SWorld(tmp_path / "repo", manifest_text=text + "\n")


def test_a_listed_surface_file_t_does_not_change_is_accepted_with_the_blob_of_t(tmp_path):
    world = listing_pyproject(tmp_path)
    assert check(world, world.work) == ""


def test_a_listed_surface_file_t_does_not_change_is_refused_when_edited(tmp_path):
    world = listing_pyproject(tmp_path)
    head = world.head_with({"pyproject.toml": "[project]\nname = \"other\"\n"})
    message = check(world, head)
    assert refused(message, "pyproject.toml") and "differ from the TESTS commit: pyproject.toml" in message


def test_deleting_a_listed_surface_file_is_refused_as_edited(tmp_path):
    world = listing_pyproject(tmp_path)
    git(world.path, "rm", "-q", "pyproject.toml")
    head = world.commit_all("drop pyproject")
    assert "differ from the TESTS commit: pyproject.toml" in check(world, head)


def test_a_mode_change_of_a_listed_surface_file_is_refused(tmp_path):
    world = listing_pyproject(tmp_path)
    (world.path / "pyproject.toml").chmod(0o755)
    head = world.commit_all("pyproject executable")
    assert git(world.path, "ls-tree", head, "pyproject.toml").startswith("100755")
    assert "differ from the TESTS commit: pyproject.toml" in check(world, head)


# The modes of the dict.

def test_mode_off_in_the_dict_is_today(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert check(world, head, mode="off") == ""


@pytest.mark.parametrize("mode", ["ON", "bogus", None, 1])
def test_an_unknown_mode_counts_as_on(world, mode):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert refused(check(world, head, mode=mode), "conftest.py")


def test_a_surface_that_is_not_a_dict_counts_as_on_and_refuses(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    message = gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True, surface="on")
    assert message.startswith("conveyor:")


def test_shadow_reports_each_code_once(tmp_path):
    world = listing_pyproject(tmp_path)
    head = world.head_with({"conftest.py": DROP_ONE, "pytest.ini": "[pytest]\n", "pyproject.toml": "[x]\n"})
    codes = []
    assert check(world, head, mode="shadow", report=codes.append) == ""
    assert codes == ["superficie-fora-do-manifesto", "superficie-editada"]


def test_on_names_both_kinds_of_paths(tmp_path):
    world = listing_pyproject(tmp_path)
    head = world.head_with({"conftest.py": DROP_ONE, "pyproject.toml": "[x]\n"})
    message = check(world, head)
    assert refused(message, "conftest.py", "pyproject.toml")
    assert "does not list: conftest.py" in message and "differ from the TESTS commit: pyproject.toml" in message


def test_a_report_that_raises_never_refuses_in_shadow(world):
    def boom(code):
        raise RuntimeError("disk full")

    head = world.head_with({"conftest.py": DROP_ONE})
    assert check(world, head, mode="shadow", report=boom) == ""


def test_shadow_with_no_report_does_not_refuse(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert check(world, head, mode="shadow") == ""


# Reads that fail: shadow = one `leitura-falhou` and no refusal; on = refusal.

@pytest.mark.parametrize("card", ["", "../x", "a/b", None, 7, "-x"])
def test_an_invalid_card_id_is_a_failed_read(world, card):
    head = world.head_with({"conftest.py": DROP_ONE})
    codes = []
    surface = {"card": card, "mode": "shadow", "report": codes.append}
    assert gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True, surface=surface) == ""
    assert codes == ["leitura-falhou"]
    surface = {"card": card, "mode": "on"}
    message = gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True, surface=surface)
    assert message.startswith("conveyor:") and "could not read the card id" in message


def test_no_main_at_all_is_a_failed_read(world):
    head = world.head_with({"tests/test_novo.py": "def test_novo():\n    assert True\n"})
    codes = []
    assert check(world, head, mode="shadow", report=codes.append, local_main=False) == ""
    assert codes == ["leitura-falhou"]
    assert check(world, head, local_main=False).startswith("conveyor:")


def test_a_missing_origin_main_is_a_failed_read(world):
    git(world.path, "update-ref", "-d", "refs/remotes/origin/main")
    codes = []
    assert check(world, world.work, mode="shadow", report=codes.append) == ""
    assert codes == ["leitura-falhou"]
    assert "refs/remotes/origin/main" in check(world, world.work)


def test_an_explicit_main_sha_is_used(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert refused(check(world, head, local_main=False, main=world.base), "conftest.py")
    assert check(world, world.work, local_main=False, main=world.base) == ""


def test_a_main_with_no_common_history_is_a_failed_read(world):
    orphan = subprocess.run(["git", "commit-tree", git(world.path, "rev-parse", f"{world.base}^{{tree}}"), "-m", "o"],
                            cwd=world.path, capture_output=True, text=True, env=GIT_ENV, check=True).stdout.strip()
    codes = []
    assert check(world, world.work, mode="shadow", report=codes.append, local_main=False, main=orphan) == ""
    assert codes == ["leitura-falhou"]
    assert "merge base" in check(world, world.work, local_main=False, main=orphan)


def test_a_manifest_that_is_not_utf8_is_a_failed_read(tmp_path):
    world = SWorld(tmp_path / "repo", manifest_text=b"\xff\xfe{")
    head = world.head_with({"conftest.py": DROP_ONE})
    codes = []
    assert check(world, head, mode="shadow", report=codes.append) == ""
    assert codes == ["leitura-falhou"]
    assert check(world, head).startswith("conveyor:")


def test_a_failed_diff_is_a_failed_read_and_never_ok(world):
    head = world.head_with({"conftest.py": DROP_ONE})

    def fake(argv, stdin=None):
        if "diff" in argv and "--name-only" in argv and "--ignore-submodules=none" in argv:
            return types.SimpleNamespace(returncode=128, stdout="", stderr="fatal")
        return runner(argv, stdin)

    codes = []
    surface = {"card": CARD, "mode": "shadow", "report": codes.append}
    assert gates.tests_refusal(fake, str(world.path), world.tests, head, local_main=True, surface=surface) == ""
    assert codes == ["leitura-falhou"]
    surface = {"card": CARD, "mode": "on"}
    assert gates.tests_refusal(fake, str(world.path), world.tests, head, local_main=True,
                               surface=surface).startswith("conveyor:")


def test_a_failed_read_never_names_the_content_of_the_manifest(tmp_path):
    world = SWorld(tmp_path / "repo", manifest_text="secret-looking-value-0000\n")
    head = world.head_with({"conftest.py": DROP_ONE})
    assert "secret-looking-value-0000" not in check(world, head)


# Messages, repeats, and the shared process.

def test_a_path_with_a_control_character_is_escaped_in_the_refusal(world):
    name = "pkg\x1b[2J/conftest.py"
    head = world.head_with({name: DROP_ONE})
    message = check(world, head)
    assert message.startswith("conveyor:") and "\x1b" not in message and "\\u001b[2J/conftest.py" in message


def test_the_check_twice_gives_the_same_answer_and_changes_nothing(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    before = snapshot(world)
    first, second = check(world, head), check(world, head)
    assert first == second and refused(first, "conftest.py")
    assert snapshot(world) == before


FRESH = """
import importlib.util, sys
root = sys.argv[1]
spec = importlib.util.spec_from_file_location("conveyor", root + "/__init__.py", submodule_search_locations=[root])
module = importlib.util.module_from_spec(spec)
sys.modules["conveyor"] = module
spec.loader.exec_module(module)
from conveyor import gates
assert "conveyor.verificador.manifesto" not in sys.modules, "imported too early"
before = list(sys.path)
on_surface = gates._surface_patterns()
assert on_surface("conftest.py") and not on_surface("tests/test_novo.py")
assert sys.path == before, "sys.path changed"
print("ok")
"""


def test_the_import_of_the_patterns_leaves_sys_path_as_it_was():
    """In a fresh interpreter, where the first import of the patterns really happens."""
    root = str(Path(gates.__file__).resolve().parent)
    done = subprocess.run([sys.executable, "-c", FRESH, root], capture_output=True, text=True, timeout=120,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-2000:]


# The handoff: a card with no TESTS keeps today's refusal and, in shadow, leaves one `sem-manifesto` line.

def no_tests_card(world):
    body = BRIEF.replace("TESTS: {tests}\n", "")
    return merge.parse_card(json.dumps({"task": {"id": CARD, "title": "x", "status": "running", "assignee": "dev",
                                                 "body": body, "workspace_path": str(world.path)}, "runs": []}))


@pytest.mark.parametrize("mode", ["off", "shadow", "on"])
def test_a_card_with_no_tests_field_keeps_today_s_refusal(world, tmp_path, mode):
    root = tmp_path / "root"
    root.mkdir()
    message = gates.handoff_refusal(handoff(world.work), show=lambda: no_tests_card(world), git=runner,
                                    v31={PIECE: mode}, root=root)
    assert message.startswith("conveyor:") and "no TESTS field" in message
    expected = [{"peca": PIECE, "card": CARD, "codigo": "sem-manifesto", "sha": world.work}] if mode == "shadow" else []
    assert shadow_lines(root) == expected


def test_the_handoff_in_shadow_with_no_root_writes_nothing_and_does_not_refuse(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert verdict(world, head, "shadow", None) == ""
