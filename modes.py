"""The `v31` setting: one mode (off, shadow, on) for each guard piece, and the shadow file.

`v31` is a mapping from a piece name to its mode. Every piece is off unless the setting says
otherwise, so a profile with no `v31` behaves as before. The value is read as it comes from the config, so this module imports no YAML reader: a YAML 1.2
reader gives the text `off` and a YAML 1.1 reader gives `False`; both mean off.

The texts of the findings name only a piece or a key, never a value, a path or a sha.
"""

from __future__ import annotations

import errno
import fcntl
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Mapping, Union

log = logging.getLogger(__name__)

PECAS = (
    "handoff_acceptance_v2",
    "handoff_surface",
    "criterio_lock",
    "merge_guard",
    "merge_check_run",
    "merge_base_moved",
)

OFF, SHADOW, ON = "off", "shadow", "on"
_WORDS = frozenset((OFF, SHADOW, ON))
_SHADOW_PARTS = ("plugin-data", "conveyor", "v31")
_SHADOW_FILE = "shadow.jsonl"
_MAX_NAME = 80
_LOCK_WAIT = 2.0
_CHUNK = 4096


def _value_mode(value: Any) -> tuple[str, bool]:
    """The mode of one piece's raw value, and whether the value is valid. An invalid value is on."""
    if value is None or value is False:
        return OFF, True
    if value is True:
        return ON, True
    if isinstance(value, str):
        word = value.strip().lower()
        if word in _WORDS:
            return word, True
    return ON, False


def modo(v31_bruto: Any, peca: str) -> str:
    """`off`, `shadow` or `on` for `peca`. A v31 that is not a mapping, and an unknown piece, are off."""
    if not isinstance(v31_bruto, Mapping) or peca not in PECAS or peca not in v31_bruto:
        return OFF
    return _value_mode(v31_bruto[peca])[0]


def _name(key: Any) -> str:
    text = key if isinstance(key, str) else type(key).__name__
    text = "".join(char if char.isprintable() else "?" for char in text)
    return text if len(text) <= _MAX_NAME else text[:_MAX_NAME] + "..."


def validar(v31_bruto: Any) -> list[tuple[str, str]]:
    """The findings (code, fixed text) of a raw v31 value. All of them are errors; none carries a value."""
    if v31_bruto is None:
        return []
    if not isinstance(v31_bruto, Mapping):
        return [("v31-forma-invalida",
                 "The v31 setting is not a mapping from a piece name to off, shadow or on, so every piece is off.")]
    found: list[tuple[str, str]] = []
    for key, value in v31_bruto.items():
        if not isinstance(key, str) or key not in PECAS:
            found.append(("v31-chave-desconhecida",
                          f"The v31 setting has the unknown key `{_name(key)}`. The code ignores it."))
        elif not _value_mode(value)[1]:
            found.append(("v31-valor-invalido",
                          f"The v31 piece `{key}` has a value that is not off, shadow or on, so it counts as on."))
    return found


def _lock(descriptor: int) -> None:
    """Take the exclusive lock of the shadow file, waiting a short time; OSError when it stays taken."""
    deadline = time.monotonic() + _LOCK_WAIT
    while True:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise OSError(errno.EAGAIN, "shadow file is locked")
            time.sleep(0.01)


def _drop_open_tail(descriptor: int) -> None:
    """Cut a tail that does not end in a newline back to the last newline, so a new line never lands on it.

    Only an earlier write that stopped midway leaves such a tail. The caller holds the lock, so no
    other call is writing now. A tail that cannot be cut is an OSError.
    """
    size = os.fstat(descriptor).st_size
    if size == 0 or os.pread(descriptor, 1, size - 1) == b"\n":
        return
    end = size
    while end > 0:
        begin = max(0, end - _CHUNK)
        chunk = os.pread(descriptor, end - begin, begin)
        if len(chunk) != end - begin:
            raise OSError(errno.EIO, "short read")
        found = chunk.rfind(b"\n")
        if found >= 0:
            os.ftruncate(descriptor, begin + found + 1)
            return
        end = begin
    os.ftruncate(descriptor, 0)


def _append_whole(descriptor: int, data: bytes) -> None:
    """Append all of `data` under the lock, or raise OSError after taking back what this call wrote.

    The lock keeps another call from writing between the size check and the cut, so the cut never
    removes a record of another call. If the cut itself fails, the open tail stays and the next call
    cuts it before writing; if that fails too, that call fails.
    """
    _lock(descriptor)
    _drop_open_tail(descriptor)
    start = os.fstat(descriptor).st_size
    written = 0
    try:
        while written < len(data):
            count = os.write(descriptor, data[written:])
            if count <= 0:
                raise OSError(errno.EIO, "short write")
            written += count
    except BaseException:
        if written:
            try:
                os.ftruncate(descriptor, start)
            except OSError:
                pass
        raise


def registrar(root: Union[str, Path], v31_bruto: Any, peca: str, card: str, codigo: str, sha: str,
              *, dry_run: bool = False) -> bool:
    """Append one JSON line (peca, card, codigo, sha) to the shadow file when `peca` is in shadow.

    Off and on write nothing, and neither does a dry run. A write error is swallowed and gives False:
    the shadow only watches and never refuses.
    """
    if dry_run or modo(v31_bruto, peca) != SHADOW:
        return False
    try:
        line = json.dumps({"peca": peca, "card": str(card), "codigo": str(codigo), "sha": str(sha)},
                          ensure_ascii=True, separators=(",", ":")) + "\n"
        directory = Path(root)
        for part in _SHADOW_PARTS:
            directory = directory / part
            try:
                directory.mkdir(mode=0o700)
            except FileExistsError:
                if not directory.is_dir():
                    raise
        directory.chmod(0o700)
        descriptor = os.open(directory / _SHADOW_FILE,
                             os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            _append_whole(descriptor, line.encode("ascii"))
        finally:
            os.close(descriptor)
    except (OSError, ValueError, TypeError) as error:
        log.warning("conveyor: v31 shadow not written (%s)", type(error).__name__)
        return False
    return True
