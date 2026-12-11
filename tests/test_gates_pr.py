"""Entrega sem PR 1/2: the handoff gate refuses a code handoff whose metadata.pr is not a GitHub pull request URL.

A handoff with `metadata.head_sha` is a code handoff. The merge queue takes the pull request from it, so a
code handoff without one ends approved and never merged. The gate refuses it before anything is read.
"""

import json
import re
import subprocess
from pathlib import Path

import pytest

from conftest import terminal_result
from conveyor import gates, merge

ROOT = Path(__file__).resolve().parent.parent
URL = "https://github.com/acme/shop/pull/7"
FORM = "https://github.com/<owner>/<repo>/pull/<number>"
ABSENT = ("conveyor: the handoff has no pull request. Push the card's branch, open the pull request against main, "
          "and call kanban_request_review again with metadata.pr set to its URL in the exact form "
          "https://github.com/<owner>/<repo>/pull/<number>.")
INVALID = ("conveyor: metadata.pr is not a pull request URL in the exact form "
           "https://github.com/<owner>/<repo>/pull/<number>. Call kanban_request_review again with that URL in "
           "metadata.pr.")

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
BRIEF = """GOAL: add the greeter
SCOPE: src/
OUT OF SCOPE: docs/
ACCEPTANCE:
- `greet Ana` prints "Hello, Ana" and exits 0 (proof: python3 src/greet.py Ana, expect Hello, Ana)
FAKES: none
TESTS: {tests}
VERIFY: python3 -m pytest -q
"""
GOOD = [{"criterion": "greet Ana prints Hello, Ana", "command": "python3 src/greet.py Ana", "exit_code": 0,
         "output": "Hello, Ana"}]


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, env=GIT_ENV,
                          check=True).stdout.strip()


def runner(argv, stdin=None):
    return merge.run_command(argv)


class Repo:
    def __init__(self, path):
        self.path = path
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        (path / "README").write_text("base\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "base")
        git(path, "checkout", "-q", "-b", "card")
        (path / "tests").mkdir()
        (path / "tests" / "test_greet.py").write_text("def test_it():\n    assert False\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "tests")
        self.tests = git(path, "rev-parse", "HEAD")
        (path / "src").mkdir()
        (path / "src" / "greet.py").write_text("print('Hello')\n")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "greet")
        self.head = git(path, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo")


def card_json(body, workspace):
    return json.dumps({"task": {"id": "t_1", "status": "running", "body": body, "workspace_path": str(workspace)},
                       "runs": []})


def never():
    raise AssertionError("the gate read the card before it checked the pull request")


def code_handoff(head="a" * 40, **metadata):
    return {"summary": "s", "metadata": {"head_sha": head, "acceptance": GOOD, "not_verified": [], **metadata}}


# 1. No pull request: refused with ABSENT, before the card is read.

@pytest.mark.parametrize("extra", [{}, {"pr": ""}, {"pr": "   "}, {"pr": None}, {"pr": 7}, {"pr": [URL]}],
                         ids=["missing", "empty", "spaces", "none", "number", "list"])
def test_absent_pr_is_refused_with_the_absent_message(extra):
    assert gates.handoff_refusal(code_handoff(**extra), show=never, git=runner) == ABSENT


def test_absent_pr_in_json_text_metadata_is_refused_too():
    args = {"summary": "s", "metadata": json.dumps({"head_sha": "a" * 40, "acceptance": GOOD})}
    assert gates.handoff_refusal(args, show=never, git=runner) == ABSENT


def test_order_no_pr_and_no_proof_gives_the_pr_message_and_never_reads_the_card():
    message = gates.handoff_refusal({"summary": "s", "metadata": {"head_sha": "a" * 40}}, show=never, git=runner)
    assert message == ABSENT


def test_order_a_valid_pr_still_checks_the_proof_before_the_card():
    message = gates.handoff_refusal({"summary": "s", "metadata": {"head_sha": "a" * 40, "pr": URL}}, show=never,
                                    git=runner)
    assert "metadata.acceptance" in message and message != ABSENT


# 2. A pull request that is not in the exact form: refused with INVALID, which never repeats the value.

@pytest.mark.parametrize("value", [
    "#7",
    "acme/shop#7",
    "https://github.com/acme/shop/pull/7/files",
    "https://github.com/acme/shop/pull/7/",
    "http://github.com/acme/shop/pull/7",
    "https://github.com/acme/shop/pull/7?x=1",
    "https://github.com/acme/shop/issues/7",
    "https://gitlab.com/acme/shop/pull/7",
    "https://github.com/acme/shop/pull/seven",
])
def test_invalid_pr_is_refused_with_the_invalid_message_and_no_echo(value):
    message = gates.handoff_refusal(code_handoff(pr=value), show=never, git=runner)
    assert message == INVALID
    assert value not in message and FORM in message


# 3. A valid pull request with the proof and the tests in order passes; a document handoff is left alone.

def test_valid_url_with_proof_and_tests_in_order_passes(repo):
    body = BRIEF.format(tests=repo.tests)
    card = merge.parse_card(card_json(body, repo.path))
    assert gates.handoff_refusal(code_handoff(repo.head, pr=URL), show=lambda: card, git=runner) == ""


def test_valid_url_with_spaces_around_it_passes(repo):
    body = BRIEF.format(tests=repo.tests)
    card = merge.parse_card(card_json(body, repo.path))
    assert gates.handoff_refusal(code_handoff(repo.head, pr=f"  {URL} "), show=lambda: card, git=runner) == ""


@pytest.mark.parametrize("args", [
    {"summary": "s", "metadata": {"acceptance": GOOD}},
    {"summary": "s", "metadata": {"pr": "#7"}},
    {"summary": "s", "metadata": {"head_sha": "", "pr": ""}},
    {"summary": "s"},
])
def test_document_handoff_without_head_sha_passes_without_reading_the_card(args):
    assert gates.handoff_refusal(args, show=never, git=runner) == ""


# 4. A relay at the same head without metadata.pr is refused by the hook, not filled from the chain file.

class HookContext:
    def __init__(self, repo, body, review_chain):
        self.repo, self.body, self.profile_name = repo, body, "impl"
        self.settings = {"review_chain": list(review_chain)}
        self.hooks = {}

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
        return subprocess.CompletedProcess(argv, 0, card_json(self.body, self.repo.path), "")

    def dispatch_tool(self, name, args):
        return terminal_result(self.read, args)


def test_relay_without_pr_is_blocked_by_the_hook(plugin, home, monkeypatch, repo):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    home.add("impl", auto_load=["conveyor:worker-contract", "conveyor:implement"])
    pinned = plugin.chain.Chain("impl", ("qa", "sec"), repo.head, ("qa",), URL)
    monkeypatch.setattr(plugin.chain, "read_chain", lambda path: pinned)
    ctx = HookContext(repo, BRIEF.format(tests=repo.tests), ("qa", "sec"))
    plugin.register(ctx)
    hook = ctx.hooks["pre_tool_call"]

    relay_with_pr = hook(tool_name="kanban_request_review", args=code_handoff(repo.head, pr=URL))
    assert relay_with_pr["action"] == "modify" and relay_with_pr["args"]["reviewer"] == "sec"

    relay_without_pr = hook(tool_name="kanban_request_review", args=code_handoff(repo.head))
    assert relay_without_pr["action"] == "block"
    assert relay_without_pr["message"] == ABSENT


# 5. The skills, the docs, the changelog and the floor probe say the new rule.

def read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_text_the_implement_skill_makes_the_pull_request_mandatory():
    implement = read("skills", "implement", "SKILL.md")
    assert "When the brief or the repository's `AGENTS.md` says that the repository works through pull requests" \
        not in implement
    assert "Every code card goes through a pull request." in implement
    assert "metadata.pr" in implement


def test_text_the_worker_contract_requires_pr_with_head_sha():
    contract = read("skills", "worker-contract", "SKILL.md")
    row = next(line for line in contract.splitlines() if line.startswith("| `pr` |"))
    assert "when one exists" not in row
    assert "Required in every handoff with `head_sha`" in row


def test_text_the_review_chain_doc_says_a_relay_without_pr_is_refused():
    doc = read("docs", "review-chain.md")
    for stale in ("adds the pull request of the last handoff when the call has none",
                  "conveyor adds it to `metadata.pr` when the call has none",
                  "conveyor adds it when the call has no `metadata.pr`",
                  "hands over no pull request, and the merge queue rejects the card with `bad-pr-url`"):
        assert stale not in doc, stale
    assert "A relay without `metadata.pr` is refused" in doc


def test_text_the_changelog_names_the_rule():
    assert "without `metadata.pr`" in read("CHANGELOG.md")


def test_probe_the_floor_probe_handoff_carries_a_valid_pr():
    source = read("acceptance", "floor_probe.py")
    start = source.index("def check_handoff")
    end = source.find("\n    def ", start + 1)
    body = source[start:end if end != -1 else len(source)]
    found = re.search(r'"pr":\s*"(https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]+)"', body)
    assert found, "check_handoff sends a code handoff with no valid metadata.pr"


def test_rename_the_gate_and_the_queue_share_one_public_pattern():
    assert not hasattr(merge, "_PR_URL")
    assert gates.PR_URL is merge.PR_URL
    assert merge.PR_URL.pattern == r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/([0-9]+)$"
