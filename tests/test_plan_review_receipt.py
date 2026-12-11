"""Acceptance tests for "Revisão de plano 1/2: gravar o recibo da revisão de plano".

Written by the Architect before the code (TDD). The developer must not change this file.

A plan-review round is a reviewer's card whose body carries `PLAN SERIES:` and `PLAN ROUND:`.
When the reviewer's Kanban worker completes its own round card, conveyor checks the round and,
after the completion succeeded, writes a write-once receipt under
`<hermes root>/plugin-data/conveyor/plan-reviews/<board>--<task>.json`.
The receipt carries every model attempt the worker process made (`pre_api_request` and
`pre_auxiliary_call`), so a later rule can tell which model family reviewed the plan.
Cards are read with `hermes kanban --board <board> show <id> --json` through the terminal tool.
All ids, texts and models below are fictitious.
"""

import hashlib
import json
import shlex

import pytest

BOARD = "b"
R1 = "t_a0000001"
R2 = "t_a0000002"
R2_OTHER = "t_a0000003"
DEV = "t_d0000001"
DEV2 = "t_d0000002"
RUN = 11
RUN2 = 12
MARKER = "SEGREDO-PLANO-123"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]


def sha(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def r1_body(series=R1, round_="1"):
    return (f"Card de documento: revisão de plano.\nPLAN SERIES: {series}\nPLAN ROUND: {round_}\n\n"
            f"Plano em prosa. {MARKER}\n")


def r2_body(series=R1, briefs=(DEV,), round_="2"):
    lines = "\n".join(briefs)
    return (f"Card de documento: revisão de plano.\nPLAN SERIES: {series}\nPLAN ROUND: {round_}\n"
            f"AUTHOR RESPONSE: 1 aceito; 2 recusado com motivo.\nBRIEFS:\n{lines}\n\nPlano v2. {MARKER}\n")


DEV_BODY = f"GOAL: fictício.\nPLAN REVIEW: {R1} {R2}\nTESTS: abc1234\n{MARKER}\n"
DEV2_BODY = f"GOAL: outro fictício.\nPLAN REVIEW: {R1} {R2}\n"


def live_events(run=RUN, claimed_at=100):
    return [{"kind": "claimed", "run_id": run, "created_at": claimed_at, "payload": {}},
            {"kind": "spawned", "run_id": run, "created_at": claimed_at, "payload": {}},
            {"kind": "worker_bound", "run_id": run, "created_at": claimed_at + 1, "payload": {}}]


def shown(task, body, *, status="running", parents=(), events=None, run=RUN, profile="rev"):
    runs = [{"id": run, "profile": profile, "status": "running", "outcome": None, "ended_at": None,
             "metadata": {}, "summary": None}] if status == "running" else []
    return json.dumps({"task": {"id": task, "status": status, "body": body, "assignee": profile},
                       "parents": list(parents), "children": [], "comments": [], "latest_summary": None,
                       "runs": runs, "events": live_events(run) if events is None else list(events)})


def brief(task, body, *, events=()):
    return json.dumps({"task": {"id": task, "status": "blocked", "body": body, "assignee": "impl"},
                       "parents": [R1], "children": [], "comments": [], "latest_summary": None,
                       "runs": [], "events": list(events)})


class FakeContext:
    """The plugin context of the reviewer's worker. `cards` answers `hermes kanban show`."""

    def __init__(self, cards, profile_name="rev", source="kanban"):
        self.cards = dict(cards)
        self.profile_name = profile_name
        self.source = source
        self.hooks, self.skills, self.cli = {}, {}, {}
        self.commands = []

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        pass

    def get_config(self, key, default=None):
        return default

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        if name != "terminal":
            return json.dumps({"ok": True})
        argv = shlex.split(args["command"])
        self.commands.append(argv)
        if argv[:3] == ["hermes", "kanban", "--board"] and len(argv) >= 6 and argv[4] == "show":
            found = self.cards.get(argv[5])
            if found is None:
                return json.dumps({"output": "no such task", "exit_code": 1, "error": None})
            return json.dumps({"output": found, "exit_code": 0, "error": None})
        return json.dumps({"output": "", "exit_code": 0, "error": None})


@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("rev", auto_load=REVIEW)
    home.add("impl", auto_load=IMPLEMENT)
    return home


def worker(plugin, monkeypatch, cards, *, task=R1, run=RUN, profile="rev", source="kanban"):
    monkeypatch.setenv("HERMES_KANBAN_TASK", task)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", BOARD)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(run))
    ctx = FakeContext(cards, profile_name=profile, source=source)
    plugin.register(ctx)
    return ctx


def attempt(ctx, provider="openai", model="gpt-5.5"):
    ctx.hooks["pre_api_request"](provider=provider, model=model, task_id="x", session_id="s", api_call_count=1)


def complete(ctx, verdict="approved", *, task_id=None, ok=True, metadata=None):
    meta = {"plan_verdict": verdict} if metadata is None else metadata
    args = {"summary": "parecer", "metadata": meta}
    if task_id:
        args["task_id"] = task_id
    before = ctx.hooks["pre_tool_call"](tool_name="kanban_complete", args=args)
    if isinstance(before, dict) and before.get("action") == "block":
        return before
    result = json.dumps({"ok": True, "task_id": task_id or "x"}) if ok else json.dumps({"ok": False, "error": "x"})
    ctx.hooks["post_tool_call"](tool_name="kanban_complete", args=args, result=result)
    return before


def receipts(plugin, home):
    return plugin.plan_review.receipts_dir(home.root)


def receipt_file(plugin, home, task):
    return receipts(plugin, home) / f"{BOARD}--{task}.json"


def read(plugin, home, task):
    return plugin.plan_review.read_receipt(receipts(plugin, home), BOARD, task)


def refused(answer):
    return (isinstance(answer, dict) and answer.get("action") == "block"
            and isinstance(answer.get("message"), str)
            and answer["message"].startswith("conveyor: plan review:")
            and MARKER not in answer["message"])


def round_one(plugin, monkeypatch, verdict="blocked"):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body())})
    attempt(ctx)
    assert complete(ctx, verdict) is None
    return ctx


def r2_world(plugin, monkeypatch, *, body=None, parents=(R1,), dev_events=(), task=R2, briefs=None):
    cards = {task: shown(task, body or r2_body(), parents=list(parents), run=RUN2),
             DEV: brief(DEV, DEV_BODY, events=dev_events), R1: shown(R1, r1_body(), status="done")}
    if briefs:
        cards.update(briefs)
    ctx = worker(plugin, monkeypatch, cards, task=task, run=RUN2)
    attempt(ctx)
    return ctx


# --- Behavior 1: the reviewer's completion of a valid round writes one receipt --------------------

def test_the_hooks_that_record_model_attempts_are_registered(plugin):
    ctx = FakeContext({})
    plugin.register(ctx)
    assert {"pre_api_request", "pre_auxiliary_call", "pre_tool_call", "post_tool_call"} <= set(ctx.hooks)


def test_round_one_completion_writes_a_receipt_with_the_attempts(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body())})
    attempt(ctx, "openai", "gpt-5.5")
    ctx.hooks["pre_auxiliary_call"](provider="openai", model="gpt-5.5-mini", aux_task="compression")
    assert complete(ctx, "blocked") is None
    assert receipt_file(plugin, profiles, R1).is_file()
    got = read(plugin, profiles, R1)
    assert got["board"] == BOARD and got["task_id"] == R1 and got["run_id"] == RUN
    assert got["profile"] == "rev"
    assert got["series"] == R1 and got["round"] == 1 and got["verdict"] == "blocked"
    assert got["body_sha256"] == sha(r1_body())
    assert got["briefs"] == {}
    assert got["attempts"] == [["openai", "gpt-5.5"], ["openai", "gpt-5.5-mini"]]


def test_a_failed_attempt_on_another_family_stays_in_the_receipt(plugin, monkeypatch, profiles):
    """A fallback attempt counts even when only GPT answered: pre_api_request fires per attempt."""
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body())})
    attempt(ctx, "openai", "gpt-5.5")
    attempt(ctx, "anthropic", "claude-sonnet-5-5")
    attempt(ctx, "openai", "gpt-5.5")
    assert complete(ctx) is None
    assert ["anthropic", "claude-sonnet-5-5"] in read(plugin, profiles, R1)["attempts"]


def test_round_two_completion_pins_the_reviewed_briefs(plugin, monkeypatch, profiles):
    round_one(plugin, monkeypatch)
    ctx = r2_world(plugin, monkeypatch, body=r2_body(briefs=(DEV, DEV2)), briefs={DEV2: brief(DEV2, DEV2_BODY)})
    assert complete(ctx, "approved") is None
    got = read(plugin, profiles, R2)
    assert (got["series"], got["round"], got["verdict"], got["run_id"]) == (R1, 2, "approved", RUN2)
    assert got["briefs"] == {DEV: sha(DEV_BODY), DEV2: sha(DEV2_BODY)}
    assert got["body_sha256"] == sha(r2_body(briefs=(DEV, DEV2)))


def test_a_receipt_is_written_once(plugin, monkeypatch, profiles):
    ctx = round_one(plugin, monkeypatch)
    first = receipt_file(plugin, profiles, R1).read_text()
    attempt(ctx, "anthropic", "claude-opus-5-5")
    assert refused(complete(ctx, "approved"))
    assert receipt_file(plugin, profiles, R1).read_text() == first


# --- Behavior 2: an invalid round is refused before the completion ---------------------------------

@pytest.mark.parametrize("body", [
    r1_body(round_="3"),
    r1_body(round_="um"),
    r1_body(series="t_A0000001"),
    r1_body(series=R2),
    "Card de documento.\nPLAN SERIES: t_a0000001\n" + MARKER,
    "Card de documento.\nPLAN ROUND: 1\n" + MARKER,
    r1_body() + "PLAN ROUND: 1\n",
])
def test_a_round_one_with_a_bad_header_is_refused_and_writes_nothing(plugin, monkeypatch, profiles, body):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, body)})
    attempt(ctx)
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R1).exists()


@pytest.mark.parametrize("metadata", [{}, {"plan_verdict": "ok"}, {"plan_verdict": ""}, {"verdict": "approved"}])
def test_a_round_without_a_valid_plan_verdict_is_refused(plugin, monkeypatch, profiles, metadata):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body())})
    attempt(ctx)
    assert refused(complete(ctx, metadata=metadata))
    assert not receipt_file(plugin, profiles, R1).exists()


def test_a_round_edited_after_the_claim_is_refused(plugin, monkeypatch, profiles):
    events = live_events() + [{"kind": "edited", "run_id": None, "created_at": 150, "payload": {"fields": ["body"]}}]
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body(), events=events)})
    attempt(ctx)
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R1).exists()


def test_a_round_edited_before_the_claim_is_accepted(plugin, monkeypatch, profiles):
    events = [{"kind": "edited", "run_id": None, "created_at": 50, "payload": {"fields": ["body"]}}] + live_events()
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body(), events=events)})
    attempt(ctx)
    assert complete(ctx) is None
    assert receipt_file(plugin, profiles, R1).is_file()


def test_round_two_without_a_round_one_receipt_is_refused(plugin, monkeypatch, profiles):
    ctx = r2_world(plugin, monkeypatch)
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R2).exists()


def test_round_two_without_round_one_in_its_parents_is_refused(plugin, monkeypatch, profiles):
    round_one(plugin, monkeypatch)
    ctx = r2_world(plugin, monkeypatch, parents=())
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R2).exists()


@pytest.mark.parametrize("body", [
    r2_body(briefs=()),
    r2_body(briefs=("t_D0000001",)),
    r2_body(briefs=(DEV, DEV)),
    r2_body().replace("AUTHOR RESPONSE: 1 aceito; 2 recusado com motivo.\n", ""),
])
def test_round_two_with_bad_briefs_or_no_author_response_is_refused(plugin, monkeypatch, profiles, body):
    round_one(plugin, monkeypatch)
    ctx = r2_world(plugin, monkeypatch, body=body)
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R2).exists()


def test_round_two_naming_a_card_that_cannot_be_read_is_refused(plugin, monkeypatch, profiles):
    round_one(plugin, monkeypatch)
    ctx = r2_world(plugin, monkeypatch, body=r2_body(briefs=(DEV, DEV2)))
    assert DEV2 not in ctx.cards
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R2).exists()


def test_round_two_is_refused_when_a_brief_was_edited_during_the_review(plugin, monkeypatch, profiles):
    round_one(plugin, monkeypatch)
    edited = [{"kind": "edited", "run_id": None, "created_at": 150, "payload": {"fields": ["body"]}}]
    ctx = r2_world(plugin, monkeypatch, dev_events=edited)
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R2).exists()


def test_a_second_round_two_in_the_same_series_is_refused(plugin, monkeypatch, profiles):
    round_one(plugin, monkeypatch)
    assert complete(r2_world(plugin, monkeypatch)) is None
    ctx = r2_world(plugin, monkeypatch, task=R2_OTHER)
    assert refused(complete(ctx))
    assert not receipt_file(plugin, profiles, R2_OTHER).exists()


def test_a_round_whose_card_cannot_be_read_is_not_completed(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {})
    attempt(ctx)
    answer = ctx.hooks["pre_tool_call"](tool_name="kanban_complete",
                                        args={"summary": "s", "metadata": {"plan_verdict": "approved"}})
    assert isinstance(answer, dict) and answer.get("action") == "block"
    assert not receipt_file(plugin, profiles, R1).exists()


# --- Behavior 3: nothing outside the reviewer's own worker writes a receipt ------------------------

def test_a_completion_outside_a_worker_session_writes_nothing(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body())}, source="cli")
    attempt(ctx)
    assert complete(ctx) is None
    assert not receipt_file(plugin, profiles, R1).exists()


def test_a_completion_of_another_card_writes_nothing(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body()), R2: shown(R2, r1_body(series=R2))}, task=R1)
    attempt(ctx)
    complete(ctx, task_id=R2)
    assert not receipt_file(plugin, profiles, R2).exists()
    assert not receipt_file(plugin, profiles, R1).exists()


def test_an_implementer_profile_writes_no_receipt(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body(), profile="impl")}, profile="impl")
    attempt(ctx)
    complete(ctx)
    assert not receipt_file(plugin, profiles, R1).exists()


def test_a_failed_completion_writes_nothing(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, r1_body())})
    attempt(ctx)
    complete(ctx, ok=False)
    assert not receipt_file(plugin, profiles, R1).exists()


def test_a_card_without_plan_fields_is_left_alone(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch, {R1: shown(R1, "Card de documento: revisão comum.\n")})
    attempt(ctx)
    assert complete(ctx) is None
    assert not receipt_file(plugin, profiles, R1).exists()


def test_a_receipt_that_is_not_json_or_has_a_bad_name_reads_as_none(plugin, profiles):
    directory = receipts(plugin, profiles)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{BOARD}--{R1}.json").write_text("{not json", encoding="utf-8")
    assert plugin.plan_review.read_receipt(directory, BOARD, R1) is None
    assert plugin.plan_review.read_receipt(directory, BOARD, "../x") is None


def test_receipts_live_under_the_conveyor_plugin_data(plugin, tmp_path):
    assert plugin.plan_review.receipts_dir(tmp_path) == tmp_path / "plugin-data" / "conveyor" / "plan-reviews"
