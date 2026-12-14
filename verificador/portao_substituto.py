"""Portão do substituto disfarçado (plano "Critério v31", card 8/9). Só biblioteca padrão, Python >= 3.9.

Porte do protótipo fluxo/portao_substituto.py, sem o embrulho de subprocesso: o `registrar` (registro.py) chama estas
funções direto, depois de conferir o aval. Determinístico: só texto e conjuntos, sem modelo.

* `palavras(texto)`: as palavras de um objetivo, em minúsculas: `[a-zà-ú0-9_]{4,}`, menos as vazias (VAZIAS).
* `mesmo_objetivo(a, b)`: o coeficiente de sobreposição |A ∩ B| / min(|A|, |B|) das palavras; 0.0 se um lado não tem
  palavra.
* `objetivo_do_corpo(corpo)`: as linhas `GOAL:` do corpo do card + "\\n" + a seção ACCEPTANCE (acceptance.py). Dois
  cabeçalhos ACCEPTANCE levantam acceptance.CriterioIlegivel.
* `pacote(registro, agora, dias=30)`: {id: {arquivos_de_teste, testes, objetivo}} de cada CRITERIO_DEFEITUOSO do
  registro fechado em `dias` dias ou menos antes de `agora` (a mesma lista que o aval grava em `pacote_substituto`).
  O objetivo vem de `<id>.objetivo.txt`, senão do `criterios_texto` da marca.
* `detectar(pac, conteudo_novo, objetivo_novo)`: {id: motivo} dos defeituosos do pacote com o mesmo arquivo de teste,
  o mesmo ID de teste ou objetivo com sobreposição >= 0,6 com o plano novo.
* `implicados(pac, declarado, conteudo_novo, objetivo_novo)`: `detectar` mais os ids que o revisor de plano declarou
  substituir e que estão no pacote (id declarado fora do pacote não vira substituição).

Dado do registro ilegível (marca, lock ou objetivo) levanta conteudo.DadoInvalido: nunca vira "nada detectado". Os
motivos levam só metadados; caminho e ID de teste saem com escape (nunca uma quebra de linha ou controle do projeto).
"""
from __future__ import annotations

import os
import re
import stat
import sys
from typing import Dict, Iterable, List, Mapping, Set

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import acceptance  # noqa: E402
import conteudo  # noqa: E402

JANELA_DIAS = conteudo.JANELA_DIAS
LIMIAR_OBJETIVO = 0.6
SUFIXO_OBJETIVO = ".objetivo.txt"
LIMITE_OBJETIVO = 4 * 1024 * 1024
MAX_MOSTRADOS = 3
VAZIAS = frozenset({"devolve", "deve", "quando", "para", "com", "sem", "pendente", "tests", "goal", "acceptance",
                    "card"})
_PALAVRA = re.compile(r"[a-zà-ú0-9_]{4,}")


# ---------------------------------------------------------------- funções puras
def palavras(texto: object) -> Set[str]:
    if not isinstance(texto, str):
        return set()
    return set(_PALAVRA.findall(texto.lower())) - VAZIAS


def mesmo_objetivo(a: object, b: object) -> float:
    pa, pb = palavras(a), palavras(b)
    if not pa or not pb:
        return 0.0
    return len(pa & pb) / min(len(pa), len(pb))


def objetivo_do_corpo(corpo: str) -> str:
    goal = "\n".join(linha for linha in corpo.splitlines() if linha.upper().startswith("GOAL:"))
    return goal + "\n" + acceptance.secao_acceptance(corpo)


def _seguro(texto: str) -> str:
    """Texto do projeto para a mensagem: ASCII visível passa, o resto sai com escape (\\n, \\x1b, \\u202e...)."""
    return "".join(c if " " <= c <= "~" else c.encode("unicode_escape").decode("ascii") for c in texto)


def _lista(itens: List[str]) -> str:
    mostrados = ", ".join('"%s"' % _seguro(x) for x in itens[:MAX_MOSTRADOS])
    return mostrados + (" e mais %d" % (len(itens) - MAX_MOSTRADOS) if len(itens) > MAX_MOSTRADOS else "")


def detectar(pac: Mapping[str, Mapping], conteudo_novo: Mapping, objetivo_novo: str) -> Dict[str, str]:
    """{id: motivo} dos defeituosos de `pac` que o plano novo repete: mesmo arquivo de teste, mesmo ID de teste ou
    objetivo com sobreposição >= LIMIAR_OBJETIVO."""
    arquivos_novos = set(conteudo_novo.get("arquivos", []))
    testes_novos = set(conteudo_novo.get("testes", []))
    achados: Dict[str, str] = {}
    for cid in sorted(pac):
        d = pac[cid]
        motivos = []
        arquivos = sorted(set(d.get("arquivos_de_teste", [])) & arquivos_novos)
        if arquivos:
            motivos.append("mesmo arquivo de teste %s" % _lista(arquivos))
        testes = sorted(set(d.get("testes", [])) & testes_novos)
        if testes:
            motivos.append("mesmo teste %s" % _lista(testes))
        sobreposicao = mesmo_objetivo(d.get("objetivo", ""), objetivo_novo)
        if sobreposicao >= LIMIAR_OBJETIVO:
            motivos.append("mesmo objetivo (sobreposicao %.2f)" % sobreposicao)
        if motivos:
            achados[cid] = "; ".join(motivos)
    return achados


def implicados(pac: Mapping[str, Mapping], declarado: Iterable[str], conteudo_novo: Mapping,
               objetivo_novo: str) -> Dict[str, str]:
    """`detectar` mais os ids declarados pelo revisor de plano que estão no pacote."""
    saida: Dict[str, str] = {cid: "declarado pelo revisor de plano" for cid in declarado if cid in pac}
    for cid, motivo in detectar(pac, conteudo_novo, objetivo_novo).items():
        saida[cid] = saida[cid] + "; " + motivo if cid in saida else motivo
    return saida


# ---------------------------------------------------------------- o pacote, lido do registro
def _ler_texto(caminho: str) -> str:
    """Texto UTF-8 de um arquivo comum do registro (nunca link, nunca FIFO), com limite. Defeito: DadoInvalido."""
    try:
        fd = os.open(caminho, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as arq:
            if not stat.S_ISREG(os.fstat(arq.fileno()).st_mode):
                raise conteudo.DadoInvalido("objetivo de um defeituoso nao e um arquivo comum no registro")
            bruto = arq.read(LIMITE_OBJETIVO + 1)
    except OSError:
        raise conteudo.DadoInvalido("objetivo de um defeituoso ilegivel no registro") from None
    if len(bruto) > LIMITE_OBJETIVO:
        raise conteudo.DadoInvalido("objetivo de um defeituoso grande demais no registro")
    try:
        return bruto.decode("utf-8")
    except UnicodeDecodeError:
        raise conteudo.DadoInvalido("objetivo de um defeituoso nao e texto UTF-8") from None


def _conteudo_da_marca(registro: str, cid: str, marca: dict) -> Dict[str, List[str]]:
    velho = marca.get("conteudo")
    if velho is None:                       # marca sem conteúdo usa o do lock do card, como defeituosos_por_conteudo
        lock = os.path.join(registro, cid + conteudo.SUFIXO_LOCK)
        velho = conteudo._ler_json(lock).get("conteudo") if os.path.lexists(lock) else None
        if velho is None:
            raise conteudo.DadoInvalido("marca sem conteudo e sem lock do card")
    return conteudo._conteudo_valido(velho)


def pacote(registro: str, agora: float, dias: int = JANELA_DIAS) -> Dict[str, dict]:
    """{id: {arquivos_de_teste, testes, objetivo}} dos CRITERIO_DEFEITUOSO do pacote_substituto (`dias` dias)."""
    recentes = set(conteudo.pacote_substituto(registro, agora, dias))
    saida: Dict[str, dict] = {}
    for cid, _caminho, marca in conteudo._marcas(registro):
        if cid not in recentes:
            continue
        objetivo = marca.get("criterios_texto", "")
        if not isinstance(objetivo, str):
            raise conteudo.DadoInvalido("marca com criterios_texto que nao e texto")
        caminho = os.path.join(registro, cid + SUFIXO_OBJETIVO)
        if os.path.lexists(caminho):
            objetivo = _ler_texto(caminho)
        velho = _conteudo_da_marca(registro, cid, marca)
        saida[cid] = {"arquivos_de_teste": velho["arquivos"], "testes": velho["testes"], "objetivo": objetivo}
    return saida
