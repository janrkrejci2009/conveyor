"""Acceptance tests for Guardas v31 8/11: the merge refuses the surface touched after T and the verifier.

Written by the Architect before the code. The implementer must not change this file.

Same piece as card 7/11 (`merge_guard` of the `v31` setting), same place (`guard.py`, called by `merge.process` for a
same-repository pull request of a repository in `merge_unprotected_repos`), same fake (the gh fake and the local mirror
of tests/test_v31_merge_guard.py, which this file imports). Two codes are new, kebab and lowercase, with fixed texts in
`merge.REASONS`: `toca-superficie` and `toca-verificador`.

The interface (the card body repeats it):
  * `guard.inspect(git_dir, head, main, tests="", card="")`: `tests` is the TESTS field of the live card body (text; T is
    the first hexadecimal word of 7 to 40 characters, backticks ignored, like `gates.tests_refusal`) and `card` is the
    task id. Called with three arguments it answers as it did in card 7. New constants: `guard.SURFACE`
    (`toca-superficie`), `guard.VERIFIER` (`toca-verificador`) and `guard.NO_MANIFEST` (`sem-manifesto`, an answer that
    is NOT a refusal: the merge goes on).
  * `merge.guard_step` passes the TESTS field and the task id, keeps the cache key apart per card when the card has a
    TESTS field (the manifest is per card), and treats `sem-manifesto` as "go on" (in shadow it writes the line).

The rule (by content, from the queue's mirror, with `git` only):
  * T = the commit named by TESTS, read in the mirror. The manifest = the blob `.criterio/<card>.json` of T, never the
    one of the head. The surface = `SUPERFICIE_PADRAO` of `verificador/manifesto.py` (`na_superficie`, which compares
    with NFD and casefold); the check imports it, it does not copy it.
  * Each path P of the surface that differs between merge-base(head, main) and head (diff with `-z`, no renames):
    (a) P in the manifest, or P is the card's own `.criterio/<card>.json`: its entry (mode and blob) at the head must be
    the one of P in T, else `toca-superficie` (a deleted P is a different entry);
    (b) P not in the manifest: `toca-superficie`, except a `test_*.py`/`*_test.py` file that is new at the head;
    (c) a commit that only main has is out (`rev-list head ^main`), so is the surface that main brought in a merge;
    (d) a commit of the pull request with two or more parents: for each path of the surface, its entry in the commit
        must be the entry of that path in one of the parents (per path, not per tree: a merge of main into a branch
        that holds T keeps T's file from one parent and main's file from the other), else `toca-superficie`.
    A middle commit that edits the surface and a later commit that puts it back is accepted: the content decides.
  * A diff that touches a path whose last component is `verificar_criterios.py` (any folder, NFD and casefold, a
    deletion or a rename out included) is `toca-verificador`, with or without TESTS or manifest. `ci/outro.py`,
    `verificador/x.py` and names that only contain the word are accepted.
  * `toca-github` still comes first. `workflow-diferente`, when the folder of the head is not the one of main, still
    refuses, and a refusal of the new codes goes before it.
  * No TESTS field in the card, or a T with no manifest of this card (not there, or `.criterio/<card>.json` of another
    card): no surface refusal. When the card names a T and the manifest is missing, the answer is `sem-manifesto` (the
    merge goes on; in shadow one line `sem-manifesto`). A card with no TESTS field writes no line (the honest-pull-request
    test of card 7 pins that).
  * A manifest that is empty, truncated, not JSON, not a mapping, of a `versao` other than 1, with `arquivos` that is not
    a mapping, a `.criterio/<card>.json` that is a folder, or a T that the mirror does not hold, is `leitura-falhou`
    (terminal; in shadow one line `leitura-falhou`, no retry, no refusal). The transient failures (the fetch of the
    mirror, the read of main) stay the retries of card 7.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

from conveyor import merge, safegit
from conveyor import guard
from conveyor.verificador import manifesto

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v31_merge_guard import (KINDS, PIECE, WF, WF_V1, GFake, build, edit, failed_code, go, one,  # noqa: E402,F401
                                  publish, refused, sabotage, saved, settings, shadow_lines)
from test_merge_main import card_json, git, is_fetch, world  # noqa: E402,F401

CARD = "t_1"
MANIFEST = f".criterio/{CARD}.json"
FROZEN = {"conftest.py": "# frozen by the Architect\n", "pytest.ini": "[pytest]\naddopts = -q\n",
          "tests/test_a.py": "def test_a():\n    assert True\n"}
ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- builders

def manifest_text(frozen=None, **override):
    files = FROZEN if frozen is None else frozen
    data = {"versao": 1, "card": CARD,
            "arquivos": {path: {"modo": "100644", "sha256": hashlib.sha256(text.encode()).hexdigest()}
                         for path, text in files.items()},
            "testes_esperados": ["tests/test_a.py::test_a"], "comando": ["python3", "-m", "pytest", "-q"], "env": {},
            "criterios_sha256": "0" * 64, "criterios_formato": "secao-v2", "criterios_texto": "- one\n", "n_criterios": 1}
    data.update(override)
    return json.dumps(data, indent=1, sort_keys=True) + "\n"


def make_t(repo, start, frozen=None, manifest="auto", extra=None):
    """The Architect's commit T on branch `card`: the frozen files, the manifest of card t_1 and `extra` files."""
    files = dict(FROZEN if frozen is None else frozen)
    files.update(extra or {})
    if manifest == "auto":
        files[MANIFEST] = manifest_text(frozen)
    elif manifest == "folder":
        files[MANIFEST + "/x"] = "x\n"
    elif manifest is not None:
        files[MANIFEST] = manifest
    return edit(repo, start, files=files, message="Acceptance tests")


def scene(tmp_path, main_files=None, **kinds):
    """main (m0, or m1 with `main_files`), and T on top of it. Returns repo, main, T."""
    repo, m0 = build(tmp_path)
    main = repo.on_branch("main", m0, main_files) if main_files else m0
    return repo, main, make_t(repo, main, **kinds)


def dev(repo, start, files=None, actions=None, message="implementation"):
    """The developer's commit on top of `start` (it always changes src/a.py, so the diff is never empty)."""
    return edit(repo, start, files={"src/a.py": "a = 1\n", **(files or {})}, actions=actions, message=message)


def mode_only(repo, start, path):
    git(repo.ws, "checkout", "-q", "-B", "card", start)
    git(repo.ws, "update-index", "--chmod=+x", path)
    git(repo.ws, "commit", "-q", "-m", "mode only")
    return git(repo.ws, "rev-parse", "HEAD")


def tfake(repo, head, main_read, t, **options):
    """The fake of card 7 with the TESTS field of the card set to `t` (a sha or any text); None = no TESTS field."""
    return GFake(card_json(head, repo.ws, t or ""), head, repo.bare, main_read, **options)


def accepted(world, fake, cfg=None):
    outcome = one(world, fake, cfg or settings())
    assert outcome.action == "merged" and fake.merges()
    assert fake.git() == []
    return outcome


def lines_of(world):
    return [(line["peca"], line["card"], line["codigo"], line["sha"]) for line in shadow_lines(world)]


NEW_SURFACE = [".pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", ".coveragerc", "sub/conftest.py",
               "pkg/pytest.ini", "sitecustomize.py", "usercustomize.py", "x.pth", "pkg/x.pth", "foo.egg-info/PKG-INFO",
               "foo-1.0.dist-info/METADATA", "x.egg-link", "pkg/entry_points.txt", ".criterio/other.json",
               "tests/conftest.py", "CONFTEST.PY", "Pytest.INI", "pyte\u017ft.ini", "SiteCustomize.py", "sub/Tox.ini",
               "dir\nname/conftest.py"]


# ---------------------------------------------------------------- 1. the surface after T

def test_1_the_pull_request_with_only_T_and_the_code_is_accepted_and_the_tests_are_proven(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"tests/test_dev.py": "def test_dev():\n    assert True\n", "tests/helper.py": "H = 1\n",
                               "pkg/tests/test_x.py": "def test_x():\n    assert True\n"})
    fake = tfake(repo, head, publish(repo, main), t)
    accepted(world, fake)
    assert saved(world.root, "done")["tests_check"] == "proven"
    assert shadow_lines(world) == []


@pytest.mark.parametrize("kind", ["edit-conftest", "edit-ini", "delete", "rename-away", "mode", "edit-manifest-file"])
def test_1_a_file_of_the_manifest_that_differs_from_T_at_the_head_is_toca_superficie(world, tmp_path, kind):
    # conftest.py is on main, T changes it: a deletion or a rename of it shows in the diff from the merge base
    repo, main, t = scene(tmp_path, main_files={"conftest.py": "# on main\n"})
    if kind == "edit-conftest":
        head = dev(repo, t, files={"conftest.py": "# evil\n"})
    elif kind == "edit-ini":
        head = dev(repo, t, files={"pytest.ini": "[pytest]\naddopts = -p evil\n"})
    elif kind == "delete":
        head = dev(repo, t, actions=[["rm", "-q", "conftest.py"]])
    elif kind == "rename-away":
        head = dev(repo, t, actions=[["mv", "conftest.py", "tests/conftest_old.py"]])
    elif kind == "mode":
        head = mode_only(repo, t, "conftest.py")
    else:
        head = dev(repo, t, files={MANIFEST: manifest_text({"tests/test_a.py": FROZEN["tests/test_a.py"]}),
                                   "conftest.py": "# evil\n"})
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-superficie")


def test_1_the_manifest_of_the_head_is_not_the_one_that_counts(world, tmp_path):
    """The developer drops conftest.py from the manifest of the pull request and edits it: T's manifest decides."""
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={MANIFEST: manifest_text({}), "conftest.py": "# evil\n"})
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-superficie")


@pytest.mark.parametrize("path", NEW_SURFACE, ids=repr)
def test_1_a_surface_file_outside_the_manifest_is_toca_superficie(world, tmp_path, path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={path: "x = 1\n"})
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-superficie")


@pytest.mark.parametrize("kind", ["edit", "delete", "rename-away"])
def test_1_a_surface_file_that_main_already_had_is_not_the_developers_to_change(world, tmp_path, kind):
    repo, main, t = scene(tmp_path, main_files={"tox.ini": "[tox]\n", "sub/conftest.py": "# sub\n"})
    if kind == "edit":
        head = dev(repo, t, files={"tox.ini": "[tox]\nenvlist = evil\n"})
    elif kind == "delete":
        head = dev(repo, t, actions=[["rm", "-q", "sub/conftest.py"]])
    else:
        head = dev(repo, t, actions=[["mv", "tox.ini", "docs-tox.ini"]])
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-superficie")


@pytest.mark.parametrize("pattern", manifesto.SUPERFICIE_PADRAO, ids=repr)
def test_1_every_pattern_of_the_surface_of_plan_A_counts(world, tmp_path, pattern):
    path = pattern.replace("**/", "sub/").replace("**", "x").replace("*", "x")
    repo, main, t = scene(tmp_path, frozen={"tests/test_a.py": FROZEN["tests/test_a.py"]})
    head = dev(repo, t, files={path: "x = 1\n"})
    expected = "toca-github" if pattern.startswith(".github") else "toca-superficie"
    refused(world, tfake(repo, head, publish(repo, main), t), expected)


def test_1_a_new_test_file_of_the_developer_and_files_that_only_look_like_the_surface_are_accepted(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"tests/test_new.py": "def test_new():\n    assert True\n",
                               "pkg/sub/test_other.py": "def test_other():\n    assert True\n",
                               "pkg/other_test.py": "def test_o():\n    assert True\n",
                               "conftest.pyi": "x = 1\n", "docs/pytest.ini.md": "x\n", "src/my_tox.ini": "x\n",
                               "setup.cfg.bak": "x\n", ".criterio-notes/a.md": "x\n", "github/x.md": "x\n"})
    accepted(world, tfake(repo, head, publish(repo, main), t))


def test_1_a_middle_commit_that_edits_the_surface_and_a_later_one_that_puts_it_back_is_accepted(world, tmp_path):
    repo, main, t = scene(tmp_path)
    middle = dev(repo, t, files={"conftest.py": "# evil\n", "tox.ini": "[tox]\n"}, message="middle")
    head = edit(repo, middle, files={"conftest.py": FROZEN["conftest.py"]}, actions=[["rm", "-q", "tox.ini"]],
                message="put it back")
    assert git(repo.ws, "rev-parse", f"{head}:conftest.py") == git(repo.ws, "rev-parse", f"{t}:conftest.py")
    accepted(world, tfake(repo, head, publish(repo, main), t))


def test_1_toca_github_still_comes_first(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={WF: "name: verify\non: push\n", "conftest.py": "# evil\n"})
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-github")


def test_1_the_surface_refusal_goes_before_workflow_diferente(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"conftest.py": "# evil\n"})
    m1 = repo.on_branch("main", main, {WF: "name: verify\non: push\n"})
    refused(world, tfake(repo, head, publish(repo, m1), t), "toca-superficie")


def test_1_workflow_diferente_still_refuses_an_honest_surface(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t)
    m1 = repo.on_branch("main", main, {WF: "name: verify\non: push\n"})
    refused(world, tfake(repo, head, publish(repo, m1), t), "workflow-diferente")


@pytest.mark.parametrize("shape", ["full", "short", "backticks"])
def test_1_T_is_read_from_the_TESTS_field_as_the_gates_read_it(world, tmp_path, shape):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"conftest.py": "# evil\n"})
    value = {"full": t, "short": t[:9], "backticks": f"`{t[:12]}` (the tests commit)"}[shape]
    refused(world, tfake(repo, head, publish(repo, main), value), "toca-superficie")


# ---------------------------------------------------------------- 2. the verifier

VERIFIERS = ["verificar_criterios.py", "ci/verificar_criterios.py", "a/b/verificar_criterios.py",
             "verificador/verificar_criterios.py", "Verificar_Criterios.PY", "ci/VERIFICAR_CRITERIOS.py",
             "d\nir/verificar_criterios.py"]


@pytest.mark.parametrize("path", VERIFIERS, ids=repr)
def test_2_a_pull_request_that_adds_a_verifier_is_toca_verificador(world, tmp_path, path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={path: "print('ok')\n"})
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-verificador")


@pytest.mark.parametrize("kind", ["edit", "delete", "rename-away", "rename-in"])
def test_2_edit_delete_and_rename_of_a_verifier_are_toca_verificador(world, tmp_path, kind):
    repo, main, t = scene(tmp_path, main_files={"ci/verificar_criterios.py": "print('v1')\n", "src/b.py": "b = 1\n"})
    if kind == "edit":
        head = dev(repo, t, files={"ci/verificar_criterios.py": "print('v2')\n"})
    elif kind == "delete":
        head = dev(repo, t, actions=[["rm", "-q", "ci/verificar_criterios.py"]])
    elif kind == "rename-away":
        head = dev(repo, t, actions=[["mv", "ci/verificar_criterios.py", "ci/old.py"]])
    else:
        head = dev(repo, t, actions=[["mv", "src/b.py", "verificar_criterios.py"]])
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-verificador")


def test_2_other_files_of_ci_and_of_the_verifier_folder_are_accepted(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"ci/outro.py": "x = 1\n", "verificador/x.py": "x = 1\n", "verificador/manifesto.py": "x\n",
                               "src/xverificar_criterios.py": "x\n", "docs/verificar_criterios.md": "x\n",
                               "verificar_criterios.py.txt": "x\n", "verificar_criterios.pyc": "x\n",
                               "src/verificar-criterios.py": "x\n"})
    accepted(world, tfake(repo, head, publish(repo, main), t))


@pytest.mark.parametrize("tests", [None, "no-manifest"])
def test_2_the_verifier_rule_does_not_need_a_manifest(world, tmp_path, tests):
    repo, main, t = scene(tmp_path, manifest=None)
    head = dev(repo, t, files={"ci/verificar_criterios.py": "print('ok')\n"})
    value = None if tests is None else t
    refused(world, tfake(repo, head, publish(repo, main), value), "toca-verificador")


# ---------------------------------------------------------------- 3. main, and merge commits

def merged_main(repo, t, m1, extra=None):
    work = dev(repo, t, files=extra)
    git(repo.ws, "checkout", "-q", "-B", "card", work)
    return repo.merge(m1)


MAIN_SURFACE = {"tox.ini": "[tox]\n", "sub/conftest.py": "# sub\n", "tests/conftest.py": "# tests\n",
                ".criterio/t_9.json": "{}\n", "ci/verificar_criterios.py": "print('main')\n"}


def test_3_a_merge_of_main_that_brought_surface_is_accepted(world, tmp_path):
    repo, m0 = build(tmp_path)
    t = make_t(repo, m0)
    m1 = repo.on_branch("main", m0, MAIN_SURFACE)
    head = merged_main(repo, t, m1)
    assert len(git(repo.ws, "rev-list", "--parents", "-n1", head).split()) == 3  # a merge of two parents
    accepted(world, tfake(repo, head, publish(repo, m1), t))
    assert saved(world.root, "done")["tests_check"] == "proven"


def test_3_the_surface_that_main_brings_after_the_merge_is_out_too(world, tmp_path):
    repo, m0 = build(tmp_path)
    t = make_t(repo, m0)
    m1 = repo.on_branch("main", m0, {"tox.ini": "[tox]\n"})
    head = merged_main(repo, t, m1)
    m2 = repo.on_branch("main", m1, {"pkg/pytest.ini": "[pytest]\n", "ci/verificar_criterios.py": "print('m2')\n"})
    accepted(world, tfake(repo, head, publish(repo, m2), t))


def test_3_main_that_edited_a_surface_file_the_head_did_not_touch_is_out(world, tmp_path):
    repo, m0 = build(tmp_path)
    m0b = repo.on_branch("main", m0, {"tox.ini": "[tox]\n"})
    t = make_t(repo, m0b)
    head = dev(repo, t)
    m1 = repo.on_branch("main", m0b, {"tox.ini": "[tox]\nenvlist = py\n"})
    accepted(world, tfake(repo, head, publish(repo, m1), t))


HIDDEN = {
    "manifest-file": ({"conftest.py": "# evil\n"}, {"conftest.py": FROZEN["conftest.py"]}),
    "main-file": ({"tox.ini": "[tox]\nv = 2\n"}, {"tox.ini": "[tox]\nv = 1\n"}),
    "new-file": ({"sitecustomize.py": "x = 1\n"}, {"sitecustomize.py": None}),
    "own-manifest": ({MANIFEST: manifest_text({})}, {MANIFEST: manifest_text()}),
}


def hidden_in_merge(repo, t, m1, tweak, revert):
    """The merge of main with a hidden surface edit, and a later commit that puts everything back (net diff clean)."""
    work = dev(repo, t)
    git(repo.ws, "checkout", "-q", "-B", "card", work)
    git(repo.ws, "merge", "-q", "--no-commit", "--no-ff", m1)
    for path, text in tweak.items():
        repo.write(path, text)
    git(repo.ws, "add", "-A")
    git(repo.ws, "commit", "-q", "-m", "merge main")
    for path, text in revert.items():
        if text is None:
            (repo.ws / path).unlink()
        else:
            repo.write(path, text)
    return repo.commit_all("tidy")


@pytest.mark.parametrize("kind", list(HIDDEN))
def test_3_a_surface_edit_hidden_in_a_merge_commit_is_toca_superficie(world, tmp_path, kind):
    repo, m0 = build(tmp_path)
    t = make_t(repo, m0)
    m1 = repo.on_branch("main", m0, {"tox.ini": "[tox]\nv = 1\n"})
    tweak, revert = HIDDEN[kind]
    head = hidden_in_merge(repo, t, m1, tweak, revert)
    assert git(repo.ws, "diff", "--name-only", m1, head).splitlines().count("tox.ini") == 0  # the net diff is clean
    refused(world, tfake(repo, head, publish(repo, m1), t), "toca-superficie")


def test_3_the_same_merge_without_the_hidden_edit_is_accepted(world, tmp_path):
    repo, m0 = build(tmp_path)
    t = make_t(repo, m0)
    m1 = repo.on_branch("main", m0, {"tox.ini": "[tox]\nv = 1\n"})
    head = hidden_in_merge(repo, t, m1, {}, {})
    accepted(world, tfake(repo, head, publish(repo, m1), t))


def test_3_a_side_branch_that_is_not_main_and_brings_surface_is_the_pull_request_s_own(world, tmp_path):
    repo, m0 = build(tmp_path)
    t = make_t(repo, m0)
    side = repo.on_branch("side", m0, {"tox.ini": "[tox]\n"})
    head = merged_main(repo, t, side)
    refused(world, tfake(repo, head, publish(repo, m0), t), "toca-superficie")


# ---------------------------------------------------------------- 4. no TESTS, no manifest

@pytest.mark.parametrize("mode", ["on", "shadow"])
def test_4_a_card_with_no_TESTS_field_has_no_surface_refusal_and_no_line(world, tmp_path, mode):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"conftest.py": "# evil\n", "tox.ini": "[tox]\n"})
    accepted(world, tfake(repo, head, publish(repo, main), None), settings(mode))
    assert shadow_lines(world) == []


MISSING = ["no-manifest", "manifest-of-another-card"]


@pytest.mark.parametrize("kind", MISSING)
def test_4_a_T_with_no_manifest_of_the_card_goes_on(world, tmp_path, kind):
    other = {MANIFEST.replace(CARD, "t_9"): manifest_text()}
    repo, main, t = scene(tmp_path, manifest=None, extra=other if kind == "manifest-of-another-card" else None)
    head = dev(repo, t, files={"sitecustomize.py": "x = 1\n", "tox.ini": "[tox]\n"})  # not T's files: the proof of T passes
    accepted(world, tfake(repo, head, publish(repo, main), t))
    assert shadow_lines(world) == []


@pytest.mark.parametrize("kind", MISSING)
def test_4_in_shadow_a_T_with_no_manifest_of_the_card_is_one_line_sem_manifesto(world, tmp_path, kind):
    other = {MANIFEST.replace(CARD, "t_9"): manifest_text()}
    repo, main, t = scene(tmp_path, manifest=None, extra=other if kind == "manifest-of-another-card" else None)
    head = dev(repo, t, files={"tox.ini": "[tox]\n"})
    accepted(world, tfake(repo, head, publish(repo, main), t), settings("shadow"))
    assert lines_of(world) == [(PIECE, CARD, "sem-manifesto", head)]


def test_4_sem_manifesto_does_not_hide_a_refusal(world, tmp_path):
    repo, main, t = scene(tmp_path, manifest=None)
    head = dev(repo, t, files={WF: "name: verify\non: push\n"})
    refused(world, tfake(repo, head, publish(repo, main), t), "toca-github")


def test_4_in_shadow_a_refusal_and_sem_manifesto_do_not_come_together(world, tmp_path):
    repo, main, t = scene(tmp_path, manifest=None)
    head = dev(repo, t, files={"ci/verificar_criterios.py": "print('x')\n"})
    accepted(world, tfake(repo, head, publish(repo, main), t), settings("shadow"))
    assert lines_of(world) == [(PIECE, CARD, "toca-verificador", head)]


# ---------------------------------------------------------------- 5. the reads that fail

GOOD = manifest_text()
BAD = {
    "empty": "",
    "truncated": GOOD[: len(GOOD) // 2],
    "garbage": "this is not json\n",
    "a-list": "[]\n",
    "unknown-version": manifest_text(versao=2),
    "boolean-version": manifest_text(versao=True),
    "files-not-a-mapping": manifest_text(arquivos=["conftest.py"]),
    "no-files": json.dumps({"versao": 1, "card": CARD}),
    "folder": "folder",
}


@pytest.mark.parametrize("kind", list(BAD))
def test_5_a_manifest_that_cannot_be_trusted_is_leitura_falhou_and_terminal(world, tmp_path, kind):
    repo, main, t = scene(tmp_path, manifest=BAD[kind])
    head = dev(repo, t)
    refused(world, tfake(repo, head, publish(repo, main), t), "leitura-falhou")


@pytest.mark.parametrize("kind", list(BAD))
def test_5_in_shadow_a_manifest_that_cannot_be_trusted_is_a_line_and_the_merge_goes_on(world, tmp_path, kind):
    repo, main, t = scene(tmp_path, manifest=BAD[kind])
    head = dev(repo, t)
    accepted(world, tfake(repo, head, publish(repo, main), t), settings("shadow"))
    assert lines_of(world) == [(PIECE, CARD, "leitura-falhou", head)]


def test_5_a_T_that_the_mirror_does_not_hold_is_leitura_falhou(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t)
    refused(world, tfake(repo, head, publish(repo, main), "deadbeef" * 5), "leitura-falhou")


def test_5_in_shadow_a_T_that_the_mirror_does_not_hold_is_a_line_and_the_guard_goes_on(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t)
    outcome = one(world, tfake(repo, head, publish(repo, main), "deadbeef" * 5), settings("shadow"))
    assert lines_of(world) == [(PIECE, CARD, "leitura-falhou", head)]
    assert outcome.action == "rejected" and failed_code(world) == "tests-changed"  # the proof of T, not the guard


@pytest.mark.parametrize("kind", KINDS)
def test_5_the_reads_of_card_7_still_fail_closed_for_a_card_with_tests(world, tmp_path, kind):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t)
    fake = tfake(repo, head, publish(repo, main), t)
    world.spy.hook = sabotage(kind, world)
    refused(world, fake, "leitura-falhou")


def test_5_a_failed_fetch_of_the_mirror_is_still_the_retry_of_the_queue(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t)
    fake = tfake(repo, head, publish(repo, main), t, always_open=True)
    world.spy.hook = lambda argv, env: safegit.Result(128, "", "fatal") if is_fetch(argv) else None
    outcome = one(world, fake, settings(attempts=2))
    assert (outcome.action, outcome.detail) == ("retry", "mirror-failed")
    assert fake.merges() == []


# ---------------------------------------------------------------- 6. modes and where it runs

def touching(tmp_path):
    """A head that adds a surface file outside the manifest and leaves T's files alone (the proof of T passes)."""
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"tox.ini": "[tox]\nenvlist = evil\n"})
    return repo, head, publish(repo, main), t


@pytest.mark.parametrize("mode", [None, "off"])
def test_6_off_is_today(world, tmp_path, mode):
    repo, head, main_read, t = touching(tmp_path)
    accepted(world, tfake(repo, head, main_read, t), settings(mode))
    assert shadow_lines(world) == []


def verifier_touching(tmp_path):
    """No TESTS field (so the queue reads no mirror for the proof) and a head the guard would refuse."""
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"ci/verificar_criterios.py": "print('ok')\n"})
    return repo, head, publish(repo, main)


@pytest.mark.parametrize("mode", [None, "off"])
def test_6_off_reads_nothing(world, tmp_path, mode):
    repo, head, main_read = verifier_touching(tmp_path)
    accepted(world, tfake(repo, head, main_read, None), settings(mode))
    assert world.spy.calls() == [] and shadow_lines(world) == []


def test_6_a_repository_that_is_not_listed_is_not_guarded(world, tmp_path):
    repo, head, main_read = verifier_touching(tmp_path)
    accepted(world, tfake(repo, head, main_read, None), settings(unprotected=()))
    assert world.spy.calls() == []


def test_6_a_fork_is_not_guarded(world, tmp_path):
    repo, head, main_read = verifier_touching(tmp_path)
    accepted(world, tfake(repo, head, main_read, None, cross=True))
    assert world.spy.calls() == []


def test_6_shadow_writes_one_line_for_each_refusal_that_would_have_happened(world, tmp_path):
    repo, head, main_read, t = touching(tmp_path)
    accepted(world, tfake(repo, head, main_read, t), settings("shadow"))
    assert lines_of(world) == [(PIECE, CARD, "toca-superficie", head)]


def test_6_shadow_writes_nothing_for_an_honest_pull_request_with_a_manifest(world, tmp_path):
    repo, main, t = scene(tmp_path)
    head = dev(repo, t)
    accepted(world, tfake(repo, head, publish(repo, main), t), settings("shadow"))
    assert shadow_lines(world) == []


def test_6_on_refuses_before_the_check_is_read_and_before_the_proof_of_the_tests(world, tmp_path):
    repo, head, main_read, t = touching(tmp_path)
    fake = tfake(repo, head, main_read, t)
    refused(world, fake, "toca-superficie")
    assert "tests_check" not in saved(world.root, "failed")


# ---------------------------------------------------------------- 7. the cache is per card when the card has tests

def test_7_two_cards_with_the_same_head_and_main_get_their_own_manifest(world, tmp_path):
    """t_1 has a manifest in T and the head adds a surface file outside it; t_2 has none: t_1's answer is not t_2's."""
    repo, main, t = scene(tmp_path)
    head = dev(repo, t, files={"tox.ini": "[tox]\nenvlist = evil\n"})
    fake = tfake(repo, head, publish(repo, main), t, always_open=True, checks="pending")
    first, second = go(world, fake, settings(), tasks=("t_1", "t_2"))
    assert (first.action, second.action) == ("rejected", "waiting")  # t_2 got past the guard and waits for the check
    assert failed_code(world) == "toca-superficie"


# ---------------------------------------------------------------- 8. the unit: guard.inspect

@pytest.fixture
def mirror_of(world, tmp_path):
    def read(build_head, **kinds):
        repo, main, t = scene(tmp_path, **kinds)
        head = build_head(repo, t)
        publish(repo, main)
        return repo.bare, head, main, t
    return read


def test_8_inspect_keeps_the_three_arguments_of_card_7(mirror_of):
    bare, head, main, _ = mirror_of(lambda repo, t: dev(repo, t, files={"conftest.py": "# evil\n"}))
    assert guard.inspect(bare, head, main) == ""


def test_8_inspect_answers_the_codes(mirror_of):
    assert (guard.SURFACE, guard.VERIFIER, guard.NO_MANIFEST) == ("toca-superficie", "toca-verificador", "sem-manifesto")
    bare, head, main, t = mirror_of(lambda repo, t: dev(repo, t, files={"conftest.py": "# evil\n"}))
    assert guard.inspect(bare, head, main, tests=t, card=CARD) == "toca-superficie"
    assert guard.inspect(bare, head, main, tests=f"`{t[:10]}`", card=CARD) == "toca-superficie"
    assert guard.inspect(bare, head, main, tests="", card=CARD) == ""
    assert guard.inspect(bare, head, main, tests=t, card="t_9") == "sem-manifesto"
    assert guard.inspect(bare, head, main, tests="no commit here", card=CARD) == ""


def test_8_inspect_an_honest_head_is_empty(mirror_of):
    bare, head, main, t = mirror_of(lambda repo, t: dev(repo, t))
    assert guard.inspect(bare, head, main, tests=t, card=CARD) == ""


def test_8_inspect_a_card_id_that_is_not_an_id_is_unreadable_not_a_path(mirror_of):
    bare, head, main, t = mirror_of(lambda repo, t: dev(repo, t))
    for card in ("../x", "a/b", "-x", "t_1\n", "t_1 "):
        assert guard.inspect(bare, head, main, tests=t, card=card) == "leitura-falhou"


def test_8_inspect_a_manifest_of_a_card_with_other_files_does_not_leak_between_cards(mirror_of):
    bare, head, main, t = mirror_of(lambda repo, t: dev(repo, t, files={"conftest.py": "# evil\n"}),
                                    extra={".criterio/t_2.json": manifest_text({})})
    assert guard.inspect(bare, head, main, tests=t, card="t_1") == "toca-superficie"
    assert guard.inspect(bare, head, main, tests=t, card="t_2") == "toca-superficie"  # conftest is not in its manifest
    assert guard.inspect(bare, head, main, tests=t, card="t_3") == "sem-manifesto"


# ---------------------------------------------------------------- 9. the fixed texts and the docs

CODES = ("toca-superficie", "toca-verificador")


@pytest.mark.parametrize("code", CODES)
def test_9_the_text_of_a_code_holds_no_path_sha_or_repository(code):
    assert re.fullmatch(r"[a-z]+(-[a-z]+)*", code)
    text = merge.REASONS[code]
    assert text and "/" not in text and not re.search(r"[0-9a-fA-F]{7,}", text)
    assert "feedback" not in text.lower() and ".github" not in text and "conftest" not in text
    assert "https://" not in text and "o/r" not in text and "acme" not in text and "t_" not in text
    assert "human" in text.lower()


def test_9_the_texts_differ():
    assert len({merge.REASONS[code] for code in (*CODES, "toca-github", "workflow-diferente", "leitura-falhou")}) == 5


@pytest.mark.parametrize("name", ["CHANGELOG.md", "docs/merge.md"])
def test_9_the_changelog_and_the_merge_doc_name_the_codes(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert all(f"`{code}`" in text for code in CODES)
