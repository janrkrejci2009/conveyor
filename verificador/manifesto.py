"""Subcomando `gerar-manifesto` (plano "Critério v31", decisão D3). Só biblioteca padrão, Python >= 3.9.

  verificar_criterios.py gerar-manifesto --repo R --card ID --corpo-do-card F --base origin/main
                         [--pythonpath P] [--requisitos F] [--venv-cache D]

Lê o HEAD do repositório pelos objetos do git (`git ls-tree`, `git cat-file`), nunca pela árvore de trabalho, e grava
`.criterio/<card>.json` na árvore de trabalho, para o commit seguinte. Recusa árvore suja (o próprio manifesto de uma
execução anterior não conta). O manifesto leva só o CONGELADO: os arquivos que HEAD adiciona ou altera contra o
merge-base de HEAD com `--base`, que sejam da superfície do pytest, `test_*.py`/`*_test.py` (em qualquer pasta) ou
`tests/**`. Stub de produto fica fora. Cada arquivo leva o modo do git e o sha256 do blob.

`testes_esperados`: os nodeids que `pytest --collect-only` coleta, numa cópia limpa do HEAD, no ambiente fixado de
`ambiente_pytest.py`, só dos arquivos congelados. Esquema: versao, card, arquivos {caminho: {modo, sha256}},
testes_esperados, comando, env, criterios_sha256, criterios_formato, criterios_texto, n_criterios. O JSON é estável
(chaves ordenadas, indent 1) e a gravação é atômica: uma recusa não deixa `.criterio/<card>.json` novo nem temporário.

Recusas (`FALHA <CODIGO>: <detalhe>`, saída 3): CARD-INVALIDO, CRITERIO-ILEGIVEL, SEM-CRITERIOS, BASE-INEXISTENTE,
ARVORE-SUJA, ARVORE-COM-LINK, AMBIENTE-DO-PYTEST, COLETA-COM-ERRO, SEM-TESTES. Erro de uso ou de git sai 3 com `ERRO: ...`.
Os detalhes levam só metadados (contagens, códigos fixos), nunca texto do projeto.

Este módulo também é a fonte da superfície: `SUPERFICIE_PADRAO`, `na_superficie`, `e_arquivo_de_teste`, `congelavel`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from typing import Dict, List, NoReturn, Optional, Set, Tuple

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import acceptance  # noqa: E402
import ambiente_pytest as ambiente  # noqa: E402
import gitseguro  # noqa: E402

VERSAO = 1
PASTA = ".criterio"
COMANDO_PADRAO = ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly"]
PRAZO_COLETA = 300
_CARD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")

# Padrões em glob (`**/` = qualquer pasta, `*` = sem barra). A comparação ignora maiúscula e minúscula (o disco do Mac
# também ignora: `PYTEST.INI` e `pyteſt.ini` abrem o `pytest.ini`). A config do pytest vale em qualquer pasta, porque o
# pytest usa a da subpasta quando recebe nodeids; só `.criterio/**` e `.github/**` valem na raiz.
SUPERFICIE_PADRAO = [
    "conftest.py", "**/conftest.py", "pytest.ini", "**/pytest.ini", ".pytest.ini", "**/.pytest.ini", "tox.ini",
    "**/tox.ini", "setup.cfg", "**/setup.cfg", "pyproject.toml", "**/pyproject.toml", ".coveragerc", "**/.coveragerc",
    "sitecustomize.py", "**/sitecustomize.py", "usercustomize.py", "**/usercustomize.py", "**/*.pth",
    "**/*.dist-info/**", "**/*.egg-info/**", "**/*.egg-link", "**/entry_points.txt", ".criterio/**", ".github/**",
]
PADROES_DE_TESTE = ["**/test_*.py", "**/*_test.py"]
PADROES_TESTS = ["tests/**"]


def _dobrar(texto: str) -> str:
    """Forma de comparação: NFD e casefold (o `ſ` vira `s`, o `K` do Kelvin vira `k`)."""
    return unicodedata.normalize("NFD", texto).casefold()


def _glob(padrao: str) -> "re.Pattern[str]":
    padrao = _dobrar(padrao)
    saida, i = "", 0
    while i < len(padrao):
        if padrao.startswith("**/", i):
            saida += "(?:.*/)?"
            i += 3
        elif padrao.startswith("**", i):
            saida += ".*"
            i += 2
        elif padrao[i] == "*":
            saida += "[^/]*"
            i += 1
        else:
            saida += re.escape(padrao[i])
            i += 1
    return re.compile(saida + r"\Z", re.DOTALL)       # DOTALL: nome com quebra de linha não escapa da regra


_SUPERFICIE = [_glob(p) for p in SUPERFICIE_PADRAO]
_TESTES = [_glob(p) for p in PADROES_DE_TESTE]
_TESTS = [_glob(p) for p in PADROES_TESTS]


def na_superficie(caminho: str) -> bool:
    """O caminho está na SUPERFICIE_PADRAO (config do pytest, conftest, sitecustomize, .pth, dist-info, .github...)."""
    caminho = _dobrar(caminho)
    return any(r.match(caminho) for r in _SUPERFICIE)


def e_arquivo_de_teste(caminho: str) -> bool:
    """`test_*.py` ou `*_test.py` em qualquer pasta."""
    caminho = _dobrar(caminho)
    return any(r.match(caminho) for r in _TESTES)


def congelavel(caminho: str) -> bool:
    """Pode entrar no manifesto: superfície, arquivo de teste ou qualquer coisa em `tests/`."""
    return na_superficie(caminho) or e_arquivo_de_teste(caminho) or any(r.match(_dobrar(caminho)) for r in _TESTS)


# ---------------------------------------------------------------- recusa e erro
class Recusa(Exception):
    def __init__(self, codigo: str, detalhe: str) -> None:
        super().__init__(codigo)
        self.codigo = codigo
        self.detalhe = detalhe


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:        # uso errado sai 3, como o resto do CLI (o argparse usaria 2)
        sys.stderr.write("ERRO: argumento invalido (%s)\n" % message.split(":")[0])
        raise SystemExit(3)


def _sha256(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


# ---------------------------------------------------------------- git
def _texto(dados: bytes) -> str:
    return dados.decode("utf-8", "surrogateescape")


def _resolver(repo: str, rev: str) -> str:
    """O sha do commit de `rev`, ou BASE-INEXISTENTE."""
    if not rev or rev.startswith("-") or "\0" in rev or "\n" in rev:
        raise Recusa("BASE-INEXISTENTE", "a base nao e uma referencia valida")
    feito = gitseguro.git(repo, "rev-parse", "--verify", "--quiet", rev + "^{commit}", check=False)
    oid = _texto(feito.stdout).strip()
    if feito.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
        raise Recusa("BASE-INEXISTENTE", "a base nao resolve para um commit")
    return oid


def _sujeira(repo: str, ignorar: str) -> int:
    """Quantas entradas do `git status` há fora de `ignorar` (o manifesto de uma execução anterior)."""
    feito = gitseguro.git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignore-submodules=none")
    campos = _texto(feito.stdout).split("\0")
    total, i = 0, 0
    while i < len(campos):
        campo = campos[i]
        i += 1
        if not campo:
            continue
        if len(campo) < 4 or campo[2] != " ":
            raise gitseguro.GitFalhou("git status: saida ilegivel")
        if campo[0] in "RC" or campo[1] in "RC":
            i += 1                                  # renomeação: o campo seguinte é o caminho de origem
        if campo[3:] != ignorar:
            total += 1
    return total


def _alterados(repo: str, base: str, head: str) -> Dict[str, str]:
    """caminho -> status (A, M, T, D...) de `git diff --name-status -z --no-renames <merge-base> <head>`."""
    feito = gitseguro.git(repo, "merge-base", base, head, check=False)
    mb = _texto(feito.stdout).strip()
    if feito.returncode != 0 or not mb:
        raise Recusa("BASE-INEXISTENTE", "sem merge-base entre a base e o HEAD")
    diff = gitseguro.git(repo, "diff", "--name-status", "-z", "--no-renames", mb, head)
    campos = _texto(diff.stdout).split("\0")
    if campos and campos[-1] == "":
        campos.pop()
    if len(campos) % 2:
        raise gitseguro.GitFalhou("git diff: saida ilegivel")
    return {campos[i + 1]: campos[i] for i in range(0, len(campos), 2)}


# ---------------------------------------------------------------- ambiente e coleta
def _venv(lista: str, cache: str, tmp: str) -> str:
    """Python de um venv da lista fixada. Com `cache`, o venv é reaproveitado (só desenvolvimento; a conferência roda sempre)."""
    if cache:
        with open(lista, "rb") as arq:
            chave = _sha256(arq.read() + sys.version.encode("ascii", "replace"))[:16]
        cache = os.path.abspath(cache)
        destino = os.path.join(cache, "v-" + chave)
        py, marca = os.path.join(destino, "bin", "python"), destino + ".ok"
        if os.path.isfile(marca) and os.path.isfile(py):
            return py
        if not os.path.lexists(destino):
            os.makedirs(cache, mode=0o700, exist_ok=True)
            py = ambiente.criar_venv(lista, destino)
            with open(marca, "w", encoding="utf-8") as arq:
                arq.write("ok\n")
            return py
        # destino sem marca: outra execução o monta agora (ou ele ficou pela metade): este usa um venv só seu
    return ambiente.criar_venv(lista, os.path.join(tmp, "venv"))


def _coletar(work: str, py: str, cfg: dict, env: Dict[str, str]) -> List[str]:
    """Os nodeids de `pytest --collect-only` em `work`. Levanta Recusa SEM-TESTES ou COLETA-COM-ERRO."""
    cmd = ambiente.comando_pytest(py, cfg, COMANDO_PADRAO) + ["--collect-only"]
    try:
        feito = subprocess.run(cmd, cwd=work, env=env, capture_output=True, timeout=PRAZO_COLETA)
    except subprocess.TimeoutExpired:
        raise Recusa("COLETA-COM-ERRO", "a coleta estourou o prazo") from None
    except (OSError, ValueError):
        raise Recusa("COLETA-COM-ERRO", "a coleta nao rodou") from None
    if feito.returncode == 5:
        raise Recusa("SEM-TESTES", "o pytest nao coletou nenhum teste")
    if feito.returncode != 0:
        raise Recusa("COLETA-COM-ERRO", "o pytest saiu com status %d na coleta" % feito.returncode)
    saida = feito.stdout.decode("utf-8", "replace").splitlines()
    ids: List[str] = []
    for linha in saida:
        if not linha.strip():
            break                                    # a lista de ids acaba na primeira linha em branco
        ids.append(linha)
    resumo = [m for m in (re.match(r"^(\d+) tests? collected", x) for x in saida) if m]
    # a contagem do resumo do pytest tem de bater com os ids lidos: nunca aceita uma coleta que não confere
    if not resumo or int(resumo[-1].group(1)) != len(ids) or any("::" not in x for x in ids):
        raise Recusa("COLETA-COM-ERRO", "a saida da coleta nao confere com a contagem do pytest")
    return ids


def _testes_esperados(repo: str, head: str, congelados: Set[str], requisitos: str, cache: str, env_extra: Dict[str, str]) -> List[str]:
    try:
        cfg, lista = ambiente.carregar_config(requisitos or None)
    except RuntimeError:
        raise Recusa("AMBIENTE-DO-PYTEST", "AMBIENTE-NAO-CRIOU") from None
    tmp = tempfile.mkdtemp(prefix="criterio-manifesto-")
    try:
        os.chmod(tmp, 0o700)
        work, home = os.path.join(tmp, "work"), os.path.join(tmp, "home")
        gitseguro.copiar_arvore(repo, head, work)
        os.mkdir(home, 0o700)
        try:
            py = _venv(lista, cache, tmp)
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as erro:
            texto = str(erro) if isinstance(erro, RuntimeError) and str(erro).startswith("AMBIENTE-NAO-CRIOU (etapa: ") else "AMBIENTE-NAO-CRIOU"
            raise Recusa("AMBIENTE-DO-PYTEST", texto) from None
        env = ambiente.env_pytest(home, env_extra, py)
        achados = ambiente.conferir(py, lista, cfg, work, env)
        if achados:
            raise Recusa("AMBIENTE-DO-PYTEST", ", ".join(achados))
        ids = _coletar(work, py, cfg, env)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    esperados = sorted({i for i in ids if i.split("::", 1)[0] in congelados})
    if not esperados:
        raise Recusa("SEM-TESTES", "nenhum teste coletado esta nos arquivos congelados")
    return esperados


# ---------------------------------------------------------------- gravação
def _gravar(repo: str, card: str, texto: str) -> str:
    """Grava `.criterio/<card>.json` de forma atômica (temporário na mesma pasta, fsync, rename)."""
    pasta = os.path.join(repo, PASTA)
    if os.path.islink(pasta) or (os.path.lexists(pasta) and not os.path.isdir(pasta)):
        raise Recusa("ARVORE-SUJA", PASTA + " nao e uma pasta comum")
    os.makedirs(pasta, exist_ok=True)
    destino = os.path.join(pasta, card + ".json")
    fd, temp = tempfile.mkstemp(prefix="." + card + ".", suffix=".tmp", dir=pasta)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arq:
            arq.write(texto)
            arq.flush()
            os.fsync(arq.fileno())
        os.chmod(temp, 0o644)
        os.replace(temp, destino)
    except BaseException:
        if os.path.lexists(temp):
            os.unlink(temp)
        raise
    return destino


# ---------------------------------------------------------------- o subcomando
def gerar(repo: str, card: str, corpo_do_card: str, base: str, pythonpath: str = "", requisitos: str = "", venv_cache: str = "") -> Tuple[dict, str]:
    """Devolve (manifesto, caminho gravado). Levanta Recusa; erro de git, de arquivo ou de uso sobe como está."""
    if not isinstance(card, str) or not _CARD.fullmatch(card):
        raise Recusa("CARD-INVALIDO", "o id do card nao casa com [A-Za-z0-9][A-Za-z0-9_.-]*")
    try:
        with open(corpo_do_card, encoding="utf-8") as arq:
            corpo = arq.read()
        texto = acceptance.secao_acceptance(corpo)
    except UnicodeDecodeError:
        raise Recusa("CRITERIO-ILEGIVEL", "o corpo do card nao e texto UTF-8") from None
    except acceptance.CriterioIlegivel:
        raise Recusa("CRITERIO-ILEGIVEL", "o corpo do card tem criterio ambiguo (mais de um cabecalho ACCEPTANCE)") from None
    itens = acceptance.itens_da_secao(texto)
    if not itens:
        raise Recusa("SEM-CRITERIOS", "o corpo do card nao tem itens sob ACCEPTANCE")
    repo = os.path.abspath(repo)
    raiz = _texto(gitseguro.git(repo, "rev-parse", "--show-toplevel").stdout).strip()
    if os.path.realpath(raiz) != os.path.realpath(repo):
        raise gitseguro.GitFalhou("--repo nao e a raiz do repositorio")
    head = _resolver(repo, "HEAD")
    base_oid = _resolver(repo, base)
    proprio = PASTA + "/" + card + ".json"
    if _sujeira(repo, proprio):
        raise Recusa("ARVORE-SUJA", "a arvore de trabalho tem alteracoes nao commitadas")
    alterados = _alterados(repo, base_oid, head)
    arvore = gitseguro.listar_arvore(repo, head)
    congelados = sorted(c for c, st in alterados.items() if st in ("A", "M", "T") and c != proprio and congelavel(c) and c in arvore)
    env_extra = {"PYTHONPATH": pythonpath} if pythonpath else {}
    try:
        esperados = _testes_esperados(repo, head, set(congelados), requisitos, venv_cache or os.environ.get("CRITERIO_VENV_CACHE", ""), env_extra)
    except gitseguro.ArvoreComLink:
        raise Recusa("ARVORE-COM-LINK", "a arvore do HEAD tem link simbolico ou submodulo") from None
    conteudos = gitseguro.ler_blobs(repo, [arvore[c][1] for c in congelados])
    arquivos = {c: {"modo": arvore[c][0], "sha256": _sha256(dados)} for c, dados in zip(congelados, conteudos)}
    manifesto = {
        "versao": VERSAO, "card": card, "arquivos": arquivos, "testes_esperados": esperados, "comando": COMANDO_PADRAO,
        "env": env_extra, "criterios_sha256": acceptance.hash_secao(texto), "criterios_formato": acceptance.FORMATO_CRITERIOS,
        "criterios_texto": texto, "n_criterios": len(itens),
    }
    return manifesto, _gravar(repo, card, json.dumps(manifesto, indent=1, sort_keys=True) + "\n")


def main(argv: Optional[List[str]] = None) -> int:
    p = _Parser(prog="verificar_criterios.py gerar-manifesto", description="Gera .criterio/<card>.json na arvore de trabalho.")
    p.add_argument("--repo", required=True)
    p.add_argument("--card", required=True)
    p.add_argument("--corpo-do-card", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--pythonpath", default="")
    p.add_argument("--requisitos", default="", help="lista fixada (com hashes) do venv do pytest; padrao: ao lado do verificador")
    p.add_argument("--venv-cache", default="", help="pasta onde reaproveitar o venv (so desenvolvimento; a conferencia roda sempre)")
    a = p.parse_args(argv)
    try:
        manifesto, _ = gerar(a.repo, a.card, a.corpo_do_card, a.base, a.pythonpath, a.requisitos, a.venv_cache)
    except Recusa as r:
        print("FALHA %s: %s" % (r.codigo, r.detalhe))
        return 3
    except gitseguro.GitFalhou as erro:
        print("ERRO: " + str(erro))
        return 3
    except OSError as erro:
        print("ERRO: arquivo ou pasta inacessivel (%s)" % type(erro).__name__)
        return 3
    print("manifesto gravado em %s/%s.json: %d arquivos, %d testes, %d criterios" % (
        PASTA, manifesto["card"], len(manifesto["arquivos"]), len(manifesto["testes_esperados"]), manifesto["n_criterios"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
