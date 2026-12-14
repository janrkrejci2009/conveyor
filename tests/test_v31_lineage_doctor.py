"""Acceptance tests for "Guardas v31 3/11: ERROR no doctor para família fora da regra".

Written by the Architect before the code (TDD). The developer must not change this file.

The doctor of the implementer profile reads `lineage`, `families`, `judge_families`, `fallback_providers`
and `auxiliary` and reports a lineage that leaves the family rule. Profiles live in tmp_path; every name is fictitious.
"""

from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor import doctor

IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]
ANTHROPIC_PROVIDER = "claude-subscription-directsdk-experimental"
NEW_CODES = {
    "familia-desconhecida", "linhagem-familias-diferentes", "fallback-fora-da-familia",
    "plan-reviewer-fora-de-judge", "plan-reviewer-na-linhagem", "plan-reviewer-nao-definido",
    "linhagem-sem-config", "families-invalida", "judge-families-invalida",
}
ROOT = Path(__file__).resolve().parent.parent


def edit(home, name, **top):
    """Set root keys of a profile's config.yaml (model, fallback_providers, auxiliary)."""
    path = home.root / "profiles" / name / "config.yaml"
    yaml = YAML(typ="safe")
    data = yaml.load(path.read_text(encoding="utf-8")) or {}
    data.update(top)
    with path.open("w", encoding="utf-8") as stream:
        yaml.dump(data, stream)


def settings(home, name, **values):
    path = home.root / "profiles" / name / "config.yaml"
    yaml = YAML(typ="safe")
    data = yaml.load(path.read_text(encoding="utf-8")) or {}
    found = data.setdefault("plugins", {}).setdefault("entries", {}).setdefault("conveyor", {}).setdefault("settings", {})
    found.update(values)
    with path.open("w", encoding="utf-8") as stream:
        yaml.dump(data, stream)


def world(home, *, lineage=("arch",), plan_reviewer="rev", judge=("openai",), families=None, lineage_reviewer=None):
    """impl (anthropic) with a lineage, rev (openai, plan reviewer), arch (anthropic, no conveyor skill)."""
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"], model="claude-sonnet-5-5", provider=ANTHROPIC_PROVIDER)
    home.add("rev", auto_load=REVIEW, model="gpt-5-test", provider="openai-codex")
    home.add("arch", model="claude-opus-5-5", provider=ANTHROPIC_PROVIDER)
    extra = {"lineage": {"profiles": list(lineage), **({"plan_reviewer": lineage_reviewer} if lineage_reviewer else {})}}
    if plan_reviewer is not None:
        extra["plan_review"] = {"reviewer": plan_reviewer, "author_family": "anthropic"}
    if judge is not None:
        extra["judge_families"] = list(judge)
    if families is not None:
        extra["families"] = families
    settings(home, "impl", **extra)


def report(home, name="impl"):
    (found,) = doctor.run(home.root, [name])
    return found


def new(found):
    return [item for item in found.findings if item.code in NEW_CODES]


def new_codes(home, name="impl"):
    return sorted(item.code for item in new(report(home, name)))


# --- healthy and absent ------------------------------------------------------------------------------

def test_healthy_lineage_has_no_finding(home):
    world(home)
    found = report(home)
    assert found.findings == ()
    assert found.ok is True


def test_healthy_lineage_with_empty_fallback_and_auto_auxiliary_has_no_finding(home):
    world(home)
    edit(home, "arch", fallback_providers=[],
         auxiliary={"vision": {"provider": "auto", "model": ""}, "compression": {"provider": "main", "model": ""},
                    "web": {"provider": "", "model": "", "timeout": 30}})
    assert new_codes(home) == []


def test_fallback_and_auxiliary_in_the_family_have_no_finding(home):
    world(home)
    edit(home, "arch", fallback_providers=[{"provider": "anthropic", "model": "claude-haiku-5-5"}],
         auxiliary={"vision": {"provider": ANTHROPIC_PROVIDER, "model": "claude-sonnet-5-5", "timeout": 30}})
    assert new_codes(home) == []


def test_no_lineage_means_no_new_finding_even_with_odd_neighbours(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"], model="claude-sonnet-5-5", provider=ANTHROPIC_PROVIDER)
    home.add("rev", auto_load=REVIEW, model="gpt-5-test", provider="openai-codex")
    home.add("arch", model="gpt-5-test", provider="openai-codex")
    edit(home, "arch", fallback_providers=[{"provider": "nobody", "model": "mystery"}])
    assert report(home).findings == ()


# --- (i) familia-desconhecida ------------------------------------------------------------------------

def test_i_unknown_model_default_names_the_profile(home):
    world(home)
    edit(home, "arch", model={"default": "mystery-1", "provider": ANTHROPIC_PROVIDER})
    found = report(home)
    assert new_codes(home) == ["familia-desconhecida"]
    (item,) = new(found)
    assert item.level is doctor.Level.ERROR and "arch" in item.message
    assert found.ok is False


def test_i_unknown_fallback_entry(home):
    world(home)
    edit(home, "arch", fallback_providers=[{"provider": "router-x", "model": "claude-haiku-5-5"}])
    assert new_codes(home) == ["familia-desconhecida"]


def test_i_unknown_auxiliary_entry(home):
    world(home)
    edit(home, "arch", auxiliary={"vision": {"provider": "anthropic", "model": "mystery-2"}})
    assert new_codes(home) == ["familia-desconhecida"]


# --- (ii) linhagem-familias-diferentes ---------------------------------------------------------------

def test_ii_profile_in_another_family_names_the_profile(home):
    world(home, lineage=("arch", "qa-reviewer"))
    home.add("qa-reviewer", auto_load=REVIEW, model="gpt-5-test", provider="openai-codex")
    found = report(home)
    assert new_codes(home) == ["linhagem-familias-diferentes"]
    (item,) = new(found)
    assert item.level is doctor.Level.ERROR and "qa-reviewer" in item.message and "arch" not in item.message
    assert found.ok is False


# --- (iii) fallback-fora-da-familia ------------------------------------------------------------------

def test_iii_fallback_in_another_family(home):
    world(home)
    edit(home, "arch", fallback_providers=[{"provider": "openai-codex", "model": "gpt-5-test"}])
    found = report(home)
    assert new_codes(home) == ["fallback-fora-da-familia"]
    (item,) = new(found)
    assert item.level is doctor.Level.ERROR and "arch" in item.message


def test_iii_auxiliary_in_another_family(home):
    world(home)
    edit(home, "arch", auxiliary={"vision": {"provider": "openai", "model": "gpt-5-test"}})
    assert new_codes(home) == ["fallback-fora-da-familia"]


# --- (iv) the plan reviewer --------------------------------------------------------------------------

def test_iv_reviewer_in_a_listed_other_family_is_fine(home):
    world(home, judge=("anthropic", "openai"))
    assert new_codes(home) == []


def test_iv_reviewer_outside_judge_families(home):
    world(home, judge=("anthropic",))
    found = report(home)
    assert new_codes(home) == ["plan-reviewer-fora-de-judge"]
    assert new(found)[0].level is doctor.Level.ERROR


def test_iv_reviewer_in_the_lineage_family(home):
    world(home, plan_reviewer="arch", judge=("anthropic", "openai"))
    found = report(home)
    assert new_codes(home) == ["plan-reviewer-na-linhagem"]
    assert new(found)[0].level is doctor.Level.ERROR


def test_iv_lineage_plan_reviewer_wins_over_plan_review_reviewer(home):
    world(home, plan_reviewer="arch", judge=("openai",), lineage_reviewer="rev")
    assert new_codes(home) == []


def test_iv_plan_review_reviewer_is_the_fallback_choice(home):
    world(home, plan_reviewer="arch", judge=("openai",))
    assert new_codes(home) == ["plan-reviewer-fora-de-judge", "plan-reviewer-na-linhagem"]


def test_iv_no_plan_reviewer_at_all_is_a_warning(home):
    world(home, plan_reviewer=None)
    found = report(home)
    assert [(item.level.value, item.code) for item in new(found)] == [("warning", "plan-reviewer-nao-definido")]
    assert found.ok is True


def test_iv_custom_families_decide_the_family_of_the_reviewer(home):
    families = {
        "anthropic": {"providers": [ANTHROPIC_PROVIDER, "anthropic"], "model_prefixes": ["claude-"]},
        "openai": {"providers": ["openai-codex", "openai"], "model_prefixes": ["gpt-"]},
        "acme": {"providers": ["acme-cloud"], "model_prefixes": ["acme-"]},
    }
    world(home, judge=("acme",), families=families)
    edit(home, "rev", model={"default": "acme-1", "provider": "acme-cloud"})
    assert new_codes(home) == []


# --- (v) linhagem-sem-config -------------------------------------------------------------------------

def test_v_listed_profile_without_config(home):
    world(home, lineage=("arch", "ghost"))
    home.add("ghost", config=False)
    found = report(home)
    assert new_codes(home) == ["linhagem-sem-config"]
    (item,) = new(found)
    assert item.level is doctor.Level.ERROR and "ghost" in item.message


def test_v_listed_profile_that_does_not_exist_at_all(home):
    world(home, lineage=("arch", "nobody"))
    assert new_codes(home) == ["linhagem-sem-config"]


# --- (vi) the lineage profile is read from the list, the other profiles emit nothing ----------------------

def test_vi_architect_without_conveyor_skill_shows_up_in_the_implementer_report(home):
    world(home)
    edit(home, "arch", model={"default": "gpt-5-test", "provider": "openai-codex"})
    reports = doctor.run(home.root, ["impl"])
    assert [item.code for item in reports[0].findings] == ["linhagem-familias-diferentes"]
    assert "arch" in reports[0].findings[0].message


def test_vi_doctor_of_another_profile_emits_no_lineage_finding(home):
    world(home)
    edit(home, "arch", model={"default": "gpt-5-test", "provider": "openai-codex"},
         fallback_providers=[{"provider": "nobody", "model": "mystery"}])
    assert new_codes(home, "rev") == []
    assert new_codes(home, "arch") == []


# --- (vii) the shape of families and judge_families --------------------------------------------------

@pytest.mark.parametrize("bad", ["abc", ["anthropic"], {}, {"anthropic": {"providers": [], "model_prefixes": ["claude-"]}}])
def test_vii_invalid_families(home, bad):
    world(home)
    settings(home, "impl", families=bad)
    found = report(home)
    assert new_codes(home) == ["families-invalida"]
    assert new(found)[0].level is doctor.Level.ERROR and found.ok is False


@pytest.mark.parametrize("bad", [["nope"], "openai", [1], ["openai", "nope"]])
def test_vii_invalid_judge_families(home, bad):
    world(home)
    settings(home, "impl", judge_families=bad)
    found = report(home)
    assert new_codes(home) == ["judge-families-invalida"]
    assert new(found)[0].level is doctor.Level.ERROR and found.ok is False


def test_vii_invalid_values_never_leak_into_the_message(home):
    world(home)
    settings(home, "impl", judge_families=["leak-bait-zz"])
    text = " ".join(item.message for item in report(home).findings)
    assert "leak-bait-zz" not in text


# --- the nine codes are documented, the suite stays green --------------------------------------------

@pytest.mark.parametrize("code", sorted(NEW_CODES))
def test_reference_lists_each_new_code(code):
    text = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    assert f"`{code}`" in text


def test_changelog_mentions_the_card():
    assert "Guardas v31 3/11" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
