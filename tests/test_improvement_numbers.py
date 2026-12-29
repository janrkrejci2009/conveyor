"""Acceptance tests for "Melhoria no conveyor 3/3" (owned by the Architect; do not change).

The improvement card carries the numbers of the last 7 x 24h of the factory: only counts, ids and durations,
never the text of a card. The tests reach the feature only through the registered `on_kanban_dispatch_tick`
hook, against a disposable board of the installed Hermes, and they make every event through the Hermes API
(claim, block, request review, request changes, link, recompute): an event is never inserted by hand. The
tests only move the time stamps of events and runs that the API wrote, to put them inside or outside the window.
No network.

The numbers section is the end of the card body, after the fixed text of card 1/3:

    Números dos últimos 7 dias:
    - devoluções: 4 (t_aaaaaaaa 3, t_bbbbbbbb 1)
    - bloqueios dependency: 0
    - bloqueios needs_input: 2 (t_cccccccc 2)
    - bloqueios capability: 0
    - bloqueios transient: 0
    - bloqueios sem tipo: 0
    - espera antes da 1ª rodada: mediana 25 min, máximo 60 min (t_dddddddd 60, t_eeeeeeee 25)
    - quedas: 0
    - quedas crashed: 0
    - quedas timed_out (prazo ou limite de iterações): 0
    - quedas stale: 0
    - quedas spawn_failed (falha ao iniciar): 0
    - quedas gave_up (sem gatilho registrado): 0

One line per number, in this order. A count line is `0`, or the total and then, between parentheses, at most
5 `<id> <count>` pairs, the highest count first and the lowest id first on a tie. The five lines after `quedas`
split its runs by type, each with its own top 5; they add up to `quedas`. A run that ended in `gave_up` is counted
under the outcome that caused it, kept by Hermes in `task_runs.metadata.trigger_outcome` (`crashed`, `timed_out`,
`stale` or `spawn_failed`); a `gave_up` with no readable trigger (no metadata, invalid JSON, no such key or any other
value) goes to the last line, which is expected to stay at 0. The wait line is
`nenhum card`, or the median and the maximum in whole minutes (the median of an even count is the whole part
of the mean of the two middle values) and then at most 5 `<id> <minutes>` pairs, the longest first and the
lowest id first on a tie. When the numbers cannot be computed the section is the single line
`Números dos últimos 7 dias: indisponíveis (falha ao calcular).` and the card is still created.
"""

import json
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HERMES = Path.home() / ".hermes" / "hermes-agent"
if HERMES.is_dir() and str(HERMES) not in sys.path:
    sys.path.append(str(HERMES))
kb = pytest.importorskip("hermes_cli.kanban_db", reason="the Hermes source is not installed")
kbc = pytest.importorskip("hermes_cli.kanban_db_connect")
dispatch = pytest.importorskip("hermes_cli.kanban_db_dispatch")

PREFIX = "conveyor:improvement:"
HEADER = "Números dos últimos 7 dias:"
FAILED = "Números dos últimos 7 dias: indisponíveis (falha ao calcular)."
DROP_LABELS = {"crashed": "quedas crashed", "timed_out": "quedas timed_out (prazo ou limite de iterações)",
               "stale": "quedas stale", "spawn_failed": "quedas spawn_failed (falha ao iniciar)",
               "gave_up": "quedas gave_up (sem gatilho registrado)"}
LABELS = ["devoluções", "bloqueios dependency", "bloqueios needs_input", "bloqueios capability",
          "bloqueios transient", "bloqueios sem tipo", "espera antes da 1ª rodada", "quedas", *DROP_LABELS.values()]
TRIGGERS = tuple(outcome for outcome in DROP_LABELS if outcome != "gave_up")
KINDS = {"dependency": "bloqueios dependency", "needs_input": "bloqueios needs_input",
         "capability": "bloqueios capability", "transient": "bloqueios transient", None: "bloqueios sem tipo"}
DROPS = ("crashed", "timed_out", "stale", "gave_up", "spawn_failed")
SECRET = "SEGREDO-do-card-4711"
DAY = 24 * 60

PAIRS = r"t_[0-9a-f]{8} \d+(?:, t_[0-9a-f]{8} \d+)*"
COUNT = re.compile(rf"0|(\d+) \(({PAIRS})\)")
WAIT = re.compile(rf"nenhum card|mediana (\d+) min, máximo (\d+) min \(({PAIRS})\)")
LINE = re.compile(r"- ([^:]+): (.+)")
CARD = re.compile(r"t_[0-9a-f]{8}")


class Context:
    profile_name = "default"

    def __init__(self, settings):
        self.settings = settings
        self.hooks = {}

    def register_skill(self, *a, **kw):
        pass

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_cli_command(self, *a, **kw):
        pass

    def register_system_prompt_section(self, *a, **kw):
        pass

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def session_source(self):
        return ""

    def dispatch_tool(self, name, args):
        return "{}"


class Factory:
    """A board with the backlog card; every card of the tests is made through the Hermes API."""

    def __init__(self, plugin, home):
        self.plugin = plugin
        home.add("architect")
        home.add("developer", auto_load=["conveyor:worker-contract", "conveyor:implement"])
        home.add("qa-reviewer", auto_load=["conveyor:worker-contract", "conveyor:review"])
        kbc.init_db()
        self.conn = kbc.connect()
        self.backlog = kb.create_task(self.conn, title="lista de melhorias", body="x", assignee=None,
                                      workspace_kind="scratch", initial_status="blocked")
        self.counted = set()

    # cards and events, through the API -------------------------------------------------------------

    def card(self, assignee="developer", title="card", body="x", parents=(), initial_status="running",
             max_retries=None, max_runtime_seconds=None):
        task = kb.create_task(self.conn, title=title, body=body, assignee=assignee, parents=list(parents),
                              workspace_kind="scratch", initial_status=initial_status, max_retries=max_retries,
                              max_runtime_seconds=max_runtime_seconds)
        if assignee in ("architect", "developer", "qa-reviewer"):
            self.counted.add(task)
        return task

    def claim(self, task):
        got = kb.claim_task(self.conn, task)
        assert got is not None
        return got

    def block(self, task, kind, reason="r"):
        self.claim(task)
        assert kb.block_task(self.conn, task, reason=reason, kind=kind)

    def back(self, task, reason="r", reviewer="qa-reviewer"):
        """One return: the implementer asks for review, the reviewer sends the card back."""
        self.claim(task)
        assert kb.request_review(self.conn, task, summary=reason, reviewer=reviewer)
        assert kb.claim_review_task(self.conn, task) is not None
        ok, _ = kb.request_changes(self.conn, task, reason=reason)
        assert ok

    def drop(self, task, outcome, error="err"):
        """One failure through the Hermes failure path. At the default limit of 2 the second failure of a card
        closes its run as `gave_up` and keeps the cause in `metadata.trigger_outcome`; a card made with a high
        `max_retries` keeps the outcome that was asked for."""
        self.claim(task)
        dispatch._record_task_failure(self.conn, task, error, outcome=outcome, release_claim=True, end_run=True)

    def time_out(self, task):
        """One expired time limit, closed by the real Hermes path (`enforce_max_runtime`, with a fake signal):
        the run ends `timed_out` and the card is never closed as `gave_up`. The card needs `max_runtime_seconds`."""
        self.claim(task)
        with kb.write_txn(self.conn):
            self.conn.execute("UPDATE tasks SET worker_pid = 999999 WHERE id = ?", (task,))
            self.conn.execute("UPDATE task_runs SET started_at = strftime('%s','now') - 600 "
                              "WHERE id = (SELECT current_run_id FROM tasks WHERE id = ?)", (task,))
        assert dispatch.enforce_max_runtime(self.conn, signal_fn=lambda pid, sig: None) == [task]

    def runs(self, task):
        """The `(outcome, trigger_outcome or None)` of every run of the card that ended in a drop outcome."""
        rows = self.conn.execute("SELECT outcome, metadata FROM task_runs WHERE task_id = ? ORDER BY id", (task,))
        return [(outcome, json.loads(metadata or "{}").get("trigger_outcome")) for outcome, metadata in rows]

    def set_metadata(self, task, metadata, outcome="gave_up"):
        """Replace the stored metadata of the runs of the card that ended in `outcome` (raw text, or None)."""
        with kb.write_txn(self.conn):
            self.conn.execute("UPDATE task_runs SET metadata = ? WHERE task_id = ? AND outcome = ?",
                              (metadata, task, outcome))

    def blocked_by_dependency(self, task):
        """A running card that waits for a parent that is not done: Hermes writes `dependency_wait` with the kind."""
        parent = self.card(assignee="stranger")
        got = self.claim(task)
        kb.link_tasks(self.conn, parent, task, expected_child_run_id=got.current_run_id)
        assert kb.block_task(self.conn, task, reason="r", kind="dependency")

    # time -----------------------------------------------------------------------------------------

    def settle(self, minutes=120):
        """Nothing is running, and every event and run of the board is at least `minutes` old."""
        with kb.write_txn(self.conn):
            self.conn.execute("UPDATE tasks SET status = 'done' WHERE assignee IS NOT NULL")
            self.conn.execute("UPDATE task_events SET created_at = MIN(created_at, strftime('%s','now') - ?)",
                              (minutes * 60,))
            self.conn.execute("UPDATE task_runs SET ended_at = MIN(ended_at, strftime('%s','now') - ?) "
                              "WHERE ended_at IS NOT NULL", (minutes * 60,))

    def events(self, task, kind):
        rows = self.conn.execute("SELECT id FROM task_events WHERE task_id = ? AND kind = ? ORDER BY id", (task, kind))
        return [row[0] for row in rows]

    def stamp(self, task, kind, minutes_ago, nth=0):
        """Move the `nth` event of `kind` of the card to `minutes_ago` minutes before now."""
        event = self.events(task, kind)[nth]
        with kb.write_txn(self.conn):
            self.conn.execute("UPDATE task_events SET created_at = strftime('%s','now') - ? WHERE id = ?",
                              (minutes_ago * 60, event))

    def stamp_runs(self, task, outcome, minutes_ago):
        with kb.write_txn(self.conn):
            self.conn.execute("UPDATE task_runs SET ended_at = strftime('%s','now') - ? "
                              "WHERE task_id = ? AND outcome = ?", (minutes_ago * 60, task, outcome))

    def wait(self, task, ready, claimed, ready_kind="created"):
        """The ready event of the card at `ready` minutes ago and its first `claimed` at `claimed` minutes ago."""
        self.stamp(task, ready_kind, ready, nth=-1 if ready_kind != "created" else 0)
        self.stamp(task, "claimed", claimed)

    # the tick ----------------------------------------------------------------------------------------

    def tick(self):
        """Run the dispatch tick of the idle board; return the body of the card it created."""
        settings = {"board": "default", "planner": "architect", "workers": ["developer", "qa-reviewer"],
                    "backlog_card": self.backlog}
        ctx = Context({"improvement": settings})
        self.plugin.register(ctx)
        ctx.hooks["on_kanban_dispatch_tick"](board="default", profile_name="default", dry_run=False,
                                             outcome="idle", result=None)
        rows = self.conn.execute("SELECT id FROM tasks WHERE idempotency_key = ?",
                                 (f"{PREFIX}default:{date.today().isoformat()}",)).fetchall()
        assert len(rows) == 1, "the idle board got no improvement card"
        return kb.get_task(self.conn, rows[0][0]).body

    def numbers(self):
        """Settle the board, run the tick and read the numbers section of the card body."""
        self.settle()
        return read(self.tick())


def read(body):
    """The numbers section as {label: value}, and the strict grammar of every line of it."""
    assert body.count(HEADER) == 1, body
    lines = [line for line in body.split(HEADER)[1].splitlines() if line.strip()]
    found = {}
    for line in lines:
        match = LINE.fullmatch(line)
        assert match, f"line outside the grammar: {line!r}"
        found[match.group(1)] = match.group(2)
    assert list(found) == LABELS, list(found)
    for label, value in found.items():
        assert (WAIT if label == "espera antes da 1ª rodada" else COUNT).fullmatch(value), f"{label}: {value!r}"
    return found


def count(value):
    """`(total, [(id, n), ...])` of a count line."""
    if value == "0":
        return 0, []
    match = COUNT.fullmatch(value)
    return int(match.group(1)), [(pair.split()[0], int(pair.split()[1])) for pair in match.group(2).split(", ")]


def wait(value):
    """`(median, maximum, [(id, minutes), ...])` of the wait line, or None for no card."""
    if value == "nenhum card":
        return None
    match = WAIT.fullmatch(value)
    pairs = [(pair.split()[0], int(pair.split()[1])) for pair in match.group(3).split(", ")]
    return int(match.group(1)), int(match.group(2)), pairs


@pytest.fixture
def factory(plugin, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setattr(plugin, "_spawn", lambda work: None)
    built = Factory(plugin, home)
    yield built
    built.conn.close()


def ranked(pairs):
    """The order of the rule: the highest first, the lowest id first on a tie."""
    return sorted(pairs, key=lambda pair: (-pair[1], pair[0]))


# the section ------------------------------------------------------------------------------------

def test_a_quiet_board_gets_the_section_with_every_number_at_zero(factory):
    factory.card("developer")
    shown = factory.numbers()
    assert [count(shown[label]) for label in LABELS if label != "espera antes da 1ª rodada"] == [(0, [])] * 12
    assert wait(shown["espera antes da 1ª rodada"]) is None


def test_the_fixed_text_of_card_1_of_3_stays_before_the_numbers(factory):
    factory.card("developer")
    factory.settle()
    body = factory.tick()
    assert body.startswith("Leia o card ")
    assert f"Leia o card {factory.backlog}" in body.split(HEADER)[0]
    assert "nada que valha hoje" in body.split(HEADER)[0]
    assert body.split(HEADER)[0].strip().endswith("Conclua este card.")


# returns ----------------------------------------------------------------------------------------

def test_a_return_is_counted_for_each_card(factory):
    first, second = factory.card(), factory.card()
    for _ in range(3):
        factory.back(first)
    factory.back(second)
    total, listed = count(factory.numbers()["devoluções"])
    assert total == 4
    assert listed == ranked([(first, 3), (second, 1)])


def test_the_passage_between_reviewers_is_not_a_return(factory):
    relayed, returned = factory.card(), factory.card()
    for _ in range(2):
        factory.back(relayed, reason="conveyor: approved by qa-reviewer")
    factory.back(returned)
    assert count(factory.numbers()["devoluções"]) == (1, [(returned, 1)])


def test_a_return_with_the_relay_words_after_the_start_is_counted(factory):
    task = factory.card()
    factory.back(task, reason="ver o texto: conveyor: approved by qa-reviewer")
    assert count(factory.numbers()["devoluções"]) == (1, [(task, 1)])


def test_a_return_outside_the_window_or_of_a_card_nobody_counts_is_left_out(factory):
    inside, edge, old, stranger = factory.card(), factory.card(), factory.card(), factory.card(assignee="stranger")
    for task in (inside, edge, old, stranger):
        factory.back(task)
    factory.settle()
    factory.stamp(edge, "changes_requested", 7 * DAY - 60)
    factory.stamp(old, "changes_requested", 7 * DAY + 60)
    assert count(read(factory.tick())["devoluções"]) == (2, ranked([(inside, 1), (edge, 1)]))


# blocks by type ---------------------------------------------------------------------------------

def test_the_blocks_are_counted_by_type_from_the_hermes_events(factory):
    needs, capability, transient, untyped, depends = (factory.card() for _ in range(5))
    factory.block(needs, "needs_input")
    factory.block(capability, "capability")
    factory.block(transient, "transient")
    factory.block(untyped, None)
    factory.blocked_by_dependency(depends)
    shown = factory.numbers()
    assert count(shown["bloqueios needs_input"]) == (1, [(needs, 1)])
    assert count(shown["bloqueios capability"]) == (1, [(capability, 1)])
    assert count(shown["bloqueios transient"]) == (1, [(transient, 1)])
    assert count(shown["bloqueios sem tipo"]) == (1, [(untyped, 1)])
    assert count(shown["bloqueios dependency"]) == (1, [(depends, 1)])


def test_the_block_loop_event_counts_under_its_kind(factory):
    task = factory.card()
    factory.block(task, "needs_input")
    assert kb.unblock_task(factory.conn, task)
    factory.claim(task)
    assert kb.block_task(factory.conn, task, reason="r", kind="needs_input")
    assert factory.events(task, "block_loop_detected") and len(factory.events(task, "blocked")) == 1
    shown = factory.numbers()
    assert count(shown["bloqueios needs_input"]) == (2, [(task, 2)])
    assert all(count(shown[KINDS[kind]])[0] == 0 for kind in KINDS if kind != "needs_input")


def test_the_wait_for_an_open_parent_and_the_first_block_of_a_new_card_are_not_blocks(factory):
    parent = factory.card(assignee="stranger")
    child = factory.card(parents=[parent])
    parked = factory.card(initial_status="blocked")
    assert factory.events(child, "dependency_wait") and factory.events(parked, "blocked")
    shown = factory.numbers()
    assert [count(shown[label]) for label in LABELS[1:6]] == [(0, [])] * 5


def test_a_block_outside_the_window_or_of_a_card_nobody_counts_is_left_out(factory):
    inside, old, stranger = factory.card(), factory.card(), factory.card(assignee="stranger")
    for task in (inside, old, stranger):
        factory.block(task, "capability")
    factory.settle()
    factory.stamp(old, "blocked", 7 * DAY + 60)
    assert count(read(factory.tick())["bloqueios capability"]) == (1, [(inside, 1)])


# wait before the first round -----------------------------------------------------------------------

def test_the_wait_is_counted_from_the_event_that_made_the_card_ready(factory):
    from_created = factory.card()
    factory.claim(from_created)
    parent = factory.card(assignee="stranger")
    from_promoted = factory.card(parents=[parent])
    assert kb.complete_task(factory.conn, parent, summary="x")
    kb.recompute_ready(factory.conn)
    factory.claim(from_promoted)
    from_unblocked = factory.card(initial_status="blocked")
    assert kb.unblock_task(factory.conn, from_unblocked)
    factory.claim(from_unblocked)
    assert factory.events(from_promoted, "promoted") and factory.events(from_unblocked, "unblocked")
    factory.settle()
    factory.wait(from_created, ready=600, claimed=590)
    factory.stamp(from_promoted, "created", 900)
    factory.wait(from_promoted, ready=300, claimed=270, ready_kind="promoted")
    factory.stamp(from_unblocked, "created", 1200)
    factory.wait(from_unblocked, ready=500, claimed=440, ready_kind="unblocked")
    median, maximum, listed = wait(read(factory.tick())["espera antes da 1ª rodada"])
    assert (median, maximum) == (30, 60)
    assert listed == ranked([(from_created, 10), (from_promoted, 30), (from_unblocked, 60)])


def test_the_last_ready_event_before_the_first_claim_is_the_one_that_counts(factory):
    first = factory.card()
    held = factory.card(initial_status="blocked")
    assert kb.unblock_task(factory.conn, held)
    factory.claim(first)
    factory.claim(held)
    factory.settle()
    factory.stamp(first, "created", 900)
    factory.stamp(first, "claimed", 100)
    factory.stamp(held, "created", 800)
    factory.stamp(held, "unblocked", 400)
    factory.stamp(held, "claimed", 380)
    median, maximum, listed = wait(read(factory.tick())["espera antes da 1ª rodada"])
    assert (median, maximum) == (410, 800)
    assert listed == ranked([(first, 800), (held, 20)])


def test_an_unblock_that_did_not_leave_the_card_ready_is_not_a_ready_event(factory):
    parent = factory.card(assignee="stranger")
    child = factory.card(parents=[parent], initial_status="blocked")
    assert kb.unblock_task(factory.conn, child)
    assert kb.complete_task(factory.conn, parent, summary="x")
    kb.recompute_ready(factory.conn)
    factory.claim(child)
    factory.settle()
    assert factory.events(child, "promoted") and factory.events(child, "unblocked")
    # the unblock left the card in `todo` (it has a payload); only `promoted` made it ready
    factory.stamp(child, "created", 1000)
    factory.stamp(child, "promoted", 700)
    factory.stamp(child, "unblocked", 100)
    factory.stamp(child, "claimed", 80)
    assert wait(read(factory.tick())["espera antes da 1ª rodada"]) == (620, 620, [(child, 620)])


def test_the_median_of_an_even_count_is_the_whole_part_of_the_mean(factory):
    short, long = factory.card(), factory.card()
    factory.claim(short)
    factory.claim(long)
    factory.settle()
    factory.wait(short, ready=300, claimed=290)
    factory.wait(long, ready=300, claimed=275)
    assert wait(read(factory.tick())["espera antes da 1ª rodada"])[:2] == (17, 25)


def test_the_wait_is_of_the_first_claim_and_only_when_that_claim_is_in_the_window(factory):
    early, later = factory.card(), factory.card()
    factory.drop(early, "crashed")
    factory.claim(early)
    factory.claim(later)
    factory.settle()
    # the first claim of `early` is 8 days old, its second one is inside the window
    factory.stamp(early, "created", 8 * DAY + 600)
    factory.stamp(early, "claimed", 8 * DAY, nth=0)
    factory.stamp(early, "claimed", 100, nth=1)
    factory.wait(later, ready=300, claimed=280)
    assert wait(read(factory.tick())["espera antes da 1ª rodada"]) == (20, 20, [(later, 20)])


def test_the_wait_of_a_card_nobody_counts_is_left_out(factory):
    mine, stranger = factory.card(), factory.card(assignee="stranger")
    factory.claim(mine)
    factory.claim(stranger)
    factory.settle()
    factory.wait(mine, ready=300, claimed=290)
    factory.wait(stranger, ready=900, claimed=100)
    assert wait(read(factory.tick())["espera antes da 1ª rodada"]) == (10, 10, [(mine, 10)])


# drops ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("outcome", DROPS)
def test_each_drop_outcome_is_counted(factory, outcome):
    task = factory.card()
    factory.drop(task, outcome)
    shown = factory.numbers()
    assert count(shown["quedas"]) == (1, [(task, 1)])
    # a first failure is recorded with the outcome that was asked for; a `gave_up` has no trigger on its run
    assert {kind: count(shown[label]) for kind, label in DROP_LABELS.items()} == {
        kind: (1, [(task, 1)]) if kind == outcome else (0, []) for kind in DROP_LABELS}


def test_drops_are_counted_by_run_and_listed_by_card(factory):
    twice, once = factory.card(), factory.card()
    factory.drop(twice, "crashed")
    factory.drop(twice, "timed_out")  # the 2nd failure at the default limit: `gave_up`, caused by `timed_out`
    factory.drop(once, "stale")
    shown = factory.numbers()
    assert count(shown["quedas"]) == (3, ranked([(twice, 2), (once, 1)]))
    assert count(shown[DROP_LABELS["crashed"]]) == (1, [(twice, 1)])
    assert count(shown[DROP_LABELS["timed_out"]]) == (1, [(twice, 1)])
    assert count(shown[DROP_LABELS["stale"]]) == (1, [(once, 1)])
    assert count(shown[DROP_LABELS["spawn_failed"]]) == count(shown[DROP_LABELS["gave_up"]]) == (0, [])


def test_a_run_that_ended_in_something_else_is_not_a_drop(factory):
    blocked, returned = factory.card(), factory.card()
    factory.block(blocked, "needs_input")
    factory.back(returned)
    shown = factory.numbers()
    assert count(shown["quedas"]) == (0, [])
    assert all(count(shown[label]) == (0, []) for label in DROP_LABELS.values())


def test_a_drop_is_dated_by_the_end_of_its_run(factory):
    inside, old, stranger = factory.card(), factory.card(), factory.card(assignee="stranger")
    for task in (inside, old, stranger):
        factory.drop(task, "crashed")
    factory.settle()
    factory.stamp_runs(old, "crashed", 7 * DAY + 60)
    assert count(read(factory.tick())["quedas"]) == (1, [(inside, 1)])


# drops by type ----------------------------------------------------------------------------------

def others_are_zero(shown, kind):
    return all(count(shown[label]) == (0, []) for name, label in DROP_LABELS.items() if name != kind)


def test_a_mix_of_types_on_one_card_and_on_more_than_five_cards_is_split_without_changing_the_total(factory):
    # (a) a card that takes several drops is made with a high limit, so each outcome is stored as asked
    cards = [factory.card(max_retries=10) for _ in range(7)]
    plan = [{"crashed": 3}, {"timed_out": 2, "stale": 1}, {"spawn_failed": 2}, {"crashed": 1, "stale": 1},
            {"timed_out": 1}, {"stale": 1}, {"spawn_failed": 1}]
    for task, drops in zip(cards, plan):
        for outcome, times in drops.items():
            for _ in range(times):
                factory.drop(task, outcome)
    assert all(outcome != "gave_up" for task in cards for outcome, _ in factory.runs(task))
    shown = factory.numbers()
    # the global line is the sum of the types of each card, ranked before the cut, with no card twice
    assert count(shown["quedas"]) == (13, ranked([(task, sum(drops.values())) for task, drops in zip(cards, plan)])[:5])
    split = {outcome: ranked([(task, drops[outcome]) for task, drops in zip(cards, plan) if outcome in drops])
             for outcome in DROP_LABELS}
    for outcome, label in DROP_LABELS.items():
        assert count(shown[label]) == (sum(n for _, n in split[outcome]) if split[outcome] else 0, split[outcome][:5]), label
    assert [count(shown[label])[0] for label in DROP_LABELS.values()] == [4, 3, 3, 3, 0]
    assert sum(count(shown[label])[0] for label in DROP_LABELS.values()) == count(shown["quedas"])[0] == 13


def test_a_type_line_lists_at_most_five_cards_by_number_and_still_counts_every_card(factory):
    tasks = [factory.card(max_retries=10) for _ in range(7)]
    for task, times in zip(tasks, (1, 1, 1, 1, 1, 2, 3)):
        for _ in range(times):
            factory.drop(task, "stale")
    shown = factory.numbers()
    expected = ranked([(tasks[6], 3), (tasks[5], 2)] + sorted((task, 1) for task in tasks[:5])[:3])
    assert count(shown[DROP_LABELS["stale"]]) == (10, expected)
    assert count(shown["quedas"]) == (10, expected)
    assert others_are_zero(shown, "stale")


@pytest.mark.parametrize("kind", TRIGGERS)
def test_two_drops_of_one_type_at_the_default_limit_are_counted_under_that_type(factory, kind):
    # (b) two failures to start and (d) two expired deadlines at the default limit of 2 failures: Hermes closes the
    # second run as `gave_up` and keeps the cause in `metadata.trigger_outcome`; the card counts the cause
    task = factory.card()
    factory.drop(task, kind)
    factory.drop(task, kind)
    assert factory.runs(task) == [(kind, None), ("gave_up", kind)], "Hermes no longer records the cause this way"
    shown = factory.numbers()
    assert count(shown["quedas"]) == (2, [(task, 2)])
    assert count(shown[DROP_LABELS[kind]]) == (2, [(task, 2)])
    assert others_are_zero(shown, kind)


def test_two_expired_deadlines_by_the_real_path_are_counted_as_timed_out(factory):
    # (c) the real Hermes path closes both runs `timed_out`, and the card tripping the limit adds no `gave_up` run
    task = factory.card(max_runtime_seconds=60)
    factory.time_out(task)
    factory.time_out(task)
    assert factory.runs(task) == [("timed_out", None), ("timed_out", None)]
    shown = factory.numbers()
    assert count(shown["quedas"]) == (2, [(task, 2)])
    assert count(shown[DROP_LABELS["timed_out"]]) == (2, [(task, 2)])
    assert others_are_zero(shown, "timed_out")


def test_a_crash_followed_by_a_deadline_at_the_default_limit_is_one_of_each(factory):
    task = factory.card()
    factory.drop(task, "crashed")
    factory.drop(task, "timed_out")
    assert factory.runs(task) == [("crashed", None), ("gave_up", "timed_out")]
    shown = factory.numbers()
    assert count(shown[DROP_LABELS["crashed"]]) == (1, [(task, 1)])
    assert count(shown[DROP_LABELS["timed_out"]]) == (1, [(task, 1)])
    assert count(shown[DROP_LABELS["gave_up"]]) == (0, [])


@pytest.mark.parametrize("kind", TRIGGERS)
def test_a_gave_up_is_counted_under_the_trigger_kept_in_its_metadata(factory, kind):
    task = factory.card()
    factory.drop(task, "gave_up")
    factory.set_metadata(task, json.dumps({"failures": 2, "trigger_outcome": kind}))
    shown = factory.numbers()
    assert count(shown["quedas"]) == (1, [(task, 1)])
    assert count(shown[DROP_LABELS[kind]]) == (1, [(task, 1)])
    assert others_are_zero(shown, kind)


@pytest.mark.parametrize("metadata", [
    None, "", "not json", "[]", "null", "{}", '{"trigger_outcome": null}', '{"trigger_outcome": 7}',
    '{"trigger_outcome": ["crashed"]}', '{"trigger_outcome": "reclaimed"}', '{"trigger_outcome": "gave_up"}',
    f'{{"trigger_outcome": "{SECRET}"}}', "{broken",
])
def test_a_gave_up_with_no_known_trigger_goes_to_the_last_line_and_is_never_unavailable(factory, metadata):
    # (e) no metadata, invalid JSON, no key or an unknown value: the run is still counted, in the last line
    task = factory.card()
    factory.drop(task, "gave_up")
    factory.set_metadata(task, metadata)
    factory.settle()
    body = factory.tick()
    shown = read(body)
    assert "indisponíveis" not in body and "falha ao calcular" not in body and SECRET not in body
    assert count(shown["quedas"]) == (1, [(task, 1)])
    assert count(shown[DROP_LABELS["gave_up"]]) == (1, [(task, 1)])
    assert others_are_zero(shown, "gave_up")


def test_only_a_gave_up_run_is_classified_by_its_metadata(factory):
    crashed, completed = factory.card(), factory.card()
    factory.drop(crashed, "crashed")
    factory.set_metadata(crashed, json.dumps({"trigger_outcome": "stale"}), outcome="crashed")
    factory.claim(completed)
    assert kb.complete_task(factory.conn, completed, summary="x")
    factory.set_metadata(completed, json.dumps({"trigger_outcome": "stale"}), outcome="completed")
    shown = factory.numbers()
    assert count(shown["quedas"]) == (1, [(crashed, 1)])
    assert count(shown[DROP_LABELS["crashed"]]) == (1, [(crashed, 1)])
    assert others_are_zero(shown, "crashed")


def test_a_run_whose_outcome_is_none_of_the_five_is_in_no_line_even_with_a_trigger(factory):
    task = factory.card()
    factory.drop(task, "crashed")
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE task_runs SET outcome = 'reclaimed', metadata = ? WHERE task_id = ?",
                             (json.dumps({"trigger_outcome": "crashed"}), task))
    shown = factory.numbers()
    assert count(shown["quedas"]) == (0, [])
    assert all(count(shown[label]) == (0, []) for label in DROP_LABELS.values())


def test_every_type_line_obeys_the_window_of_the_end_of_the_run_and_the_counted_profiles(factory):
    direct = [factory.card() for _ in range(3)] + [factory.card(assignee="stranger")]
    budget = [factory.card() for _ in range(3)] + [factory.card(assignee="stranger")]
    for task in direct:
        factory.drop(task, "stale")
    for task in budget:
        factory.drop(task, "gave_up")
        factory.set_metadata(task, json.dumps({"trigger_outcome": "timed_out"}))
    factory.settle()
    for group, outcome in ((direct, "stale"), (budget, "gave_up")):
        factory.stamp_runs(group[1], outcome, 7 * DAY - 60)
        factory.stamp_runs(group[2], outcome, 7 * DAY + 60)
    shown = read(factory.tick())
    assert count(shown["quedas"]) == (4, ranked([(direct[0], 1), (direct[1], 1), (budget[0], 1), (budget[1], 1)]))
    assert count(shown[DROP_LABELS["stale"]]) == (2, ranked([(direct[0], 1), (direct[1], 1)]))
    assert count(shown[DROP_LABELS["timed_out"]]) == (2, ranked([(budget[0], 1), (budget[1], 1)]))
    assert count(shown[DROP_LABELS["gave_up"]]) == (0, [])


def test_run_metadata_that_cannot_be_read_gets_the_fixed_notice_and_no_partial_numbers(factory, monkeypatch):
    factory.drop(factory.card(), "stale")
    factory.settle()
    real = kbc.connect

    def guarded(*args, **kwargs):
        conn = real(*args, **kwargs)
        conn.set_authorizer(lambda action, table, column, *_: sqlite3.SQLITE_DENY
                            if (action, table, column) == (sqlite3.SQLITE_READ, "task_runs", "metadata")
                            else sqlite3.SQLITE_OK)
        return conn

    monkeypatch.setattr(kbc, "connect", guarded)
    body = factory.tick()
    assert FAILED in body
    assert "quedas" not in body.split(HEADER)[1]


# the list of ids ----------------------------------------------------------------------------------

def test_at_most_five_ids_are_listed_by_number_and_the_total_still_counts_every_card(factory):
    tasks = [factory.card() for _ in range(7)]
    for task, times in zip(tasks, (1, 1, 1, 1, 1, 2, 3)):
        for _ in range(times):
            factory.back(task)
    total, listed = count(factory.numbers()["devoluções"])
    assert total == 10
    assert len(listed) == 5
    assert listed == ranked([(tasks[6], 3), (tasks[5], 2)] + sorted((task, 1) for task in tasks[:5])[:3])


def test_at_most_five_ids_in_the_wait_list_the_longest_first(factory):
    tasks = [factory.card() for _ in range(7)]
    for task in tasks:
        factory.claim(task)
    factory.settle()
    for number, task in enumerate(tasks):
        factory.wait(task, ready=600, claimed=600 - 10 * (number % 4 + 1))
    median, maximum, listed = wait(read(factory.tick())["espera antes da 1ª rodada"])
    expected = ranked([(task, 10 * (number % 4 + 1)) for number, task in enumerate(tasks)])[:5]
    assert (median, maximum) == (20, 40)
    assert listed == expected


# no text of a card ------------------------------------------------------------------------------

def test_the_text_of_a_card_never_reaches_the_body(factory):
    task = factory.card(title=f"título {SECRET}", body=f"corpo {SECRET}")
    blocked = factory.card(title=f"outro {SECRET}")
    factory.back(task, reason=f"motivo {SECRET}")
    factory.block(blocked, "capability", reason=f"bloqueio {SECRET}")
    factory.drop(factory.card(title=f"queda {SECRET}"), "crashed", error=f"erro {SECRET}")
    kb.add_comment(factory.conn, task, "developer", f"comentário {SECRET}")
    kb.add_comment(factory.conn, factory.backlog, "architect", f"item {SECRET}")
    factory.settle()
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE task_runs SET summary = ?", (f"resumo {SECRET}",))
    body = factory.tick()
    assert SECRET not in body
    shown = read(body)
    assert count(shown["devoluções"])[0] == 1 and count(shown["bloqueios capability"])[0] == 1


def test_the_section_holds_only_counts_ids_and_minutes_of_counted_cards(factory):
    for _ in range(2):
        factory.back(factory.card(title=f"x {SECRET}"))
    factory.drop(factory.card(), "gave_up")
    claimed = factory.card()
    factory.claim(claimed)
    factory.card(assignee="stranger", title=f"alheio {SECRET}")
    factory.settle()
    factory.wait(claimed, ready=300, claimed=285)
    body = factory.tick()
    section = body.split(HEADER)[1]
    read(body)
    assert set(CARD.findall(section)) <= factory.counted


# when it cannot be computed -------------------------------------------------------------------------

def test_a_failure_to_calculate_still_creates_the_card_and_says_so(factory, monkeypatch):
    factory.back(factory.card())
    factory.settle()
    real = kbc.connect

    def guarded(*args, **kwargs):
        conn = real(*args, **kwargs)

        def authorizer(action, arg1, arg2, db, trigger):
            if action == sqlite3.SQLITE_READ and (arg1, arg2) == ("task_events", "payload"):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn.set_authorizer(authorizer)
        return conn

    monkeypatch.setattr(kbc, "connect", guarded)
    body = factory.tick()
    assert FAILED in body
    assert "devoluções" not in body.split(HEADER)[1]
    assert f"Leia o card {factory.backlog}" in body.split(HEADER)[0]


def test_a_working_calculation_never_says_it_failed(factory):
    factory.back(factory.card())
    factory.settle()
    body = factory.tick()
    assert "indisponíveis" not in body and "falha ao calcular" not in body
