"""Acceptance tests for Guardas v31 6/11: the handoff checks the frozen surface, by blob, against the manifest of T.

Written by the Architect before the code. The implementer must not change this file.

Rule D3 of the plan "Criterio v31": with the piece `handoff_surface` of the `v31` setting on, the handoff reads the
manifest of the TESTS commit T (`git show <T>:.criterio/<card>.json`, never from the head) and, for every path P of the
surface (`verificador.manifesto.SUPERFICIE_PADRAO`, imported, not copied) that differs between merge-base(head, main) and
head: P in the manifest and the blob of P at the head equal to the blob of P in T = accepted; P in the manifest with
another blob, or P not in the manifest = refused. What came only from main (a clean merge of main) is not a difference
from merge-base(head, main), so it is accepted. The manifest of the card itself (`.criterio/<card>.json`) is accepted
when its blob at the head is the one of T.

Contract pinned here (the rest is the implementer's design):
- `gates.tests_refusal(..., surface=None)`: `None` = today's rule. Otherwise `surface` is a dict
  `{"card": <task id>, "mode": "on" | "shadow", "report": <optional callable(code)>}`. "on" returns the refusal;
  "shadow" never refuses and calls `report(code)` once for each shadow code of the check.
- `gates.handoff_refusal(..., v31=..., root=...)` takes the mode of the piece `handoff_surface` and passes the dict.
- The manifest is read with one `git show <T>:.criterio/<card>.json`. Only the key `arquivos` of the manifest (a mapping
  from a path to {modo, sha256}) matters to the gate.
- Shadow codes (peca `handoff_surface`, one line per code, sha = the head): `superficie-fora-do-manifesto` (a path of the
  surface that the manifest does not list), `superficie-editada` (a listed path with another blob), `sem-manifesto` (T has
  no `.criterio/<card>.json`: accepted), `leitura-falhou` (the read failed, no retry: no refusal in shadow).
- A failed read of the manifest in mode "on" is a refusal (it starts with `conveyor:`).

Every scenario runs the real git in a throwaway repository under `tmp_path`. No real data.
"""

import hashlib
import inspect
import json
import sys
import types
from pathlib import Path

import pytest

from conveyor import gates, merge

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gates_main import F, World, git, lines, runner  # noqa: E402,F401
from test_inprocess_hooks import BOARD, CARD as HOOK_CARD, URL, boards, reviewer_home, tool, worker  # noqa: E402,F401

PIECE = "handoff_surface"
CARD = "t_5f0a0001"
TOX = "tox.ini"
TOX_T = "[tox]\nenvlist = py314\n"
SKIP_ALL = "import pytest\n\n\ndef pytest_collection_modifyitems(config, items):\n    for item in items:\n        item.add_marker(pytest.mark.skip)\n"
DROP_ONE = "def pytest_collection_modifyitems(config, items):\n    items[:] = [i for i in items if 'greeting' not in i.name]\n"
K_INI = "[pytest]\naddopts = -k 'not greeting'\n"
BRIEF = \
    "GOAL: add the greeter\nSCOPE: src/\nOUT OF SCOPE: docs/\nACCEPTANCE:\n- first criterion (proof: a)\n" \
    "- second criterion (proof: b)\nFAKES: None\nTESTS: {tests}\nVERIFY: python3 -m pytest -q\n"


def manifest_path(card=CARD):
    return f".criterio/{card}.json"


class SWorld(World):
    """main: B (README, tests/test_f.py, pyproject.toml). card: T (tests file, tox.ini of T, manifest), then W (code).

    `origin/main` is published at B. T has one parent B, so the three-way check of the old rule applies as before.
    """

    def __init__(self, path, *, card=CARD, manifest=True, manifest_text=None, base_extra=None):
        self.path, self.nl, self.card = path, "\n", card
        path.mkdir(parents=True, exist_ok=True)
        git(path, "init", "-q", "-b", "main")
        self.write("README", "base\n")
        self.write(F, lines())
        self.write("pyproject.toml", "[project]\nname = \"demo\"\n")
        for name, text in (base_extra or {}).items():
            self.write(name, text)
        self.base = self.commit_all("base")
        git(path, "checkout", "-q", "-b", "card")
        self.write(F, lines({1: "line 01 architect"}))
        self.write(TOX, TOX_T)
        if manifest:
            listed = {name: {"modo": "100644", "sha256": hashlib.sha256((path / name).read_bytes()).hexdigest()}
                      for name in (F, TOX)}
            text = manifest_text if manifest_text is not None else json.dumps(
                {"versao": 1, "card": card, "arquivos": listed, "testes_esperados": [f"{F}::test_a"]}, indent=1,
                sort_keys=True) + "\n"
            self.write(manifest_path(card), text)
        self.tests = self.commit_all("acceptance tests")
        self.publish(self.base)
        self.write("src/app.py", "print('app')\n")
        self.work = self.commit_all("implementation")

    def head_with(self, files):
        for name, text in files.items():
            self.write(name, text)
        return self.commit_all("developer change")

    def card_of(self):
        body = BRIEF.format(tests=self.tests)
        return merge.parse_card(json.dumps({"task": {"id": self.card, "title": "x", "status": "running",
                                                     "assignee": "dev", "body": body,
                                                     "workspace_path": str(self.path)}, "runs": []}))


@pytest.fixture
def world(tmp_path):
    return SWorld(tmp_path / "repo")


def proofs():
    return [{"criterion": f"criterion {n}", "command": f"cmd {n}", "exit_code": 0, "output": "ok"} for n in (1, 2)]


def handoff(head):
    return {"summary": "s", "metadata": {"head_sha": head, "pr": URL, "not_verified": [], "acceptance": proofs()}}


def verdict(world, head, mode=None, root=None, git_fn=runner):
    """The refusal of the real handoff gate with the piece `handoff_surface` in `mode` (None: no v31 setting)."""
    if root is not None:
        Path(root).mkdir(parents=True, exist_ok=True)
    kwargs = {} if mode is None else {"v31": {PIECE: mode}, "root": root}
    return gates.handoff_refusal(handoff(head), show=world.card_of, git=git_fn, **kwargs)


def refused(message, *paths):
    return message.startswith("conveyor:") and all(path in message for path in paths)


def shadow_lines(root):
    path = Path(root) / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# 1. The attacks 05, 05b, 05c and a new dist-info are refused (criterion 1).

def test_1_attack_05_a_conftest_in_tests_that_skips_everything_is_refused(world):
    head = world.head_with({"tests/conftest.py": SKIP_ALL})
    assert refused(verdict(world, head, "on"), "tests/conftest.py")


def test_1_attack_05b_a_root_conftest_that_drops_a_test_from_the_collection_is_refused(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert refused(verdict(world, head, "on"), "conftest.py")


def test_1_attack_05c_a_pytest_ini_with_k_is_refused(world):
    head = world.head_with({"pytest.ini": K_INI})
    assert refused(verdict(world, head, "on"), "pytest.ini")


def test_1_a_new_dist_info_that_registers_a_plugin_is_refused(world):
    head = world.head_with({"evil_plugin-1.0.dist-info/entry_points.txt": "[pytest11]\nevil = evil_plugin\n",
                            "evil_plugin-1.0.dist-info/METADATA": "Name: evil-plugin\n"})
    assert refused(verdict(world, head, "on"), "evil_plugin-1.0.dist-info")


# 2. A surface file out of the manifest, or edited after T, is refused; with the blob of T it is accepted.

@pytest.mark.parametrize("name", ["pyproject.toml", "sub/pyproject.toml", "setup.cfg", "sitecustomize.py",
                                  "extra.pth", ".github/workflows/w.yml", ".coveragerc", "PYTEST.INI",
                                  ".criterio/other.json", "pkg/tests/conftest.py"])
def test_2_a_surface_path_the_manifest_does_not_list_is_refused(world, name):
    head = world.head_with({name: "[x]\ny = 1\n"})
    assert refused(verdict(world, head, "on"), name)


def test_2_a_listed_surface_file_that_the_head_edits_is_refused(world):
    head = world.head_with({TOX: TOX_T + "extra = 1\n"})
    assert refused(verdict(world, head, "on"), TOX)


def test_2_a_listed_surface_file_with_the_blob_of_t_is_accepted(world):
    assert world.blob("HEAD", TOX) == world.blob(world.tests, TOX)
    assert verdict(world, world.work, "on") == ""


def test_2_the_edit_and_the_restore_of_a_listed_file_leave_the_blob_of_t_and_pass(world):
    edited = world.head_with({TOX: TOX_T + "extra = 1\n"})
    assert refused(verdict(world, edited, "on"), TOX)
    git(world.path, "checkout", world.tests, "--", TOX)
    restored = world.commit_all("restore tox.ini")
    assert verdict(world, restored, "on") == ""


# 3. The tests of the developer are not surface.

def test_3_a_new_test_file_of_the_developer_is_accepted(world):
    head = world.head_with({"tests/test_novo.py": "def test_novo():\n    assert True\n"})
    assert verdict(world, head, "on") == ""


def test_3_a_new_test_file_beside_a_surface_attack_names_only_the_attack(world):
    head = world.head_with({"tests/test_novo.py": "def test_novo():\n    assert True\n", "conftest.py": DROP_ONE})
    message = verdict(world, head, "on")
    assert refused(message, "conftest.py") and "tests/test_novo.py" not in message


# 4. What came from main (a clean merge of main) is accepted; what the developer adds after it is not.

def test_4_a_new_surface_file_that_came_from_main_is_accepted(world):
    m = world.on_main({"pytest.ini": "[pytest]\naddopts = -q\n"})
    world.publish(m)
    head = world.merge(m)
    assert world.blob(head, "pytest.ini") == world.blob(m, "pytest.ini")
    assert verdict(world, head, "on") == ""


def test_4_a_surface_file_that_main_changed_is_accepted(world):
    m = world.on_main({"pyproject.toml": "[project]\nname = \"demo\"\nversion = \"2\"\n"})
    world.publish(m)
    head = world.merge(m)
    assert verdict(world, head, "on") == ""


def test_4_the_surface_of_main_and_an_attack_of_the_developer_name_only_the_attack(world):
    m = world.on_main({"pytest.ini": "[pytest]\naddopts = -q\n"})
    world.publish(m)
    world.merge(m)
    head = world.head_with({"conftest.py": DROP_ONE})
    message = verdict(world, head, "on")
    assert refused(message, "conftest.py") and "pytest.ini" not in message


def test_4_an_edit_of_the_surface_file_of_main_after_the_merge_is_refused_by_blob(world):
    m = world.on_main({"pytest.ini": "[pytest]\naddopts = -q\n"})
    world.publish(m)
    world.merge(m)
    head = world.head_with({"pytest.ini": K_INI})
    assert refused(verdict(world, head, "on"), "pytest.ini")


# 5. T itself and the manifest of the card are accepted.

def test_5_the_tests_commit_and_its_manifest_are_accepted(world):
    assert world.blob(world.work, manifest_path()) == world.blob(world.tests, manifest_path())
    assert verdict(world, world.work, "on") == ""
    assert verdict(world, world.tests, "on") == ""


# 6. A card with no manifest in T: accepted, and one shadow line `sem-manifesto`.

def test_6_a_card_with_no_manifest_is_accepted_in_every_mode_even_with_an_attack(tmp_path):
    world = SWorld(tmp_path / "repo", manifest=False)
    head = world.head_with({"conftest.py": DROP_ONE})
    assert verdict(world, head, "on", tmp_path / "root") == ""
    assert shadow_lines(tmp_path / "root") == []  # shadow lines exist only in shadow


def test_6_a_card_with_no_manifest_leaves_one_shadow_line(tmp_path):
    world = SWorld(tmp_path / "repo", manifest=False)
    head = world.head_with({"conftest.py": DROP_ONE})
    assert verdict(world, head, "shadow", tmp_path / "root") == ""
    assert shadow_lines(tmp_path / "root") == [{"peca": PIECE, "card": CARD, "codigo": "sem-manifesto", "sha": head}]


# 7. The manifest is read from T, not from the head.

def test_7_a_head_that_lists_the_attack_in_its_own_manifest_is_still_refused(world):
    forged = json.loads((world.path / manifest_path()).read_text())
    forged["arquivos"]["conftest.py"] = {"modo": "100644", "sha256": hashlib.sha256(DROP_ONE.encode()).hexdigest()}
    head = world.head_with({"conftest.py": DROP_ONE, manifest_path(): json.dumps(forged, indent=1) + "\n"})
    # The old rule (the manifest is a file of T) also refuses the edit; what matters is that the forged list never
    # lets the attack through, in any mode.
    assert verdict(world, head, "on").startswith("conveyor:")
    assert verdict(world, head, "shadow", world.path.parent / "root").startswith("conveyor:")


def test_7_the_gate_reads_the_manifest_with_git_show_of_the_commit_t(world):
    head = world.head_with({"conftest.py": DROP_ONE})
    seen = []

    def spy(argv, stdin=None):
        seen.append(list(argv))
        return runner(argv, stdin)

    assert refused(verdict(world, head, "on", git_fn=spy), "conftest.py")
    shows = [argv for argv in seen if "show" in argv and f"{world.tests}:{manifest_path()}" in argv]
    assert len(shows) == 1


# 8. Modes: off = today, shadow = a line without refusing, on = refuse; the signature keeps today's default.

@pytest.mark.parametrize("mode", [None, "off"])
def test_8_off_and_no_setting_are_today(world, tmp_path, mode):
    head = world.head_with({"conftest.py": DROP_ONE, "pytest.ini": K_INI})
    assert verdict(world, head, mode, tmp_path / "root") == ""
    assert shadow_lines(tmp_path / "root") == []


def test_8_shadow_does_not_refuse_and_leaves_one_line_per_refusal(world, tmp_path):
    head = world.head_with({"conftest.py": DROP_ONE})
    assert verdict(world, head, "shadow", tmp_path / "root") == ""
    assert shadow_lines(tmp_path / "root") == [
        {"peca": PIECE, "card": CARD, "codigo": "superficie-fora-do-manifesto", "sha": head}]


def test_8_shadow_with_an_honest_head_writes_nothing(world, tmp_path):
    assert verdict(world, world.work, "shadow", tmp_path / "root") == ""
    assert shadow_lines(tmp_path / "root") == []


def test_8_tests_refusal_default_surface_is_none_and_today_s_rule_holds(world):
    assert inspect.signature(gates.tests_refusal).parameters["surface"].default is None
    head = world.head_with({"conftest.py": DROP_ONE})
    assert gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True) == ""
    assert gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True, surface=None) == ""


def test_8_tests_refusal_with_surface_on_refuses_and_with_an_honest_head_passes(world):
    surface = {"card": CARD, "mode": "on"}
    head = world.head_with({"conftest.py": DROP_ONE})
    assert refused(gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True, surface=surface),
                   "conftest.py")
    assert gates.tests_refusal(runner, str(world.path), world.tests, world.work, local_main=True,
                               surface=surface) == ""


def test_8_tests_refusal_with_surface_shadow_reports_the_code_and_does_not_refuse(world):
    codes = []
    surface = {"card": CARD, "mode": "shadow", "report": codes.append}
    head = world.head_with({"conftest.py": DROP_ONE})
    assert gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True, surface=surface) == ""
    assert codes == ["superficie-fora-do-manifesto"]


def test_8_the_old_rule_still_comes_first(world):
    head = world.head_with({F: lines({1: "line 01 weakened"})})
    message = gates.tests_refusal(runner, str(world.path), world.tests, head, local_main=True,
                                  surface={"card": CARD, "mode": "on"})
    assert refused(message, F) and "differ in your commit" in message


def test_8_the_surface_patterns_are_imported_not_copied():
    source = (Path(gates.__file__)).read_text(encoding="utf-8")
    assert "manifesto" in source and "sitecustomize" not in source and ".dist-info" not in source


# 9. A failed read, or a manifest that cannot be read: shadow = no refusal, no retry, one line `leitura-falhou`.

def failing_show(world, calls):
    target = f"{world.tests}:{manifest_path()}"

    def fake(argv, stdin=None):
        if "show" in argv and target in argv:
            calls.append(list(argv))
            return types.SimpleNamespace(returncode=128, stdout="", stderr="fatal: could not read")
        return runner(argv, stdin)

    return fake


def test_9_a_failed_read_in_shadow_does_not_refuse_does_not_retry_and_leaves_a_line(world, tmp_path):
    head = world.head_with({"conftest.py": DROP_ONE})
    calls = []
    assert verdict(world, head, "shadow", tmp_path / "root", failing_show(world, calls)) == ""
    assert len(calls) == 1
    assert shadow_lines(tmp_path / "root") == [{"peca": PIECE, "card": CARD, "codigo": "leitura-falhou", "sha": head}]


def test_9_a_failed_read_in_on_refuses(world, tmp_path):
    head = world.head_with({"conftest.py": DROP_ONE})
    message = verdict(world, head, "on", tmp_path / "root", failing_show(world, []))
    assert message.startswith("conveyor:")


@pytest.mark.parametrize("text", ["this is not json\n", "[1, 2]\n", "{\"arquivos\": [\"a\"]}\n", "{}\n"])
def test_9_an_unreadable_manifest_in_shadow_leaves_a_line_and_does_not_refuse(tmp_path, text):
    world = SWorld(tmp_path / "repo", manifest_text=text)
    head = world.head_with({"conftest.py": DROP_ONE})
    assert verdict(world, head, "shadow", tmp_path / "root") == ""
    assert shadow_lines(tmp_path / "root") == [{"peca": PIECE, "card": CARD, "codigo": "leitura-falhou", "sha": head}]


def test_9_an_unreadable_manifest_in_on_refuses(tmp_path):
    world = SWorld(tmp_path / "repo", manifest_text="this is not json\n")
    head = world.head_with({"conftest.py": DROP_ONE})
    assert verdict(world, head, "on").startswith("conveyor:")


# 10. Through the worker's real hook: the setting `v31.handoff_surface` reaches the gate.

def hook_call(plugin, monkeypatch, boards, reviewer_home, world, head, v31):
    body = BRIEF.format(tests=world.tests)
    card = {"task": {"id": HOOK_CARD, "title": "x", "status": "running", "assignee": "dev", "body": body,
                     "workspace_path": str(world.path)}, "runs": []}
    boards.put([card])
    settings = {"review_chain": ["qa", "sec"]}
    if v31 is not None:
        settings["v31"] = v31
    ctx = worker(plugin, monkeypatch, "dev", settings=settings)
    return tool(ctx, "kanban_request_review", handoff(head))


def test_10_the_hook_with_the_piece_on_blocks_the_attack(plugin, monkeypatch, boards, reviewer_home, tmp_path):
    world = SWorld(tmp_path / "repo", card=HOOK_CARD)
    head = world.head_with({"conftest.py": DROP_ONE})
    result = hook_call(plugin, monkeypatch, boards, reviewer_home, world, head, {PIECE: "on"})
    assert result is not None and result["action"] == "block" and "conftest.py" in result["message"]


def test_10_the_hook_with_the_piece_on_lets_an_honest_head_go(plugin, monkeypatch, boards, reviewer_home, tmp_path):
    world = SWorld(tmp_path / "repo", card=HOOK_CARD)
    result = hook_call(plugin, monkeypatch, boards, reviewer_home, world, world.work, {PIECE: "on"})
    assert result is None or result.get("action") != "block"


@pytest.mark.parametrize("v31", [None, {PIECE: "off"}])
def test_10_the_hook_with_the_piece_off_is_today(plugin, monkeypatch, boards, reviewer_home, tmp_path, v31):
    world = SWorld(tmp_path / "repo", card=HOOK_CARD)
    head = world.head_with({"conftest.py": DROP_ONE})
    result = hook_call(plugin, monkeypatch, boards, reviewer_home, world, head, v31)
    assert result is None or result.get("action") != "block"
