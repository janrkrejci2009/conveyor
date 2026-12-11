"""Acceptance tests for "Leitura em processo 2/2: usar a leitura em processo nos hooks do worker".

Written by the Architect before the code (TDD). The developer must not change this file.

The worker's hooks read their cards with `reader.db_runner` (card 1/2), never through the terminal
tool: every hook invocation gets a fresh runner with one 20 s deadline shared by all its reads.
When a hook blocks and that runner recorded a failure, the message becomes
"conveyor: could not read the card (<reason>)". Without a failure, decisions and messages are the
same as the terminal path gave for the same card ("before" is computed below by calling the same
module functions with a runner that answers the same card JSON).

The board is a synthetic SQLite file; Hermes' resolver (`hermes_cli.kanban_db.kanban_db_path`) is a
fake module that points at it. All ids, texts and models are fictitious.
"""

import importlib
import importlib.util
import json
import sqlite3
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reader_contract import TASK_KEYS, create_board  # noqa: E402

from conveyor import chain, escalation, gates, kanban, merge, plan_review  # noqa: E402
from conveyor.merge import CommandResult  # noqa: E402

_spec = importlib.util.spec_from_file_location("plan_gate_world_inprocess",
                                               Path(__file__).with_name("test_plan_review_gate.py"))
world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(world)

BOARD = world.BOARD  # "b"
CARD = "t_e0000001"
SHA = "a" * 40
URL = "https://github.com/acme/shop/pull/7"
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
DEADLINE = 20.0
NOT_A_TERMINAL = json.dumps({"output": "the terminal tool must not be used", "exit_code": 1, "error": None})


# --- the synthetic board and the fake Hermes resolver ---------------------------------------------------

def write_board(path: Path, cards) -> Path:
    """A board file with `cards` (show-like dicts or JSON texts), in the columns read_card reads."""
    create_board(path)
    with sqlite3.connect(path) as conn:
        for raw in cards:
            data = json.loads(raw) if isinstance(raw, str) else raw
            task = data["task"]
            conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)", tuple(task.get(k) for k in TASK_KEYS))
            for parent in data.get("parents", []):
                conn.execute("INSERT INTO task_links VALUES (?,?)", (parent, task["id"]))
            for index, run in enumerate(data.get("runs", [])):
                metadata = run.get("metadata")
                conn.execute("INSERT INTO task_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                    run["id"], task["id"], run.get("profile"), run.get("status"), run.get("outcome"),
                    run.get("summary"), run.get("error"), None if metadata is None else json.dumps(metadata),
                    run.get("worker_pid"), run.get("started_at") or index + 1, run.get("ended_at")))
            for event in data.get("events", []):
                payload = event.get("payload")
                conn.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?,?,?,?,?)",
                             (task["id"], event.get("run_id"), event.get("kind"),
                              None if payload is None else json.dumps(payload), event.get("created_at") or 0))
    conn.close()
    return path


class Boards:
    def __init__(self, tmp_path):
        self.tmp_path, self.paths, self.asked = tmp_path, {}, []

    def put(self, cards, board=BOARD) -> Path:
        path = self.tmp_path / f"board-{board}-{len(self.asked)}-{time.monotonic_ns()}.db"
        self.paths[board] = write_board(path, cards)
        return path

    def resolve(self, board=None):
        self.asked.append(board)
        return str(self.paths[board])


@pytest.fixture
def boards(tmp_path, monkeypatch):
    found = Boards(tmp_path)
    module = types.ModuleType("hermes_cli.kanban_db")
    module.kanban_db_path = found.resolve
    package = types.ModuleType("hermes_cli")
    package.__path__ = []
    package.kanban_db = module
    monkeypatch.setitem(sys.modules, "hermes_cli", package)
    monkeypatch.setitem(sys.modules, "hermes_cli.kanban_db", module)
    return found


def projection(path: Path, task: str) -> str:
    """The card JSON that read_card gives: the same text the terminal path would have answered."""
    reader = importlib.import_module("conveyor.reader")
    return json.dumps(reader.read_card(path, task, time.monotonic() + 5))


def answering(texts: dict):
    """A runner of the terminal contract that answers `show` of each card from `texts` (the "before" path)."""
    def runner(argv, timeout=0):
        task = argv[5] if len(argv) > 5 else ""
        text = texts.get(task)
        return CommandResult(0, text, "") if text is not None else CommandResult(1, "", f"no such task: {task}")
    return runner


# --- a worker context whose terminal tool must never be used -------------------------------------------

class Ctx:
    def __init__(self, profile, settings=None):
        self.profile_name, self.settings = profile, dict(settings or {})
        self.hooks, self.terminal, self.dispatched = {}, [], []

    def register_skill(self, *args, **kwargs):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, *args, **kwargs):
        pass

    def register_system_prompt_section(self, *args, **kwargs):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return "kanban"

    def dispatch_tool(self, name, args):
        if name == "terminal":
            self.terminal.append(args)
            return NOT_A_TERMINAL
        self.dispatched.append((name, args))
        return json.dumps({"ok": True, "task_id": CARD, "status": "ready"})


def worker(plugin, monkeypatch, profile, *, task=CARD, run="42", settings=None):
    monkeypatch.setenv("HERMES_KANBAN_TASK", task)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", BOARD)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", run)
    ctx = Ctx(profile, settings)
    plugin.register(ctx)
    return ctx


def tool(ctx, name, args):
    return ctx.hooks["pre_tool_call"](tool_name=name, args=args)


def block(message):
    return {"action": "block", "message": message}


# --- the third return (escalation) -------------------------------------------------------------------------

def esc_run(id_, outcome, profile="qa", summary=""):
    return {"id": id_, "profile": profile, "status": "done", "outcome": outcome, "summary": summary,
            "metadata": {}, "started_at": id_, "ended_at": id_ + 1}


def esc_card(*outcomes):
    runs = [esc_run(i + 1, outcome, "developer" if outcome == "review_requested" else "qa", "wrong")
            for i, outcome in enumerate(outcomes)]
    return {"task": {"id": CARD, "title": "x", "status": "running", "assignee": "qa"}, "runs": runs}


@pytest.fixture
def reviewer_home(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("qa", auto_load=REVIEW)
    home.add("sec", auto_load=REVIEW)
    home.add("dev", auto_load=IMPLEMENT)
    return home


THIRD = ("review_requested", "changes_requested", "review_requested", "changes_requested", "review_requested")
SECOND = ("review_requested", "changes_requested", "review_requested")


def test_the_third_return_reads_the_card_in_process_with_the_same_decision(plugin, monkeypatch, boards,
                                                                            reviewer_home):
    path = boards.put([esc_card(*THIRD)])
    expected = escalation.refusal(merge.parse_card(projection(path, CARD)), "wrong")
    assert expected
    ctx = worker(plugin, monkeypatch, "qa")
    assert tool(ctx, kanban.CHANGES_TOOL, {"reason": "wrong"}) == block(expected)
    assert ctx.terminal == [] and BOARD in boards.asked


def test_the_second_return_reads_the_card_in_process_and_passes(plugin, monkeypatch, boards, reviewer_home):
    boards.put([esc_card(*SECOND)])
    ctx = worker(plugin, monkeypatch, "qa")
    assert tool(ctx, kanban.CHANGES_TOOL, {"reason": "wrong"}) is None
    assert ctx.terminal == [] and BOARD in boards.asked


def test_an_unreadable_board_names_the_reason_and_never_the_path(plugin, monkeypatch, boards, reviewer_home, tmp_path):
    missing = tmp_path / "gone" / "kanban.db"
    missing.parent.mkdir()
    boards.paths[BOARD] = missing
    ctx = worker(plugin, monkeypatch, "qa")
    directive = tool(ctx, kanban.CHANGES_TOOL, {"reason": "wrong"})
    assert directive["action"] == "block"
    message = directive["message"]
    assert message.startswith("conveyor: could not read the card (") and message.endswith(")")
    assert "deadline" not in message and str(missing) not in message and str(tmp_path) not in message
    assert ctx.terminal == []


# --- the completion of a reviewer (chain) --------------------------------------------------------------------

def chain_card():
    required = {"chain": ["qa", "sec"], "head_sha": SHA}
    return {"task": {"id": CARD, "title": "x", "status": "running", "assignee": "qa"},
            "runs": [{"id": 41, "profile": "dev", "status": "done", "outcome": "review_requested",
                      "started_at": 1, "ended_at": 1700000000,
                      "metadata": {"pr": URL, "head_sha": SHA, "conveyor_required": required}},
                     {"id": 42, "profile": "qa", "status": "running", "outcome": None, "started_at": 2,
                      "ended_at": None, "metadata": None}]}


def test_a_completion_reads_the_card_in_process_with_the_same_decision(plugin, monkeypatch, boards, reviewer_home):
    path = boards.put([chain_card()])
    args = {"summary": "s", "metadata": {"review_outcome": "approved", "approved_head_sha": SHA}}
    expected = chain.on_completion(chain.COMPLETE_TOOL, args, profile="qa", session_source="kanban", own_task=CARD,
                                   board=BOARD, run_id="42", directory=chain.chains_dir(),
                                   runner=answering({CARD: projection(path, CARD)}),
                                   dispatch=lambda *a, **k: json.dumps({"ok": True}))
    assert expected and expected["action"] == "block"
    ctx = worker(plugin, monkeypatch, "qa", settings={"review_chain": ["qa", "sec"]})
    assert tool(ctx, chain.COMPLETE_TOOL, args) == expected
    assert ctx.terminal == [] and ctx.dispatched == [] and BOARD in boards.asked


# --- the implementer's handoff (gates) ------------------------------------------------------------------------

NO_TESTS_BRIEF = """GOAL: add the greeter
SCOPE: src/
OUT OF SCOPE: docs/
ACCEPTANCE:
- `greet Ana` prints "Hello, Ana" and exits 0 (proof: python3 src/greet.py Ana, expect Hello, Ana)
- `greet` with no name exits 2 (proof: python3 src/greet.py; echo $?, expect 2)
FAKES: none, the greeter calls no outside service
VERIFY: python3 -m pytest -q
"""


def proof(criterion, command, output):
    return {"criterion": criterion, "command": command, "exit_code": 0, "output": output}


HANDOFF = {"summary": "s", "metadata": {
    "head_sha": SHA, "pr": URL, "not_verified": [],
    "acceptance": [proof("greet Ana prints Hello, Ana", "python3 src/greet.py Ana", "Hello, Ana"),
                   proof("greet with no name exits 2", "python3 src/greet.py; echo $?", "2")]}}


def test_a_handoff_reads_the_card_in_process_with_the_same_decision(plugin, monkeypatch, boards, reviewer_home,
                                                                     tmp_path):
    card = {"task": {"id": CARD, "title": "x", "status": "running", "assignee": "dev", "body": NO_TESTS_BRIEF,
                     "workspace_path": str(tmp_path)}, "runs": []}
    path = boards.put([card])
    message = gates.handoff_refusal(HANDOFF, show=lambda: merge.parse_card(projection(path, CARD)),
                                    git=merge.run_command)
    assert "TESTS" in message
    ctx = worker(plugin, monkeypatch, "dev", settings={"review_chain": ["qa", "sec"]})
    assert tool(ctx, "kanban_request_review", HANDOFF) == block(message)
    assert ctx.terminal == [] and BOARD in boards.asked


# --- the plan review barrier (pre_llm_call and pre_tool_call) ---------------------------------------------------

def plan_world(home, plugin, briefs=1):
    """The plan-review world of test_plan_review_gate.py, with `briefs` cards named in round 2."""
    home.add("impl", auto_load=world.IMPLEMENT)
    home.add("rev", auto_load=world.REVIEW)
    world.set_plan_review(home, "impl", dict(world.SETTINGS))
    others = [f"t_d00000{n:02x}" for n in range(2, briefs + 1)]
    r2_body = world.R2_BODY.replace(f"BRIEFS:\n{world.DEV}\n", "BRIEFS:\n" + "".join(
        f"{task}\n" for task in [world.DEV, *others]))
    receipts = world.good_receipts()
    receipts[world.R2] = world.receipt(world.R2, world.RUN2, 2, "approved", r2_body,
                                       briefs={task: world.sha(world.DEV_BODY) for task in [world.DEV, *others]})
    cards = world.good_cards()
    cards[world.R2] = world.round_card(world.R2, r2_body, world.RUN2, parents=[world.R1])
    directory = plugin.plan_review.receipts_dir(home.root)
    world.write_receipts(directory, receipts)
    return cards, directory


@pytest.fixture
def plan_home(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    return home


def implementer(plugin, monkeypatch):
    return worker(plugin, monkeypatch, "impl", task=world.DEV, run=str(world.DEV_RUN))


def test_a_valid_plan_review_is_read_in_process_and_lets_the_turn_and_the_tool_through(plugin, monkeypatch, boards,
                                                                                     plan_home):
    cards, _ = plan_world(plan_home, plugin)
    boards.put(cards.values())
    ctx = implementer(plugin, monkeypatch)
    assert world.turn(ctx) is None
    assert tool(ctx, "read_file", {"path": "x"}) is None
    assert ctx.terminal == [] and BOARD in boards.asked


def test_a_broken_plan_review_is_read_in_process_with_the_same_message(plugin, monkeypatch, boards, plan_home):
    _, directory = plan_world(plan_home, plugin)
    receipts, cards = world.broken("round-body-changed")
    world.write_receipts(directory, receipts)
    path = boards.put(cards.values())
    texts = {task: projection(path, task) for task in cards}
    expected = plan_review.card_refusal(task_id=world.DEV, board=BOARD, show=plan_review.reader(answering(texts), BOARD),
                                        directory=directory, settings=dict(world.SETTINGS))
    assert expected
    ctx = implementer(plugin, monkeypatch)
    assert world.turn(ctx) == block(expected)
    assert tool(ctx, "read_file", {"path": "x"}) == block(expected)
    assert ctx.terminal == []


def _hold(path: Path, ready: threading.Event, release: threading.Event):
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.execute("BEGIN EXCLUSIVE")
    conn.execute("UPDATE tasks SET title = 'x'")
    ready.set()
    release.wait(60)
    conn.execute("ROLLBACK")
    conn.close()


def test_eight_briefs_under_an_exclusive_lock_end_in_deadline_within_one_shared_deadline(plugin, monkeypatch, boards,
                                                                                         plan_home):
    cards, _ = plan_world(plan_home, plugin, briefs=8)
    path = boards.put(cards.values())
    ctx = implementer(plugin, monkeypatch)
    assert world.turn(ctx) is None  # the 8-brief world is valid when the board is free
    ready, release = threading.Event(), threading.Event()
    holder = threading.Thread(target=_hold, args=(path, ready, release))
    holder.start()
    try:
        assert ready.wait(10)
        started = time.monotonic()
        directive = world.turn(ctx)
        took = time.monotonic() - started
    finally:
        release.set()
        holder.join(60)
    assert directive == block("conveyor: could not read the card (deadline)")
    assert took <= DEADLINE + 1.0, f"took {took:.2f}s"
    assert world.turn(ctx) is None  # a new invocation has a new deadline
    assert ctx.terminal == []
