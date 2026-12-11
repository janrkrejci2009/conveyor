"""The swap of `links.rewrite` repeats until the guard pattern no longer matches (names are fictitious)."""

from conveyor import links

P = "https://" + "github.com/"


def test_a_pasted_prefix_ends_with_no_match_and_a_second_call_returns_none():
    out = links.rewrite(P + P + "fake-owner/fake-repo/pull/7/pull/8")
    assert out is not None
    assert links.PR_URL_RE.search(out) is None
    assert links.rewrite(out) is None


def test_well_formed_text_is_changed_in_one_pass_and_nothing_else_moves():
    body = f"see {P}acme/widgets/pull/42/files#diff-abc and {P}acme/widgets/pull/43."
    assert links.rewrite(body) == "see acme/widgets#42/files#diff-abc and acme/widgets#43."


def test_past_the_pass_limit_a_leftover_match_is_replaced():
    body = P * 12 + "fake-owner/fake-repo" + "/pull/1" * 14
    out = links.rewrite(body)
    assert out is not None
    assert links.REMOVED in out
    assert links.PR_URL_RE.search(out) is None
    assert links.rewrite(out) is None
