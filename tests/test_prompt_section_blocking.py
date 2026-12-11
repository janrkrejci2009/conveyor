"""The fail-closed text of the `conveyor-contract` section must lead a worker to a blocked card (card "Contrato no prompt 1/1", QA round 1).

Hermes v1.0.0 refuses `kanban_block` with `kind` `capability` on a goal_mode card and leaves it
running, so the text names `needs_input`, which blocks a card in both modes. Also: a
`skills.auto_load` that is not a list is a profile that cannot be read, not a profile with no role.

The live part runs only when CONVEYOR_HERMES_REPO names the public Hermes clone, on the real tool
handler of v1.0.0 (tests/hermes_runtime.py) with synthetic cards.
"""

import json
import os
import re
import sys
import types
from pathlib import Path

import pytest
from ruamel.yaml import YAML

TESTS = Path(__file__).resolve().parent
REPO = os.environ.get("CONVEYOR_HERMES_REPO")
V100 = "2e0157dd930767521e3f9ed1a7f61a7b59a0576d"
TOLD = re.compile(r"call `kanban_block` with `kind` `(\w+)`")


def test_the_fail_closed_text_tells_the_worker_to_block_with_needs_input(plugin):
    text = plugin.prompt_section.FAIL_CLOSED
    assert TOLD.findall(text) == ["needs_input"]
    assert len(text.replace("`", "")) <= 1500


def test_the_fail_closed_text_names_capability_only_as_something_not_to_use(plugin):
    text = plugin.prompt_section.FAIL_CLOSED
    assert [match.start() for match in re.finditer("capability", text)] != []
    for match in re.finditer("capability", text):
        assert text[max(0, match.start() - 20):match.start()].endswith("Do not use `"), text[match.start() - 40:match.end()]


# --- a skills.auto_load that is not a list ---------------------------------------------------------------

class Ctx:
    profile_name = "odd"

    def __init__(self):
        self.sections = {}

    def register_skill(self, name, path): pass

    def register_hook(self, name, callback): pass

    def register_cli_command(self, name, help, setup_fn, handler_fn): pass

    def get_config(self, key, default=None):
        return default

    def dispatch_tool(self, name, args):
        return "{}"

    def session_source(self):
        return "kanban"

    def in_delegated_child(self, *, include_subprocesses=False):
        return False

    def fork_origin(self):
        return ""

    def register_system_prompt_section(self, id, content, *, position="after_memory", max_chars=4000):
        self.sections[id] = content


def write_profile(home, auto_load):
    directory = home.root / "profiles" / "odd"
    directory.mkdir(parents=True)
    with (directory / "config.yaml").open("w", encoding="utf-8") as stream:
        YAML(typ="safe").dump({"plugins": {"enabled": ["conveyor"]}, "skills": {"auto_load": auto_load}}, stream)


def registered(plugin, home, monkeypatch, auto_load):
    write_profile(home, auto_load)
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_0000feed")
    ctx = Ctx()
    plugin.register(ctx)
    return ctx.sections["conveyor-contract"](types.MappingProxyType({"profile_name": "odd"}))


@pytest.mark.parametrize("auto_load", ["conveyor:implement", {"conveyor:implement": True}, 7],
                         ids=["string", "mapping", "number"])
def test_an_auto_load_that_is_not_a_list_gives_the_fail_closed_text(plugin, home, monkeypatch, auto_load):
    assert registered(plugin, home, monkeypatch, auto_load) == plugin.prompt_section.FAIL_CLOSED


def test_an_empty_auto_load_list_is_a_profile_with_no_role_and_gets_an_empty_section(plugin, home, monkeypatch):
    assert registered(plugin, home, monkeypatch, []) == ""


def test_a_valid_auto_load_list_still_gets_the_contract(plugin, home, monkeypatch):
    text = registered(plugin, home, monkeypatch, ["conveyor:implement", "conveyor:worker-contract"])
    assert text not in ("", plugin.prompt_section.FAIL_CLOSED) and "kanban_request_review" in text


def test_the_roles_the_hooks_read_are_not_changed_by_a_bad_auto_load(plugin, home, monkeypatch):
    """The old hooks keep reading roles_of: a string auto_load is still no role for them."""
    write_profile(home, "conveyor:implement")
    facts = plugin.doctor.read_profile(home.root, "odd")
    assert plugin.doctor.roles_of(facts) == []


# --- the real handler of Hermes v1.0.0 ---------------------------------------------------------------------

@pytest.fixture(scope="module")
def live(tmp_path_factory):
    if not REPO:
        pytest.skip("set CONVEYOR_HERMES_REPO to the public Hermes clone")
    sys.path.insert(0, str(TESTS))
    from hermes_runtime import Runtime

    runtime = Runtime(REPO, V100, tmp_path_factory.mktemp("runtime"))
    done = runtime.python(str(TESTS / "prompt_block_live_runner.py"), "prompt-block-live")
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_live_the_kind_the_text_tells_blocks_a_card_with_and_without_goal_mode(live):
    assert live["told"] == "needs_input"
    assert (live["plain"]["status"], live["plain"]["kind"]) == ("blocked", "needs_input"), live["plain"]
    assert (live["goal"]["status"], live["goal"]["kind"]) == ("blocked", "needs_input"), live["goal"]


def test_live_control_capability_leaves_a_goal_mode_card_running(live):
    assert live["control_goal_capability"]["status"] == "running", live["control_goal_capability"]
