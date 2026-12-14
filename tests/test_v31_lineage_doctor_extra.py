"""Failure cases of the lineage doctor that the Architect's tests do not reach. Every name is fictitious."""

import pytest

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("lineage_doctor_helpers", Path(__file__).with_name("test_v31_lineage_doctor.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
ANTHROPIC_PROVIDER, edit, new, new_codes, report, settings, world = (
    _helpers.ANTHROPIC_PROVIDER, _helpers.edit, _helpers.new, _helpers.new_codes, _helpers.report, _helpers.settings, _helpers.world)


@pytest.mark.parametrize("bad", ["abc", 3, {"a": 1}, [None], ["x"]])
def test_malformed_fallback_providers_is_an_unknown_family(home, bad):
    world(home)
    edit(home, "arch", fallback_providers=bad)
    assert new_codes(home) == ["familia-desconhecida"]


@pytest.mark.parametrize("bad", ["abc", ["x"], {"vision": "abc"}, {"vision": {"provider": 5, "model": ""}}])
def test_malformed_auxiliary_is_an_unknown_family(home, bad):
    world(home)
    edit(home, "arch", auxiliary=bad)
    assert new_codes(home) == ["familia-desconhecida"]


def test_auxiliary_task_with_null_value_is_empty(home):
    world(home)
    edit(home, "arch", auxiliary={"vision": None, "web": {}})
    assert new_codes(home) == []


def test_auxiliary_with_auto_provider_and_a_model_is_unknown(home):
    world(home)
    edit(home, "arch", auxiliary={"vision": {"provider": "auto", "model": "claude-haiku-5-5"}})
    assert new_codes(home) == ["familia-desconhecida"]


def test_listed_profile_without_model_is_an_unknown_family(home):
    world(home)
    home.add("bare", auto_load=[])
    settings(home, "impl", lineage={"profiles": ["arch", "bare"]})
    assert new_codes(home) == ["familia-desconhecida"]


def test_a_name_that_leaves_the_profiles_folder_is_never_read(home):
    world(home, lineage=("arch", "../../outside"))
    found = report(home)
    assert new_codes(home) == ["linhagem-sem-config"]
    assert "outside" not in " ".join(item.message for item in found.findings)


def test_same_profile_listed_twice_reports_once(home):
    world(home, lineage=("arch", "ghost", "Ghost"))
    assert new_codes(home) == ["linhagem-sem-config"]


def test_plan_reviewer_without_config_is_reported(home):
    world(home, plan_reviewer="ghost")
    assert new_codes(home) == ["linhagem-sem-config"]


def test_plan_reviewer_with_unknown_family(home):
    world(home)
    edit(home, "rev", model={"default": "mystery-3", "provider": "openai-codex"})
    assert new_codes(home) == ["familia-desconhecida"]


def test_implementer_with_unknown_family_reports_only_that(home):
    world(home)
    edit(home, "impl", model={"default": "mystery-4", "provider": ANTHROPIC_PROVIDER})
    assert new_codes(home) == ["familia-desconhecida"]


def test_missing_judge_families_makes_the_reviewer_fall_outside(home):
    world(home, judge=None)
    assert new_codes(home) == ["plan-reviewer-fora-de-judge"]


def test_running_twice_gives_the_same_findings(home):
    world(home)
    edit(home, "arch", fallback_providers=[{"provider": "openai-codex", "model": "gpt-5-test"}])
    assert report(home).findings == report(home).findings


def test_findings_hold_no_value_of_the_config(home):
    world(home)
    edit(home, "arch", fallback_providers=[{"provider": "leak-bait-prov", "model": "leak-bait-model"}],
         auxiliary={"vision": {"provider": "openai", "model": "gpt-leak-bait"}})
    text = " ".join(item.message for item in report(home).findings)
    assert "leak-bait" not in text


def test_lineage_without_profiles_list_adds_no_profile_finding(home):
    world(home)
    settings(home, "impl", lineage={"profiles": "arch"})
    assert [item.code for item in new(report(home))] == []


# --- precedence: settings first, and an unknown family only silences its own profile -------------------

def _break_yaml(home, name):
    (home.root / "profiles" / name / "config.yaml").write_text("model: [unclosed\n  - : :\n", encoding="utf-8")


def test_invalid_families_is_reported_before_any_listed_profile_is_read(home):
    world(home, families="invalid")
    _break_yaml(home, "arch")
    assert new_codes(home) == ["families-invalida"]


def test_invalid_judge_families_is_reported_before_any_listed_profile_is_read(home):
    world(home, judge=("nonexistent",))
    _break_yaml(home, "arch")
    assert new_codes(home) == ["judge-families-invalida"]


def test_unknown_family_of_a_profile_silences_only_that_profile(home):
    world(home, lineage_reviewer="arch")
    edit(home, "arch", auxiliary={"vision": {"provider": "anthropic", "model": "mystery-5"}})
    settings(home, "impl", judge_families=["openai"])
    assert new_codes(home) == ["familia-desconhecida"]


def test_unknown_implementer_family_still_reports_a_listed_profile_without_config(home):
    world(home, lineage=("ghost",))
    edit(home, "impl", model={"default": "mystery-6", "provider": ANTHROPIC_PROVIDER})
    assert new_codes(home) == ["familia-desconhecida", "linhagem-sem-config"]


def test_unknown_implementer_family_does_not_hide_an_unknown_listed_profile(home):
    world(home)
    edit(home, "impl", model={"default": "mystery-7", "provider": ANTHROPIC_PROVIDER})
    edit(home, "arch", model={"default": "mystery-8", "provider": ANTHROPIC_PROVIDER})
    found = report(home)
    assert sorted(item.code for item in new(found)) == ["familia-desconhecida", "familia-desconhecida"]
    assert {"impl" in item.message or "arch" in item.message for item in new(found)} == {True}


# --- (ii) compares with the implementer, (iii) with the profile's own model ----------------------------

def _arch_in_openai(home, fallback_provider, fallback_model):
    world(home)
    edit(home, "arch", model={"default": "gpt-5-test", "provider": "openai-codex"},
         fallback_providers=[{"provider": fallback_provider, "model": fallback_model}])


def test_profile_in_another_family_with_a_fallback_in_the_implementer_family_gets_both_codes(home):
    _arch_in_openai(home, ANTHROPIC_PROVIDER, "claude-opus-5-5")
    assert new_codes(home) == ["fallback-fora-da-familia", "linhagem-familias-diferentes"]


def test_profile_in_another_family_with_a_fallback_in_its_own_family_gets_only_the_family_code(home):
    _arch_in_openai(home, "openai-codex", "gpt-5-test")
    assert new_codes(home) == ["linhagem-familias-diferentes"]


def test_profile_in_the_implementer_family_with_a_fallback_in_another_family_gets_only_the_fallback_code(home):
    world(home)
    edit(home, "arch", fallback_providers=[{"provider": "openai-codex", "model": "gpt-5-test"}])
    assert new_codes(home) == ["fallback-fora-da-familia"]


def test_fallback_outside_the_profile_family_is_found_when_the_implementer_family_is_unknown(home):
    world(home)
    edit(home, "impl", model={"default": "mystery-9", "provider": ANTHROPIC_PROVIDER})
    edit(home, "arch", fallback_providers=[{"provider": "openai-codex", "model": "gpt-5-test"}])
    assert new_codes(home) == ["fallback-fora-da-familia", "familia-desconhecida"]


# --- precedence also when the unreadable profile is in the review_chain ---------------------------------

def test_invalid_families_is_reported_when_a_review_chain_profile_cannot_be_read(home):
    world(home, families="invalid", lineage=("rev",))
    _break_yaml(home, "rev")
    assert new_codes(home) == ["families-invalida"]


def test_invalid_judge_families_is_reported_when_a_review_chain_profile_cannot_be_read(home):
    world(home, judge=("nonexistent",), lineage=("rev",))
    _break_yaml(home, "rev")
    assert new_codes(home) == ["judge-families-invalida"]


def test_review_chain_profile_that_cannot_be_read_still_fails_loudly_when_the_settings_are_valid(home):
    world(home)
    _break_yaml(home, "rev")
    with pytest.raises(Exception):
        report(home)
