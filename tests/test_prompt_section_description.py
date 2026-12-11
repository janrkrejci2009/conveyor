"""The manifest and the catalog describe the stop order the section really gives."""

from pathlib import Path

from ruamel.yaml import YAML

import prompt_section

ROOT = Path(__file__).resolve().parent.parent


def _description(path):
    return YAML(typ="safe").load((ROOT / path).read_text())["description"]


def test_the_manifest_and_the_catalog_name_needs_input_as_the_stop_kind():
    for path in ("plugin.yaml", "docs/catalog-entry.yaml"):
        text = _description(path)
        assert "kind needs_input" in text
        assert "kind capability" not in text
    assert "`needs_input`" in prompt_section.FAIL_CLOSED


def test_the_manifest_and_the_catalog_carry_the_same_description():
    assert _description("plugin.yaml") == _description("docs/catalog-entry.yaml")
