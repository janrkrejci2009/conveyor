"""ACCEPTANCE v2 section of a card body (plan "Critério v31", decision D4).

Standard library only, Python >= 3.9, and nothing imported from the conveyor: the verifier and the conveyor
load this same file, so both read the section the same way.

The section starts at the `ACCEPTANCE:` header in column 0 and runs to the next known field in column 0
(GOAL, SCOPE, OUT OF SCOPE, FAKES, TESTS, VERIFY, CONTEXT, REVIEWER, FORBIDDEN). An indented field, a list item
such as `- TESTS: x` and any loose line stay INSIDE the section, so they are inside the hash too. The only
normalization is end-of-line: CRLF and CR become LF, spaces and tabs at the end of a line and blank lines after the
last line with text are dropped. Two ACCEPTANCE headers are ambiguous and raise CriterioIlegivel.
"""
from __future__ import annotations

import hashlib
import re
from typing import List

CAMPOS_DO_CARD = (
    "GOAL", "SCOPE", "OUT OF SCOPE", "ACCEPTANCE", "FAKES", "TESTS", "VERIFY", "CONTEXT", "REVIEWER", "FORBIDDEN",
)
FORMATO_CRITERIOS = "secao-v2"

# A field header is the name in capitals at column 0 followed at once by a colon (D4: the literal `NAME:`). A list
# marker, indentation, markdown decoration or a space before the colon makes the line an ordinary line.
_CABECALHO = re.compile(r"^(" + "|".join(re.escape(c) for c in CAMPOS_DO_CARD) + r"):")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")


class CriterioIlegivel(ValueError):
    """The criterion text cannot be read without guessing (ambiguous or not text)."""


def _linhas(corpo: str) -> List[str]:
    if not isinstance(corpo, str):
        raise CriterioIlegivel("o corpo do card não é texto (%s)" % type(corpo).__name__)
    # split on "\n" only: str.splitlines() would also cut on \x0b, \x0c, \x85 and U+2028, hiding text from the hash
    return corpo.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _nome_do_campo(linha: str) -> str:
    achado = _CABECALHO.match(linha)
    return achado.group(1) if achado else ""


def secao_acceptance(corpo: str) -> str:
    """The whole ACCEPTANCE section, header included, or "" when the body has no ACCEPTANCE header."""
    linhas = _linhas(corpo)
    inicios = [i for i, linha in enumerate(linhas) if _nome_do_campo(linha) == "ACCEPTANCE"]
    if not inicios:
        return ""
    if len(inicios) > 1:
        raise CriterioIlegivel(
            "%d cabeçalhos ACCEPTANCE (linhas %s): ambíguo" % (len(inicios), [i + 1 for i in inicios])
        )
    fim = len(linhas)
    for j in range(inicios[0] + 1, len(linhas)):
        if _nome_do_campo(linhas[j]):
            fim = j
            break
    bloco = [linha.rstrip(" \t") for linha in linhas[inicios[0]:fim]]
    while bloco and not bloco[-1]:
        bloco.pop()
    return "\n".join(bloco)


def hash_secao(texto: str) -> str:
    """SHA-256 (hex) of the section text in UTF-8."""
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def itens_da_secao(texto: str) -> List[str]:
    """The items of a section text: every list line (indented or not) is an item of its own.

    An indented line without a list marker is a continuation, glued to the item before it. A loose line becomes
    an item of its own and is never dropped. Text after the colon of the header counts as the first item. An empty
    section has no items.
    """
    if not texto:
        return []
    linhas = texto.split("\n")
    itens: List[str] = []
    for linha in linhas[1:]:
        achado = _ITEM.match(linha)
        if achado:
            itens.append(achado.group(1))
        elif linha.strip() and itens and linha.startswith((" ", "\t")):
            itens[-1] += " " + linha.strip()
        elif linha.strip():
            itens.append(linha.strip())
    resto = linhas[0].partition(":")[2].strip()
    return ([resto] if resto else []) + itens


def campo_tests(corpo: str) -> str:
    """The value of the `TESTS:` field in column 0, or "" when there is none.

    A `- TESTS: x` line inside ACCEPTANCE is not the field. Two TESTS fields are ambiguous and raise CriterioIlegivel.
    """
    valores = [linha.partition(":")[2].strip() for linha in _linhas(corpo) if _nome_do_campo(linha) == "TESTS"]
    if len(valores) > 1:
        raise CriterioIlegivel("%d campos TESTS: ambíguo" % len(valores))
    return valores[0] if valores else ""
