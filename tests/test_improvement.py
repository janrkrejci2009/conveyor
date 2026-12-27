"""Acceptance tests for "Melhoria no conveyor 1/3" (owned by the Architect; do not change).

With the factory out of work, the dispatch tick creates one card for the planner to pull an
improvement, at most one a day. The tests reach the feature only through the registered
`on_kanban_dispatch_tick` hook, against a disposable board of the installed Hermes. No network.
"""

import sys
import threading
from datetime import date
from pathlib import Path

import pytest
from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parent.parent
HERMES = Path.home() / ".hermes" / "hermes-agent"
if HERMES.is_dir() and str(HERMES) not in sys.path:
    sys.path.append(str(HERMES))
kb = pytest.importorskip("hermes_cli.kanban_db", reason="the Hermes source is not installed")
kbc = pytest.importorskip("hermes_cli.kanban_db_connect")
kbs = pytest.importorskip("hermes_cli.kanban_db_schedule")
boards = pytest.importorskip("hermes_cli.kanban_db_boards")

PREFIX = "conveyor:improvement:"
FAR = "2099-01-01T00:00:00+00:00"


def today_key(board="default"):
    return f"{PREFIX}{board}:{date.today().isoformat()}"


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
    """A board with the backlog card (blocked, nobody's) and one card the developer finished two hours ago."""

    def __init__(self, plugin, home, monkeypatch):
        self.plugin, self.home, self.monkeypatch = plugin, home, monkeypatch
        home.add("architect")
        home.add("developer", auto_load=["conveyor:worker-contract", "conveyor:implement"])
        home.add("qa-reviewer", auto_load=["conveyor:worker-contract", "conveyor:review"])
        kbc.init_db()
        self.conn = kbc.connect()
        self.backlog = self.card(None, status="blocked", title="lista de melhorias")
        self.finished = self.card("developer", status="done")
        self.age(120)

    def card(self, assignee, status="ready", title="card", parents=(), key=None, conn=None):
        conn = conn or self.conn
        task_id = kb.create_task(conn, title=title, body="x", assignee=assignee, parents=list(parents),
                                 idempotency_key=key, workspace_kind="scratch")
        with kb.write_txn(conn):
            conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
        return task_id

    def age(self, minutes, conn=None):
        """Every event and run of the board happened `minutes` ago."""
        conn = conn or self.conn
        with kb.write_txn(conn):
            conn.execute("UPDATE task_events SET created_at = strftime('%s','now') - ?", (minutes * 60,))
            conn.execute("UPDATE task_runs SET ended_at = strftime('%s','now') - ? WHERE ended_at IS NOT NULL",
                         (minutes * 60,))

    def setting(self, **changes):
        value = {"board": "default", "planner": "architect", "workers": ["developer", "qa-reviewer"],
                 "backlog_card": self.backlog}
        value.update(changes)
        return {key: item for key, item in value.items() if item is not None}

    def hook(self, settings=None, **extra):
        ctx = Context({"improvement": self.setting() if settings is None else settings, **extra})
        self.plugin.register(ctx)
        return ctx.hooks["on_kanban_dispatch_tick"]

    def tick(self, settings=None, board="default", dry_run=False, outcome="idle", **extra):
        assert self.hook(settings, **extra)(board=board, profile_name="default", dry_run=dry_run,
                                            outcome=outcome, result=None) is None
        return self.made(board)

    def made(self, board="default"):
        """The ids of the cards with a conveyor improvement key."""
        if board != "default" and not kb.kanban_db_path(board=board).is_file():
            return []
        conn = self.conn if board == "default" else kbc.connect(board=board)
        rows = conn.execute("SELECT id FROM tasks WHERE idempotency_key LIKE ? ORDER BY rowid", (PREFIX + "%",))
        return [row[0] for row in rows]


@pytest.fixture
def factory(plugin, home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setattr(plugin, "_spawn", lambda work: None)
    built = Factory(plugin, home, monkeypatch)
    yield built
    built.conn.close()


# the card ---------------------------------------------------------------------------------------

def test_an_idle_factory_gets_one_card_for_the_planner(factory):
    made = factory.tick()
    assert len(made) == 1
    task = kb.get_task(factory.conn, made[0])
    assert task.title == f"Melhoria: puxar a próxima ({date.today().isoformat()})"
    assert (task.assignee, task.status, task.priority) == ("architect", "ready", -1)
    assert (task.workspace_kind, task.created_by, task.idempotency_key) == ("scratch", "conveyor", today_key())


@pytest.mark.parametrize("phrase", [
    "comentários", "já anotado", "já decidido", "3 vezes ou mais", "número de hoje", "o que deve melhorar",
    "nada que valha hoje", "priority -1", "comente no card",
])
def test_the_fixed_body_tells_the_planner_what_to_do(factory, phrase):
    body = kb.get_task(factory.conn, factory.tick()[0]).body
    assert factory.backlog in body
    assert phrase in body


def test_a_second_tick_creates_nothing_more(factory):
    factory.tick()
    factory.age(120)
    assert len(factory.tick()) == 1


# off by default and invalid settings ------------------------------------------------------------

@pytest.mark.parametrize("settings", [{}, "yes", ["default"]])
def test_without_a_usable_setting_nothing_is_created(factory, settings):
    assert factory.tick(settings) == []


def test_without_the_setting_at_all_nothing_is_created(factory):
    ctx = Context({})
    factory.plugin.register(ctx)
    ctx.hooks["on_kanban_dispatch_tick"](board="default", profile_name="default", dry_run=False, outcome="idle",
                                         result=None)
    assert factory.made() == []


@pytest.mark.parametrize("key", ["board", "planner", "workers", "backlog_card"])
def test_a_missing_required_key_turns_it_off(factory, key):
    settings = factory.setting()
    del settings[key]
    assert factory.tick(settings) == []


@pytest.mark.parametrize("changes", [
    {"max_per_day": 2},
    {"board": 1},
    {"planner": ["architect"]},
    {"planner": "nobody"},
    {"planner": "developer"},
    {"workers": "developer"},
    {"workers": []},
    {"workers": ["developer", "nobody"]},
    {"workers": ["developer", 7]},
    {"backlog_card": "t_00000000"},
    {"backlog_card": 5},
    {"idle_minutes": 0},
    {"idle_minutes": True},
    {"idle_minutes": "60"},
])
def test_an_invalid_value_turns_it_off(factory, changes):
    assert factory.tick(factory.setting(**changes)) == []


def test_a_board_that_does_not_exist_turns_it_off_and_is_not_created(factory):
    assert factory.tick(factory.setting(board="nope"), board="nope") == []
    assert not kb.kanban_db_path(board="nope").exists()
    assert factory.made() == []


def test_the_tick_of_another_board_does_nothing(factory):
    boards.create_board("shop")
    assert factory.tick(board="shop") == []
    assert factory.made() == []


def test_the_configured_board_gets_the_card_on_its_own_tick(factory):
    boards.create_board("shop")
    conn = kbc.connect(board="shop")
    try:
        backlog = factory.card(None, status="blocked", conn=conn)
        factory.card("developer", status="done", conn=conn)
        factory.age(120, conn=conn)
        made = factory.tick(factory.setting(board="shop", backlog_card=backlog), board="shop")
        assert len(made) == 1
        assert kb.get_task(conn, made[0]).idempotency_key == today_key("shop")
        assert factory.made() == []
    finally:
        conn.close()


@pytest.mark.parametrize("fields", [{"dry_run": True}, {"outcome": "skipped_locked"}])
def test_a_dry_run_or_a_skipped_tick_does_nothing(factory, fields):
    assert factory.tick(**fields) == []


# a) work in hand --------------------------------------------------------------------------------

@pytest.mark.parametrize("assignee", ["developer", "qa-reviewer", "architect"])
@pytest.mark.parametrize("status", ["ready", "running", "review"])
def test_a_card_in_hand_holds_the_improvement(factory, assignee, status):
    factory.card(assignee, status=status)
    factory.age(120)
    assert factory.tick() == []


def test_a_card_of_another_profile_does_not_hold_it(factory):
    factory.card("luna", status="ready")
    factory.card(None, status="ready")
    factory.age(120)
    assert len(factory.tick()) == 1


def test_a_scheduled_card_holds_it_only_with_a_deadline(factory):
    parked = factory.card("developer")
    assert kbs.schedule_task(factory.conn, parked, until=FAR)
    factory.age(120)
    assert factory.tick() == []
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE tasks SET scheduled_until = NULL WHERE id = ?", (parked,))
    assert len(factory.tick()) == 1


def test_a_blocked_or_triage_card_is_not_work(factory):
    factory.card("developer", status="blocked")
    factory.card("developer", status="triage")
    factory.age(120)
    assert len(factory.tick()) == 1


# b) todo that moves on its own ------------------------------------------------------------------

def chain(factory, parent_status, parent_assignee="developer", until=None, links=1):
    """A counted todo card `links` generations below a parent left in `parent_status`."""
    root = factory.card(parent_assignee)
    if until:
        assert kbs.schedule_task(factory.conn, root, until=until)
    last = root
    for _ in range(links):
        last = factory.card("developer", parents=[last])
    with kb.write_txn(factory.conn):
        if not until:
            factory.conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (parent_status, root))
        factory.conn.execute(
            "UPDATE tasks SET status = 'todo' WHERE id IN (SELECT child_id FROM task_links)")
    factory.age(120)


@pytest.mark.parametrize("parent_status", ["blocked", "triage", "scheduled"])
@pytest.mark.parametrize("links", [1, 2])
def test_a_todo_behind_a_stopped_card_does_not_hold_it(factory, parent_status, links):
    chain(factory, parent_status, links=links)
    assert len(factory.tick()) == 1


@pytest.mark.parametrize("parent_status", ["done", "archived"])
def test_a_todo_whose_parents_are_finished_holds_it(factory, parent_status):
    chain(factory, parent_status)
    assert factory.tick() == []


@pytest.mark.parametrize("parent_status", ["ready", "running", "review"])
@pytest.mark.parametrize("links", [1, 2])
def test_a_todo_behind_a_moving_card_of_any_profile_holds_it(factory, parent_status, links):
    chain(factory, parent_status, parent_assignee="luna", links=links)
    assert factory.tick() == []


def test_a_todo_behind_a_scheduled_deadline_holds_it(factory):
    chain(factory, "scheduled", parent_assignee="luna", until=FAR, links=2)
    assert factory.tick() == []


def test_one_stopped_parent_is_enough_to_stop_a_todo(factory):
    stopped = factory.card("luna")
    finished = factory.card("luna")
    child = factory.card("developer", parents=[stopped, finished])
    with kb.write_txn(factory.conn):
        for task_id, status in ((stopped, "blocked"), (finished, "done"), (child, "todo")):
            factory.conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
    factory.age(120)
    assert len(factory.tick()) == 1


def test_a_todo_with_no_parent_holds_it(factory):
    factory.card("developer", status="todo")
    factory.age(120)
    assert factory.tick() == []


# c) merge queue ---------------------------------------------------------------------------------

def pending(home):
    folder = home.root / "plugin-data" / "conveyor" / "merge-queue" / "pending"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shop--t_1--7.json").write_text("{}")


def test_a_merge_request_waiting_holds_it_when_merging_is_on(factory, home):
    pending(home)
    assert factory.tick(merge_enabled=True) == []


def test_a_forgotten_merge_request_does_not_hold_it_when_merging_is_off(factory, home):
    pending(home)
    assert len(factory.tick()) == 1


def test_it_runs_with_merging_on_and_an_empty_queue(factory):
    assert len(factory.tick(merge_enabled=True)) == 1


# d) idle time -----------------------------------------------------------------------------------

@pytest.mark.parametrize("minutes, idle, expected", [(30, None, 0), (61, None, 1), (30, 10, 1), (5, 10, 0)])
def test_the_factory_must_be_idle_for_idle_minutes(factory, minutes, idle, expected):
    factory.age(minutes)
    assert len(factory.tick(factory.setting(idle_minutes=idle))) == expected


def test_a_recent_run_end_counts_as_activity(factory):
    with kb.write_txn(factory.conn):
        factory.conn.execute(
            "INSERT INTO task_runs (task_id, status, started_at, ended_at, outcome) "
            "VALUES (?, 'done', strftime('%s','now') - 7200, strftime('%s','now') - 60, 'completed')",
            (factory.finished,))
    assert factory.tick() == []


def test_recent_activity_of_another_profile_does_not_count(factory):
    factory.card("luna", status="done")
    assert len(factory.tick()) == 1


def test_a_board_where_the_factory_never_did_anything_gets_nothing(factory):
    with kb.write_txn(factory.conn):
        factory.conn.execute("UPDATE tasks SET assignee = NULL WHERE id = ?", (factory.finished,))
    assert factory.tick() == []


# e) and f) one open card, one a day -------------------------------------------------------------

@pytest.mark.parametrize("status", ["blocked", "triage", "todo", "ready", "scheduled"])
def test_an_open_improvement_card_holds_the_next(factory, status):
    old = factory.card("architect", status=status, key=f"{PREFIX}default:2000-01-01")
    factory.age(120)
    assert factory.tick() == [old]


def test_a_title_alone_does_not_make_an_improvement_card(factory):
    factory.card("architect", status="blocked", title="Melhoria: puxar a próxima (2000-01-01)")
    factory.age(120)
    assert len(factory.tick()) == 1


@pytest.mark.parametrize("status", ["done", "archived"])
def test_a_closed_card_of_another_day_lets_today_start(factory, status):
    factory.card("architect", status=status, key=f"{PREFIX}default:2000-01-01")
    factory.age(120)
    assert len(factory.tick()) == 2


@pytest.mark.parametrize("status", ["done", "archived"])
def test_a_card_of_today_in_any_status_is_the_only_one_of_the_day(factory, status):
    old = factory.card("architect", status=status, key=today_key())
    factory.age(120)
    assert factory.tick() == [old]


def test_archiving_todays_card_does_not_bring_another(factory):
    made = factory.tick()
    assert kb.archive_task(factory.conn, made[0])
    factory.age(120)
    assert factory.tick() == made


def test_ticks_at_the_same_time_create_only_one(factory):
    hook = factory.hook()
    together = threading.Barrier(8)
    failures = []

    def run():
        try:
            together.wait(timeout=30)
            hook(board="default", profile_name="default", dry_run=False, outcome="idle", result=None)
        except Exception as error:  # pragma: no cover - reported below
            failures.append(error)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert failures == []
    assert len(factory.made()) == 1


# failures ---------------------------------------------------------------------------------------

def broken(*a, **kw):
    raise RuntimeError("boom")


@pytest.mark.parametrize("module, name", [(kb, "create_task"), (kb, "write_txn"), (kbc, "connect")])
def test_a_failure_to_read_or_create_does_not_raise(factory, module, name):
    hook = factory.hook()
    with factory.monkeypatch.context() as patch:
        patch.setattr(module, name, broken)
        assert hook(board="default", profile_name="default", dry_run=False, outcome="idle", result=None) is None
    assert factory.made() == []


def test_a_failing_improvement_setting_does_not_stop_the_merge(factory, home):
    pending(home)
    passes = []
    factory.monkeypatch.setattr(factory.plugin, "_spawn", lambda work: passes.append(work))

    class Failing(Context):
        def get_config(self, key, default=None):
            if key == "improvement":
                raise RuntimeError("boom")
            return super().get_config(key, default)

    ctx = Failing({"merge_enabled": True, "merge_repos": ["acme/shop"]})
    factory.plugin.register(ctx)
    ctx.hooks["on_kanban_dispatch_tick"](board="default", profile_name="default", dry_run=False, outcome="idle",
                                         result=None)
    assert len(passes) == 1


# documents, manifest and floor probe ------------------------------------------------------------

def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


@pytest.mark.parametrize("path, phrases", [
    ("docs/reference.md", ["improvement", "backlog_card", "idle_minutes", "planner", "workers",
                           "conveyor:improvement:"]),
    ("docs/limits.md", ["improvement", "scheduled", "subscriber", "midnight"]),
    ("docs/concepts.md", ["improvement"]),
    ("CHANGELOG.md", ["improvement"]),
])
def test_the_documents_describe_the_improvement_card(path, phrases):
    content = text(path)
    assert [phrase for phrase in phrases if phrase not in content] == []


def test_the_documents_no_longer_say_that_nothing_starts_from_a_timer():
    assert "Each step starts from a Kanban event, never from a timer." not in text("README.md")
    assert "Each step starts from an event of the Kanban, never from a timer." not in text("docs/concepts.md")
    assert "improvement" in text("README.md")


def test_the_manifest_declares_the_setting_off_by_default():
    manifest = YAML(typ="safe").load(text("plugin.yaml"))
    assert manifest["config_schema"]["improvement"]["default"] == {}
    assert manifest["config_schema"]["improvement"]["type"] == "dict"
    assert "improvement" in manifest["description"]


def test_the_floor_probe_drives_the_creation_in_the_pinned_release():
    probe = text("acceptance/floor_probe.py")
    check = probe[probe.index("def check_kanban_db"):]
    check = check[:check.index("\nclass ")]
    assert "create_task(" in check
    assert "write_txn(" in check
