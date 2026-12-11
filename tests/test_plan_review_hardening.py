"""Extra tests for the plan-review receipt: the verdict is checked as sent, and a failed cleanup is not a failed write.

They reuse the fictitious world of `test_plan_review_receipt.py` (the Architect's file, untouched).
"""

import importlib.util
import logging
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("terminal_reads")

_spec = importlib.util.spec_from_file_location("plan_receipt_world", Path(__file__).with_name("test_plan_review_receipt.py"))
world = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(world)

R1, BOARD, RUN = world.R1, world.BOARD, world.RUN


@pytest.fixture
def profiles(home, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(home.root))
    home.add("rev", auto_load=world.REVIEW)
    home.add("impl", auto_load=world.IMPLEMENT)
    return home


def one_round(plugin, monkeypatch):
    ctx = world.worker(plugin, monkeypatch, {R1: world.shown(R1, world.r1_body())})
    world.attempt(ctx)
    return ctx


def files(plugin, home):
    directory = world.receipts(plugin, home)
    return sorted(item.name for item in directory.iterdir()) if directory.exists() else []


@pytest.mark.parametrize("verdict", [" approved ", "approved\n", "Approved", "blocked ", "", True, ["approved"], 1])
def test_a_verdict_that_is_not_exactly_approved_or_blocked_is_refused_and_takes_no_slot(
        plugin, monkeypatch, profiles, verdict):
    ctx = one_round(plugin, monkeypatch)
    answer = world.complete(ctx, metadata={"plan_verdict": verdict})
    assert world.refused(answer)
    assert "metadata.plan_verdict" in answer["message"] and R1 in answer["message"]
    assert "approved " not in answer["message"].replace("approved or blocked", "")
    assert files(plugin, profiles) == []
    assert world.read(plugin, profiles, R1) is None


def test_an_exact_verdict_still_completes_after_a_refused_one(plugin, monkeypatch, profiles):
    ctx = one_round(plugin, monkeypatch)
    assert world.refused(world.complete(ctx, metadata={"plan_verdict": " approved "}))
    assert world.complete(ctx, "approved") is None
    assert world.read(plugin, profiles, R1)["verdict"] == "approved"


def test_a_write_that_fails_before_publication_leaves_no_receipt_and_logs_only_the_type(
        plugin, monkeypatch, profiles, caplog):
    ctx = one_round(plugin, monkeypatch)

    def refuse_link(*args, **kwargs):
        raise PermissionError(f"{world.MARKER} /private/path")

    monkeypatch.setattr(os, "link", refuse_link)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert world.complete(ctx, "approved") is None
    assert world.read(plugin, profiles, R1) is None
    assert [name for name in files(plugin, profiles) if name.endswith(".json") or name.endswith(".tmp")] == []
    messages = [record.getMessage() for record in caplog.records]
    assert messages == ["conveyor: could not write the plan-review receipt: PermissionError"]


def test_a_cleanup_that_fails_after_publication_keeps_the_receipt_and_is_not_a_failed_write(
        plugin, monkeypatch, profiles, caplog):
    ctx = one_round(plugin, monkeypatch)
    real_unlink = Path.unlink

    def refuse_tmp(self, *args, **kwargs):
        if self.name.endswith(".tmp"):
            raise PermissionError(f"{world.MARKER} /private/path")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse_tmp)
    with caplog.at_level(logging.WARNING, logger="conveyor"):
        assert world.complete(ctx, "approved") is None
    got = world.read(plugin, profiles, R1)
    assert got is not None and got["verdict"] == "approved" and got["task_id"] == R1
    messages = [record.getMessage() for record in caplog.records]
    assert not any("could not write" in message for message in messages)
    assert messages == ["conveyor: plan review: could not remove a temporary file: PermissionError"]
    assert world.MARKER not in " ".join(messages)
