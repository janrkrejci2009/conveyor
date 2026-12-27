"""Acceptance tests for "Melhoria no conveyor 2/3" (owned by the Architect; do not change).

`hermes conveyor doctor` tells when the improvement card is off by mistake or stuck:
- a warning for each invalid field of the `improvement` setting (same rules as card 1/3), naming the field;
- a warning for an improvement card (key `conveyor:improvement:`) open in `blocked` or `triage`, naming its id;
- a profile that has the setting filled is checked without a name, and needs no role;
- the doctor reads the board read-only: it never creates, migrates or writes the file.
"""

import hashlib
import re
import sys
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor import doctor

ROOT = Path(__file__).resolve().parent.parent
HERMES = Path.home() / ".hermes" / "hermes-agent"
if HERMES.is_dir() and str(HERMES) not in sys.path:
    sys.path.append(str(HERMES))

IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
PREFIX = "conveyor:improvement:"
FIELDS = ("board", "planner", "workers", "backlog_card", "idle_minutes", "max_per_day")
INVALID, STUCK = "improvement-invalida", "improvement-card-parado"


def hermes():
    kb = pytest.importorskip("hermes_cli.kanban_db", reason="the Hermes source is not installed")
    kbc = pytest.importorskip("hermes_cli.kanban_db_connect")
    return kb, kbc


def put_setting(home, name, value):
    """Write `plugins.entries.conveyor.settings.improvement` into the config of profile `name`."""
    path = (home.root if name == "default" else home.root / "profiles" / name) / "config.yaml"
    yaml = YAML(typ="safe")
    config = yaml.load(path.read_text(encoding="utf-8")) or {}
    settings = config.setdefault("plugins", {}).setdefault("entries", {}).setdefault("conveyor", {}).setdefault("settings", {})
    settings["improvement"] = value
    with path.open("w", encoding="utf-8") as stream:
        yaml.dump(config, stream)


def mine(report, code=None):
    return [f for f in report.findings if f.code in ((INVALID, STUCK) if code is None else (code,))]


def fields_of(report):
    """The setting fields that the `improvement-invalida` messages name, each alone between backticks."""
    text = " ".join(f.message for f in mine(report, INVALID))
    return {field for field in FIELDS if f"`{field}`" in text}


class World:
    """A Hermes home with the gateway (`default`), a planner and two workers, and a board with the backlog card."""

    def __init__(self, home, monkeypatch):
        self.kb, self.kbc = hermes()
        self.home = home
        monkeypatch.setenv("HERMES_HOME", str(home.root))
        monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
        home.add("default")
        home.add("architect")
        home.add("developer", auto_load=IMPLEMENT)
        home.add("qa-reviewer", auto_load=REVIEW)
        self.kbc.init_db()
        self.conn = self.kbc.connect()
        self.backlog = self.card(None, status="blocked", title="lista de melhorias")

    def card(self, assignee, status="ready", title="card", key=None):
        task_id = self.kb.create_task(self.conn, title=title, body="x", assignee=assignee, idempotency_key=key,
                                      workspace_kind="scratch")
        with self.kb.write_txn(self.conn):
            self.conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
        return task_id

    def setting(self, **changes):
        value = {"board": "default", "planner": "architect", "workers": ["developer", "qa-reviewer"],
                 "backlog_card": self.backlog}
        value.update(changes)
        return {key: item for key, item in value.items() if item is not None}

    def report(self, value=None, **changes):
        """The doctor's report for `default`, whose config holds the setting (the default setting plus `changes`)."""
        put_setting(self.home, "default", self.setting(**changes) if value is None else value)
        (found,) = doctor.run(self.home.root, ["default"])
        return found

    def board_file(self):
        return self.kb.kanban_db_path(board="default")

    def settle(self):
        """Close the writer so the file on disk is complete before it is hashed."""
        self.conn.close()


@pytest.fixture
def world(home, monkeypatch):
    built = World(home, monkeypatch)
    yield built
    try:
        built.conn.close()
    except Exception:
        pass


# the setting ------------------------------------------------------------------------------------

def test_a_valid_setting_gives_no_finding(world):
    found = world.report()
    assert found.findings == () and found.ok is True


def test_a_valid_setting_with_idle_minutes_gives_no_finding(world):
    assert world.report(idle_minutes=30).findings == ()


@pytest.mark.parametrize("changes, field", [
    ({"max_per_day": 2}, "max_per_day"),
    ({"board": 1}, "board"),
    ({"board": "nope"}, "board"),
    ({"planner": ["architect"]}, "planner"),
    ({"planner": "nobody"}, "planner"),
    ({"planner": "developer"}, "planner"),
    ({"workers": "developer"}, "workers"),
    ({"workers": []}, "workers"),
    ({"workers": ["developer", "nobody"]}, "workers"),
    ({"workers": ["developer", 7]}, "workers"),
    ({"backlog_card": "t_00000000"}, "backlog_card"),
    ({"backlog_card": 5}, "backlog_card"),
    ({"idle_minutes": 0}, "idle_minutes"),
    ({"idle_minutes": True}, "idle_minutes"),
    ({"idle_minutes": "60"}, "idle_minutes"),
])
def test_an_invalid_field_is_a_warning_that_names_the_field(world, changes, field):
    found = world.report(**changes)
    assert fields_of(found) == {field}
    assert [(f.level, f.code) for f in found.findings] == [(doctor.Level.WARNING, INVALID)]
    assert found.ok is True


@pytest.mark.parametrize("key", ["board", "planner", "workers", "backlog_card"])
def test_a_missing_required_key_names_that_key(world, key):
    found = world.report(**{key: None})
    assert fields_of(found) == {key}


@pytest.mark.parametrize("value", ["yes", ["default"], 3])
def test_a_setting_that_is_not_a_mapping_names_improvement(world, value):
    found = world.report(value)
    (finding,) = found.findings
    assert (finding.level, finding.code) == (doctor.Level.WARNING, INVALID)
    assert "`improvement`" in finding.message
    assert fields_of(found) == set()


def test_each_invalid_field_gets_its_own_mention(world):
    found = world.report(planner="nobody", idle_minutes=0)
    assert fields_of(found) == {"planner", "idle_minutes"}


def test_a_message_never_holds_a_value_of_the_setting(world):
    found = world.report(planner="leak-bait-aa", workers=["developer", "leak-bait-bb"], board="leak-bait-cc",
                         idle_minutes="leak-bait-dd")
    text = " ".join(f.message for f in found.findings)
    assert "leak-bait" not in text
    assert {"planner", "workers", "board", "idle_minutes"} <= fields_of(found)


def test_an_empty_mapping_is_the_default_and_gives_no_finding(world):
    found = world.report({})
    assert mine(found) == []


# the stuck card ---------------------------------------------------------------------------------

@pytest.mark.parametrize("status", ["blocked", "triage"])
def test_an_improvement_card_open_in_blocked_or_triage_is_a_warning_with_its_id(world, status):
    stuck = world.card("architect", status=status, key=f"{PREFIX}default:2026-01-05")
    found = world.report()
    (finding,) = found.findings
    assert (finding.level, finding.code) == (doctor.Level.WARNING, STUCK)
    assert stuck in finding.message
    assert found.ok is True


@pytest.mark.parametrize("status", ["ready", "running", "review", "todo", "done", "archived"])
def test_an_improvement_card_in_any_other_status_is_not_stuck(world, status):
    world.card("architect", status=status, key=f"{PREFIX}default:2026-01-05")
    assert world.report().findings == ()


def test_only_the_key_identifies_the_card(world):
    world.card("architect", status="blocked", title="Melhoria: puxar a próxima (2026-01-05)")
    world.card("architect", status="blocked", key="conveyor:other:default:2026-01-05")
    assert world.report().findings == ()


def test_each_stuck_card_is_named(world):
    first = world.card("architect", status="blocked", key=f"{PREFIX}default:2026-01-04")
    second = world.card("architect", status="triage", key=f"{PREFIX}default:2026-01-05")
    found = world.report()
    text = " ".join(f.message for f in mine(found, STUCK))
    assert first in text and second in text
    assert {f.code for f in found.findings} == {STUCK}


def test_a_message_names_the_id_and_not_the_title_or_the_body(world):
    world.card("architect", status="blocked", title="leak-bait-title", key=f"{PREFIX}default:2026-01-05")
    stuck = world.card("architect", status="triage", title="leak-bait-title-2", key=f"{PREFIX}default:2026-01-06")
    found = world.report()
    text = " ".join(f.message for f in mine(found, STUCK))
    assert stuck in text and "leak-bait" not in text


def test_a_stuck_card_is_found_even_with_another_field_invalid(world):
    stuck = world.card("architect", status="blocked", key=f"{PREFIX}default:2026-01-05")
    found = world.report(idle_minutes=0)
    assert {f.code for f in found.findings} == {INVALID, STUCK}
    assert stuck in " ".join(f.message for f in mine(found, STUCK))


def test_without_the_setting_a_stuck_card_gives_no_improvement_finding(world):
    world.card("architect", status="blocked", key=f"{PREFIX}default:2026-01-05")
    (found,) = doctor.run(world.home.root, ["default"])
    codes = [f.code for f in found.findings]
    assert "no-role" in codes and not [code for code in codes if code.startswith("improvement-")]


# who is checked, and the role -------------------------------------------------------------------

def test_a_profile_that_only_has_the_setting_is_checked_without_a_name_and_needs_no_role(home, monkeypatch, capsys):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("default")
    put_setting(home, "default", {"board": "nope", "planner": "architect", "workers": ["developer"],
                                  "backlog_card": "t_00000000"})
    reports = doctor.run(home.root, [])
    assert [r.profile for r in reports] == ["default"]
    (found,) = reports
    assert found.roles == ()
    assert "no-role" not in [f.code for f in found.findings]
    assert found.ok is True
    assert {f.code for f in found.findings} == {INVALID}
    args = type("Args", (), {"conveyor_command": "doctor", "profiles": [], "json": True})()
    assert doctor.handle(args) == 0
    assert '"profile": "default"' in capsys.readouterr().out


def test_a_profile_named_with_only_the_setting_gets_no_no_role_error(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("default")
    put_setting(home, "default", "yes")
    (found,) = doctor.run(home.root, ["default"])
    assert [f.code for f in found.findings] == [INVALID]
    assert doctor.check_profile(doctor.read_profile(home.root, "default")) == []


def test_the_setting_in_a_profile_with_another_role_keeps_its_other_checks(world):
    put_setting(world.home, "developer", world.setting())
    (found,) = doctor.run(world.home.root, ["developer"])
    assert [f.code for f in found.findings] == ["no-review-chain"]


def test_a_profile_with_the_setting_still_needs_the_plugin_enabled(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("default", enabled=())
    put_setting(home, "default", "yes")
    (found,) = doctor.run(home.root, [])
    codes = [f.code for f in found.findings]
    assert "plugin-not-enabled" in codes and "no-role" not in codes
    assert found.ok is False


def test_a_profile_with_no_setting_and_no_skill_stays_out_of_the_search(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("default")
    home.add("bystander")
    put_setting(home, "default", {})
    put_setting(home, "bystander", None)
    assert doctor.run(home.root, []) == []


def test_the_profile_with_the_setting_joins_the_ones_found_by_skill(world):
    put_setting(world.home, "default", world.setting())
    names = [r.profile for r in doctor.run(world.home.root, [])]
    assert "default" in names and "developer" in names and "qa-reviewer" in names
    assert "architect" not in names


# read-only --------------------------------------------------------------------------------------

def test_the_doctor_never_calls_connect_or_init_db(world, monkeypatch):
    stuck = world.card("architect", status="blocked", key=f"{PREFIX}default:2026-01-05")
    world.settle()

    def refuse(*args, **kwargs):
        raise AssertionError("the doctor must not open the board with connect() or init_db()")

    for module in (world.kb, world.kbc):
        for name in ("connect", "init_db"):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, refuse)
    found = world.report()
    assert stuck in " ".join(f.message for f in found.findings)


def test_the_board_file_is_the_same_after_the_doctor(world):
    world.card("architect", status="blocked", key=f"{PREFIX}default:2026-01-05")
    world.settle()
    path = world.board_file()
    before = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns, path.stat().st_size)
    found = world.report()
    assert {f.code for f in found.findings} == {STUCK}
    after = (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns, path.stat().st_size)
    assert after == before


def test_a_board_that_does_not_exist_is_not_created(world):
    path = world.kb.kanban_db_path(board="nope")
    assert not path.parent.exists()
    found = world.report(board="nope")
    assert fields_of(found) == {"board"}
    assert not path.exists() and not path.parent.exists()


def test_a_default_board_with_no_file_is_not_created(home, monkeypatch):
    kb, _ = hermes()
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    home.add("default")
    home.add("architect")
    home.add("developer", auto_load=IMPLEMENT)
    put_setting(home, "default", {"board": "default", "planner": "architect", "workers": ["developer"],
                                  "backlog_card": "t_00000000"})
    path = kb.kanban_db_path(board="default")
    assert not path.exists()
    (found,) = doctor.run(home.root, ["default"])
    assert "board" in fields_of(found)
    assert not path.exists()


def test_a_board_file_that_cannot_be_read_does_not_stop_the_doctor(world):
    world.settle()
    world.board_file().write_bytes(b"this is not a sqlite file" * 100)
    found = world.report(planner="nobody")
    assert "planner" in fields_of(found)
    assert mine(found, STUCK) == []


# the tick keeps off a board that has no file (note of the 1/3 review) ---------------------------

class Context:
    profile_name = "default"

    def __init__(self, settings):
        self.settings, self.hooks = settings, {}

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


def test_the_tick_does_not_create_the_default_board_file(home, plugin, monkeypatch):
    kb, _ = hermes()
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_BOARD", "default")
    monkeypatch.setattr(plugin, "_spawn", lambda work: None)
    home.add("default")
    home.add("architect")
    home.add("developer", auto_load=IMPLEMENT)
    path = kb.kanban_db_path(board="default")
    assert not path.exists()
    ctx = Context({"improvement": {"board": "default", "planner": "architect", "workers": ["developer"],
                                   "backlog_card": "t_00000000"}})
    plugin.register(ctx)
    ctx.hooks["on_kanban_dispatch_tick"](board="default", profile_name="default", dry_run=False, outcome="idle",
                                         result=None)
    assert not path.exists()


# documents --------------------------------------------------------------------------------------

def reference_section():
    text = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    return re.split(r"^## ", text.split("\n## Doctor findings\n", 1)[1], flags=re.M)[0]


@pytest.mark.parametrize("code", [INVALID, STUCK])
def test_the_reference_lists_each_new_code_as_a_warning(code):
    assert re.search(rf"^\| `{code}` \| warning \|", reference_section(), re.M)


def test_the_reference_says_the_doctor_reads_the_board_read_only_and_names_the_setting():
    text = reference_section()
    assert "read-only" in text
    assert "improvement" in text


@pytest.mark.parametrize("code", [INVALID, STUCK])
def test_the_changelog_mentions_each_new_code(code):
    assert f"`{code}`" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
