"""Shadow writes that stop midway: `registrar` never reports success without a whole line and never leaves a fragment."""
import errno
import json
import os
from pathlib import Path
from unittest import mock

from conveyor import modes

RAW = {"merge_guard": "shadow"}


def shadow_file(root):
    return Path(root) / "plugin-data" / "conveyor" / "v31" / "shadow.jsonl"


def lines_ok(root):
    text = shadow_file(root).read_text()
    assert text.endswith("\n")
    return [json.loads(line) for line in text.splitlines()]


def record(root, card="c1"):
    return modes.registrar(root, RAW, "merge_guard", card, "code-x", "abc123")


def short_writer(limit):
    real = os.write

    def write(fd, data):
        return real(fd, data[:limit])
    return write


def test_short_write_is_completed(tmp_path):
    assert record(tmp_path, "c1")
    with mock.patch.object(modes.os, "write", short_writer(12)):
        assert record(tmp_path, "c2") is True
    assert record(tmp_path, "c3") is True
    assert [r["card"] for r in lines_ok(tmp_path)] == ["c1", "c2", "c3"]


def test_partial_then_error_leaves_no_fragment(tmp_path):
    assert record(tmp_path, "c1")
    real = os.write
    calls = []

    def write(fd, data):
        calls.append(len(data))
        if len(calls) == 1:
            return real(fd, data[:12])
        raise OSError(errno.ENOSPC, "full")
    with mock.patch.object(modes.os, "write", write):
        assert record(tmp_path, "c2") is False
    assert record(tmp_path, "c3") is True
    assert [r["card"] for r in lines_ok(tmp_path)] == ["c1", "c3"]


def test_zero_byte_write_is_a_failure(tmp_path):
    assert record(tmp_path, "c1")
    with mock.patch.object(modes.os, "write", lambda fd, data: 0):
        assert record(tmp_path, "c2") is False
    assert [r["card"] for r in lines_ok(tmp_path)] == ["c1"]


def test_fragment_that_cannot_be_cut_is_ended_with_newline(tmp_path):
    assert record(tmp_path, "c1")
    real = os.write
    calls = []

    def write(fd, data):
        calls.append(data)
        if len(calls) == 1:
            return real(fd, data[:12])
        if len(calls) == 2:
            raise OSError(errno.EIO, "io")
        return real(fd, data)
    with mock.patch.object(modes.os, "write", write), \
            mock.patch.object(modes.os, "ftruncate", side_effect=OSError(errno.EPERM, "no")):
        assert record(tmp_path, "c2") is False
    assert record(tmp_path, "c3") is True
    good = []
    for line in shadow_file(tmp_path).read_text().splitlines():
        try:
            good.append(json.loads(line)["card"])
        except ValueError:
            pass
    assert good == ["c1", "c3"]
