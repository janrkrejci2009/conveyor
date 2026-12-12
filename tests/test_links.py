# Acceptance tests frozen by the Architect for card t_c9f74360 on the main of 2026-12-11 (with #16, #17, #19).
"""Acceptance tests for "Link de PR sem trava 1/1" (the Architect's file: do not change it).

The Hermes respawn guard keeps a card out of the ready lane for 24 hours after a comment that holds a
GitHub pull request URL. conveyor rewrites each such URL in the body of a `kanban_comment` of a conveyor
role into `owner/repo#number`, so no comment of a worker trips the guard. All names and numbers are
fictitious.
"""

import importlib.util
import logging
import re
from pathlib import Path

import pytest

from conveyor import links

_spec = importlib.util.spec_from_file_location("link_gate_world", Path(__file__).with_name("test_plan_review_gate.py"))
world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(world)

ROOT = Path(__file__).resolve().parent.parent

# A literal copy of `_RESPAWN_GUARD_PR_URL_RE` in hermes_cli/kanban_db_respawn_guard.py of Hermes v1.0.0
# (2e0157dd). The floor probe compares links.PR_URL_RE with the tag's own object.
GUARD = re.compile(r"https?://github\.com/[^/\s]+/[^/\s]+/pull/\d+", re.IGNORECASE)
MARKER = "SEGREDO-LINK-123"
URL = "https://github.com/acme/widgets/pull/42"


def guard_free(text):
    return GUARD.search(text) is None


# --- links.rewrite ----------------------------------------------------------------------------------

def test_the_pattern_is_an_exact_copy_of_the_guard():
    assert links.PR_URL_RE.pattern == GUARD.pattern
    assert links.PR_URL_RE.flags == GUARD.flags
    assert links.PR_URL_RE.groups == 0, "no capture groups: the probe compares the pattern text with the tag's"


@pytest.mark.parametrize("body, expected", [
    (URL, "acme/widgets#42"),
    (f"PR aberto: {URL} pronto.", "PR aberto: acme/widgets#42 pronto."),
    ("http://github.com/acme/widgets/pull/7", "acme/widgets#7"),
    ("HTTPS://GITHUB.COM/Acme/Widgets/PULL/7", "Acme/Widgets#7"),
    (f"{URL} e https://github.com/acme/gears/pull/8", "acme/widgets#42 e acme/gears#8"),
    (f"{URL}/files#diff-abc", "acme/widgets#42/files#diff-abc"),
    (f"[PR]({URL})", "[PR](acme/widgets#42)"),
    ("https://github.com/acme/widgets/pull/\u0664\u0662", "acme/widgets#\u0664\u0662"),
    (f"linha 1\n{URL}\nlinha 3", "linha 1\nacme/widgets#42\nlinha 3"),
])
def test_each_pull_request_url_becomes_owner_repo_number(body, expected):
    assert links.rewrite(body) == expected
    assert guard_free(expected)


@pytest.mark.parametrize("body", [
    "sem link nenhum",
    "acme/widgets#42 já reescrito",
    "https://github.com/acme/widgets/pulls/42",
    "https://github.com/acme/widgets/issues/42",
    "https://gitlab.com/acme/widgets/pull/42",
    "",
])
def test_a_body_with_nothing_to_rewrite_gives_none(body):
    assert links.rewrite(body) is None


@pytest.mark.parametrize("body", [None, 5, b"https://github.com/acme/widgets/pull/42", ["x"], {"body": URL}])
def test_a_body_that_is_not_text_gives_none_without_an_exception(body):
    assert links.rewrite(body) is None


def test_rewriting_twice_changes_nothing_the_second_time():
    once = links.rewrite(f"veja {URL}")
    assert once == "veja acme/widgets#42"
    assert links.rewrite(once) is None


# --- the pre_tool_call hook -------------------------------------------------------------------------

@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=world.IMPLEMENT)
    home.add("rev", auto_load=world.REVIEW)
    home.add("plain", auto_load=())
    return home


def worker(plugin, monkeypatch, profile="impl", source="kanban"):
    monkeypatch.setenv("HERMES_KANBAN_TASK", world.DEV)
    monkeypatch.setenv("HERMES_KANBAN_BOARD", world.BOARD)
    monkeypatch.setenv("HERMES_KANBAN_RUN_ID", str(world.DEV_RUN))
    ctx = world.FakeContext(world.good_cards(), profile_name=profile, source=source)
    plugin.register(ctx)
    return ctx


def comment(ctx, args):
    return ctx.hooks["pre_tool_call"](tool_name="kanban_comment", args=args)


def modified(answer, body):
    return answer == {"action": "modify", "args": {"body": body}}


@pytest.mark.parametrize("profile", ["impl", "rev"])
def test_a_conveyor_role_gets_its_comment_rewritten(plugin, monkeypatch, profiles, profile):
    ctx = worker(plugin, monkeypatch, profile=profile)
    answer = comment(ctx, {"task_id": world.DEV, "body": f"PR: {URL}"})
    assert modified(answer, "PR: acme/widgets#42")


def test_the_comment_on_another_card_is_rewritten_too(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch)
    assert modified(comment(ctx, {"task_id": "t_d0000009", "body": URL}), "acme/widgets#42")


def test_the_directive_carries_only_the_body(plugin, monkeypatch, profiles):
    ctx = worker(plugin, monkeypatch)
    answer = comment(ctx, {"task_id": world.DEV, "body": URL, "author": "impl"})
    assert answer["action"] == "modify" and set(answer["args"]) == {"body"}


@pytest.mark.parametrize("profile, source", [("plain", "kanban"), ("ghost", "kanban"), ("impl", "cli"), ("impl", "")])
def test_outside_a_conveyor_role_in_a_kanban_session_nothing_changes(plugin, monkeypatch, profiles, profile, source):
    ctx = worker(plugin, monkeypatch, profile=profile, source=source)
    assert comment(ctx, {"task_id": world.DEV, "body": URL}) is None


@pytest.mark.parametrize("args", [
    None, "texto", ["x"], {}, {"task_id": world.DEV}, {"task_id": world.DEV, "body": ""},
    {"task_id": world.DEV, "body": 5}, {"task_id": world.DEV, "body": None},
    {"task_id": world.DEV, "body": "sem link"}, {"task_id": world.DEV, "body": "acme/widgets#42"},
])
def test_a_comment_with_nothing_to_rewrite_gets_no_directive(plugin, monkeypatch, profiles, args):
    ctx = worker(plugin, monkeypatch)
    assert comment(ctx, args) is None


def test_an_internal_error_leaves_the_comment_alone_and_logs_only_the_error_type(plugin, monkeypatch, profiles, caplog):
    def boom(body):
        raise RuntimeError(f"{MARKER} {body}")

    ctx = worker(plugin, monkeypatch)
    monkeypatch.setattr(plugin.links, "rewrite", boom)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        answer = comment(ctx, {"task_id": world.DEV, "body": f"{MARKER} {URL}"})
    assert answer is None
    warnings = [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1
    text = warnings[0].getMessage()
    assert "RuntimeError" in text
    assert MARKER not in text and "github.com" not in text


def test_the_plan_barrier_still_comes_first(plugin, monkeypatch, profiles):
    world.set_plan_review(profiles, "impl", dict(world.SETTINGS))
    ctx = worker(plugin, monkeypatch)
    answer = comment(ctx, {"task_id": world.DEV, "body": URL})
    assert world.vetoed(answer)


@pytest.mark.parametrize("tool, args", [
    ("kanban_block", {"task_id": world.DEV, "reason": f"esperando {URL}"}),
    ("terminal", {"command": f"echo {URL}"}),
])
def test_other_tools_are_never_rewritten(plugin, monkeypatch, profiles, tool, args):
    ctx = worker(plugin, monkeypatch)
    answer = ctx.hooks["pre_tool_call"](tool_name=tool, args=dict(args))
    if isinstance(answer, dict) and answer.get("action") == "modify":  # another guard may modify, never the URL
        assert "body" not in answer["args"]
        assert URL in " ".join(str(value) for value in answer["args"].values())


# --- what the plugin tells people and workers -------------------------------------------------------

SKILL_LINE = "In a `kanban_comment`, cite a pull request as `owner/repo#N`, never by its URL."
DISCLOSURE = "rewrites each GitHub pull request URL in the body of a kanban_comment into owner/repo#number"


@pytest.mark.parametrize("skill", ["implement", "review"])
def test_the_role_skills_tell_the_worker_to_cite_without_the_url(skill):
    assert SKILL_LINE in (ROOT / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")


def test_the_reference_doc_discloses_the_rewrite():
    section = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8").split("## What conveyor does on your machine", 1)[1]
    section = section.split("\n## ", 1)[0]
    assert DISCLOSURE in section


def test_the_floor_table_names_kanban_comment_in_the_pre_tool_call_row():
    rows = [line for line in (ROOT / "docs" / "hermes-floor.md").read_text(encoding="utf-8").splitlines()
            if line.startswith("| `pre_tool_call`")]
    assert len(rows) == 1 and "kanban_comment" in rows[0]
