"""Acceptance tests for Guardas v31 1/11: the `v31` setting, its value rule, the shadow file and the 4 new settings."""
import json
import os
import stat
from pathlib import Path

import pytest
from ruamel.yaml import YAML

from conveyor import doctor, merge, modes

ROOT = Path(__file__).resolve().parent.parent
PIECES = ("handoff_acceptance_v2", "handoff_surface", "criterio_lock", "merge_guard", "merge_check_run",
          "merge_base_moved")
IMPLEMENT = ["conveyor:worker-contract", "conveyor:implement"]


def modes_of(raw):
    return {piece: modes.modo(raw, piece) for piece in PIECES}


def all_off(raw):
    return set(modes_of(raw).values()) == {"off"}


def codes(raw):
    return [code for code, _text in modes.validar(raw)]


def write_profile(root, name, settings, *, auto_load=("conveyor:worker-contract", "conveyor:implement"), merge_enabled=None):
    directory = root if name == "default" else root / "profiles" / name
    plugin = directory / "plugins" / "conveyor"
    for skill in ("implement", "review", "worker-contract"):
        (plugin / "skills" / skill).mkdir(parents=True, exist_ok=True)
        (plugin / "skills" / skill / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    (plugin / "plugin.yaml").write_text("name: conveyor\n", encoding="utf-8")
    (plugin / "__init__.py").write_text("", encoding="utf-8")
    settings = dict(settings)
    if merge_enabled is not None:
        settings["merge_enabled"] = merge_enabled
    data = {"plugins": {"enabled": ["conveyor"], "disabled": [],
                        "entries": {"conveyor": {"settings": settings}}},
            "skills": {"auto_load": list(auto_load), "disabled": []}}
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "config.yaml").open("w", encoding="utf-8") as stream:
        YAML(typ="safe").dump(data, stream)
    return directory


# a) absent, None and {} -------------------------------------------------------------------------------

@pytest.mark.parametrize("raw", [None, {}], ids=["none", "empty"])
def test_absent_none_and_empty_are_off_everywhere_with_no_finding(raw):
    assert all_off(raw)
    assert modes.validar(raw) == []


def test_the_six_pieces_are_the_ones_of_the_plan():
    assert tuple(modes.PECAS) == PIECES


# b) a valid mapping -----------------------------------------------------------------------------------

@pytest.mark.parametrize("piece", PIECES)
@pytest.mark.parametrize("value, mode", [("off", "off"), ("shadow", "shadow"), ("on", "on")])
def test_a_valid_mapping_gives_the_mode_of_each_piece(piece, value, mode):
    raw = {piece: value}
    assert modes.modo(raw, piece) == mode
    assert [modes.modo(raw, other) for other in PIECES if other != piece] == ["off"] * 5
    assert modes.validar(raw) == []


# c) the value rule ------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, mode", [(True, "on"), (False, "off"), ("ON", "on"), (" Shadow ", "shadow"),
                                         ("OFF", "off"), (None, "off")])
def test_the_value_of_a_piece_is_read_by_the_rule(value, mode):
    raw = {"merge_guard": value}
    assert modes.modo(raw, "merge_guard") == mode
    assert modes.validar(raw) == []


@pytest.mark.parametrize("value", [3, 0, 1.5, ["on"], "talvez", ""], ids=["int", "zero", "float", "list", "word", "empty-text"])
def test_an_invalid_value_of_a_known_piece_is_on_and_an_error_names_the_piece(value):
    raw = {"merge_guard": value}
    assert modes.modo(raw, "merge_guard") == "on"
    found = modes.validar(raw)
    assert [code for code, _ in found] == ["v31-valor-invalido"]
    assert "merge_guard" in found[0][1]
    assert modes_of({"merge_guard": value})["merge_check_run"] == "off"


# d) a v31 that is not a mapping -----------------------------------------------------------------------

@pytest.mark.parametrize("raw", [["merge_guard"], 3, "on", "merge_guard: on", True, False],
                         ids=["list", "number", "text", "yaml-text", "true", "false"])
def test_a_v31_that_is_not_a_mapping_is_all_off_with_one_error(raw):
    assert all_off(raw)
    found = modes.validar(raw)
    assert [code for code, _ in found] == ["v31-forma-invalida"]
    assert not any(piece in found[0][1] for piece in PIECES)


# e) unknown key ---------------------------------------------------------------------------------------

def test_an_unknown_key_is_ignored_by_the_code_and_named_by_the_error():
    raw = {"merge_gard": "on"}
    assert all_off(raw)
    found = modes.validar(raw)
    assert [code for code, _ in found] == ["v31-chave-desconhecida"]
    assert "merge_gard" in found[0][1]


def test_a_known_piece_next_to_a_typo_still_works_and_the_typo_is_reported():
    raw = {"merge_guard": "on", "merge_gard": "on"}
    assert modes.modo(raw, "merge_guard") == "on"
    assert codes(raw) == ["v31-chave-desconhecida"]


def test_the_texts_of_the_errors_never_carry_the_value():
    found = modes.validar({"merge_guard": "secret-marker-9", "oops": "secret-marker-9"})
    assert found and all("secret-marker-9" not in text for _code, text in found)


# f) the two YAML readers agree ------------------------------------------------------------------------

def load_safe(text):
    return YAML(typ="safe").load(text)


def load_yaml11(text):
    reader = YAML(typ="safe")
    reader.version = (1, 1)
    return reader.load(text)


SAMPLE = "merge_guard: off\nmerge_check_run: on\nhandoff_surface: shadow\ncriterio_lock:\n"


def test_off_and_on_without_quotes_give_the_same_mode_in_both_readers():
    safe, yaml11 = load_safe(SAMPLE), load_yaml11(SAMPLE)
    assert safe["merge_guard"] == "off" and yaml11["merge_guard"] is False
    assert safe["merge_check_run"] == "on" and yaml11["merge_check_run"] is True
    assert modes_of(safe) == modes_of(yaml11)
    assert modes_of(safe)["merge_check_run"] == "on" and modes_of(safe)["handoff_surface"] == "shadow"
    assert modes.validar(safe) == [] and modes.validar(yaml11) == []


# g) the shadow file -----------------------------------------------------------------------------------

def shadow_path(root):
    return root / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"


def lines(root):
    return [json.loads(line) for line in shadow_path(root).read_text(encoding="utf-8").splitlines()]


def test_shadow_writes_one_json_line_with_the_four_keys_and_no_card_text(tmp_path):
    marker = "CARD-TEXT-MARKER-5521"
    wrote = modes.registrar(tmp_path, {"merge_guard": "shadow"}, "merge_guard", "t_ab12", "toca-github", "a" * 40)
    assert wrote is True
    (entry,) = lines(tmp_path)
    assert entry == {"peca": "merge_guard", "card": "t_ab12", "codigo": "toca-github", "sha": "a" * 40}
    assert marker not in shadow_path(tmp_path).read_text(encoding="utf-8")


def test_the_file_is_0600_in_a_0700_folder(tmp_path):
    modes.registrar(tmp_path, {"merge_guard": "shadow"}, "merge_guard", "t_1", "c", "b" * 40)
    assert stat.S_IMODE(os.stat(shadow_path(tmp_path)).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(shadow_path(tmp_path).parent).st_mode) == 0o700


def test_two_writes_are_two_lines_in_order(tmp_path):
    raw = {"merge_guard": "shadow"}
    modes.registrar(tmp_path, raw, "merge_guard", "t_1", "um", "c" * 40)
    modes.registrar(tmp_path, raw, "merge_guard", "t_2", "dois", "d" * 40)
    assert [(line["card"], line["codigo"]) for line in lines(tmp_path)] == [("t_1", "um"), ("t_2", "dois")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_write_error_never_raises_and_never_refuses(tmp_path):
    parent = shadow_path(tmp_path).parent.parent  # plugin-data/conveyor, with no room for the v31 folder
    parent.mkdir(parents=True)
    parent.chmod(0o500)
    try:
        assert modes.registrar(tmp_path, {"merge_guard": "shadow"}, "merge_guard", "t_1", "c", "e" * 40) is False
    finally:
        parent.chmod(0o700)
    assert not shadow_path(tmp_path).exists()


def test_a_write_error_on_a_file_where_the_folder_should_be_never_raises(tmp_path):
    (tmp_path / "plugin-data").write_text("not a folder", encoding="utf-8")
    assert modes.registrar(tmp_path, {"merge_guard": "shadow"}, "merge_guard", "t_1", "c", "f" * 40) is False


def test_dry_run_writes_nothing(tmp_path):
    assert modes.registrar(tmp_path, {"merge_guard": "shadow"}, "merge_guard", "t_1", "c", "a" * 40, dry_run=True) is False
    assert not (tmp_path / "plugin-data").exists()


def test_the_dry_run_command_creates_no_shadow_file(tmp_path):
    root = tmp_path / "hermes"
    root.mkdir()
    settings = merge.MergeSettings(enabled=True, v31={"merge_guard": "shadow"})

    def no_command(*args, **kwargs):
        raise AssertionError("a dry run of an empty queue runs no command")

    assert merge.run_queue(root, settings, runner=no_command, dry_run=True) == []
    assert not shadow_path(root).exists()


# h) off and shadow in each of the six pieces ----------------------------------------------------------

@pytest.mark.parametrize("piece", PIECES)
@pytest.mark.parametrize("mode, writes", [("off", False), ("on", False), ("shadow", True), (True, False), (False, False)])
def test_only_a_piece_in_shadow_writes(tmp_path, piece, mode, writes):
    assert modes.registrar(tmp_path, {piece: mode}, piece, "t_1", "codigo", "a" * 40) is writes
    assert shadow_path(tmp_path).exists() is writes


def test_a_piece_absent_from_v31_writes_nothing(tmp_path):
    assert modes.registrar(tmp_path, None, "merge_guard", "t_1", "codigo", "a" * 40) is False
    assert modes.registrar(tmp_path, {}, "merge_guard", "t_1", "codigo", "a" * 40) is False
    assert not shadow_path(tmp_path).exists()


# i) the doctor and the manifest -----------------------------------------------------------------------

def test_read_profile_returns_the_four_raw_values(tmp_path):
    settings = {"v31": {"merge_guard": "shadow"}, "families": {"x": {"providers": ["p"], "model_prefixes": ["m-"]}},
                "judge_families": ["x"], "lineage": {"profiles": ["developer"], "plan_reviewer": "pr"}}
    write_profile(tmp_path, "impl", settings)
    facts = doctor.read_profile(tmp_path, "impl")
    assert facts.v31 == {"merge_guard": "shadow"}
    assert facts.families == settings["families"]
    assert facts.judge_families == ["x"]
    assert facts.lineage == settings["lineage"]


def test_read_profile_gives_none_when_the_settings_are_absent(tmp_path):
    write_profile(tmp_path, "impl", {})
    facts = doctor.read_profile(tmp_path, "impl")
    assert (facts.v31, facts.families, facts.judge_families, facts.lineage) == (None, None, None, None)


def test_a_wrong_shape_is_kept_raw_not_fixed(tmp_path):
    write_profile(tmp_path, "impl", {"v31": "on", "families": "texto", "judge_families": {"a": 1}, "lineage": ["x"]})
    facts = doctor.read_profile(tmp_path, "impl")
    assert (facts.v31, facts.families, facts.judge_families, facts.lineage) == ("on", "texto", {"a": 1}, ["x"])


def finding_codes(root, name):
    (report,) = doctor.run(root, [name])
    return [finding.code for finding in report.findings]


def test_the_doctor_reports_the_three_codes_as_errors(tmp_path):
    write_profile(tmp_path, "impl", {"v31": {"merge_gard": "on", "merge_guard": 7}, "review_chain": ["rev"]})
    write_profile(tmp_path, "rev", {}, auto_load=("conveyor:worker-contract", "conveyor:review"))
    (report,) = doctor.run(tmp_path, ["impl"])
    mine = {finding.code: finding for finding in report.findings if finding.code.startswith("v31-")}
    assert set(mine) == {"v31-chave-desconhecida", "v31-valor-invalido"}
    assert all(finding.level is doctor.Level.ERROR for finding in mine.values())
    assert "merge_gard" in mine["v31-chave-desconhecida"].message
    assert "merge_guard" in mine["v31-valor-invalido"].message
    assert report.ok is False


def test_a_v31_that_is_a_list_is_reported_as_wrong_shape(tmp_path):
    write_profile(tmp_path, "impl", {"v31": ["merge_guard"]})
    assert "v31-forma-invalida" in finding_codes(tmp_path, "impl")


def test_the_gateway_profile_without_a_role_is_validated_too(tmp_path):
    write_profile(tmp_path, "gateway", {"v31": {"merge_gard": "on"}}, auto_load=(), merge_enabled=True)
    assert finding_codes(tmp_path, "gateway") == ["v31-chave-desconhecida"]


def test_a_clean_v31_adds_no_finding(tmp_path):
    write_profile(tmp_path, "gateway", {"v31": {"merge_guard": "shadow", "criterio_lock": False}}, auto_load=(),
                  merge_enabled=True)
    assert finding_codes(tmp_path, "gateway") == []


def test_the_merge_side_reads_v31_through_settings_from():
    values = {"v31": {"merge_guard": "on"}}
    settings = merge.settings_from(lambda key, default=None: values.get(key, default))
    assert settings.v31 == {"merge_guard": "on"}
    assert merge.settings_from(lambda key, default=None: default).v31 is None


def test_the_three_codes_are_in_the_reference():
    text = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    for code in ("v31-forma-invalida", "v31-valor-invalido", "v31-chave-desconhecida"):
        assert f"`{code}`" in text, code


def test_the_manifest_declares_the_four_settings_with_a_description():
    schema = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))["config_schema"]
    for key, kind in (("v31", "dict"), ("families", "dict"), ("judge_families", "list"), ("lineage", "dict")):
        assert schema[key]["type"] == kind
        assert schema[key]["description"].strip()
    assert schema["v31"]["default"] in ({}, None)


def test_the_description_discloses_the_shadow_file_and_the_catalog_entry_matches():
    manifest = YAML(typ="safe").load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    entry = YAML(typ="safe").load((ROOT / "docs" / "catalog-entry.yaml").read_text(encoding="utf-8"))
    assert "plugin-data/conveyor/v31/shadow.jsonl" in manifest["description"]
    assert "\n" not in manifest["description"].strip()
    assert entry["description"] == manifest["description"]


def test_modes_imports_no_yaml_reader():
    source = (ROOT / "modes.py").read_text(encoding="utf-8")
    assert "ruamel" not in source and "import yaml" not in source and "from yaml" not in source
