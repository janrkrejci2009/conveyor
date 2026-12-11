"""A config.yaml whose shape hides `skills.auto_load` is a profile that cannot be read (card "Contrato no prompt 1/1", QA round 2).

`doctor.read_profile` reads an explicit null, a `skills` section that is not a mapping and a root
that is not a mapping as "no role". For the prompt section that is wrong: the worker would get no
contract and no order to stop. A key that is absent, or an empty list, stays "no role".
"""

import types

import pytest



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


def sections_text(plugin, home, monkeypatch, config_text):
    directory = home.root / "profiles" / "odd"
    directory.mkdir(parents=True)
    (directory / "config.yaml").write_text(config_text, encoding="utf-8")
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    monkeypatch.setenv("HERMES_KANBAN_TASK", "t_0000feed")
    ctx = Ctx()
    plugin.register(ctx)
    return ctx.sections["conveyor-contract"](types.MappingProxyType({"profile_name": "odd"}))


@pytest.mark.parametrize("config_text", [
    "skills:\n  auto_load:\n",
    "skills:\n  auto_load: null\n",
    "skills: conveyor:implement\n",
    "skills:\n",
    "skills:\n  - conveyor:implement\n",
    "- conveyor:implement\n",
    "just a string\n",
], ids=["null-auto-load", "explicit-null", "skills-string", "skills-null", "skills-list", "root-list", "root-string"])
def test_a_config_shape_that_hides_auto_load_gives_the_fail_closed_text(plugin, home, monkeypatch, config_text):
    assert sections_text(plugin, home, monkeypatch, config_text) == plugin.prompt_section.FAIL_CLOSED


@pytest.mark.parametrize("config_text", [
    "",
    "# only a comment\n",
    "plugins:\n  enabled: [conveyor]\n",
    "skills: {}\n",
    "skills:\n  disabled: []\n",
    "skills:\n  auto_load: []\n",
], ids=["empty-file", "comment-only", "no-skills-key", "empty-skills", "no-auto-load-key", "empty-list"])
def test_a_readable_config_with_no_role_gets_an_empty_section(plugin, home, monkeypatch, config_text):
    assert sections_text(plugin, home, monkeypatch, config_text) == ""


def test_a_config_that_is_not_yaml_gives_the_fail_closed_text(plugin, home, monkeypatch):
    assert sections_text(plugin, home, monkeypatch, "skills: [unclosed\n  - x: {\n") == plugin.prompt_section.FAIL_CLOSED


def test_a_valid_list_still_gets_the_contract(plugin, home, monkeypatch):
    text = sections_text(plugin, home, monkeypatch, "skills:\n  auto_load:\n    - conveyor:implement\n")
    assert "kanban_request_review" in text and text != plugin.prompt_section.FAIL_CLOSED
