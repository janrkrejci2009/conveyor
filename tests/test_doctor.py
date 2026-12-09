import json
from argparse import Namespace
from pathlib import Path

import pytest

from conveyor import doctor

IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]
REVIEW = ["conveyor:worker-contract", "conveyor:review"]


def codes(home, name):
    (report,) = doctor.run(home.root, [name])
    return [finding.code for finding in report.findings]


def test_healthy_pair_passes(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=REVIEW)
    reports = doctor.run(home.root, ["impl", "rev"])
    assert [(r.profile, r.ok, r.roles, r.findings) for r in reports] == [
        ("impl", True, ("implement",), ()),
        ("rev", True, ("review",), ()),
    ]


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"enabled": ()}, ["plugin-not-enabled"]),
        ({"disabled": ("conveyor",)}, ["plugin-disabled"]),
        ({"loadable": False}, ["plugin-not-installed"]),
        ({"loadable": False, "installed": ()}, ["plugin-not-installed"]),
        ({"auto_load": ["conveyor:review"]}, ["skill-not-loaded"]),
        ({"auto_load": ["conveyor:worker-contract"]}, ["no-role"]),
        ({"auto_load": ["conveyor:worker-contract", "conveyor:implement", "conveyor:review"]}, ["two-roles"]),
        ({"skills_disabled": ("conveyor:review",)}, ["skill-disabled"]),
        ({"skills_disabled": ("worker-contract",)}, ["skill-disabled"]),
        ({"installed": ("worker-contract", "implement")}, ["skill-missing"]),
    ],
)
def test_broken_review_profile_reports_one_error(home, overrides, expected):
    home.add("rev", **{"auto_load": REVIEW, **overrides})
    (report,) = doctor.run(home.root, ["rev"])
    assert [finding.code for finding in report.findings] == expected
    assert report.ok is False


def test_profile_without_config_fails(home):
    home.add("ghost", config=False)
    assert codes(home, "ghost") == ["no-config"]


def test_unknown_profile_fails(home):
    assert codes(home, "nobody") == ["no-config"]


def test_auto_load_that_is_not_a_list_fails_because_hermes_ignores_it(home):
    directory = home.add("rev", auto_load=REVIEW)
    (directory / "config.yaml").write_text(
        "plugins:\n  enabled: [conveyor]\nskills:\n  auto_load: 'conveyor:worker-contract, conveyor:review'\n",
        encoding="utf-8",
    )
    assert codes(home, "rev") == ["not-a-list", "no-role", "skill-not-loaded"]


def test_implementer_without_review_chain_passes_with_warning(home):
    home.add("impl", auto_load=IMPLEMENT)
    (report,) = doctor.run(home.root, ["impl"])
    assert report.ok is True
    assert [(f.level.value, f.code) for f in report.findings] == [("warning", "no-review-chain")]


@pytest.mark.parametrize("reviewer", ["impl", "IMPL", " Impl "])
def test_implementer_that_reviews_itself_fails(home, reviewer):
    home.add("impl", auto_load=IMPLEMENT, review_chain=[reviewer])
    assert codes(home, "impl") == ["self-review"]


def test_chain_entry_that_does_not_exist_fails(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    assert codes(home, "impl") == ["reviewer-not-found"]


def test_chain_entry_that_is_another_implementer_fails(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["other"])
    home.add("other", auto_load=IMPLEMENT)
    assert codes(home, "impl") == ["reviewer-without-role"]


def test_reviewer_with_its_own_errors_fails_the_implementer(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=REVIEW, enabled=(), loadable=False)
    (report,) = doctor.run(home.root, ["impl"])
    assert report.ok is False
    assert [(f.code, f.message) for f in report.findings] == [(
        "reviewer-broken",
        "review_chain lists `rev`, and that profile has errors: plugin-not-enabled, plugin-not-installed. "
        "Run `hermes conveyor doctor rev`.",
    )]


def test_reviewer_without_role_takes_precedence_over_reviewer_broken(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=[], enabled=())
    assert codes(home, "impl") == ["reviewer-without-role"]


def test_chain_with_a_missing_second_entry_names_that_entry(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa", "sec"])
    home.add("qa", auto_load=REVIEW)
    (report,) = doctor.run(home.root, ["impl"])
    assert [(f.code, f.message) for f in report.findings] == [
        ("reviewer-not-found", "review_chain lists `sec`, and no profile with that name has a config.yaml.")]


def test_chain_that_lists_a_reviewer_twice_fails_once_for_the_repeat(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa", "sec", "QA"])
    home.add("qa", auto_load=REVIEW)
    home.add("sec", auto_load=REVIEW)
    (report,) = doctor.run(home.root, ["impl"])
    assert [(f.code, f.message) for f in report.findings] == [
        ("duplicate-reviewer", "review_chain lists `QA` more than once. List each reviewer once.")]


def test_chain_that_is_not_a_list_fails_because_the_hook_ignores_it(home):
    directory = home.add("impl", auto_load=IMPLEMENT)
    (directory / "config.yaml").write_text(
        "plugins:\n  enabled: [conveyor]\n  entries:\n    conveyor:\n      settings:\n        review_chain: qa\n"
        "skills:\n  auto_load: ['conveyor:worker-contract', 'conveyor:implement']\n", encoding="utf-8")
    assert codes(home, "impl") == ["not-a-list", "no-review-chain"]


def test_each_entry_of_a_chain_gets_its_own_finding(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["impl", "other", "ghost", "rev"])
    home.add("other", auto_load=IMPLEMENT)
    home.add("rev", auto_load=REVIEW, enabled=())
    (report,) = doctor.run(home.root, ["impl"])
    assert [f.code for f in report.findings] == ["self-review", "reviewer-without-role", "reviewer-not-found", "reviewer-broken"]


def warnings(home, name):
    (report,) = doctor.run(home.root, [name])
    return [(f.level.value, f.code, f.message) for f in report.findings]


def test_reviewer_on_the_implementers_model_warns_when_review_model_is_empty(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa", "sec"], model="sonnet", provider="anthropic")
    home.add("qa", auto_load=REVIEW, model="sonnet", provider="anthropic")
    home.add("sec", auto_load=REVIEW, model="gpt-x", provider="openai-codex")
    assert warnings(home, "impl") == [("warning", "same-model-review",
        "review_chain lists `qa`, which runs on the same model as this profile (`sonnet`). "
        "Give `qa` a different `model.default`, or set `review_model`.")]


def test_same_model_name_on_another_provider_does_not_warn(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa"], model="sonnet", provider="anthropic")
    home.add("qa", auto_load=REVIEW, model="sonnet", provider="other")
    assert warnings(home, "impl") == []


def test_review_model_equal_to_the_implementers_model_warns_once(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa", "sec"], model="sonnet", provider="anthropic",
             review_model="sonnet")
    home.add("qa", auto_load=REVIEW, model="sonnet", provider="anthropic")
    home.add("sec", auto_load=REVIEW, model="sonnet", provider="anthropic")
    assert warnings(home, "impl") == [("warning", "same-model-review",
        "review_model `sonnet` is the model this profile implements with, so every review runs on the implementer's model.")]


def test_review_model_that_differs_gives_no_warning_even_when_reviewers_share_the_model(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa"], model="sonnet", provider="anthropic",
             review_model="gpt-x")
    home.add("qa", auto_load=REVIEW, model="sonnet", provider="anthropic")
    assert warnings(home, "impl") == []


def test_different_models_give_no_warning(home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa"], model="sonnet", provider="anthropic")
    home.add("qa", auto_load=REVIEW, model="gpt-x", provider="openai-codex")
    assert warnings(home, "impl") == []


def test_default_profile_lives_at_the_root(home):
    home.add("default", auto_load=REVIEW)
    (report,) = doctor.run(home.root, ["default"])
    assert report.ok is True


def test_no_names_follows_every_entry_of_every_chain(home):
    home.add("default", auto_load=[])
    home.add("impl", auto_load=IMPLEMENT, review_chain=["qa", "sec"])
    home.add("qa", auto_load=[])
    home.add("sec", auto_load=[])
    reports = doctor.run(home.root, [])
    assert [r.profile for r in reports] == ["impl", "qa", "sec"]


def test_no_names_finds_role_profiles_and_the_reviewers_they_name(home):
    home.add("default", auto_load=[])
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=[])
    home.add("other", auto_load=["pstack:unslop"])
    reports = doctor.run(home.root, [])
    assert [(r.profile, r.ok, [f.code for f in r.findings]) for r in reports] == [
        ("impl", False, ["reviewer-without-role"]),
        ("rev", False, ["no-role", "skill-not-loaded"]),
    ]


@pytest.mark.parametrize(
    "hermes_home, expected",
    [
        ("/data/hermes", "/data/hermes"),
        ("/data/hermes/profiles/impl", "/data/hermes"),
    ],
)
def test_root_is_found_from_a_profile_home(hermes_home, expected):
    assert doctor.hermes_root({"HERMES_HOME": hermes_home}) == Path(expected)


def run_cli(monkeypatch, capsys, home, profiles, as_json=False):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    code = doctor.handle(Namespace(conveyor_command="doctor", profiles=profiles, json=as_json))
    return code, capsys.readouterr().out


def test_cli_exits_zero_when_every_profile_passes(monkeypatch, capsys, home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=REVIEW)
    code, out = run_cli(monkeypatch, capsys, home, [])
    assert code == 0
    assert out == "OK   impl (implement)\nOK   rev (review)\n"


def test_cli_exits_one_and_names_the_fix(monkeypatch, capsys, home):
    home.add("rev", auto_load=REVIEW, enabled=())
    code, out = run_cli(monkeypatch, capsys, home, ["rev"])
    assert code == 1
    assert out.splitlines() == [
        "FAIL rev (review)",
        "     error: `conveyor` is not in plugins.enabled. Run `hermes -p rev plugins enable conveyor`. [plugin-not-enabled]",
    ]


def test_cli_exits_one_when_a_reviewer_lost_its_skills(monkeypatch, capsys, home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=[])
    code, out = run_cli(monkeypatch, capsys, home, [])
    assert code == 1
    assert out.splitlines()[0] == "FAIL impl (implement)"
    assert "FAIL rev (no role)" in out.splitlines()


def test_cli_exits_one_when_no_profile_has_a_role(monkeypatch, capsys, home):
    home.add("default", auto_load=[])
    code, out = run_cli(monkeypatch, capsys, home, [])
    assert code == 1
    assert out.startswith("No profile lists a conveyor skill")


def test_cli_json_output(monkeypatch, capsys, home):
    home.add("impl", auto_load=IMPLEMENT, review_chain=["impl"])
    code, out = run_cli(monkeypatch, capsys, home, ["impl"], as_json=True)
    assert code == 1
    assert json.loads(out) == [{
        "profile": "impl",
        "roles": ["implement"],
        "ok": False,
        "findings": [{
            "level": "error",
            "code": "self-review",
            "message": "review_chain lists this profile, `impl`. Name a different profile, or the implementer reviews its own card.",
        }],
    }]


def test_cli_without_subcommand_prints_usage(capsys):
    assert doctor.handle(Namespace(conveyor_command=None)) == 2
    assert capsys.readouterr().out == "Usage: hermes conveyor doctor [profile ...] [--json]\n"


def test_a_profile_that_only_merges_needs_no_role(home):
    home.add("default", auto_load=(), merge_enabled=True)
    (report,) = doctor.run(home.root, ["default"])
    assert report.ok and report.roles == () and report.findings == ()


def test_a_profile_with_no_role_and_no_merging_still_fails(home):
    home.add("default", auto_load=(), merge_enabled=False)
    (report,) = doctor.run(home.root, ["default"])
    assert [f.code for f in report.findings] == ["no-role", "skill-not-loaded"]


def test_a_merge_only_profile_still_needs_the_plugin_enabled_and_installed(home):
    home.add("default", auto_load=(), merge_enabled=True, enabled=(), loadable=False)
    (report,) = doctor.run(home.root, ["default"])
    assert [f.code for f in report.findings] == ["plugin-not-enabled", "plugin-not-installed"]


def test_checking_every_profile_includes_the_merge_only_one(home):
    home.add("default", auto_load=(), merge_enabled=True)
    home.add("impl", auto_load=IMPLEMENT, review_chain=["rev"])
    home.add("rev", auto_load=REVIEW)
    assert [r.profile for r in doctor.run(home.root, [])] == ["default", "impl", "rev"]
