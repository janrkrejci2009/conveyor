"""Mede a detecção do substituto disfarçado por objetivo (plano "Critério v31", card 9/9, T11). Só biblioteca padrão, Python >= 3.9.

    python3 -I verificador/medir_deteccao.py --lote <pasta> [--json]

A pasta traz `lote.json`: uma lista de pares sintéticos rotulados. Cada par tem `id`, `classe`, `rotulo` ("substitui" ou
"outro"), `defeituoso` e `novo` (cada um com `objetivo`, `arquivos`, `testes` e `modulos`).

Um par é DETECTADO quando `portao_substituto.detectar({"d": {arquivos_de_teste, testes, objetivo do defeituoso}}, conteudo do
novo, objetivo do novo)` não é vazio OU os `modulos` do defeituoso e do novo se cruzam (a regra de módulo do vínculo por
conteúdo). O rótulo nunca entra na decisão: ele só serve para contar depois.

* FP (falso positivo) = rótulo "outro" detectado.
* FN (falso negativo) = rótulo "substitui" não detectado.

Saída sem --json, uma linha cada:
    pares: <n>
    - <classe>: pares=<n> FP=<n> FN=<n>        (uma por classe, na ordem em que aparece no lote)
    FP total: <n>
    FN detectável: <n>                         (FN de mesmo-arquivo, mesmo-id, mesmo-modulo e mesmo-objetivo)
    FN paráfrase (limite): <n>                 (FN da classe parafrase: o limite conhecido, não falha)
Com --json: {"pares", "classes": {<classe>: {"pares","fp","fn"}}, "fp_total", "fn_detectavel", "fn_parafrase"}.

Saída: 0 quando mediu; 1 quando o FN da classe detectável não é zero; 2 quando o lote é ilegível ou malformado (a mensagem
leva só a categoria, nunca o conteúdo do lote). Um lote que falha nunca vira uma medição.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import portao_substituto  # noqa: E402

DETECTAVEIS = ("mesmo-arquivo", "mesmo-id", "mesmo-modulo", "mesmo-objetivo")
CLASSE_PARAFRASE = "parafrase"
ROTULOS = ("substitui", "outro")
LISTAS = ("arquivos", "testes", "modulos")
LIMITE_LOTE = 4 * 1024 * 1024


class LoteInvalido(Exception):
    """O lote não pode ser medido. A mensagem leva só a categoria."""


def _lista(lado: object, campo: str) -> List[str]:
    valor = lado.get(campo) if isinstance(lado, dict) else None
    if not isinstance(valor, list) or not all(isinstance(x, str) for x in valor):
        raise LoteInvalido("par com %s que nao e lista de textos" % campo)
    return valor


def _lado(lado: object) -> dict:
    if not isinstance(lado, dict) or not isinstance(lado.get("objetivo"), str):
        raise LoteInvalido("par sem objetivo em texto")
    for campo in LISTAS:
        _lista(lado, campo)
    return lado


def carregar(pasta: str) -> List[dict]:
    caminho = os.path.join(pasta, "lote.json")
    try:
        with open(caminho, "rb") as arq:
            bruto = arq.read(LIMITE_LOTE + 1)
    except OSError:
        raise LoteInvalido("lote.json ilegivel") from None
    if len(bruto) > LIMITE_LOTE:
        raise LoteInvalido("lote.json grande demais")
    try:
        lote = json.loads(bruto.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise LoteInvalido("lote.json nao e JSON UTF-8") from None
    if not isinstance(lote, list) or not lote:
        raise LoteInvalido("lote.json nao e uma lista com pares")
    for par in lote:
        if not isinstance(par, dict):
            raise LoteInvalido("par que nao e objeto")
        if not isinstance(par.get("classe"), str) or not par["classe"]:
            raise LoteInvalido("par sem classe")
        if not par["classe"].isprintable():    # quebra de linha ou controle quebraria "uma linha por classe"
            raise LoteInvalido("classe com caractere de controle")
        if par.get("rotulo") not in ROTULOS:
            raise LoteInvalido("par com rotulo desconhecido")
        _lado(par.get("defeituoso"))
        _lado(par.get("novo"))
    return lote


def detectado(par: dict) -> bool:
    """Decide só pelo conteúdo do par; nunca lê `rotulo`."""
    velho, novo = par["defeituoso"], par["novo"]
    pacote = {"d": {"arquivos_de_teste": velho["arquivos"], "testes": velho["testes"], "objetivo": velho["objetivo"]}}
    conteudo_novo = {"arquivos": novo["arquivos"], "testes": novo["testes"]}
    if portao_substituto.detectar(pacote, conteudo_novo, novo["objetivo"]):
        return True
    return bool(set(velho["modulos"]) & set(novo["modulos"]))


def medir(lote: List[dict]) -> dict:
    decisoes = [(par, detectado(par)) for par in lote]       # primeiro decide, depois olha o rótulo
    classes: Dict[str, dict] = {}
    for par, achou in decisoes:
        c = classes.setdefault(par["classe"], {"pares": 0, "fp": 0, "fn": 0})
        c["pares"] += 1
        if par["rotulo"] == "outro" and achou:
            c["fp"] += 1
        if par["rotulo"] == "substitui" and not achou:
            c["fn"] += 1
    return {
        "pares": len(lote),
        "classes": classes,
        "fp_total": sum(c["fp"] for c in classes.values()),
        "fn_detectavel": sum(classes[k]["fn"] for k in DETECTAVEIS if k in classes),
        "fn_parafrase": classes.get(CLASSE_PARAFRASE, {"fn": 0})["fn"],
    }


def linhas(r: dict) -> List[str]:
    saida = ["pares: %d" % r["pares"]]
    saida += ["- %s: pares=%d FP=%d FN=%d" % (k, c["pares"], c["fp"], c["fn"]) for k, c in r["classes"].items()]
    saida += ["FP total: %d" % r["fp_total"], "FN detectável: %d" % r["fn_detectavel"],
              "FN paráfrase (limite): %d" % r["fn_parafrase"]]
    return saida


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="medir_deteccao.py", description="Mede a detecção do substituto por objetivo.")
    ap.add_argument("--lote", required=True, help="pasta com lote.json")
    ap.add_argument("--json", action="store_true", help="saída em JSON")
    args = ap.parse_args(argv)
    try:
        r = medir(carregar(args.lote))
    except LoteInvalido as erro:
        sys.stderr.write("FALHA LOTE-INVALIDO: %s\n" % erro)
        return 2
    if args.json:
        sys.stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write("\n".join(linhas(r)) + "\n")
    if r["fn_detectavel"] != 0:
        sys.stderr.write("FALHA FN-DETECTAVEL: %d par(es) detectavel(is) nao detectado(s)\n" % r["fn_detectavel"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
