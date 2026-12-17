"""Read the criterion lock of a card from the registry (plan "Critério v31", decision D9).

The lock is `<hermes root>/plugin-data/conveyor/criterios/<card>.lock.json`, written once (mode 0444) by the
`registrar` of the verifier after the plan review. With the piece `criterio_lock` of `v31`, the handoff and the merge
queue take TESTS and ACCEPTANCE from it instead of the live card body, which anyone who can edit the card can change.

Every refusal is a `LockError` with a `code` and a fixed text that names no path, no sha and no value read.
"""

from __future__ import annotations

import errno
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Union

from .verificador import acceptance as secao

PIECE = "criterio_lock"
ABSENT, UNREADABLE, OTHER_CARD, READ_FAILED = "lock-ausente", "lock-ilegivel", "lock-de-outro-card", "leitura-falhou"
CHANGED, REPOINTED = "criterio-alterado", "tests-reapontado"
REGISTRY = ("plugin-data", "conveyor", "criterios")
SUFFIX = ".lock.json"
FORMAT = "secao-v2"
MAX_BYTES = 1 << 20  # a lock is a few kilobytes; a larger file is not one the registrar wrote

CARD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_NAMED = re.compile(r"\b[0-9a-f]{7,40}\b")
_MISSING = (errno.ENOENT, errno.ENOTDIR)
_LINK = (errno.ELOOP, getattr(errno, "EMLINK", errno.ELOOP))

TEXTS = {
    ABSENT: "the card has no registered criterion",
    UNREADABLE: "the registered criterion of the card cannot be read safely",
    OTHER_CARD: "the registered criterion found is not the one of this card",
    READ_FAILED: "the registered criterion of the card could not be read",
}


class LockError(Exception):
    """A lock that cannot be used. `code` is one of the four codes of `TEXTS`; the text holds no path."""

    def __init__(self, code: str) -> None:
        super().__init__(f"{code}: {TEXTS[code]}")
        self.code = code


def _open_folder(parent: int, name: str) -> int:
    """Open one folder of the registry path under `parent` without following a link."""
    try:
        return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except OSError as error:
        if error.errno == errno.ENOENT:
            raise LockError(ABSENT) from None
        if error.errno in _LINK or error.errno == errno.ENOTDIR:
            raise LockError(UNREADABLE) from None  # a link or a file where a folder of the registry should be
        raise LockError(READ_FAILED) from None


def _read_bytes(root: Union[str, Path], card: str) -> bytes:
    try:
        folder = os.open(os.fspath(root), os.O_RDONLY | os.O_DIRECTORY)
    except OSError as error:
        raise LockError(ABSENT if error.errno in _MISSING else READ_FAILED) from None
    try:
        for name in REGISTRY:
            inner = _open_folder(folder, name)
            os.close(folder)
            folder = inner
        try:
            handle = os.open(card + SUFFIX, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        except OSError as error:
            if error.errno == errno.ENOENT:
                raise LockError(ABSENT) from None
            if error.errno in _LINK:
                raise LockError(UNREADABLE) from None
            raise LockError(READ_FAILED) from None
    finally:
        os.close(folder)
    try:
        info = os.fstat(handle)
        if stat.S_ISDIR(info.st_mode):
            raise LockError(READ_FAILED)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise LockError(UNREADABLE)
        chunks, total = [], 0
        while True:
            chunk = os.read(handle, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_BYTES:
                raise LockError(UNREADABLE)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        raise LockError(READ_FAILED) from None
    finally:
        os.close(handle)


def _no_duplicates(pairs: list) -> dict:
    data: dict = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("duplicate key")
        data[key] = value
    return data


def _no_constant(name: str) -> Any:
    raise ValueError("not a JSON number")


def _valid(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    hexes = [(data.get("tests_commit"), _COMMIT), (data.get("manifesto_sha256"), _SHA256),
             (data.get("criterios_sha256"), _SHA256)]
    return (isinstance(data.get("card"), str)
            and all(isinstance(value, str) and pattern.fullmatch(value) for value, pattern in hexes)
            and data.get("criterios_formato") == FORMAT)


def ler_lock(raiz_hermes: Union[str, Path], card: Any) -> dict:
    """The lock of `card` as a dict, with every key it has. Raises `LockError` and nothing else.

    The card id is checked before any file is opened; no link is followed inside the registry.
    """
    try:
        if not isinstance(card, str) or not CARD_ID.fullmatch(card):
            raise LockError(UNREADABLE)
        raw = _read_bytes(raiz_hermes, card)
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise LockError(UNREADABLE) from None
        if not _valid(data):
            raise LockError(UNREADABLE)
        if data["card"] != card:
            raise LockError(OTHER_CARD)
        return data
    except LockError:
        raise
    except Exception:
        raise LockError(READ_FAILED) from None


def acceptance_hash(body: Any) -> str:
    """The hash of the ACCEPTANCE section of `body` (not stripped), or \"\" when the section cannot be read."""
    try:
        return secao.hash_secao(secao.secao_acceptance(body))
    except (secao.CriterioIlegivel, TypeError, ValueError):
        return ""


def named_commit(tests: Any) -> str:
    """The sha (7 to 40 hex) a TESTS field names, lowered, or \"\" when it names none."""
    found = _NAMED.search(tests.replace("`", " ").lower()) if isinstance(tests, str) else None
    return found.group(0) if found else ""


def tests_field(body: Any) -> Any:
    """The TESTS field of `body` as the verifier reads it (`TESTS:` in column 0 only), or None when it cannot be read
    without guessing (two TESTS fields, a body that is not text). A quoted `> TESTS:` or a `- TESTS:` item is not it."""
    try:
        return secao.campo_tests(body)
    except (secao.CriterioIlegivel, TypeError, ValueError):
        return None


def comparar(dados: dict, corpo: Any) -> list[str]:
    """The codes, in order, by which the live body disagrees with a valid lock: `criterio-alterado` and
    `tests-reapontado`. `corpo` is the body not stripped. Both fields are read with the parser of the verifier, so a
    quoted example elsewhere in the body is never taken for them. An empty or absent TESTS field agrees (the lock
    supplies it); a TESTS field that cannot be read does not."""
    found = []
    if acceptance_hash(corpo) != dados["criterios_sha256"]:
        found.append(CHANGED)
    tests = tests_field(corpo)
    if tests is None:
        found.append(REPOINTED)
    elif tests:
        named = named_commit(tests)
        if not named or not dados["tests_commit"].startswith(named):
            found.append(REPOINTED)
    return found
