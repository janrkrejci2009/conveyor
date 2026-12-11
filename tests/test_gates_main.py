"""Acceptance tests of "Testes congelados com a main 1/2".

The TESTS gate keeps accepting only the Architect's tests as they were, except for the change that
came from main: when the implementer runs `git merge origin/main` and main changed a file of the
TESTS commit, the file must be exactly the clean three-way merge of that file (base B = the parent
of the TESTS commit T, ours = T, theirs = M = the main the head already holds).

Every scenario runs the real git in a throwaway repository under `tmp_path`. No real data.
"""

import hashlib
import subprocess
import types
from pathlib import Path

import pytest

from conveyor import gates, merge

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
ROOT = Path(__file__).resolve().parent.parent
F = "tests/test_f.py"
G = "tests/test_g.py"
FORBIDDEN = {"fetch", "pull", "push", "ls-remote", "update-ref", "-w", "write-tree", "checkout", "switch", "reset",
             "update-index", "commit", "merge", "gc", "add", "rm", "mv", "stash", "symbolic-ref", "config"}


def git(cwd, *args, check=True):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=GIT_ENV, check=check)
    return done.stdout.strip()


def blob_bytes(cwd, rev, path):
    return subprocess.run(["git", "cat-file", "blob", f"{rev}:{path}"], cwd=cwd, capture_output=True,
                          env=GIT_ENV, check=True).stdout


def runner(argv, stdin=None):
    return merge.run_command(argv)


def three_way(cwd, tests, base, main, path):
    """(exit code of `git merge-file`, blob id of its raw output): the expected file, computed apart from the gate."""
    ids = [git(cwd, "rev-parse", f"{rev}:{path}") for rev in (tests, base, main)]
    done = subprocess.run(["git", "merge-file", "--object-id", "-p", *ids], cwd=cwd, capture_output=True, env=GIT_ENV)
    blob = subprocess.run(["git", "hash-object", "--stdin"], cwd=cwd, input=done.stdout, capture_output=True,
                          env=GIT_ENV, check=True).stdout.decode().strip()
    return done.returncode, blob


def lines(changes=None, newline="\n"):
    """Twelve lines; `changes` maps a line number (1-12) to its new text."""
    changes = changes or {}
    return newline.join(changes.get(n, f"line {n:02d}") for n in range(1, 13)) + newline


class World:
    """main: B (base). card: T (the Architect's tests, one parent B), then W (the implementer's code)."""

    def __init__(self, path, newline="\n", extra=0):
        self.path, self.nl = path, newline
        git(path, "init", "-q", "-b", "main")
        self.write("README", "base\n")
        self.write(F, lines(newline=newline))
        self.write(G, lines(newline=newline))
        self.base = self.commit_all("base")
        git(path, "checkout", "-q", "-b", "card")
        self.write(F, lines({1: "line 01 architect"}, newline))
        self.write(G, lines({1: "line 01 architect"}, newline))
        self.extras = [f"tests/extra_{n:02d}.py" for n in range(extra)]
        for name in self.extras:
            self.write(name, "def test_extra():\n    assert False\n")
        self.tests = self.commit_all("acceptance tests")
        self.write("src/app.py", "print('app')\n")
        self.work = self.commit_all("implementation")

    def write(self, name, text):
        target = self.path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.unlink()
        target.write_bytes(text.encode() if isinstance(text, str) else text)

    def commit_all(self, message):
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.path, "rev-parse", "HEAD")

    def commit(self, name, text):
        self.write(name, text)
        return self.commit_all(f"change {name}")

    def on_main(self, changes):
        """One commit on main; `changes` maps a path to its new text, or to None to delete it."""
        git(self.path, "checkout", "-q", "main")
        for name, text in changes.items():
            if text is None:
                git(self.path, "rm", "-q", name)
            else:
                self.write(name, text)
        sha = self.commit_all("main moves")
        git(self.path, "checkout", "-q", "card")
        return sha

    def publish(self, sha):
        git(self.path, "update-ref", "refs/remotes/origin/main", sha)

    def merge(self, sha):
        """`git merge` that must be clean."""
        git(self.path, "merge", "-q", "--no-edit", sha)
        return git(self.path, "rev-parse", "HEAD")

    def merge_resolving(self, sha, resolution):
        """`git merge` that may conflict: write `resolution` (path -> text), then commit whatever is in the tree."""
        clean = subprocess.run(["git", "merge", "-q", "--no-edit", sha], cwd=self.path, capture_output=True,
                               env=GIT_ENV).returncode == 0
        for name, text in resolution.items():
            self.write(name, text)
        if clean:
            return self.commit_all("after the merge") if resolution else git(self.path, "rev-parse", "HEAD")
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "--no-edit")
        return git(self.path, "rev-parse", "HEAD")

    def blob(self, rev, path=F):
        return git(self.path, "rev-parse", f"{rev}:{path}")

    def expected(self, main, path=F):
        return three_way(self.path, self.tests, self.base, main, path)

    def check(self, head, **options):
        options.setdefault("local_main", True)
        return gates.tests_refusal(runner, str(self.path), self.tests, head, **options)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def main_bottom(nl="\n"):
    return lines({12: "line 12 main"}, nl)


def both(nl="\n"):
    return lines({1: "line 01 architect", 12: "line 12 main"}, nl)


def old_message(world, head, shown):
    """The refusal of today's gate, word for word."""
    sha = world.tests
    return (f"conveyor: the Architect's tests (commit {sha}) differ in your commit {head}: {shown}. Restore them with "
            f"`git checkout {sha} -- <path>`, commit, and call kanban_request_review again. If a test is "
            "wrong, do not edit it: post a kanban_comment with the test, the value you expected and why, "
            "and call kanban_block so the Architect corrects it.")


# 1. Disjoint changes from main are accepted.

def test_1_disjoint_change_from_main_is_accepted(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    head = world.merge(m)
    assert blob_bytes(world.path, head, F) == both().encode()
    assert world.expected(m) == (0, world.blob(head))
    assert world.check(head) == ""


def test_1_crlf_file_merged_from_main_is_accepted(tmp_path):
    world = World(tmp_path, newline="\r\n")
    m = world.on_main({F: main_bottom("\r\n")})
    world.publish(m)
    head = world.merge(m)
    assert blob_bytes(world.path, head, F) == both("\r\n").encode()
    assert world.expected(m) == (0, world.blob(head))
    assert world.check(head) == ""


# 2-4. Anything but the clean merge is refused.

def test_2_losing_the_architects_side_is_refused(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    world.merge(m)
    head = world.commit(F, main_bottom())
    assert world.expected(m)[1] != world.blob(head)
    message = world.check(head)
    assert message.startswith("conveyor: ") and F in message


def test_3_losing_the_main_side_is_refused_even_when_the_file_equals_tests(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    world.merge(m)
    head = world.commit(F, lines({1: "line 01 architect"}))
    assert blob_bytes(world.path, head, F) == blob_bytes(world.path, world.tests, F)
    assert world.expected(m)[1] != world.blob(head)
    message = world.check(head)
    assert message.startswith("conveyor: ") and F in message


def test_3_the_same_change_on_both_sides_is_accepted(world):
    m = world.on_main({F: lines({1: "line 01 architect"})})
    world.publish(m)
    head = world.merge(m)
    assert blob_bytes(world.path, head, F) == blob_bytes(world.path, world.tests, F)
    assert world.blob(m) != world.blob(world.base) and world.expected(m) == (0, world.blob(head))
    assert world.check(head) == ""


def test_4_the_clean_merge_plus_an_extra_line_is_refused(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    world.merge(m)
    head = world.commit(F, both() + "extra\n")
    assert world.expected(m)[1] != world.blob(head)
    message = world.check(head)
    assert message.startswith("conveyor: ") and F in message


# 5. A conflict is refused, whatever the resolution, without telling the implementer to restore the file.

@pytest.mark.parametrize("resolved", ["architect", "main", "combined"])
def test_5_a_conflict_is_refused_and_sent_to_the_architect(world, resolved):
    m = world.on_main({F: lines({1: "line 01 main"})})
    world.publish(m)
    text = {"architect": lines({1: "line 01 architect"}), "main": lines({1: "line 01 main"}),
            "combined": lines({1: "line 01 architect main"})}[resolved]
    head = world.merge_resolving(m, {F: text})
    assert world.expected(m)[0] > 0
    message = world.check(head)
    assert message.startswith("conveyor: ") and F in message
    assert "cannot prove" in message and "kanban_block" in message
    assert "git checkout" not in message


# 6. A structural change by main is refused, even when the head keeps the Architect's file.

def test_6_main_deletes_the_file_and_the_head_keeps_the_architects_version(world):
    m = world.on_main({F: None})
    world.publish(m)
    head = world.merge_resolving(m, {F: lines({1: "line 01 architect"})})
    assert blob_bytes(world.path, head, F) == blob_bytes(world.path, world.tests, F)
    message = world.check(head)
    assert F in message and "cannot prove" in message


def test_6_main_renames_the_file(world):
    git(world.path, "checkout", "-q", "main")
    git(world.path, "mv", F, "tests/test_renamed.py")
    m = world.commit_all("rename")
    git(world.path, "checkout", "-q", "card")
    world.publish(m)
    head = world.merge_resolving(m, {})
    assert git(world.path, "ls-tree", head, "--", F) == ""
    message = world.check(head)
    assert F in message and "cannot prove" in message


def test_6_main_changes_the_mode_of_the_file(world):
    git(world.path, "checkout", "-q", "main")
    (world.path / F).chmod(0o755)
    m = world.commit_all("mode")
    assert git(world.path, "ls-tree", m, F).startswith("100755")
    git(world.path, "checkout", "-q", "card")
    world.publish(m)
    head = world.merge(m)
    assert blob_bytes(world.path, head, F) == blob_bytes(world.path, world.tests, F)
    message = world.check(head)
    assert F in message and "cannot prove" in message


def test_6_the_head_turns_the_file_into_a_symlink(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    world.merge(m)
    (world.path / F).unlink()
    (world.path / F).symlink_to("test_g.py")
    head = world.commit_all("symlink")
    message = world.check(head)
    assert message.startswith("conveyor: ") and F in message


# 7. Only the main the head holds counts; a newer main that is not merged adds nothing.

def test_7_a_newer_main_that_is_not_merged_changes_nothing(world):
    m = world.on_main({F: main_bottom()})
    head = world.merge(m)
    r = world.on_main({F: lines({6: "line 06 newer", 12: "line 12 main"})})
    world.publish(r)
    assert git(world.path, "merge-base", "--all", head, r) == m and world.expected(m) == (0, world.blob(head))
    assert world.check(head) == ""


def test_7_copying_a_change_of_the_newer_main_without_merging_it_is_refused(world):
    m = world.on_main({F: main_bottom()})
    world.merge(m)
    r = world.on_main({F: lines({6: "line 06 newer", 12: "line 12 main"})})
    world.publish(r)
    head = world.commit(F, lines({1: "line 01 architect", 6: "line 06 newer", 12: "line 12 main"}))
    assert git(world.path, "merge-base", "--all", head, r) == m and world.expected(m)[1] != world.blob(head)
    message = world.check(head)
    assert message.startswith("conveyor: ") and F in message


# 8. Without refs/remotes/origin/main the old rule holds.

def test_8_without_the_main_ref_unchanged_tests_pass(world):
    assert world.check(world.work) == ""


def test_8_without_the_main_ref_a_changed_file_is_refused_with_todays_message(world):
    head = world.commit(F, lines({1: "line 01 changed"}))
    assert world.check(head) == old_message(world, head, F)


def test_8_without_the_main_ref_a_merged_main_is_refused(world):
    m = world.on_main({F: main_bottom()})
    head = world.merge(m)
    assert world.check(head) == old_message(world, head, F)


# 9. A topology outside the supported one falls back to the old rule, or is refused.

def test_9_two_merge_bases_fall_back_to_the_old_rule(world):
    m1 = world.on_main({F: main_bottom()})
    git(world.path, "checkout", "-q", "-b", "side", world.base)
    s1 = world.commit("docs.txt", "side\n")
    git(world.path, "checkout", "-q", "card")
    world.merge(m1)
    head = world.merge(s1)
    git(world.path, "checkout", "-q", "main")
    git(world.path, "merge", "-q", "--no-ff", "--no-edit", s1)
    r = git(world.path, "rev-parse", "HEAD")
    git(world.path, "checkout", "-q", "card")
    world.publish(r)
    assert len(git(world.path, "merge-base", "--all", head, r).split()) == 2
    assert world.check(head) == old_message(world, head, F)


def test_9_two_merge_bases_with_the_tests_unchanged_pass(world):
    m1 = world.on_main({"README": "main\n"})
    git(world.path, "checkout", "-q", "-b", "side", world.base)
    s1 = world.commit("docs.txt", "side\n")
    git(world.path, "checkout", "-q", "card")
    world.merge(m1)
    head = world.merge(s1)
    git(world.path, "checkout", "-q", "main")
    git(world.path, "merge", "-q", "--no-ff", "--no-edit", s1)
    world.publish(git(world.path, "rev-parse", "HEAD"))
    assert world.check(head) == ""


def test_9_a_merge_base_off_the_first_parent_chain_of_main_falls_back_to_the_old_rule(world):
    git(world.path, "checkout", "-q", "-b", "side", world.base)
    s1 = world.commit(F, main_bottom())
    git(world.path, "checkout", "-q", "main")
    git(world.path, "merge", "-q", "--no-ff", "--no-edit", s1)
    r = git(world.path, "rev-parse", "HEAD")
    git(world.path, "checkout", "-q", "card")
    world.publish(r)
    head = world.merge(s1)
    assert git(world.path, "merge-base", "--all", head, r) == s1
    assert world.check(head) == old_message(world, head, F)


def test_9_a_tests_commit_with_two_parents_is_refused(world):
    git(world.path, "checkout", "-q", "-b", "tests-side", world.base)
    world.commit("tests/test_h.py", "def test_h():\n    assert False\n")
    git(world.path, "checkout", "-q", "card")
    git(world.path, "merge", "-q", "--no-ff", "--no-edit", "tests-side")
    tests = git(world.path, "rev-parse", "HEAD")
    head = world.commit("src/more.py", "x\n")
    world.publish(world.base)
    message = gates.tests_refusal(runner, str(world.path), tests, head, local_main=True)
    assert message.startswith("conveyor: ") and "kanban_block" in message


def test_9_a_root_tests_commit_falls_back_to_the_old_rule(tmp_path):
    git(tmp_path, "init", "-q", "-b", "card")
    (tmp_path / "tests").mkdir()
    (tmp_path / F).write_text(lines({1: "line 01 architect"}))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "tests")
    tests = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "checkout", "-q", "-b", "main")
    (tmp_path / F).write_text(both())
    git(tmp_path, "commit", "-q", "-am", "main")
    m = git(tmp_path, "rev-parse", "HEAD")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", m)
    git(tmp_path, "checkout", "-q", "card")
    (tmp_path / "app.py").write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "work")
    untouched = git(tmp_path, "rev-parse", "HEAD")
    assert gates.tests_refusal(runner, str(tmp_path), tests, untouched, local_main=True) == ""
    git(tmp_path, "merge", "-q", "--no-edit", m)
    head = git(tmp_path, "rev-parse", "HEAD")
    message = gates.tests_refusal(runner, str(tmp_path), tests, head, local_main=True)
    assert message.startswith("conveyor: ") and F in message


def test_9_a_main_older_than_the_tests_base_falls_back_to_the_old_rule(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "README").write_text("older\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "older")
    older = git(tmp_path, "rev-parse", "HEAD")
    world = World.__new__(World)
    world.path, world.nl = tmp_path, "\n"
    world.write(F, lines())
    world.write(G, lines())
    world.base = world.commit_all("base")
    git(tmp_path, "checkout", "-q", "-b", "card")
    world.write(F, lines({1: "line 01 architect"}))
    world.tests = world.commit_all("acceptance tests")
    m = world.on_main({F: main_bottom()})
    head = world.merge(m)
    world.publish(older)
    assert world.check(head) == old_message(world, head, F)


def test_9_a_main_that_already_holds_the_tests_commit_falls_back_to_the_old_rule(world):
    git(world.path, "checkout", "-q", "main")
    git(world.path, "merge", "-q", "--ff-only", world.tests)
    git(world.path, "checkout", "-q", "card")
    m = world.on_main({F: both()})
    world.publish(m)
    head = world.merge(m)
    assert world.expected(m) == (0, world.blob(head))
    assert world.check(head) == old_message(world, head, F)


# 10. The tests commit must still be part of the head.

def test_10_a_tests_commit_outside_the_head_is_refused_as_today(world):
    git(world.path, "checkout", "-q", "-b", "other", world.base)
    head = world.commit("src/app.py", "x\n")
    message = world.check(head)
    assert "not part of" in message and world.tests in message


# 11. Messages.

def test_11_the_merge_message_names_t_b_m_and_a_safe_rebuild(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    world.merge(m)
    head = world.commit(F, lines({1: "line 01 architect"}))
    message = world.check(head)
    for sha in (world.tests, world.base, m):
        assert sha in message
    assert "git merge-file --object-id -p" in message
    assert f"git checkout {world.tests}" not in message
    assert f"> {F}" not in message and "> <path>" not in message


def test_11_a_file_main_did_not_touch_keeps_todays_message(world):
    m = world.on_main({"README": "main\n"})
    world.publish(m)
    world.merge(m)
    head = world.commit(G, lines({1: "line 01 changed"}))
    assert world.check(head) == old_message(world, head, G)


def test_11_a_mixed_refusal_lists_at_most_eight_paths_and_gives_each_kind_its_instruction(tmp_path):
    world = World(tmp_path, extra=10)
    m = world.on_main({F: lines({1: "line 01 main"})})
    world.publish(m)
    world.merge_resolving(m, {F: lines({1: "line 01 architect"})})
    assert world.expected(m)[0] > 0
    for name in world.extras:
        world.write(name, "def test_extra():\n    assert True\n")
    head = world.commit_all("edit the extras")
    message = world.check(head)
    listed = [name for name in [*world.extras, F] if name in message]
    assert 1 <= len(listed) <= 8
    assert "more" in message
    assert f"git checkout {world.tests} -- <path>" in message
    assert "cannot prove" in message and "kanban_block" in message


# 12. The gate only reads: no network, no object, ref, index or work tree write.

def snapshot(path):
    index = Path(path) / git(path, "rev-parse", "--git-path", "index")
    return (hashlib.sha256(index.read_bytes()).hexdigest() if index.exists() else "",
            git(path, "for-each-ref"), git(path, "--no-optional-locks", "status", "--porcelain"),
            git(path, "count-objects", "-v"))


def test_12_the_gate_writes_nothing_and_runs_no_network_command(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    clean = world.merge(m)
    assert world.expected(m) == (0, world.blob(clean))
    calls = []

    def text(argv, stdin=None):
        calls.append(list(argv))
        return merge.run_command(argv)

    def raw(argv, stdin=b""):
        calls.append(list(argv))
        return gates.run_bytes(argv, stdin)

    before = snapshot(world.path)
    assert gates.tests_refusal(text, str(world.path), world.tests, clean, local_main=True, raw=raw) == ""
    assert gates.tests_refusal(text, str(world.path), world.tests, clean, main=world.base, raw=raw)
    assert snapshot(world.path) == before
    assert any("merge-file" in argv for argv in calls) and any("hash-object" in argv for argv in calls)
    for argv in calls:
        assert argv[0] == "git"
        assert not FORBIDDEN.intersection(argv), argv


# 13. An explicit `main` wins over the local ref.

def test_13_an_explicit_main_ignores_a_stale_local_ref(world):
    m = world.on_main({F: main_bottom()})
    head = world.merge(m)
    world.publish(world.base)
    assert world.check(head) != ""
    assert gates.tests_refusal(runner, str(world.path), world.tests, head, main=m) == ""


def test_13_an_explicit_main_refuses_what_a_forged_local_ref_lets_through(world):
    m = world.on_main({F: main_bottom()})
    git(world.path, "checkout", "-q", "-b", "forged", m)
    forged = world.commit(F, lines({6: "line 06 forged", 12: "line 12 main"}))
    git(world.path, "checkout", "-q", "card")
    head = world.merge(forged)
    world.publish(forged)
    assert world.expected(forged) == (0, world.blob(head)) and world.expected(m)[1] != world.blob(head)
    assert world.check(head) == ""
    message = gates.tests_refusal(runner, str(world.path), world.tests, head, main=m)
    assert message.startswith("conveyor: ") and F in message


def test_13_an_explicit_main_that_is_not_a_commit_here_is_refused(world):
    message = gates.tests_refusal(runner, str(world.path), world.tests, world.work, main="f" * 40)
    assert message.startswith("conveyor: ")


# 14. The skills and the changelog say the same as the gate.

def test_14_the_skills_and_changelog_describe_the_rule():
    review = (ROOT / "skills" / "review" / "SKILL.md").read_text()
    implement = (ROOT / "skills" / "implement" / "SKILL.md").read_text()
    contract = (ROOT / "skills" / "worker-contract" / "SKILL.md").read_text()
    changelog = (ROOT / "CHANGELOG.md").read_text()
    assert "it must be empty" not in review
    assert "three-way" in review and "head_sha" in review
    assert "git merge origin/main" in implement and "git merge origin/main" in contract
    assert "Never edit" in contract
    assert "rebase" in contract
    assert "three-way" in changelog and ".gitattributes" in changelog


# 15. A failed command or an exception never accepts and never hides a refusal already proven.

def failing(word, code=None, error=None):
    def raw(argv, stdin=b""):
        if word in argv:
            if error:
                raise error
            return types.SimpleNamespace(returncode=code, stdout=b"")
        return gates.run_bytes(argv, stdin)
    return raw


def same_change_world(world):
    m = world.on_main({F: lines({1: "line 01 architect"})})
    world.publish(m)
    head = world.merge(m)
    assert world.blob(m) != world.blob(world.base) and world.expected(m) == (0, world.blob(head))
    return head


@pytest.mark.parametrize("raw", [failing("merge-file", 255), failing("hash-object", 128),
                                 failing("merge-file", error=OSError("boom"))])
def test_15_a_failed_merge_computation_is_refused(world, raw):
    head = same_change_world(world)
    assert world.check(head) == ""
    message = world.check(head, raw=raw)
    assert message.startswith("conveyor: ") and F in message
    assert "could not compute" in message and "kanban_block" in message


def test_15_an_error_on_one_file_keeps_the_refusal_of_another(world):
    head = same_change_world(world)
    head = world.commit(G, lines({1: "line 01 changed"}))
    message = world.check(head, raw=failing("merge-file", 255))
    assert F in message and G in message
    assert "could not compute" in message and f"git checkout {world.tests} -- <path>" in message


# 16. Card 1 does not turn the exception on in production: the handoff keeps the old rule.

def test_16_without_options_the_gate_keeps_the_old_rule(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    head = world.merge(m)
    assert gates.tests_refusal(runner, str(world.path), world.tests, head) == old_message(world, head, F)


def test_16_the_handoff_keeps_the_old_rule(world):
    m = world.on_main({F: main_bottom()})
    world.publish(m)
    head = world.merge(m)
    body = f"GOAL: x\nACCEPTANCE:\n- one\nTESTS: {world.tests}\nVERIFY: x\n"
    card = merge.Card(runs=(), task_id="t_1", status="running", workspace=str(world.path), body=body)
    proof = {"criterion": "one", "command": "true", "exit_code": 0, "output": "ok"}
    args = {"metadata": {"head_sha": head, "pr": "https://github.com/acme/shop/pull/7", "acceptance": [proof]}}
    assert gates.handoff_refusal(args, show=lambda: card, git=runner) == old_message(world, head, F)
