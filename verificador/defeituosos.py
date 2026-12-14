"""Subcomandos `marcar-defeituoso` e `pacote-plano` (plano "Critério v31", card 7/9, D5 e D7). Só biblioteca padrão, Python >= 3.9.

  marcar-defeituoso --repo R --card C --registro DIR --motivo TXT [--agora EPOCH]
      Grava `<C>.defeituoso.json` no registro (só-cria, 0444): {card, fechamento: "CRITERIO_DEFEITUOSO", motivo, conteudo
      (do lock), criterios_texto (da seção ACCEPTANCE do manifesto em lock.tests_commit), entrega (lock.relacoes.entrega),
      fechado_em (--agora; sem ele, o relógio do sistema)}. O card precisa de lock no registro: sem ele `FALHA SEM-LOCK`
      (saída 3). Marcar de novo não muda nada: saída 0 e "já estava marcado".

  pacote-plano --repo R --tests-commit T --card C --registro DIR [--agora EPOCH]
      Imprime (só) o JSON do pacote que o revisor de plano recebe: {card, conteudo, pacote_sha256 (o mesmo do
      `pacote-digest`), defeituosos_do_mesmo_conteudo: {id: entrada}, defeituosos_30_dias: {id: entrada}}.
      entrada = {motivo, acceptance, arquivos_de_teste, testes, objetivo} + `cruzou` nos do mesmo conteúdo e
      `fechado_ha_dias` nos de 30 dias. `objetivo` = o texto de `<id>.objetivo.txt` do registro, senão o acceptance.
      Mesmo conteúdo não tem janela de tempo (D7) e nunca traz o próprio card; 30 dias = fechado_em até 30 dias antes de
      --agora, o limite incluído (a mesma lista que o aval grava em `pacote_substituto`). O relógio é a flag, nunca o
      ambiente. Registro que não existe é registro vazio.

Recusas (`FALHA <CODIGO>: <detalhe>`): CARD-INVALIDO, SEM-LOCK, SEM-MANIFESTO saem 3. Erro de uso, de git, de arquivo ou
de dado do registro (marca, lock ou objetivo ilegível; lock que não confere com o manifesto) sai 3 com `ERRO: ...`; nunca
vira pacote vazio nem marca gravada pela metade. As mensagens levam só metadados, nunca texto do projeto.

O despachante chama `main(argv)` sem o nome do subcomando; `main` o lê de `sys.argv[1]` (ou, sem ele, de `--motivo`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from typing import Dict, List, NoReturn, Optional, Tuple

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import conteudo  # noqa: E402
import gitseguro  # noqa: E402
import registro as _registro  # noqa: E402

SUBCOMANDOS = ("marcar-defeituoso", "pacote-plano")
FECHAMENTO = "CRITERIO_DEFEITUOSO"
SUFIXO_OBJETIVO = ".objetivo.txt"
MAX_MOTIVO = 2000


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:        # uso errado sai 3, como o resto do CLI (o argparse usaria 2)
        sys.stderr.write("ERRO: argumento invalido (%s)\n" % message.split(":")[0])
        raise SystemExit(3)


def _epoch(texto: str) -> int:
    if not re.fullmatch(r"[0-9]{1,15}", texto):
        raise argparse.ArgumentTypeError("epoch invalido")
    return int(texto)


def _parser(sub: str) -> argparse.ArgumentParser:
    p = _Parser(prog="verificar_criterios.py " + sub, allow_abbrev=False)
    p.add_argument("--repo", required=True)
    p.add_argument("--card", required=True)
    p.add_argument("--registro", required=True)
    p.add_argument("--agora", type=_epoch, default=None, help="epoch do relogio (nunca vem do ambiente)")
    if sub == "marcar-defeituoso":
        p.add_argument("--motivo", required=True)
    else:
        p.add_argument("--tests-commit", required=True)
    return p


def _uso(mensagem: str) -> conteudo.Recusa:
    return conteudo.Recusa("USO", mensagem)


def _pasta_do_registro(caminho: str) -> str:
    if os.path.lexists(caminho) and not os.path.isdir(caminho):
        raise _uso("--registro nao e uma pasta")
    return os.path.abspath(caminho)


# ---------------------------------------------------------------- marcar-defeituoso
def _motivo(texto: str) -> str:
    texto = texto.strip()
    if not texto or len(texto) > MAX_MOTIVO or "\0" in texto:
        raise _uso("--motivo vazio ou grande demais")
    return texto


def _lock_do_card(registro: str, card: str) -> dict:
    caminho = os.path.join(registro, card + conteudo.SUFIXO_LOCK)
    if not os.path.lexists(caminho):
        raise conteudo.Recusa("SEM-LOCK", "o card nao tem lock no registro")
    return conteudo._ler_json(caminho)


def _criterios_do_lock(repo: str, lock: dict, card: str) -> str:
    """A seção ACCEPTANCE congelada no manifesto de `lock.tests_commit`, que tem de ser o manifesto do lock."""
    t = lock.get("tests_commit")
    if not isinstance(t, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", t):
        raise conteudo.DadoInvalido("o lock nao traz um tests_commit valido")
    t_sha = conteudo.resolver_commit(repo, t)
    bruto, manifesto = conteudo.ler_manifesto(repo, t_sha, card)
    if hashlib.sha256(bruto).hexdigest() != lock.get("manifesto_sha256"):
        raise conteudo.DadoInvalido("o manifesto em tests_commit nao e o manifesto do lock")
    texto = manifesto.get("criterios_texto")
    if not isinstance(texto, str):
        raise conteudo.DadoInvalido("o manifesto do lock nao traz o texto dos criterios")
    return texto


def _marca_existente_confere(caminho: str, card: str) -> None:
    """A marca que já existe tem de ser uma marca deste card (arquivo comum, JSON, fechamento certo)."""
    marca = conteudo._ler_json(caminho)
    if marca.get("card") != card or marca.get("fechamento") != FECHAMENTO:
        raise conteudo.DadoInvalido("o registro ja tem uma marca deste card com conteudo inesperado")


def cmd_marcar(a: argparse.Namespace) -> int:
    card = conteudo.validar_card(a.card)
    motivo = _motivo(a.motivo)
    fechado_em = int(time.time()) if a.agora is None else a.agora
    registro = _pasta_do_registro(a.registro)
    destino = os.path.join(registro, card + conteudo.SUFIXO_MARCA)
    lock = _lock_do_card(registro, card)
    if os.path.lexists(destino):
        _marca_existente_confere(destino, card)
        print("já estava marcado: card=%s" % card)
        return 0
    rel = lock.get("relacoes")
    entrega = rel.get("entrega") if isinstance(rel, dict) else None
    if not isinstance(entrega, str):
        raise conteudo.DadoInvalido("o lock nao traz a entrega do card")
    marca = {
        "card": card, "fechamento": FECHAMENTO, "motivo": motivo,
        "conteudo": conteudo._conteudo_valido(lock.get("conteudo")),
        "criterios_texto": _criterios_do_lock(a.repo, lock, card), "entrega": entrega, "fechado_em": fechado_em,
    }
    texto = json.dumps(marca, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if not _registro._publicar(registro, card + conteudo.SUFIXO_MARCA, texto.encode("utf-8")):
        _marca_existente_confere(destino, card)         # outra execução marcou no meio: a dela fica
        print("já estava marcado: card=%s" % card)
        return 0
    print("marcado %s: card=%s" % (FECHAMENTO, card))
    return 0


# ---------------------------------------------------------------- pacote-plano
def _objetivo(registro: str, cid: str, acceptance: str) -> str:
    caminho = os.path.join(registro, cid + SUFIXO_OBJETIVO)
    if not os.path.lexists(caminho):
        return acceptance
    try:
        return _registro._ler_comum(caminho).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise conteudo.DadoInvalido("objetivo de um defeituoso ilegivel no registro") from None


def _conteudo_da_marca(registro: str, cid: str, marca: dict) -> Dict[str, List[str]]:
    """O conteúdo gravado na marca; marca sem ele usa o do lock do card (como `defeituosos_por_conteudo`)."""
    velho = marca.get("conteudo")
    if velho is None:
        lock = os.path.join(registro, cid + conteudo.SUFIXO_LOCK)
        velho = conteudo._ler_json(lock).get("conteudo") if os.path.lexists(lock) else None
        if velho is None:
            raise conteudo.DadoInvalido("marca sem conteudo e sem lock do card")
    return conteudo._conteudo_valido(velho)


def _entrada(registro: str, cid: str, marca: dict) -> dict:
    acc = marca.get("criterios_texto", "")
    if not isinstance(acc, str):
        raise conteudo.DadoInvalido("marca com criterios_texto que nao e texto")
    motivo = marca.get("motivo", "")
    if not isinstance(motivo, str):
        raise conteudo.DadoInvalido("marca com motivo que nao e texto")
    velho = _conteudo_da_marca(registro, cid, marca)
    return {"motivo": motivo, "acceptance": acc, "arquivos_de_teste": velho["arquivos"], "testes": velho["testes"],
            "objetivo": _objetivo(registro, cid, acc)}


def cmd_pacote(a: argparse.Namespace) -> int:
    card = conteudo.validar_card(a.card)
    agora = int(time.time()) if a.agora is None else a.agora
    registro = _pasta_do_registro(a.registro)
    t_sha = conteudo.resolver_commit(a.repo, a.tests_commit)
    _bruto, manifesto = conteudo.ler_manifesto(a.repo, t_sha, card)
    conteudo_t = conteudo.conteudo_do_criterio(a.repo, t_sha, manifesto)
    digest = conteudo.pacote_sha256(a.repo, t_sha, card)
    marcas: Dict[str, dict] = {cid: marca for cid, _c, marca in conteudo._marcas(registro)}

    mesmo: Dict[str, dict] = {}
    for cid, achado in conteudo.defeituosos_por_conteudo(registro, conteudo_t, card).items():
        mesmo[cid] = dict(_entrada(registro, cid, marcas[cid]), cruzou=achado["cruzou"])
    recentes: Dict[str, dict] = {}
    for cid in conteudo.pacote_substituto(registro, agora):
        fechado = conteudo._numero(marcas[cid].get("fechado_em"), "fechado_em")
        recentes[cid] = dict(_entrada(registro, cid, marcas[cid]), fechado_ha_dias=round((agora - fechado) / conteudo.DIA, 1))

    pacote = {"card": card, "conteudo": conteudo_t, "pacote_sha256": digest,
              "defeituosos_do_mesmo_conteudo": mesmo, "defeituosos_30_dias": recentes}
    print(json.dumps(pacote, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


# ---------------------------------------------------------------- entrada
def _qual_subcomando(argv: List[str]) -> Tuple[str, List[str]]:
    """O despachante tira o nome do subcomando do argv: ele volta de `sys.argv[1]`, e na falta dele pela presença de --motivo."""
    if argv and argv[0] in SUBCOMANDOS:
        return argv[0], argv[1:]
    if sys.argv[1:2] and sys.argv[1] in SUBCOMANDOS and sys.argv[2:] == argv:
        return sys.argv[1], argv
    marca = any(x == "--motivo" or x.startswith("--motivo=") for x in argv)
    return ("marcar-defeituoso" if marca else "pacote-plano"), argv


def main(argv: Optional[List[str]] = None) -> int:
    sub, resto = _qual_subcomando(list(sys.argv[1:] if argv is None else argv))
    a = _parser(sub).parse_args(resto)
    try:
        return cmd_marcar(a) if sub == "marcar-defeituoso" else cmd_pacote(a)
    except conteudo.Recusa as r:
        print("FALHA %s: %s" % (r.codigo, r.detalhe) if r.codigo != "USO" else "ERRO: " + r.detalhe)
        return r.saida
    except conteudo.DadoInvalido as erro:
        print("ERRO: " + str(erro))
        return 3
    except gitseguro.GitFalhou as erro:
        print("ERRO: " + str(erro))
        return 3
    except (OSError, subprocess.SubprocessError) as erro:
        print("ERRO: arquivo, pasta ou registro inacessivel (%s)" % type(erro).__name__)
        return 3


if __name__ == "__main__":
    sys.exit(main())
