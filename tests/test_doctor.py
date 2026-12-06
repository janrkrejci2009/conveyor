import json
from argparse import Namespace
from pathlib import Path

import pytest

from conveyor import doctor

IMPLEMENT = ("conveyor:worker-contract", "conveyor:implement")
REVIEW = ("conveyor:worker-contract", "conveyor:review")


def codes(home, name):
    (report,) = doctor.run(home.root, [name])
    return [finding.code for finding in report.findings]


def test_healthy_implement_profile_passes(home):
    home("impl", auto_load=IMPLEMENT, default_reviewer="rev")
    (report,) = doctor.run(home.root, ["impl"])
    assert (report.ok, report.roles, report.findings) == (True, ("implement",), ())


def test_healthy_review_profile_passes(home):
    home("rev", auto_load=REVIEW)
    (report,) = doctor.run(home.root, ["rev"])
    assert (report.ok, report.roles, report.findings) == (True, ("review",), ())


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"enabled": ()}, ["plugin-not-enabled"]),
        ({"disabled": ("conveyor",)}, ["plugin-disabled"]),
        ({"installed": ()}, ["plugin-not-installed"]),
        ({"auto_load": ("conveyor:review",)}, ["skill-not-loaded"]),
        ({"auto_load": ("conveyor:worker-contract",)}, ["no-role"]),
        ({"auto_load": ("conveyor:worker-contract", "conveyor:implement", "conveyor:review")}, ["two-roles"]),
        ({"skills_disabled": ("conveyor:review",)}, ["skill-disabled"]),
        ({"skills_disabled": ("worker-contract",)}, ["skill-disabled"]),
        ({"installed": ("worker-contract", "implement")}, ["skill-missing"]),
    ],
)
def test_broken_review_profile_reports_one_error(home, overrides, expected):
    home("rev", **{"auto_load": REVIEW, **overrides})
    (report,) = doctor.run(home.root, ["rev"])
    assert [finding.code for finding in report.findings] == expected
    assert report.ok is False


def test_profile_without_config_fails(home):
    home("ghost", config=False)
    assert codes(home, "ghost") == ["no-config"]


def test_unknown_profile_fails(home):
    assert codes(home, "nobody") == ["no-config"]


def test_implementer_without_default_reviewer_passes_with_warning(home):
    home("impl", auto_load=IMPLEMENT)
    (report,) = doctor.run(home.root, ["impl"])
    assert report.ok is True
    assert [(f.level.value, f.code) for f in report.findings] == [("warning", "no-default-reviewer")]


def test_implementer_that_reviews_itself_fails(home):
    home("impl", auto_load=IMPLEMENT, default_reviewer="impl")
    assert codes(home, "impl") == ["self-review"]


def test_reviewer_needs_no_default_reviewer(home):
    home("rev", auto_load=REVIEW)
    assert codes(home, "rev") == []


def test_default_profile_lives_at_the_root(home):
    home("default", auto_load=REVIEW)
    (report,) = doctor.run(home.root, ["default"])
    assert report.ok is True


def test_no_names_checks_every_profile_that_loads_a_conveyor_skill(home):
    home("default", auto_load=())
    home("impl", auto_load=IMPLEMENT, default_reviewer="rev")
    home("rev", auto_load=("conveyor:review",))
    home("other", auto_load=("pstack:unslop",))
    reports = doctor.run(home.root, [])
    assert [(r.profile, r.ok) for r in reports] == [("impl", True), ("rev", False)]


def test_auto_load_written_as_comma_string_is_read(home):
    directory = home("rev", auto_load=REVIEW)
    text = (directory / "config.yaml").read_text(encoding="utf-8")
    assert "auto_load:" in text
    (directory / "config.yaml").write_text(
        "plugins:\n  enabled: conveyor\nskills:\n  auto_load: 'conveyor:worker-contract, conveyor:review'\n",
        encoding="utf-8",
    )
    assert codes(home, "rev") == []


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
    home("rev", auto_load=REVIEW)
    code, out = run_cli(monkeypatch, capsys, home, [])
    assert code == 0
    assert out == "OK   rev (review)\n"


def test_cli_exits_one_and_names_the_fix(monkeypatch, capsys, home):
    home("rev", auto_load=REVIEW, enabled=())
    code, out = run_cli(monkeypatch, capsys, home, ["rev"])
    assert code == 1
    assert out.splitlines() == [
        "FAIL rev (review)",
        "     error: `conveyor` is not in plugins.enabled. Run `hermes -p rev plugins enable conveyor`. [plugin-not-enabled]",
    ]


def test_cli_exits_one_when_no_profile_has_a_role(monkeypatch, capsys, home):
    home("default", auto_load=())
    code, out = run_cli(monkeypatch, capsys, home, [])
    assert code == 1
    assert out.startswith("No profile lists a conveyor skill")


def test_cli_json_output(monkeypatch, capsys, home):
    home("impl", auto_load=IMPLEMENT, default_reviewer="impl")
    code, out = run_cli(monkeypatch, capsys, home, ["impl"], as_json=True)
    assert code == 1
    assert json.loads(out) == [{
        "profile": "impl",
        "roles": ["implement"],
        "ok": False,
        "findings": [{
            "level": "error",
            "code": "self-review",
            "message": "default_reviewer is this profile. Name a different profile, or the implementer reviews its own card.",
        }],
    }]


def test_cli_without_subcommand_prints_usage(capsys):
    assert doctor.handle(Namespace(conveyor_command=None)) == 2
    assert capsys.readouterr().out == "Usage: hermes conveyor doctor [profile ...] [--json]\n"
