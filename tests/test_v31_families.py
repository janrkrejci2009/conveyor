"""Acceptance tests for "Guardas v31 2/11: ler as famílias da configuração".

Written by the Architect before the code (TDD). The developer must not change this file.

The family of a model comes from the `families` setting of the implementer's profile
(`{name: {providers: [...], model_prefixes: [...]}}`), in the worker and in the merge queue.
Without `families` the default holds: anthropic and openai; google is out. All names are fictitious.
"""

import importlib.util
import json
import re
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor import merge

_spec = importlib.util.spec_from_file_location("plan_gate_world", Path(__file__).with_name("test_plan_review_gate.py"))
world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(world)

R1, R2, DEV, BOARD, MARKER = world.R1, world.R2, world.DEV, world.BOARD, world.MARKER
ROOT = Path(__file__).resolve().parent.parent

ANTHROPIC = {"providers": ["claude-subscription-directsdk-experimental", "anthropic"], "model_prefixes": ["claude-"]}
OPENAI = {"providers": ["openai-codex", "openai"], "model_prefixes": ["gpt-", "o1", "o3", "o4"]}
GOOGLE = {"providers": ["google"], "model_prefixes": ["gemini-"]}
WITH_GOOGLE = {"anthropic": ANTHROPIC, "openai": OPENAI, "google": GOOGLE}
ONLY_ANTHROPIC_AND_GOOGLE = {"anthropic": ANTHROPIC, "google": GOOGLE}


def set_families(home, profile, value):
    path = home.root / "profiles" / profile / "config.yaml"
    yaml = YAML(typ="safe")
    data = yaml.load(path.read_text(encoding="utf-8"))
    data.setdefault("plugins", {}).setdefault("entries", {}).setdefault("conveyor", {}).setdefault("settings", {})
    data["plugins"]["entries"]["conveyor"]["settings"]["families"] = value
    with path.open("w", encoding="utf-8") as stream:
        yaml.dump(data, stream)


@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("impl", auto_load=world.IMPLEMENT)
    home.add("rev", auto_load=world.REVIEW)
    world.set_plan_review(home, "impl", dict(world.SETTINGS))
    return home


@pytest.fixture
def receipts_dir(plugin, profiles):
    return plugin.plan_review.receipts_dir(profiles.root)


def google_author(**more):
    return {"reviewer": "rev", "author_family": "google", **more}


# --- 1, 2, 3: the default families ------------------------------------------------------------------------

@pytest.mark.parametrize("provider, model, expected", [
    ("claude-subscription-directsdk-experimental", "claude-opus-5-5", "anthropic"),
    ("openai-codex", "gpt-6.3-astra", "openai"),
    ("anthropic", "claude-haiku-5-5", "anthropic"),
    ("openai", "o3-mini", "openai"),
    ("  Anthropic ", "claude-haiku-5-5", "anthropic"),
    ("anthropic", "CLAUDE-Haiku-5-5", "anthropic"),
    ("anthropic", "gpt-5.5", ""),
    ("openai", "claude-sonnet-5-5", ""),
    ("google", "gemini-3-pro", ""),
    ("anthropic", "", ""),
    ("anthropic", "mystery-1", ""),
    ("acme", "mystery-1", ""),
    ("", "", ""),
    (None, None, ""),
    (7, 5, ""),
    ("my-claude-proxy", "claude-x", ""),
    ("openrouter", "openai/gpt-5.5", ""),
    ("openrouter", "anthropic/claude-haiku-5-5", ""),
    ("openai", "gpt-claude-mix", "openai"),
])
def test_default_families(plugin, provider, model, expected):
    assert plugin.plan_review.family(provider, model) == expected
    assert plugin.plan_review.family(provider, model, None) == expected


def test_the_default_families_are_anthropic_and_openai(plugin):
    assert tuple(plugin.plan_review.FAMILIES) == ("anthropic", "openai")


# --- 4: an override with google -----------------------------------------------------------------------------

def test_an_override_with_google_knows_google(plugin):
    family = plugin.plan_review.family
    assert family("google", "gemini-3-pro", WITH_GOOGLE) == "google"
    assert family("claude-subscription-directsdk-experimental", "claude-opus-5-5", WITH_GOOGLE) == "anthropic"
    assert family("openai-codex", "gpt-6.3-astra", WITH_GOOGLE) == "openai"
    assert family("google", "gemini-3-pro", {"google": GOOGLE}) == "google"
    assert family("anthropic", "claude-haiku-5-5", {"google": GOOGLE}) == ""


def test_the_override_drops_what_it_does_not_list(plugin):
    assert plugin.plan_review.family("openai", "gpt-5.5", ONLY_ANTHROPIC_AND_GOOGLE) == ""


def test_the_google_author_passes_with_the_override_and_is_refused_without_it(plugin, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    answer, _ = world.rule(plugin, receipts_dir, settings=google_author())
    assert answer.startswith("conveyor: plan review:")
    assert MARKER not in answer
    passed = plugin.plan_review.refusal(world.DEV_BODY, task_id=DEV, board=BOARD, show=world.Shows(world.good_cards()),
                                        directory=receipts_dir, settings=google_author(), families=WITH_GOOGLE)
    assert passed == ""


def test_an_author_family_that_is_not_a_key_of_the_map_is_refused(plugin, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    answer = plugin.plan_review.refusal(world.DEV_BODY, task_id=DEV, board=BOARD, show=world.Shows(world.good_cards()),
                                        directory=receipts_dir, settings=google_author(),
                                        families={"anthropic": ANTHROPIC, "openai": OPENAI})
    assert answer.startswith("conveyor: plan review:")


def test_a_receipt_attempt_of_an_unlisted_family_is_refused(plugin, receipts_dir):
    receipts = world.good_receipts()
    receipts[R2]["attempts"] = [["openai", "gpt-5.5"]]
    world.write_receipts(receipts_dir, receipts)
    answer = plugin.plan_review.refusal(world.DEV_BODY, task_id=DEV, board=BOARD, show=world.Shows(world.good_cards()),
                                        directory=receipts_dir, settings=google_author(),
                                        families=ONLY_ANTHROPIC_AND_GOOGLE)
    assert answer.startswith("conveyor: plan review:") and MARKER not in answer


def test_a_receipt_attempt_on_the_author_family_is_refused_with_the_override(plugin, receipts_dir):
    receipts = world.good_receipts()
    receipts[R2]["attempts"] = [["openai", "gpt-5.5"], ["google", "gemini-3-pro"]]
    world.write_receipts(receipts_dir, receipts)
    answer = plugin.plan_review.refusal(world.DEV_BODY, task_id=DEV, board=BOARD, show=world.Shows(world.good_cards()),
                                        directory=receipts_dir, settings=google_author(), families=WITH_GOOGLE)
    assert answer.startswith("conveyor: plan review:")


# --- 5: invalid forms ---------------------------------------------------------------------------------------------

INVALID = [
    "SEGREDO-FAM", ["anthropic"], {}, 7, True, "",
    {"anthropic": "x"}, {"anthropic": None}, {"anthropic": {}},
    {"anthropic": {"providers": ["anthropic"]}},
    {"anthropic": {"model_prefixes": ["claude-"]}},
    {"anthropic": {"providers": "anthropic", "model_prefixes": ["claude-"]}},
    {"anthropic": {"providers": ["anthropic"], "model_prefixes": "claude-"}},
    {"anthropic": ANTHROPIC, "openai": {"providers": ["openai"]}},
]


@pytest.mark.parametrize("value", INVALID)
def test_family_with_an_invalid_map_raises_the_error_of_the_module(plugin, value):
    with pytest.raises(plugin.plan_review.Refused):
        plugin.plan_review.family("anthropic", "claude-haiku-5-5", value)


@pytest.mark.parametrize("value", INVALID)
def test_the_plan_review_refuses_an_invalid_map_with_a_fixed_text(plugin, receipts_dir, value):
    world.write_receipts(receipts_dir, world.good_receipts())
    answer = plugin.plan_review.refusal(world.DEV_BODY, task_id=DEV, board=BOARD, show=world.Shows(world.good_cards()),
                                        directory=receipts_dir, settings=dict(world.SETTINGS), families=value)
    assert answer.startswith("conveyor: plan review:")
    assert "SEGREDO" not in answer and MARKER not in answer


def test_card_refusal_takes_the_map_too(plugin, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    cards = world.good_cards()
    cards[DEV] = world.dev_card()
    show = world.Shows(cards)
    kw = dict(task_id=DEV, board=BOARD, show=show, directory=receipts_dir)
    assert plugin.plan_review.card_refusal(settings=google_author(), families=WITH_GOOGLE, **kw) == ""
    assert plugin.plan_review.card_refusal(settings=google_author(), **kw) != ""
    assert plugin.plan_review.card_refusal(settings=dict(world.SETTINGS), families="x", **kw) != ""


# --- 6: ambiguity ------------------------------------------------------------------------------------------------

def test_the_same_provider_in_two_families_is_no_family(plugin):
    twice = {"anthropic": ANTHROPIC, "mine": {"providers": ["anthropic"], "model_prefixes": ["claude-"]}}
    assert plugin.plan_review.family("anthropic", "claude-haiku-5-5", twice) == ""
    twice_other_prefix = {"anthropic": ANTHROPIC, "mine": {"providers": ["anthropic"], "model_prefixes": ["zz-"]}}
    assert plugin.plan_review.family("anthropic", "claude-haiku-5-5", twice_other_prefix) == ""


def test_the_same_prefix_in_two_families_is_no_family(plugin):
    twice = {"anthropic": ANTHROPIC, "mine": {"providers": ["mine"], "model_prefixes": ["claude-"]}}
    assert plugin.plan_review.family("anthropic", "claude-haiku-5-5", twice) == ""
    assert plugin.plan_review.family("mine", "claude-haiku-5-5", twice) == ""


# --- 7: both call shapes ----------------------------------------------------------------------------------------

def test_family_takes_two_or_three_arguments(plugin):
    family = plugin.plan_review.family
    assert family("openai", "gpt-5.5") == "openai"
    assert family("openai", "gpt-5.5", None) == "openai"
    assert family("openai", "gpt-5.5", {"openai": OPENAI}) == "openai"
    assert family("openai", "gpt-5.5", families={"openai": OPENAI}) == "openai"


# --- 8: the configuration is the implementer's, in the worker and in the merge --------------------------------

def test_the_worker_uses_the_families_of_the_implementer_profile(plugin, monkeypatch, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", google_author())
    set_families(profiles, "rev", ONLY_ANTHROPIC_AND_GOOGLE)
    set_families(profiles, "impl", WITH_GOOGLE)
    ctx = world.implementer(plugin, monkeypatch)
    assert not world.vetoed(world.turn(ctx))
    assert world.tool(ctx, "terminal") is None


def test_the_worker_does_not_use_the_families_of_another_profile(plugin, monkeypatch, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", google_author())
    set_families(profiles, "rev", WITH_GOOGLE)
    ctx = world.implementer(plugin, monkeypatch)
    assert world.vetoed(world.turn(ctx))
    assert world.vetoed(world.tool(ctx, "terminal"))


def test_the_worker_blocks_when_the_families_of_the_implementer_do_not_list_the_attempt(plugin, monkeypatch, profiles,
                                                                                        receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", google_author())
    set_families(profiles, "impl", ONLY_ANTHROPIC_AND_GOOGLE)
    ctx = world.implementer(plugin, monkeypatch)
    assert world.vetoed(world.turn(ctx))


@pytest.mark.parametrize("value", ["SEGREDO-FAM", ["x"], {}, {"anthropic": {}}])
def test_the_worker_and_the_claim_block_when_the_families_of_the_implementer_are_invalid(plugin, monkeypatch, profiles,
                                                                                         receipts_dir, value):
    world.write_receipts(receipts_dir, world.good_receipts())
    set_families(profiles, "impl", value)
    ctx = world.implementer(plugin, monkeypatch)
    assert world.vetoed(world.turn(ctx))
    cards = world.claim(plugin, monkeypatch)
    assert len(cards.blocked) == 1 and "SEGREDO" not in cards.blocked[0][2]


def test_the_claim_uses_the_families_of_the_implementer(plugin, monkeypatch, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", google_author())
    assert len(world.claim(plugin, monkeypatch).blocked) == 1
    set_families(profiles, "impl", WITH_GOOGLE)
    assert world.claim(plugin, monkeypatch).blocked == []


class ShowRunner:
    def __init__(self, cards):
        self.cards = cards

    def __call__(self, argv, *rest):
        found = self.cards.get(argv[5]) if len(argv) > 5 and argv[4] == "show" else None
        if found is None:
            return merge.CommandResult(1, "", "no such task")
        return merge.CommandResult(0, found, "")


def queue_check(plugin, root):
    card = merge.parse_card(world.approved_card(world.DEV_BODY))
    entry = merge.Entry(board=BOARD, task_id=DEV)
    check = merge._plan_review_for(card, root, ShowRunner(world.good_cards()), entry)
    assert check is not None
    return check(card)


def test_the_merge_queue_uses_the_families_of_the_implementer_profile(plugin, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    world.set_plan_review(profiles, "impl", google_author())
    set_families(profiles, "rev", ONLY_ANTHROPIC_AND_GOOGLE)
    assert queue_check(plugin, profiles.root) != ""
    set_families(profiles, "impl", WITH_GOOGLE)
    assert queue_check(plugin, profiles.root) == ""


def test_the_merge_queue_without_families_uses_the_default(plugin, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    assert queue_check(plugin, profiles.root) == ""
    world.set_plan_review(profiles, "impl", google_author())
    set_families(profiles, "rev", WITH_GOOGLE)
    assert queue_check(plugin, profiles.root) != ""


def test_the_merge_queue_refuses_an_invalid_map_with_a_fixed_text(plugin, profiles, receipts_dir):
    world.write_receipts(receipts_dir, world.good_receipts())
    set_families(profiles, "impl", "SEGREDO-FAM")
    answer = queue_check(plugin, profiles.root)
    assert answer.startswith("conveyor: plan review:") and "SEGREDO" not in answer


# --- the text of the docs: the list comes from `families` -------------------------------------------------------

def _author_bullet():
    lines = (ROOT / "docs" / "plan-review.md").read_text(encoding="utf-8").splitlines()
    found = [line for line in lines if line.startswith("- `author_family`")]
    assert len(found) == 1
    return found[0]


def test_the_docs_say_that_the_list_of_families_comes_from_the_setting():
    bullet = _author_bullet()
    assert "`families`" in bullet
    assert "`anthropic`, `openai` or `google`" not in bullet
    assert "`google`" in bullet, "tests/test_readme_layout.py needs the google token"
    assert "`google`" in (ROOT / "docs" / "plan-review.md").read_text(encoding="utf-8")


def test_the_changelog_names_the_families_setting_as_the_source_of_the_family():
    lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    found = [line for line in lines if "`families`" in line and "anthropic" in line and "openai" in line]
    assert found, "a changelog line must say that `families` gives the family, with the default anthropic and openai"
