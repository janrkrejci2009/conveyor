"""Every refusal of a plan-review round names the field and the card's own id, and never echoes the card's text.

They reuse the fictitious world of `test_plan_review_receipt.py` (the Architect's file, untouched).
"""

import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("terminal_reads")

_spec = importlib.util.spec_from_file_location("plan_receipt_world", Path(__file__).with_name("test_plan_review_receipt.py"))
world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(world)

R1, R2, DEV = world.R1, world.R2, world.DEV

@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("rev", auto_load=world.REVIEW)
    home.add("impl", auto_load=world.IMPLEMENT)
    return home


BAD_SERIES = "t_A0000001"
BAD_LINE = "t_ZZZZZZZZ"

ROUND_ONE = [
    (world.r1_body(round_="3"), "PLAN ROUND"),
    (world.r1_body(round_="um"), "PLAN ROUND"),
    (world.r1_body(series=BAD_SERIES), "PLAN SERIES"),
    (world.r1_body(series=R2), "PLAN SERIES"),
    ("Card de documento.\nPLAN SERIES: t_a0000001\n" + world.MARKER, "PLAN ROUND"),
    ("Card de documento.\nPLAN ROUND: 1\n" + world.MARKER, "PLAN SERIES"),
    (world.r1_body() + "PLAN ROUND: 1\n", "PLAN ROUND"),
]

ROUND_TWO = [
    (world.r2_body(briefs=()), "BRIEFS"),
    (world.r2_body(briefs=(BAD_LINE,)), "BRIEFS"),
    (world.r2_body(briefs=(DEV, DEV)), "BRIEFS"),
    (world.r2_body().replace("BRIEFS:\n", "BRIEFS: " + DEV + "\n"), "BRIEFS"),
    (world.r2_body().replace("BRIEFS:", "BRIEFS:\nBRIEFS:", 1), "BRIEFS"),
    (world.r2_body().replace("AUTHOR RESPONSE: 1 aceito; 2 recusado com motivo.\n", ""), "AUTHOR RESPONSE"),
    (world.r2_body().replace("AUTHOR RESPONSE: 1 aceito; 2 recusado com motivo.", "AUTHOR RESPONSE:"), "AUTHOR RESPONSE"),
    (world.r2_body(series=R2), "PLAN SERIES"),
]


def message_of(answer, field, own):
    assert world.refused(answer)
    message = answer["message"]
    assert field in message and own in message
    assert BAD_SERIES not in message and BAD_LINE not in message
    return message


@pytest.mark.parametrize("body, field", ROUND_ONE)
def test_a_round_one_header_refusal_names_the_field_and_the_own_id(plugin, monkeypatch, profiles, body, field):
    ctx = world.worker(plugin, monkeypatch, {R1: world.shown(R1, body)})
    world.attempt(ctx)
    message_of(world.complete(ctx), field, R1)
    assert not world.receipt_file(plugin, profiles, R1).exists()


@pytest.mark.parametrize("body, field", ROUND_TWO)
def test_a_round_two_header_refusal_names_the_field_and_the_own_id(plugin, monkeypatch, profiles, body, field):
    world.round_one(plugin, monkeypatch)
    ctx = world.r2_world(plugin, monkeypatch, body=body)
    message_of(world.complete(ctx), field, R2)
    assert not world.receipt_file(plugin, profiles, R2).exists()


def test_a_round_two_without_round_one_in_its_parents_names_the_own_id(plugin, monkeypatch, profiles):
    world.round_one(plugin, monkeypatch)
    ctx = world.r2_world(plugin, monkeypatch, parents=())
    message_of(world.complete(ctx), "round 1", R2)


def test_round_two_without_a_round_one_receipt_names_the_own_id(plugin, monkeypatch, profiles):
    ctx = world.r2_world(plugin, monkeypatch)
    message_of(world.complete(ctx), "round 1", R2)


def test_a_brief_that_was_edited_during_the_review_names_the_own_id(plugin, monkeypatch, profiles):
    world.round_one(plugin, monkeypatch)
    edited = [{"kind": "edited", "run_id": None, "created_at": 150, "payload": {"fields": ["body"]}}]
    ctx = world.r2_world(plugin, monkeypatch, dev_events=edited)
    message_of(world.complete(ctx), DEV, R2)


def test_a_claim_that_is_not_in_the_events_names_the_own_id(plugin, monkeypatch, profiles):
    ctx = world.worker(plugin, monkeypatch, {R1: world.shown(R1, world.r1_body(), events=[])})
    world.attempt(ctx)
    message_of(world.complete(ctx), "claim", R1)
