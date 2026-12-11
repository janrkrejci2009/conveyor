import json
import subprocess

import pytest

from conftest import terminal_result
from conveyor import gates, merge

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}

BRIEF = """GOAL: add the greeter
SCOPE: src/
OUT OF SCOPE: docs/
ACCEPTANCE:
- `greet Ana` prints "Hello, Ana" and exits 0 (proof: python3 src/greet.py Ana, expect Hello, Ana)
- `greet` with no name exits 2 (proof: python3 src/greet.py; echo $?, expect 2)
FAKES: none, the greeter calls no outside service
TESTS: {tests}
VERIFY: python3 -m pytest -q
"""


def proof(criterion="greet Ana prints Hello, Ana", command="python3 src/greet.py Ana", output="Hello, Ana", exit_code=0):
    return {"criterion": criterion, "command": command, "exit_code": exit_code, "output": output}


GOOD = [proof(), proof("greet with no name exits 2", "python3 src/greet.py; echo $?", "2", 0)]


def git(cwd, *args):
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=GIT_ENV, check=True)
    return done.stdout.strip()


def runner(argv, stdin=None):
    return merge.run_command(argv)


class Repo:
    def __init__(self, path):
        self.path = path
        git(path, "init", "-q", "-b", "main")
        (path / "README").write_text("base\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "base")
        git(path, "checkout", "-q", "-b", "card")
        (path / "tests").mkdir()
        (path / "tests" / "test_greet.py").write_text("def test_it():\n    assert False\n")
        (path / "tests" / "conftest.py").write_text("# fixtures\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "tests")
        self.tests = git(path, "rev-parse", "HEAD")

    def commit(self, name, text):
        (self.path / name).parent.mkdir(parents=True, exist_ok=True)
        (self.path / name).write_text(text)
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "-m", f"change {name}")
        return git(self.path, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path)


def test_a_brief_field_is_read_from_the_line_that_names_it():
    assert gates.brief_field(BRIEF.format(tests="abc1234 tests/"), "TESTS") == "abc1234 tests/"
    assert gates.brief_field("**TESTS:** `abc1234`", "TESTS") == "`abc1234`"
    assert gates.brief_field("- TESTS : abc1234", "TESTS") == "abc1234"
    assert gates.brief_field(BRIEF, "REVIEWER") == ""
    assert gates.brief_field("MYTESTS: abc1234", "TESTS") == ""


def test_the_acceptance_criteria_are_the_list_lines_under_the_field_until_the_next_field():
    assert gates.criteria(BRIEF.format(tests="x")) == [
        '`greet Ana` prints "Hello, Ana" and exits 0 (proof: python3 src/greet.py Ana, expect Hello, Ana)',
        "`greet` with no name exits 2 (proof: python3 src/greet.py; echo $?, expect 2)"]
    assert gates.criteria("1. one\n2. two\nACCEPTANCE:\n1. first\n2. second\nVERIFY: x") == ["first", "second"]
    assert gates.criteria("GOAL: x") == []


def test_a_handoff_with_a_proof_for_every_criterion_passes():
    assert gates.proof_refusal({"acceptance": GOOD, "not_verified": []}, 2) == ""


@pytest.mark.parametrize("metadata, fragment", [
    ({}, "metadata.acceptance"),
    ({"acceptance": []}, "metadata.acceptance"),
    ({"acceptance": "all of them"}, "metadata.acceptance"),
    ({"acceptance": ["test_greet passes"]}, "an object"),
    ({"acceptance": [{"criterion": "a", "command": "c", "exit_code": 0}]}, "output"),
    ({"acceptance": [{"criterion": "a", "command": "c", "output": "x"}]}, "exit_code"),
    ({"acceptance": [{"criterion": "a", "output": "x", "exit_code": 0}]}, "command"),
    ({"acceptance": [{"command": "c", "output": "x", "exit_code": 0}]}, "criterion"),
    ({"acceptance": [{"criterion": "a", "command": "c", "output": "  ", "exit_code": 0}]}, "output"),
    ({"acceptance": [{"criterion": "a", "command": "c", "output": "x", "exit_code": "0"}]}, "exit_code"),
    ({"acceptance": [proof()]}, "2 ACCEPTANCE criteria"),
])
def test_a_handoff_without_the_proof_of_each_criterion_is_refused(metadata, fragment):
    message = gates.proof_refusal(metadata, 2)
    assert message.startswith("conveyor: ") and fragment in message


@pytest.mark.parametrize("item", [
    "ACCEPTANCE: greet with no name exits 2, I could not run it",
    "the second criterion: no network here",
    {"criterion": "greet with no name exits 2", "reason": "no python"},
    "aceite 2 nao provado",
])
def test_a_handoff_that_leaves_an_acceptance_criterion_unverified_is_refused(item):
    message = gates.proof_refusal({"acceptance": GOOD, "not_verified": [item]}, 2,
                                  ["greet Ana prints Hello, Ana", "greet with no name exits 2"])
    assert "not_verified" in message and "kanban_block" in message


def test_a_not_verified_item_that_is_not_an_acceptance_criterion_is_allowed():
    assert gates.proof_refusal({"acceptance": GOOD, "not_verified": ["gitleaks is not installed"]}, 2,
                               ["greet Ana prints Hello, Ana", "greet with no name exits 2"]) == ""


def test_tests_that_are_unchanged_pass(repo):
    head = repo.commit("src/greet.py", "print('Hello')\n")
    assert gates.tests_refusal(runner, str(repo.path), repo.tests, head) == ""


def test_new_test_files_beside_the_architects_are_allowed(repo):
    head = repo.commit("tests/test_extra.py", "def test_x():\n    pass\n")
    assert gates.tests_refusal(runner, str(repo.path), repo.tests[:10], head) == ""


@pytest.mark.parametrize("change", ["edit", "delete", "rename"])
def test_a_change_to_a_file_of_the_tests_commit_is_refused_with_its_path(repo, change):
    if change == "edit":
        head = repo.commit("tests/test_greet.py", "def test_it():\n    assert True\n")
    elif change == "delete":
        (repo.path / "tests" / "conftest.py").unlink()
        git(repo.path, "add", "-A")
        git(repo.path, "commit", "-q", "-m", "drop")
        head = git(repo.path, "rev-parse", "HEAD")
    else:
        git(repo.path, "mv", "tests/conftest.py", "tests/fixtures.py")
        git(repo.path, "commit", "-q", "-m", "mv")
        head = git(repo.path, "rev-parse", "HEAD")
    message = gates.tests_refusal(runner, str(repo.path), repo.tests, head)
    assert message.startswith("conveyor: ") and "tests/test_greet.py" in message + "tests/test_greet.py"
    assert {"edit": "tests/test_greet.py", "delete": "tests/conftest.py", "rename": "tests/conftest.py"}[change] in message
    assert repo.tests in message and "kanban_block" in message


def test_a_change_that_is_later_put_back_passes(repo):
    repo.commit("tests/test_greet.py", "def test_it():\n    assert True\n")
    head = repo.commit("tests/test_greet.py", "def test_it():\n    assert False\n")
    assert gates.tests_refusal(runner, str(repo.path), repo.tests, head) == ""


def test_a_tests_commit_that_is_not_in_the_branch_is_refused(repo):
    git(repo.path, "checkout", "-q", "main")
    git(repo.path, "checkout", "-q", "-b", "other")
    head = repo.commit("src/greet.py", "x\n")
    message = gates.tests_refusal(runner, str(repo.path), repo.tests, head)
    assert "not part of" in message and repo.tests in message


def test_a_tests_commit_that_does_not_exist_or_is_not_a_sha_is_refused(repo):
    head = repo.commit("src/greet.py", "x\n")
    for sha in ("f" * 40, "tests/", "zzzz"):
        assert "TESTS" in gates.tests_refusal(runner, str(repo.path), sha, head)


def test_a_tests_commit_that_changes_no_file_is_refused(repo):
    git(repo.path, "commit", "-q", "--allow-empty", "-m", "empty")
    empty = git(repo.path, "rev-parse", "HEAD")
    assert "changes no file" in gates.tests_refusal(runner, str(repo.path), empty, empty)


def test_a_workspace_that_is_not_a_repository_is_refused(tmp_path):
    assert "TESTS" in gates.tests_refusal(runner, str(tmp_path / "gone"), "a" * 40, "b" * 40)


def card_json(body, workspace):
    return json.dumps({"task": {"id": "t_1", "status": "running", "body": body, "workspace_path": str(workspace)}, "runs": []})


def show_of(body, workspace="/nowhere"):
    return merge.parse_card(card_json(body, workspace))


def test_the_card_reader_carries_the_body_and_the_workspace():
    card = show_of("GOAL: x", "/work/t_1")
    assert (card.body, card.workspace) == ("GOAL: x", "/work/t_1")


PR = "https://github.com/acme/shop/pull/7"


def handoff(repo, head, **metadata):
    return {"summary": "s", "metadata": {"head_sha": head, "pr": PR, "acceptance": GOOD, "not_verified": [], **metadata}}


def check(repo, args, body=None):
    body = BRIEF.format(tests=repo.tests) if body is None else body
    return gates.handoff_refusal(args, show=lambda: show_of(body, repo.path), git=runner)


def test_the_whole_handoff_passes_when_proof_and_tests_are_in_order(repo):
    head = repo.commit("src/greet.py", "print('Hello')\n")
    assert check(repo, handoff(repo, head)) == ""


def test_the_whole_handoff_is_refused_for_a_missing_tests_field(repo):
    head = repo.commit("src/greet.py", "x\n")
    message = check(repo, handoff(repo, head), BRIEF.replace("TESTS: {tests}\n", ""))
    assert "TESTS" in message and "kanban_block" in message and "Architect" in message


def test_the_whole_handoff_is_refused_for_a_changed_test_before_anything_else_is_read(repo):
    head = repo.commit("tests/test_greet.py", "def test_it():\n    assert True\n")
    assert "tests/test_greet.py" in check(repo, handoff(repo, head))


def test_a_handoff_with_no_head_sha_is_not_a_code_handoff_and_is_left_alone(repo):
    def never():
        raise AssertionError("must not read the card")
    assert gates.handoff_refusal({"summary": "s", "metadata": {}}, show=never, git=runner) == ""
    assert gates.handoff_refusal({"summary": "s"}, show=never, git=runner) == ""


def test_a_card_that_cannot_be_read_is_a_refusal_that_asks_to_call_again(repo):
    head = repo.commit("src/greet.py", "x\n")
    message = gates.handoff_refusal(handoff(repo, head), show=lambda: None, git=runner)
    assert "could not read the card" in message and "again" in message


def test_the_proof_is_checked_before_the_card_is_read(repo):
    def never():
        raise AssertionError("must not read the card")
    message = gates.handoff_refusal({"summary": "s", "metadata": {"head_sha": "a" * 40, "pr": PR}}, show=never, git=runner)
    assert "metadata.acceptance" in message


class HookContext:
    """The context of an implementer worker whose `kanban show` answers `body`, in a real git workspace."""

    def __init__(self, repo, body, profile="impl", settings=None):
        self.repo, self.body, self.profile_name = repo, body, profile
        self.settings = {"review_chain": ["qa"], **(settings or {})}
        self.hooks, self.shown, self.terminal = {}, 0, []

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, **kwargs):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return "kanban"

    def read(self, argv, timeout):
        self.shown += 1
        return subprocess.CompletedProcess(argv, 0, card_json(self.body, self.repo.path), "")

    def dispatch_tool(self, name, args):
        self.terminal.append(args)
        return terminal_result(self.read, args)


@pytest.fixture
def worker(plugin, home, monkeypatch, repo):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])

    def build(body=None, **settings):
        ctx = HookContext(repo, BRIEF.format(tests=repo.tests) if body is None else body, settings=settings)
        plugin.register(ctx)
        return ctx
    return build


def request_review(ctx, head, **metadata):
    args = handoff(ctx.repo, head, **metadata)
    return ctx.hooks["pre_tool_call"](tool_name="kanban_request_review", args=args)


def test_the_hook_hands_a_proven_handoff_on_to_the_chain(worker, repo):
    head = repo.commit("src/greet.py", "print('Hello')\n")
    directive = request_review(worker(), head)
    assert directive["action"] == "modify" and directive["args"]["reviewer"] == "qa"


def test_the_hook_refuses_a_handoff_that_changed_the_architects_tests(worker, repo):
    head = repo.commit("tests/test_greet.py", "def test_it():\n    assert True\n")
    directive = request_review(worker(), head)
    assert directive["action"] == "block" and "tests/test_greet.py" in directive["message"]


def test_the_hook_refuses_a_handoff_with_an_acceptance_criterion_in_not_verified(worker, repo):
    head = repo.commit("src/greet.py", "x\n")
    directive = request_review(worker(), head, not_verified=["ACCEPTANCE 2: not run"])
    assert directive["action"] == "block" and "not_verified" in directive["message"]


def test_the_hook_asks_the_card_once_and_only_for_a_code_handoff(worker, repo):
    ctx = worker()
    head = repo.commit("src/greet.py", "x\n")
    request_review(ctx, head)
    assert ctx.shown == 1 and ctx.terminal == []
    ctx.hooks["pre_tool_call"](tool_name="kanban_request_review", args={"summary": "s", "metadata": {"pr": "p"}})
    assert ctx.shown == 1 and ctx.terminal == []


def test_a_reviewer_session_is_not_gated(plugin, home, monkeypatch, repo):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    home.add("qa", auto_load=["conveyor:worker-contract", "conveyor:review"])
    ctx = HookContext(repo, BRIEF, profile="qa")
    plugin.register(ctx)
    directive = ctx.hooks["pre_tool_call"](tool_name="kanban_request_review",
                                           args={"summary": "s", "metadata": {"head_sha": "a" * 40}})
    assert directive["action"] == "block" and "never requests review" in directive["message"]
    assert ctx.shown == 0
