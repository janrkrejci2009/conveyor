"""Acceptance tests for "Revisão de plano 2/2: barrar o implementer sem recibo".

Written by the Architect before the code (TDD). The developer must not change this file.

An implementer profile opts in with `plugins.entries.conveyor.settings.plan_review:
{reviewer: <profile>, author_family: anthropic|openai|google}`. Then a card of that implementer
needs one `PLAN REVIEW: <round 1 id> <round 2 id>` line and the two receipts that card 1/2 writes
under `<hermes root>/plugin-data/conveyor/plan-reviews/<board>--<task>.json`. Without them:
no model turn (`pre_llm_call` block), no tool (`pre_tool_call` block, which also covers
`kanban_request_review`), the claim blocks the card for the Architect, and the merge queue refuses
with the code `plan-review`. A receipt with an attempt on the author's family (a Claude fallback)
never releases a card. Cards are read with `hermes kanban --board <board> show <id> --json`.
All ids, texts and models below are fictitious.
"""

import hashlib
import json
import shlex
from datetime import datetime, timezone

import pytest
from ruamel.yaml import YAML

from conveyor import doctor, escalation, merge

BOARD = "b"
R1 = "t_a0000001"
R2 = "t_a0000002"
DEV = "t_d0000001"
RUN1, RUN2, DEV_RUN, REVIEW_RUN = 11, 12, 21, 9
MARKER = "SEGREDO-PLANO-123"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
SETTINGS = {"reviewer": "rev", "author_family": "anthropic"}
GPT = [["openai", "gpt-5.5"]]
SHA = "a" * 40
COMMIT = "c" * 40
URL = "https://github.com/acme/shop/pull/7"
MERGE_SETTINGS = merge.MergeSettings(enabled=True, repos=("acme/shop",))


def sha(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


R1_BODY = f"Card de documento.\nPLAN SERIES: {R1}\nPLAN ROUND: 1\n\nPlano. {MARKER}\n"
R2_BODY = (f"Card de documento.\nPLAN SERIES: {R1}\nPLAN ROUND: 2\nAUTHOR RESPONSE: 1 aceito.\n"
           f"BRIEFS:\n{DEV}\n\nPlano v2. {MARKER}\n")
DEV_BODY = f"GOAL: fictício.\nPLAN REVIEW: {R1} {R2}\nTESTS: abc1234\n{MARKER}\n"


def worker_events(run, at=100):
    return [{"kind": "claimed", "run_id": run, "created_at": at, "payload": {}},
            {"kind": "spawned", "run_id": run, "created_at": at, "payload": {}},
            {"kind": "worker_bound", "run_id": run, "created_at": at + 1, "payload": {}},
            {"kind": "completed", "run_id": run, "created_at": at + 5, "payload": {}}]


def round_card(task, body, run, *, status="done", parents=(), events=None, outcome="completed"):
    return json.dumps({"task": {"id": task, "status": status, "body": body, "assignee": "rev"},
                       "parents": list(parents), "children": [], "comments": [], "latest_summary": None,
                       "runs": [{"id": run, "profile": "rev", "status": "done", "outcome": outcome, "ended_at": 200,
                                 "metadata": {}, "summary": "parecer"}],
                       "events": worker_events(run) if events is None else list(events)})


def dev_card(body=DEV_BODY, *, status="running"):
    return json.dumps({"task": {"id": DEV, "status": status, "body": body, "assignee": "impl"},
                       "parents": [R2], "children": [], "comments": [], "latest_summary": None,
                       "runs": [{"id": DEV_RUN, "profile": "impl", "status": "running", "outcome": None,
                                 "ended_at": None, "metadata": {}, "summary": None}],
                       "events": worker_events(DEV_RUN, at=300)[:3]})


def receipt(task, run, round_, verdict, body, briefs=None, attempts=GPT, profile="rev", series=R1):
    return {"board": BOARD, "task_id": task, "run_id": run, "profile": profile, "series": series, "round": round_,
            "verdict": verdict, "body_sha256": sha(body), "briefs": dict(briefs or {}), "attempts": attempts}


def good_receipts():
    return {R1: receipt(R1, RUN1, 1, "blocked", R1_BODY),
            R2: receipt(R2, RUN2, 2, "approved", R2_BODY, briefs={DEV: sha(DEV_BODY)})}


def good_cards():
    return {R1: round_card(R1, R1_BODY, RUN1), R2: round_card(R2, R2_BODY, RUN2, parents=[R1]), DEV: dev_card()}


def write_receipts(directory, found):
    directory.mkdir(parents=True, exist_ok=True)
    for task, data in found.items():
        path = directory / f"{BOARD}--{task}.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def set_plan_review(home, profile, value):
    path = home.root / "profiles" / profile / "config.yaml"
    yaml = YAML(typ="safe")
    data = yaml.load(path.read_text(encoding="utf-8"))
    data.setdefault("plugins", {}).setdefault("entries", {}).setdefault("conveyor", {}).setdefault("settings", {})
    data["plugins"]["entries"]["conveyor"]["settings"]["plan_review"] = value
    with path.open("w", encoding="utf-8") as stream:
        yaml.dump(data, stream)


@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    set_plan_review(home, "impl", dict(SETTINGS))
    return home


@pytest.fixture
def receipts_dir(plugin, profiles):
    return plugin.plan_review.receipts_dir(profiles.root)


class Shows:
    def __init__(self, cards):
        self.cards, self.calls = dict(cards), []

    def __call__(self, task):
        self.calls.append(task)
        return self.cards.get(task)


def rule(plugin, directory, *, cards=None, body=DEV_BODY, settings=None):
    show = Shows(good_cards() if cards is None else cards)
    answer = plugin.plan_review.refusal(body, task_id=DEV, board=BOARD, show=show, directory=directory,
                                        settings=dict(SETTINGS) if settings is None else settings)
    return answer, show


# --- The model family of an attempt ------------------------------------------------------------

@pytest.mark.parametrize("provider, model, expected", [
    ("openai", "gpt-5.5", "openai"),
    ("openai-codex", "gpt-5.5", "openai"),
    ("openrouter", "openai/gpt-5.5", "openai"),
    ("anthropic", "claude-sonnet-5-5", "anthropic"),
    ("claude-subscription-directsdk-experimental", "claude-opus-5-5", "anthropic"),
    ("openrouter", "anthropic/claude-haiku-5-5", "anthropic"),
    ("google", "gemini-3-pro", "google"),
    ("openai", "claude-sonnet-5-5", ""),
    ("acme", "mystery-1", ""),
    ("", "", ""),
    (None, None, ""),
])
def test_family_reads_the_provider_and_the_model(plugin, provider, model, expected):
    assert plugin.plan_review.family(provider, model) == expected


# --- The rule ------------------------------------------------------------------------------------

def test_a_card_with_two_valid_rounds_passes(plugin, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    assert rule(plugin, receipts_dir)[0] == ""


@pytest.mark.parametrize("body", [
    "GOAL: sem campo.\n",
    f"PLAN REVIEW: {R1} {R2}\nPLAN REVIEW: {R1} {R2}\n",
    f"PLAN REVIEW: {R1}\n",
    f"PLAN REVIEW: {R1} {R2} t_a0000009\n",
    f"PLAN REVIEW: {R1} {R1}\n",
    f"PLAN REVIEW: t_A0000001 {R2}\n",
    f"PLAN REVIEW: {R1} t_a00000021\n",
    f"PLAN REVIEW: {R1} ../{R2}\n",
])
def test_a_missing_or_malformed_plan_review_line_is_refused_before_any_read(plugin, receipts_dir, body):
    write_receipts(receipts_dir, good_receipts())
    answer, show = rule(plugin, receipts_dir, body=body + MARKER)
    assert answer and MARKER not in answer
    if "t_A" in body or "t_a00000021" in body or "../" in body:
        assert show.calls == []


def broken(name):
    """One change that must make the rule refuse."""
    receipts, cards = good_receipts(), good_cards()
    if name == "no-r1-receipt":
        del receipts[R1]
    elif name == "no-r2-receipt":
        del receipts[R2]
    elif name == "unreadable-receipt":
        receipts[R2] = "{not json"
    elif name == "r2-other-series":
        receipts[R2]["series"] = "t_a0000009"
    elif name == "r1-is-round-two":
        receipts[R1]["round"] = 2
    elif name == "r2-not-approved":
        receipts[R2]["verdict"] = "blocked"
    elif name == "card-not-in-briefs":
        receipts[R2]["briefs"] = {"t_d0000009": sha(DEV_BODY)}
    elif name == "brief-edited-after-approval":
        receipts[R2]["briefs"] = {DEV: sha(DEV_BODY + "mudou")}
    elif name == "r2-without-r1-parent":
        cards[R2] = round_card(R2, R2_BODY, RUN2, parents=[])
    elif name == "r2-archived":
        cards[R2] = round_card(R2, R2_BODY, RUN2, parents=[R1], status="archived")
    elif name == "r1-not-done":
        cards[R1] = round_card(R1, R1_BODY, RUN1, status="running")
    elif name == "r2-missing-card":
        del cards[R2]
    elif name == "no-worker-bound":
        cards[R2] = round_card(R2, R2_BODY, RUN2, parents=[R1],
                               events=[e for e in worker_events(RUN2) if e["kind"] != "worker_bound"])
    elif name == "run-not-completed":
        cards[R2] = round_card(R2, R2_BODY, RUN2, parents=[R1], outcome="blocked")
    elif name == "round-body-changed":
        cards[R2] = round_card(R2, R2_BODY + "editado", RUN2, parents=[R1])
    elif name == "other-reviewer":
        receipts[R2]["profile"] = "impl"
    elif name == "no-attempts":
        receipts[R1]["attempts"] = []
    elif name == "claude-fallback-in-r2":
        receipts[R2]["attempts"] = [["openai", "gpt-5.5"], ["anthropic", "claude-sonnet-5-5"]]
    elif name == "claude-round-one":
        receipts[R1]["attempts"] = [["anthropic", "claude-opus-5-5"]]
    elif name == "unknown-provider":
        receipts[R1]["attempts"] = [["acme", "mystery-1"]]
    return receipts, cards


CASES = ["no-r1-receipt", "no-r2-receipt", "unreadable-receipt", "r2-other-series", "r1-is-round-two",
         "r2-not-approved", "card-not-in-briefs", "brief-edited-after-approval", "r2-without-r1-parent",
         "r2-archived", "r1-not-done", "r2-missing-card", "no-worker-bound", "run-not-completed",
         "round-body-changed", "other-reviewer", "no-attempts", "claude-fallback-in-r2", "claude-round-one",
         "unknown-provider"]


@pytest.mark.parametrize("name", CASES)
def test_the_rule_refuses(plugin, receipts_dir, name):
    receipts, cards = broken(name)
    write_receipts(receipts_dir, receipts)
    answer, _ = rule(plugin, receipts_dir, cards=cards)
    assert isinstance(answer, str) and answer, name
    assert MARKER not in answer


@pytest.mark.parametrize("settings", [{}, {"reviewer": "rev"}, {"reviewer": "rev", "author_family": "acme"},
                                      {"reviewer": "", "author_family": "anthropic"}, "rev", None])
def test_malformed_settings_are_refused(plugin, receipts_dir, settings):
    write_receipts(receipts_dir, good_receipts())
    show = Shows(good_cards())
    answer = plugin.plan_review.refusal(DEV_BODY, task_id=DEV, board=BOARD, show=show, directory=receipts_dir,
                                        settings=settings)
    assert answer


def test_an_author_on_the_reviewers_family_is_refused(plugin, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    answer, _ = rule(plugin, receipts_dir, settings={"reviewer": "rev", "author_family": "openai"})
    assert answer


# --- The implementer's worker: no model turn, no tool --------------------------------------------

class FakeContext:
    def __init__(self, cards, profile_name="impl", source="kanban"):
        self.cards = dict(cards)
        self.profile_name, self.source = profile_name, source
        self.hooks, self.skills, self.cli = {}, {}, {}

    def register_skill(self, name, path):
        self.skills[name] = path

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, name, help, setup_fn, handler_fn):
        self.cli[name] = (setup_fn, handler_fn)

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        pass

    def get_config(self, key, default=None):
        return {"review_chain": ["rev"]}.get(key, default)

    def session_source(self):
        return self.source

    def dispatch_tool(self, name, args):
        if name != "terminal":
            return json.dumps({"ok": True})
        argv = shlex.split(args["command"])
        if argv[:3] == ["hermes", "kanban", "--board"] and len(argv) >= 6 and argv[4] == "show":
            found = self.cards.get(argv[5])
            if found is None:
                return json.dumps({"output": "no such task", "exit_code": 1, "error": None})
            return json.dumps({"output": found, "exit_code": 0, "error": None})
        return json.dumps({"output": "", "exit_code": 0, "error": None})


def implementer(plugin, monkeypatch, cards=None, *, profile="impl", source="kanban"):
    monkeypatch.setenv("HERMES_KANBAN_TASK", DEV)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", BOARD)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(DEV_RUN))
    ctx = FakeContext(good_cards() if cards is None else cards, profile_name=profile, source=source)
    plugin.register(ctx)
    return ctx


def turn(ctx):
    return ctx.hooks["pre_llm_call"](session_id="s", task_id="x", turn_id="u", user_message="work kanban task",
                                     conversation_history=[], is_first_turn=True, model="claude-sonnet-5-5",
                                     platform="kanban", parent_session_id=None, sender_id=None)


def tool(ctx, name="terminal", args=None):
    return ctx.hooks["pre_tool_call"](tool_name=name, args=args if args is not None else {"command": "ls"})


def vetoed(answer):
    return (isinstance(answer, dict) and answer.get("action") == "block"
            and isinstance(answer.get("message"), str) and answer["message"].startswith("conveyor: plan review:")
            and MARKER not in answer["message"])


def test_pre_llm_call_is_registered(plugin):
    ctx = FakeContext({})
    plugin.register(ctx)
    assert "pre_llm_call" in ctx.hooks


def test_without_receipts_the_implementer_gets_no_turn_and_no_tool(plugin, monkeypatch, profiles):
    ctx = implementer(plugin, monkeypatch)
    assert vetoed(turn(ctx))
    for name, args in [("terminal", {"command": "ls"}), ("read_file", {"path": "x"}),
                       ("write_file", {"path": "x", "content": "y"}), ("delegate_task", {"goal": "x"}),
                       ("kanban_request_review", {"summary": "pronto", "metadata": {"head_sha": SHA}}),
                       ("kanban_complete", {"summary": "pronto"})]:
        assert vetoed(tool(ctx, name, args)), name


def test_with_valid_receipts_the_implementer_works_as_before(plugin, monkeypatch, profiles, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    ctx = implementer(plugin, monkeypatch)
    assert not vetoed(turn(ctx))
    assert tool(ctx, "terminal") is None


def test_a_claude_fallback_receipt_does_not_release_the_implementer(plugin, monkeypatch, profiles, receipts_dir):
    receipts, _ = broken("claude-fallback-in-r2")
    write_receipts(receipts_dir, receipts)
    ctx = implementer(plugin, monkeypatch)
    assert vetoed(turn(ctx))
    assert vetoed(tool(ctx, "kanban_request_review", {"summary": "pronto"}))


def test_a_revoked_round_blocks_the_next_turn_with_no_stale_pass(plugin, monkeypatch, profiles, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    ctx = implementer(plugin, monkeypatch)
    assert not vetoed(turn(ctx))
    ctx.cards[R2] = round_card(R2, R2_BODY, RUN2, parents=[R1], status="archived")
    assert vetoed(turn(ctx))
    assert vetoed(tool(ctx, "terminal"))


def test_an_unreadable_own_card_blocks(plugin, monkeypatch, profiles, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    cards = good_cards()
    del cards[DEV]
    ctx = implementer(plugin, monkeypatch, cards)
    assert vetoed(turn(ctx))
    assert vetoed(tool(ctx, "terminal"))


def test_an_error_inside_the_rule_blocks(plugin, monkeypatch, profiles, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    ctx = implementer(plugin, monkeypatch)

    def explode(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(plugin.plan_review, "refusal", explode)
    assert vetoed(turn(ctx))
    assert vetoed(tool(ctx, "terminal"))


def test_malformed_settings_on_the_implementer_block(plugin, monkeypatch, profiles, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    set_plan_review(profiles, "impl", "rev")
    ctx = implementer(plugin, monkeypatch)
    assert vetoed(turn(ctx))


def test_an_implementer_without_the_setting_is_not_gated(plugin, monkeypatch, home):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    ctx = implementer(plugin, monkeypatch)
    assert turn(ctx) is None
    assert tool(ctx, "terminal") is None


def test_the_reviewer_and_a_chat_session_are_not_gated(plugin, monkeypatch, profiles):
    reviewer = implementer(plugin, monkeypatch, profile="rev")
    assert turn(reviewer) is None
    assert tool(reviewer, "terminal") is None
    chat = implementer(plugin, monkeypatch, source="cli")
    assert turn(chat) is None
    assert tool(chat, "terminal") is None


# --- The claim: the card goes back to the Architect -----------------------------------------------

class FakeCards:
    def __init__(self):
        self.blocked = []

    def view(self, board, task):
        return escalation.View(status="running", assignee="impl")

    def set_override(self, board, task, model, provider):
        return True

    def block(self, board, task, reason):
        self.blocked.append((board, task, reason))
        return True


def claim(plugin, monkeypatch, assignee="impl"):
    cards = FakeCards()
    monkeypatch.setattr(plugin, "_cards", lambda: cards)
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    ctx = FakeContext(good_cards(), profile_name="dispatcher", source="")
    plugin.register(ctx)
    ctx.hooks["kanban_task_claimed"](task_id=DEV, board=BOARD, assignee=assignee)
    return cards


def test_the_claim_of_a_card_without_receipts_blocks_it_for_the_architect(plugin, monkeypatch, profiles):
    cards = claim(plugin, monkeypatch)
    assert len(cards.blocked) == 1
    board, task, reason = cards.blocked[0]
    assert (board, task) == (BOARD, DEV)
    assert reason.startswith("conveyor: plan review:") and MARKER not in reason


def test_the_claim_of_a_card_with_receipts_or_of_a_reviewer_blocks_nothing(plugin, monkeypatch, profiles,
                                                                            receipts_dir):
    assert claim(plugin, monkeypatch, assignee="rev").blocked == []
    write_receipts(receipts_dir, good_receipts())
    assert claim(plugin, monkeypatch).blocked == []


# --- The merge queue: plan-review --------------------------------------------------------------

def approved_card(body):
    handoff = {"pr": URL, "head_sha": SHA, "conveyor_required": {"chain": ["rev"], "head_sha": SHA}}
    approval = {"review_outcome": "approved", "approved_head_sha": SHA,
                "conveyor_chain": {"chain": ["rev"], "head_sha": SHA, "approvals": ["rev"]}}
    runs = [{"id": 7, "profile": "impl", "status": "review", "outcome": "review_requested", "metadata": handoff},
            {"id": REVIEW_RUN, "profile": "rev", "status": "done", "outcome": "completed", "metadata": approval}]
    events = [{"kind": kind, "run_id": REVIEW_RUN} for kind in ("claimed", "spawned", "worker_bound", "completed")]
    return json.dumps({"task": {"id": DEV, "status": "done", "body": body}, "runs": runs, "events": events})


def roles(profile):
    return {"impl": [doctor.Role.IMPLEMENT], "rev": [doctor.Role.REVIEW]}.get(profile, [])


def test_decide_refuses_with_plan_review_when_the_check_refuses():
    card = merge.parse_card(approved_card(DEV_BODY))
    assert merge.decide(card, MERGE_SETTINGS, roles, task_id=DEV, run_id=REVIEW_RUN).outcome == "merge"
    refused = merge.decide(card, MERGE_SETTINGS, roles, task_id=DEV, run_id=REVIEW_RUN,
                           plan_review=lambda found: "PLAN REVIEW is missing")
    assert (refused.outcome, refused.code) == ("reject", "plan-review")
    passed = merge.decide(card, MERGE_SETTINGS, roles, task_id=DEV, run_id=REVIEW_RUN, plan_review=lambda found: "")
    assert passed.outcome == "merge"


MERGED = json.dumps({"state": "MERGED", "mergeCommit": {"oid": COMMIT}, "headRefName": "feature/x",
                     "headRefOid": SHA, "baseRefName": "main", "isCrossRepository": False})


class Runner:
    def __init__(self, shows):
        self.shows, self.calls = shows, []

    def __call__(self, argv, stdin=None):
        self.calls.append(list(argv))
        if argv[0] == "hermes" and len(argv) >= 6 and argv[4] == "show":
            found = self.shows.get(argv[5])
            return merge.CommandResult(0 if found else 1, found or "", "" if found else "no such task")
        if argv[0] == "gh" and argv[2] == "view":
            return merge.CommandResult(0, MERGED, "")
        if argv[0] == "gh" and argv[2] == "diff":
            return merge.CommandResult(0, "diff --git a/f b/f\n+ok\n", "")
        return merge.CommandResult(0, "", "")


def merge_pass(root, card_body):
    shows = {**good_cards(), DEV: approved_card(card_body)}
    merge.enqueue(root, board=BOARD, task_id=DEV, run_id=REVIEW_RUN, profile_name="rev",
                  clock=lambda: datetime(2026, 1, 2, tzinfo=timezone.utc))
    runner = Runner(shows)
    outcomes = merge.run_queue(root, MERGE_SETTINGS, runner=runner,
                               clock=lambda: datetime(2026, 1, 2, tzinfo=timezone.utc))
    return outcomes, runner


def merged_by_gh(runner):
    return any(call[:3] == ["gh", "pr", "merge"] and "--disable-auto" not in call for call in runner.calls)


def failed_codes(root):
    folder = merge.queue_dir(root) / "failed"
    return [json.loads(p.read_text())["code"] for p in folder.glob("*.json")] if folder.is_dir() else []


def test_the_queue_refuses_a_card_without_plan_review(profiles):
    (outcome,), runner = merge_pass(profiles.root, "GOAL: sem o campo.\n")
    assert (outcome.decision, outcome.action) == ("reject", "rejected")
    assert failed_codes(profiles.root) == ["plan-review"]
    assert not merged_by_gh(runner)


def test_the_queue_refuses_a_card_whose_round_ran_on_claude(plugin, profiles, receipts_dir):
    receipts, _ = broken("claude-fallback-in-r2")
    write_receipts(receipts_dir, receipts)
    (outcome,), runner = merge_pass(profiles.root, DEV_BODY)
    assert failed_codes(profiles.root) == ["plan-review"]
    assert not merged_by_gh(runner)


def test_the_queue_merges_a_card_with_valid_receipts(plugin, profiles, receipts_dir):
    write_receipts(receipts_dir, good_receipts())
    (outcome,), runner = merge_pass(profiles.root, DEV_BODY)
    # The fake `gh pr view` already answers MERGED, so since the required-CI gate the queue
    # reconciles instead of calling `gh pr merge`; what matters here is that plan-review let it pass.
    assert (outcome.decision, outcome.action) == ("merge", "merged")
    assert failed_codes(profiles.root) == []


def test_the_queue_ignores_plan_review_when_the_implementer_has_no_setting(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW)
    (outcome,), runner = merge_pass(home.root, "GOAL: sem o campo.\n")
    assert (outcome.decision, outcome.action) == ("merge", "merged")
