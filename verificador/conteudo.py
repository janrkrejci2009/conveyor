"""Conteúdo do critério e pacote da revisão de plano (plano "Critério v31", card 5/9). Só biblioteca padrão, Python >= 3.9.

Fonte única de quatro coisas que o aval assinado (`aval.py`) e os cards seguintes usam:

* `conteudo_do_criterio(repo, t_sha, manifesto)` -> {arquivos, testes, modulos}: o que o critério de um card toca, lido de
  T pelos objetos do git (nunca pela árvore de trabalho). `arquivos` são os arquivos de teste congelados, `testes` os
  nodeids esperados do manifesto, `modulos` os arquivos do produto que esses testes importam.
* `defeituosos_por_conteudo(registro, conteudo, card="")` -> {id: {cruzou, motivo, ...}}: os CRITERIO_DEFEITUOSO do registro
  cujo conteúdo cruza com `conteudo`. Vínculo por conteúdo, sem janela de tempo (D7); o próprio `card` nunca conta.
* `pacote_substituto(registro, agora, dias=30)` -> lista ordenada de ids dos CRITERIO_DEFEITUOSO com `fechado_em` dentro de
  `dias` dias antes de `agora` (inclusive o limite). O relógio é sempre o parâmetro `agora`; nunca o ambiente, nunca o
  relógio do sistema.
* `pacote_sha256(repo, t_sha, card)`: o sha256 do que o revisor de plano recebe (T23): o manifesto, o conteúdo de cada
  arquivo congelado como está em T e o próprio commit T. O corpo do card não entra.

Pasta de registro que não existe é registro vazio. Marca ilegível, sem `fechado_em` válido ou sem conteúdo NUNCA vira
"nada achado": levanta `DadoInvalido` (o chamador sai com erro). As mensagens levam só metadados, nunca texto do projeto.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import re
import stat
import sys
from typing import Dict, Iterator, List, Set, Tuple

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import gitseguro  # noqa: E402
import manifesto as _manifesto  # noqa: E402

PASTA = ".criterio"
SUFIXO_MARCA = ".defeituoso.json"
SUFIXO_LOCK = ".lock.json"
JANELA_DIAS = 30
DIA = 86400
LIMITE_JSON = 4 * 1024 * 1024
CHAVES_CONTEUDO = ("arquivos", "testes", "modulos")
ID_CARD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_SHA_GIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_IMPORT = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)\s+import|import\s+([A-Za-z_][\w.]*(?:\s*,\s*[A-Za-z_][\w.]*)*))", re.M)


class Recusa(Exception):
    """Recusa de entrada: `FALHA <codigo>: <detalhe>` e o código de saída `saida`."""

    def __init__(self, codigo: str, detalhe: str, saida: int = 3) -> None:
        super().__init__(codigo)
        self.codigo = codigo
        self.detalhe = detalhe
        self.saida = saida


class DadoInvalido(ValueError):
    """Um dado que devia estar íntegro não está (marca, lock, manifesto ou arquivo de T): sempre erro visível."""


def validar_card(card: object) -> str:
    if not isinstance(card, str) or not ID_CARD.fullmatch(card):
        raise Recusa("CARD-INVALIDO", "o id do card nao casa com [A-Za-z0-9][A-Za-z0-9_.-]*")
    return card


def _sha256(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


# ---------------------------------------------------------------- leitura de T
def resolver_commit(repo: str, rev: str) -> str:
    """O sha do commit `rev`, ou a recusa SEM-MANIFESTO (T que não resolve não tem manifesto)."""
    if not isinstance(rev, str) or not rev or rev.startswith("-") or "\0" in rev or "\n" in rev:
        raise Recusa("SEM-MANIFESTO", "o tests-commit nao resolve para um commit")
    feito = gitseguro.git(repo, "rev-parse", "--verify", "--quiet", rev + "^{commit}", check=False)
    oid = feito.stdout.decode("ascii", "replace").strip()
    if feito.returncode != 0 or not _SHA_GIT.fullmatch(oid):
        raise Recusa("SEM-MANIFESTO", "o tests-commit nao resolve para um commit")
    return oid


def ler_manifesto(repo: str, t_sha: str, card: str) -> Tuple[bytes, dict]:
    """Os bytes e o JSON de `.criterio/<card>.json` em T. Sem o arquivo: SEM-MANIFESTO. Manifesto torto: DadoInvalido."""
    validar_card(card)
    arvore = gitseguro.listar_arvore(repo, t_sha)
    entrada = arvore.get("%s/%s.json" % (PASTA, card))
    if entrada is None:
        raise Recusa("SEM-MANIFESTO", "o tests-commit nao tem o manifesto do card")
    if entrada[0] not in gitseguro.MODOS_REGULARES:
        raise DadoInvalido("o manifesto do card nao e um arquivo comum")
    bruto = gitseguro.ler_blobs(repo, [entrada[1]])[0]
    try:
        manifesto = json.loads(bruto.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise DadoInvalido("o manifesto do card nao e JSON valido") from None
    arquivos, testes = (manifesto.get("arquivos"), manifesto.get("testes_esperados")) if isinstance(manifesto, dict) else (None, None)
    if (not isinstance(arquivos, dict) or not all(isinstance(k, str) for k in arquivos)
            or not isinstance(testes, list) or not all(isinstance(t, str) for t in testes)
            or not isinstance(manifesto.get("criterios_sha256"), str) or manifesto.get("card") != card):
        raise DadoInvalido("o manifesto do card nao tem o formato esperado")
    return bruto, manifesto


def pacote_sha256(repo: str, t_sha: str, card: str) -> str:
    """O sha256 do pacote da revisão de plano: manifesto + conteúdo de cada arquivo congelado em T + o commit T."""
    bruto, manifesto = ler_manifesto(repo, t_sha, card)
    arvore = gitseguro.listar_arvore(repo, t_sha)
    caminhos = sorted(manifesto["arquivos"])
    for caminho in caminhos:
        if caminho not in arvore:
            raise DadoInvalido("arquivo congelado do manifesto nao existe em T")
        if arvore[caminho][0] not in gitseguro.MODOS_REGULARES:
            raise DadoInvalido("arquivo congelado do manifesto nao e um arquivo comum em T")
    blobs = gitseguro.ler_blobs(repo, [arvore[c][1] for c in caminhos])
    pacote = {
        "versao": 1, "tests_commit": t_sha, "manifesto_sha256": _sha256(bruto),
        "arquivos": {c: {"modo": arvore[c][0], "sha256": _sha256(d)} for c, d in zip(caminhos, blobs)},
    }
    return _sha256(json.dumps(pacote, sort_keys=True, separators=(",", ":")).encode("ascii"))


# ---------------------------------------------------------------- conteúdo do critério
def _importados_regex(texto: str) -> Set[str]:
    nomes: Set[str] = set()
    for m in _IMPORT.finditer(texto):
        for nome in (m.group(1) or m.group(2)).split(","):
            nomes.add(nome.strip())
    return nomes


def _importados(texto: str) -> Set[str]:
    """Os nomes que um arquivo de teste importa. Sintaxe que o `ast` deste Python não lê cai na leitura por regex."""
    try:
        arvore = ast.parse(texto)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return _importados_regex(texto)
    nomes: Set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            nomes.update(a.name for a in no.names)
        elif isinstance(no, ast.ImportFrom):
            base = no.module or ""
            if base:
                nomes.add(base)
            for a in no.names:
                if a.name != "*":
                    nomes.add(base + "." + a.name if base else a.name)
    return nomes


def conteudo_do_criterio(repo: str, t_sha: str, manifesto: dict) -> Dict[str, List[str]]:
    """O que o critério toca, por CONTEÚDO, lido de T: {arquivos, testes, modulos} (listas ordenadas).

    arquivos: os arquivos de teste congelados (`test_*.py`/`*_test.py`; config e conftest ficam fora, todo card os tem).
    testes: os nodeids esperados do manifesto. modulos: os arquivos do PRODUTO em T que esses testes importam (o nome do
    arquivo de teste e das funções se trocam de graça, o módulo testado não). Determinístico: só git e ast, sem modelo."""
    arvore = gitseguro.listar_arvore(repo, t_sha)
    arquivos = sorted(c for c in manifesto.get("arquivos", {}) if _manifesto.e_arquivo_de_teste(c))
    for caminho in arquivos:
        if caminho not in arvore or arvore[caminho][0] not in gitseguro.MODOS_REGULARES:
            raise DadoInvalido("arquivo de teste do manifesto nao existe como arquivo comum em T")
    nomes: Set[str] = set()
    for dados in gitseguro.ler_blobs(repo, [arvore[c][1] for c in arquivos]):
        nomes |= _importados(dados.decode("utf-8", "replace"))
    produto = [c for c, (modo, _o) in arvore.items()
               if modo in gitseguro.MODOS_REGULARES and c.endswith(".py")
               and not _manifesto.e_arquivo_de_teste(c) and not _manifesto.na_superficie(c)]
    modulos: Set[str] = set()
    for nome in nomes:
        rel = nome.replace(".", "/")
        if not rel or rel.startswith("/") or rel.endswith("/"):
            continue
        for caminho in produto:
            if (caminho in (rel + ".py", rel + "/__init__.py") or caminho.endswith("/" + rel + ".py")
                    or caminho.endswith("/" + rel + "/__init__.py")):
                modulos.add(caminho)
    testes = manifesto.get("testes_esperados", [])
    return {"arquivos": arquivos, "testes": sorted(testes), "modulos": sorted(modulos)}


# ---------------------------------------------------------------- o registro
def _ler_json(caminho: str) -> dict:
    """JSON de um arquivo comum do registro (nunca link), com limite de tamanho. Qualquer defeito: DadoInvalido."""
    try:
        if not stat.S_ISREG(os.lstat(caminho).st_mode):
            raise DadoInvalido("arquivo do registro nao e um arquivo comum")
        with open(caminho, "rb") as arq:
            bruto = arq.read(LIMITE_JSON + 1)
    except OSError:
        raise DadoInvalido("arquivo do registro ilegivel") from None
    if len(bruto) > LIMITE_JSON:
        raise DadoInvalido("arquivo do registro grande demais")
    try:
        dado = json.loads(bruto.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise DadoInvalido("arquivo do registro nao e JSON valido") from None
    if not isinstance(dado, dict):
        raise DadoInvalido("arquivo do registro nao e um objeto JSON")
    return dado


def _marcas(registro: str) -> Iterator[Tuple[str, str, dict]]:
    """(id, caminho, marca) de cada `<id>.defeituoso.json` do registro, em ordem. Registro que não existe: nada."""
    if not registro or not os.path.isdir(registro):
        return
    try:
        nomes = sorted(os.listdir(registro))
    except OSError:
        raise DadoInvalido("registro ilegivel") from None
    for nome in nomes:
        if not nome.endswith(SUFIXO_MARCA):
            continue
        cid = nome[:-len(SUFIXO_MARCA)]
        if not ID_CARD.fullmatch(cid):
            raise DadoInvalido("marca com nome de card invalido no registro")
        caminho = os.path.join(registro, nome)
        yield cid, caminho, _ler_json(caminho)


def _conteudo_valido(velho: object) -> Dict[str, List[str]]:
    if not isinstance(velho, dict):
        raise DadoInvalido("conteudo da marca nao e um objeto")
    saida: Dict[str, List[str]] = {}
    for chave in CHAVES_CONTEUDO:
        valor = velho.get(chave, [])
        if not isinstance(valor, list) or not all(isinstance(x, str) for x in valor):
            raise DadoInvalido("conteudo da marca com lista invalida")
        saida[chave] = valor
    return saida


def defeituosos_por_conteudo(registro: str, conteudo: Dict[str, List[str]], card: str = "") -> Dict[str, dict]:
    """Os CRITERIO_DEFEITUOSO do registro cujo conteúdo (arquivos, ids de teste, módulos) cruza com `conteudo`.

    Vale sem pai, sem origem e sem entrega em comum e sem janela de tempo (D7). O próprio `card` não conta. A marca sem
    `conteudo` usa o do lock do mesmo card; sem nenhum dos dois levanta DadoInvalido (nunca vira "nada achado")."""
    achados: Dict[str, dict] = {}
    for cid, _caminho, marca in _marcas(registro):
        if cid == card:
            continue
        velho = marca.get("conteudo")
        if velho is None:
            lock = os.path.join(registro, cid + SUFIXO_LOCK)
            velho = _ler_json(lock).get("conteudo") if os.path.lexists(lock) else None
            if velho is None:
                raise DadoInvalido("marca sem conteudo e sem lock do card")
        velho = _conteudo_valido(velho)
        cruzou = {k: sorted(set(conteudo.get(k, [])) & set(velho[k])) for k in CHAVES_CONTEUDO}
        if any(cruzou.values()):
            achados[cid] = {"cruzou": {k: v for k, v in cruzou.items() if v}, "motivo": str(marca.get("motivo", "")),
                            "criterios_texto": str(marca.get("criterios_texto", "")), "testes": velho["testes"]}
    return achados


def _numero(valor: object, nome: str) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise DadoInvalido("%s nao e um numero" % nome)
    return valor


def pacote_substituto(registro: str, agora: float, dias: int = JANELA_DIAS) -> List[str]:
    """Ids ordenados dos CRITERIO_DEFEITUOSO fechados em `dias` dias ou menos antes de `agora` (o limite entra).

    `agora` é um epoch recebido do chamador: função única do pacote, sem relógio próprio. Marca sem `fechado_em` numérico
    levanta DadoInvalido: um defeituoso de data desconhecida nunca some do pacote em silêncio."""
    agora = _numero(agora, "agora")
    janela = _numero(dias, "dias") * DIA
    return sorted(cid for cid, _c, marca in _marcas(registro)
                  if agora - _numero(marca.get("fechado_em"), "fechado_em") <= janela)
