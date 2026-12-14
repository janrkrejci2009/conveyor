"""Git seguro do verificador (plano "Critério v31", decisões D11 e D12). Só biblioteca padrão, Python >= 3.9.

Todo git do verificador roda por aqui. O que o autor de uma branch escreve no repositório não pode mudar o que o
verificador lê: `refs/replace` (desligado por `--no-replace-objects`), `.git/info/grafts` (o `--no-replace-objects` NÃO o
desliga: só `GIT_GRAFT_FILE=/dev/null` desliga), config do usuário e qualquer `GIT_*` herdado do processo que chama.

Git que falha levanta `GitFalhou`; nunca vira "saída vazia". As mensagens de erro levam só metadados (subcomando e
status), nunca a saída do git.

`copiar_arvore` copia a árvore de um commit pelos blobs (D11): `git ls-tree -r -z` + `git cat-file --batch`, escrevendo
cada blob como está (nunca `git archive` nem `checkout-index`, que aplicam `.gitattributes`: eol, ident, export-ignore).
"""
from __future__ import annotations

import os
import subprocess
from typing import Dict, Iterable, List, Optional, Tuple

PRAZO_GIT = 300
MODO_LINK = "120000"
MODO_SUBMODULO = "160000"
MODOS_REGULARES = ("100644", "100755")


class GitFalhou(RuntimeError):
    """O git falhou (status diferente de zero, não rodou ou estourou o prazo)."""


class ArvoreComLink(RuntimeError):
    """A árvore tem link simbólico (120000) ou submódulo (160000): a cópia limpa é recusada."""


class CaminhoRecusado(RuntimeError):
    """Caminho de blob com `..`, absoluto, vazio ou com componente `.git`: a cópia limpa é recusada."""


def _ambiente() -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_GRAFT_FILE": os.devnull,       # `--no-replace-objects` não desliga .git/info/grafts
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    })
    return env


def git(repo: str, *args: str, check: bool = True, stdin: Optional[bytes] = None) -> "subprocess.CompletedProcess[bytes]":
    """Roda `git -C repo <args>` e devolve o CompletedProcess (stdout e stderr em bytes).

    `check=True` (padrão): status diferente de zero levanta GitFalhou. Git que não roda ou estoura o prazo levanta
    GitFalhou também com `check=False`: resultado desconhecido nunca vira um CompletedProcess.
    """
    nome = str(args[0]) if args else ""
    cmd = ["git", "--no-replace-objects", "-c", "core.fsmonitor=false", "-C", str(repo), "--literal-pathspecs"] + [str(a) for a in args]
    try:
        feito = subprocess.run(cmd, input=stdin, capture_output=True, env=_ambiente(), timeout=PRAZO_GIT)
    except subprocess.TimeoutExpired:
        raise GitFalhou("git %s: prazo estourado" % nome) from None
    except (OSError, ValueError):
        raise GitFalhou("git %s: nao rodou" % nome) from None
    if check and feito.returncode != 0:
        raise GitFalhou("git %s: status %d" % (nome, feito.returncode))
    return feito


def _rev_valido(rev: str) -> str:
    if not isinstance(rev, str) or not rev or rev.startswith("-") or "\0" in rev or "\n" in rev:
        raise GitFalhou("revisao invalida")
    return rev


def listar_arvore(repo: str, rev: str) -> Dict[str, Tuple[str, str]]:
    """caminho -> (modo, oid do blob) de toda a árvore de `rev` (`git ls-tree -r -z --full-tree`)."""
    feito = git(repo, "ls-tree", "-r", "-z", "--full-tree", _rev_valido(rev))
    saida: Dict[str, Tuple[str, str]] = {}
    for registro in feito.stdout.decode("utf-8", "surrogateescape").split("\0"):
        if not registro:
            continue
        meta, tab, nome = registro.partition("\t")
        partes = meta.split(" ")
        if not tab or len(partes) != 3 or not nome:
            raise GitFalhou("git ls-tree: saida ilegivel")
        saida[nome] = (partes[0], partes[2])
    return saida


def ler_blobs(repo: str, oids: List[str]) -> List[bytes]:
    """O conteúdo de cada blob, na ordem pedida (`git cat-file --batch`). Blob ausente ou saída torta levanta GitFalhou."""
    if not oids:
        return []
    for oid in oids:
        if len(oid) not in (40, 64) or any(c not in "0123456789abcdef" for c in oid):
            raise GitFalhou("oid invalido")
    bruto = git(repo, "cat-file", "--batch", stdin=("\n".join(oids) + "\n").encode("ascii")).stdout
    saida: List[bytes] = []
    pos = 0
    for oid in oids:
        fim = bruto.find(b"\n", pos)
        if fim < 0:
            raise GitFalhou("git cat-file: saida truncada")
        cabecalho = bruto[pos:fim].split(b" ")
        if len(cabecalho) != 3 or cabecalho[0].decode("ascii", "replace") != oid or cabecalho[1] != b"blob":
            raise GitFalhou("git cat-file: objeto ausente ou nao e blob")
        try:
            tamanho = int(cabecalho[2])
        except ValueError:
            raise GitFalhou("git cat-file: tamanho ilegivel") from None
        ini = fim + 1
        if tamanho < 0 or ini + tamanho > len(bruto):
            raise GitFalhou("git cat-file: saida truncada")
        saida.append(bruto[ini:ini + tamanho])
        pos = ini + tamanho + 1          # o git acrescenta um LF depois do conteúdo
    if pos != len(bruto):
        raise GitFalhou("git cat-file: saida com sobra")
    return saida


def _componentes_seguros(caminho: str) -> List[str]:
    if not caminho or caminho.startswith("/") or "\0" in caminho or "\\" in caminho:
        raise CaminhoRecusado("caminho recusado")
    partes = caminho.split("/")
    for parte in partes:
        if parte in ("", ".", "..") or parte.lower().rstrip(". ") == ".git":
            raise CaminhoRecusado("caminho recusado")
    return partes


def copiar_arvore(repo: str, rev: str, destino: str) -> None:
    """Copia a árvore de `rev` para `destino` (pasta nova ou vazia) pelos blobs, sem filtros do git (D11).

    Recusa, antes de escrever qualquer coisa: link simbólico ou submódulo (ArvoreComLink), caminho absoluto, com `..`,
    vazio ou com componente `.git` (CaminhoRecusado). Escreve cada arquivo de forma exclusiva (O_EXCL, sem seguir link);
    modo 100755 vira executável, o resto 100644.
    """
    arvore = listar_arvore(repo, rev)
    for nome, (modo, _oid) in arvore.items():
        if modo in (MODO_LINK, MODO_SUBMODULO):
            raise ArvoreComLink("a arvore tem link simbolico ou submodulo")
        if modo not in MODOS_REGULARES:
            raise GitFalhou("git ls-tree: modo inesperado")
        _componentes_seguros(nome)
    nomes = sorted(arvore)
    blobs = ler_blobs(repo, [arvore[n][1] for n in nomes])
    raiz = os.path.abspath(destino)
    try:
        if os.path.lexists(raiz):
            if os.path.islink(raiz) or not os.path.isdir(raiz) or os.listdir(raiz):
                raise FileExistsError
        else:
            os.makedirs(os.path.dirname(raiz), exist_ok=True)
            os.mkdir(raiz, 0o700)
        for nome, dados in zip(nomes, blobs):
            partes = _componentes_seguros(nome)
            pasta = raiz
            for parte in partes[:-1]:
                pasta = os.path.join(pasta, parte)
                if os.path.islink(pasta):
                    raise CaminhoRecusado("caminho recusado")
                if not os.path.isdir(pasta):
                    os.mkdir(pasta, 0o755)
            arquivo = os.path.join(pasta, partes[-1])
            fd = os.open(arquivo, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as arq:
                arq.write(dados)
            os.chmod(arquivo, 0o755 if arvore[nome][0] == "100755" else 0o644)
    except OSError:
        raise GitFalhou("copia da arvore falhou") from None
