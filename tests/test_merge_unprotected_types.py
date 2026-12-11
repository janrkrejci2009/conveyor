"""merge_unprotected_repos grants the exception only for a string or a list.

Added in review (QA round 1) next to the frozen tests/test_merge_unprotected.py: a tuple, a set or any
other container in the raw setting must grant nothing, like a dict, a number, a bool or None.
"""

import pytest

from conveyor import merge


def settings(value):
    cfg = {"plugins": {"entries": {"conveyor": {"settings": {"merge_unprotected_repos": value}}}}}
    return merge.settings_from_config(cfg)


@pytest.mark.parametrize("value", [
    (" Acme/Shop ",),
    ("acme/shop", "acme/other"),
    {"acme/shop"},
    frozenset({"acme/shop"}),
    b"acme/shop",
    iter(["acme/shop"]),
], ids=["tuple", "tuple-of-two", "set", "frozenset", "bytes", "iterator"])
def test_a_container_that_is_not_a_list_grants_no_exception(value):
    assert settings(value).unprotected_repos == ()


def test_a_list_and_a_string_still_grant_it_and_the_result_stays_a_tuple():
    assert settings([" Acme/Shop "]).unprotected_repos == ("acme/shop",)
    assert settings("ACME/Shop").unprotected_repos == ("acme/shop",)
    assert isinstance(settings(["acme/shop"]).unprotected_repos, tuple)
