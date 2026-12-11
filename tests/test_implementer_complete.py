# Acceptance tests frozen by the Architect for card t_eeb2a868 (TESTS recommitted with the test_chain fix).
"""Acceptance tests for "Implementer sem complete 1/1": the implementer never completes a card.

In a Kanban worker session, `kanban_complete` on the worker's own card by a profile that has the implement
role and not the review role is blocked with one fixed message. The rule reads only the profile's role: no
card read, no dispatch. A profile whose role cannot be read is left to the completion check that follows.
"""

import json
import subprocess

import pytest

from conveyor import chain

SHA = "a" * 40
URL = "https://github.com/acme/shop/pull/7"
RUN = "42"
SHOW = ["hermes", "kanban", "--board", "shop", "show", "t_1", "--json"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
BOTH = ["conveyor:worker-contract", "conveyor:implement", "conveyor:review"]
OK = '{"ok": true, "task_id": "t_1", "status": "ready"}'
MESSAGE = ("conveyor: the implementer never completes a card; call kanban_request_review with metadata.head_sha, "
           "metadata.pr and metadata.acceptance (the last reviewer completes it)")
BLOCKED = {"action": "block", "message": MESSAGE}
HANDOFF = {"id": 41, "profile": "impl", "outcome": "review_requested", "ended_at": 1700000000,
           "metadata": {"pr": URL, "head_sha": SHA, "conveyor_required": {"chain": ["qa", "sec"], "head_sha": SHA}}}
CURRENT = {"id": 42, "profile": "qa", "ended_at": None}
WITH_HANDOFF = json.dumps({"task": {"id": "t_1", "status": "running"}, "runs": [HANDOFF, CURRENT]})
DOCUMENT_CARD = json.dumps({"task": {"id": "t_1", "status": "running", "body": "Card de documento\nGOAL: x"},
                            "runs": [{"id": 42, "profile": "impl", "ended_at": None}]})
FRESH = {"implementer": "impl", "chain": ["qa", "sec"], "head_sha": SHA, "approvals": [], "pr": URL}
APPROVED = {"review_outcome": "approved", "approved_head_sha": SHA}
RELAYED = {
    "action": "block",
    "message": f"conveyor recorded your approval at {SHA} and returned the card to the implementer, "
               "who hands it to sec. Your run is over: call no other Kanban tool and stop.",
}


class FakeContext:
    def __init__(self, profile_name, runner, source="kanban"):
        self.profile_name, self.source, self.runner = profile_name, source, runner
        self.hooks, self.dispatched, self.terminal = {}, [], []

    def register_skill(self, name, path):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        pass

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        pass

    def get_config(self, key, default=None):
        return {"review_chain": ["qa", "sec"]}.get(key, default)

    def session_source(self):
        return self.source

    def read(self, argv, timeout):
        return self.runner(argv, timeout)

    def dispatch_tool(self, name, args):
        self.dispatched.append((name, args))
        return OK


class FakeRunner:
    def __init__(self):
        self.calls, self.stdout = [], WITH_HANDOFF

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        return subprocess.CompletedProcess(argv, 0, self.stdout, "")


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture(autouse=True)
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=IMPLEMENT)
    home.add("both", auto_load=BOTH)
    home.add("other", auto_load=[])
    for name in ("qa", "sec"):
        home.add(name, auto_load=REVIEW)


@pytest.fixture(autouse=True)
def worker(monkeypatch):
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_1")
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "shop")
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", RUN)


@pytest.fixture(autouse=True)
def gates_pass(plugin, monkeypatch):
    """The handoff gates have their own tests; here the completion rule is under test."""
    monkeypatch.setattr(plugin.gates, "handoff_refusal", lambda *a, **k: "")


@pytest.fixture
def make(plugin, runner):
    def build(profile, source="kanban"):
        ctx = FakeContext(profile, runner, source)
        plugin.register(ctx)
        return ctx
    return build


def state_file():
    return chain.chains_dir() / "shop--t_1.json"


def write_state(data):
    state_file().parent.mkdir(parents=True, exist_ok=True)
    state_file().write_text(json.dumps(data))


def complete(ctx, **extra):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_complete",
                                      args={"summary": "s", "metadata": APPROVED, **extra})


def test_the_implementer_completing_its_card_is_blocked_with_the_handoff_instruction(make, runner):
    write_state(FRESH)
    impl = make("impl")
    assert complete(impl) == BLOCKED
    assert runner.calls == []
    assert impl.dispatched == []
    assert impl.terminal == []


def test_the_block_names_the_own_card_when_the_task_id_is_given(make, runner):
    impl = make("impl")
    assert complete(impl, task_id="t_1") == BLOCKED
    assert runner.calls == []


def test_the_implementer_is_blocked_whatever_the_card_holds(make, runner):
    """A card with no handoff, a document card, or no chain file: the rule never reads the card."""
    runner.stdout = DOCUMENT_CARD
    impl = make("impl")
    assert complete(impl) == BLOCKED
    assert runner.calls == []
    assert not state_file().exists()


def test_the_reviewer_completes_as_before_and_the_relay_still_happens(make, runner):
    write_state(FRESH)
    qa = make("qa")
    assert complete(qa) == RELAYED
    assert qa.dispatched == [("kanban_request_changes", {
        "task_id": "t_1", "reason": f"conveyor: approved by qa at {SHA}; the implementer hands the card to sec"})]
    assert runner.calls == [(SHOW, 12)]


def test_the_last_reviewer_still_gets_the_chain_proof(make, runner):
    write_state({**FRESH, "approvals": ["qa"]})
    sec = make("sec")
    assert complete(sec) == {"action": "modify", "args": {"metadata": {
        **APPROVED, "conveyor_chain": {"chain": ["qa", "sec"], "head_sha": SHA, "approvals": ["qa", "sec"]}}}}
    assert sec.dispatched == []


@pytest.mark.parametrize("source", ["cli", ""])
def test_outside_a_kanban_worker_session_the_implementer_completes_untouched(make, runner, source):
    write_state(FRESH)
    assert complete(make("impl", source=source)) is None
    assert runner.calls == []


def test_a_profile_with_no_conveyor_role_is_left_to_the_chain_check(make, runner):
    write_state(FRESH)
    other = make("other")
    directive = complete(other)
    assert directive["action"] == "block"
    assert directive["message"].startswith("conveyor: the implementer handed this card to the review chain qa, sec, "
                                            "and other is not in it")
    assert directive != BLOCKED


def test_a_completion_of_another_card_passes_through(make, runner):
    write_state(FRESH)
    assert complete(make("impl"), task_id="t_2") is None
    assert runner.calls == []


def test_a_session_with_no_card_of_its_own_passes_through(make, runner, monkeypatch):
    monkeypatch.delenv("HERMES_KANBAN_TASK")
    assert complete(make("impl")) is None
    assert runner.calls == []


@pytest.mark.parametrize("broken", ["missing", "unreadable"])
def test_a_profile_whose_role_cannot_be_read_is_left_to_the_completion_check(make, runner, home, broken):
    directory = home.root / "profiles" / "impl"
    if broken == "missing":
        (directory / "config.yaml").unlink()
    else:
        (directory / "config.yaml").write_text("skills: [unclosed\n", encoding="utf-8")
    runner.stdout = json.dumps({"task": {"id": "t_1", "status": "running"},
                                "runs": [{"id": 42, "profile": "impl", "ended_at": None}]})
    impl = make("impl")
    assert complete(impl) is None
    assert runner.calls == [(SHOW, 12)]
    assert impl.dispatched == []


def test_a_profile_with_both_roles_is_left_to_the_chain_check(make, runner):
    write_state(FRESH)
    both = make("both")
    directive = complete(both)
    assert directive != BLOCKED
    assert directive["action"] == "block"
    assert directive["message"].startswith("conveyor: the implementer handed this card to the review chain qa, sec, "
                                            "and both is not in it")


def test_the_implementer_can_still_hand_the_card_over(make, runner):
    impl = make("impl")
    directive = impl.hooks["pre_tool_call"](
        tool_name="kanban_request_review", args={"summary": "s", "metadata": {"pr": URL, "head_sha": SHA}})
    assert directive is not None and directive["action"] == "modify"
    assert directive["args"]["reviewer"] == "qa"


@pytest.mark.parametrize("tool, args", [
    ("kanban_block", {"reason": "the brief is missing GOAL"}),
    ("kanban_request_changes", {"reason": "conveyor: approved by qa at " + SHA + "; the implementer hands the card to sec"}),
    ("kanban_comment", {"body": "a note"}),
])
def test_the_implementer_keeps_its_other_kanban_tools(make, runner, tool, args):
    impl = make("impl")
    directive = impl.hooks["pre_tool_call"](tool_name=tool, args=args)
    assert directive is None or MESSAGE not in json.dumps(directive)
    assert impl.dispatched == []


def test_the_gate_is_a_public_function_of_chain(plugin):
    assert callable(getattr(chain, "implementer_complete", None))
