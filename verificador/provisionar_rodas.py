#!/usr/bin/env python3
"""Provisiona as rodas OFFLINE do pytest fixado. Só biblioteca padrão, Python >= 3.9.

`ambiente_pytest.criar_venv` instala sempre offline, a partir da pasta local `rodas/` ao lado deste módulo. Este comando
baixa UMA vez as rodas de `requisitos-pytest.txt` (pip, com `--require-hashes`) para essa pasta, que fica fora do git:

    python3 verificador/provisionar_rodas.py [--destino <pasta>] [--requisitos <lista>]

Nada chega ao destino sem passar na conferência: a pasta baixada é uma pasta temporária NOVA, irmã do destino; só depois de
TODA roda passar (só arquivos .whl comuns; nome e versão na lista; sha256 entre os hashes daquele requisito; cada requisito
sem marcador presente) ela vira o destino. Um destino já válido não baixa nada; um destino com outro conteúdo só é
substituído depois da conferência. Falha: RuntimeError("RODAS-NAO-PROVISIONADAS (etapa: lista|download|hash|gravar)"), com
texto fixo (sem caminho, hash nem saída do pip), destino como estava e nenhuma pasta temporária sobrando.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from typing import Callable, Dict, List, Optional, Set, Tuple

AQUI = os.path.dirname(os.path.realpath(__file__))
RODAS_PADRAO = os.path.join(AQUI, "rodas")

CODIGO = "RODAS-NAO-PROVISIONADAS"
PRAZO_PIP = 900
PATH_FIXO = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
# Rede de saída por proxy ou certificado próprio: só estas chaves passam adiante (os hashes protegem o conteúdo).
_REDE = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE")

Baixar = Callable[[str, str], object]


def _falha(etapa: str) -> RuntimeError:
    return RuntimeError(CODIGO + " (etapa: " + etapa + ")")


def _ambiente():
    """O módulo irmão `ambiente_pytest`, carregado pelo caminho do arquivo (sem mexer no sys.path)."""
    spec = importlib.util.spec_from_file_location("ambiente_pytest_irmao", os.path.join(AQUI, "ambiente_pytest.py"))
    if spec is None or spec.loader is None:
        raise _falha("lista")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _norma(nome: str) -> str:
    return re.sub(r"[-_.]+", "-", nome.lower())


# nome normalizado + versão -> (hashes aceitos, tem marcador)
Lista = Dict[Tuple[str, str], Tuple[Set[str], bool]]


def _ler_lista(requisitos: Optional[str]) -> Tuple[str, Lista]:
    """(caminho real da lista, requisitos com seus hashes). Qualquer problema: etapa lista."""
    try:
        amb = _ambiente()
        if requisitos is None:
            requisitos = amb.carregar_config()[1]
        os.stat(requisitos)
        requisitos = os.path.realpath(requisitos)
        itens = amb._itens_da_lista(requisitos)          # mesma validação estrita do criar_venv
        with open(requisitos, encoding="utf-8") as arq:
            texto = arq.read()
    except (OSError, ValueError, UnicodeDecodeError, RuntimeError, AttributeError, SyntaxError, ImportError):
        raise _falha("lista") from None
    linhas = [x.strip() for x in re.sub(r"\\[ \t]*\r?\n", " ", texto).splitlines()]
    linhas = [x for x in linhas if x and not x.startswith("#")]
    if len(linhas) != len(itens):
        raise _falha("lista")
    lista: Lista = {}
    for (nome, versao, marcador), linha in zip(itens, linhas):
        hashes = set(re.findall(r"--hash=sha256:([0-9a-f]{64})", linha))
        if not hashes or (nome, versao) in lista:
            raise _falha("lista")
        lista[(nome, versao)] = (hashes, bool(marcador))
    return requisitos, lista


def _sha256(caminho: str) -> str:
    resumo = hashlib.sha256()
    with open(caminho, "rb") as arq:
        for bloco in iter(lambda: arq.read(1 << 20), b""):
            resumo.update(bloco)
    return resumo.hexdigest()


def _conferir(pasta: str, lista: Lista) -> List[str]:
    """Nomes ordenados das rodas de `pasta` se TODAS passam; senão levanta a etapa que falhou (download | hash)."""
    try:
        nomes = sorted(os.listdir(pasta))
    except OSError:
        raise _falha("download") from None
    if not nomes:
        raise _falha("download")
    vistas: Set[Tuple[str, str]] = set()
    for nome in nomes:
        caminho = os.path.join(pasta, nome)
        partes = nome[:-4].split("-") if nome.endswith(".whl") else []
        if len(partes) < 5 or os.path.islink(caminho) or not os.path.isfile(caminho):
            raise _falha("hash")
        chave = (_norma(partes[0]), partes[1])
        if chave not in lista or chave in vistas:
            raise _falha("hash")
        vistas.add(chave)
        try:
            if _sha256(caminho) not in lista[chave][0]:
                raise _falha("hash")
        except OSError:
            raise _falha("hash") from None
    if any(chave not in vistas for chave, (_h, marcador) in lista.items() if not marcador):
        raise _falha("download")
    return nomes


def baixar_com_pip(requisitos: str, pasta: str) -> None:
    """`pip download` das rodas da lista (hash obrigatório), só do índice padrão, com ambiente mínimo e cwd fora do projeto."""
    try:
        requisitos = os.path.realpath(requisitos)
        pasta = os.path.realpath(pasta)
        casa = tempfile.mkdtemp(prefix="criterio-pip-")
    except (OSError, ValueError):
        raise _falha("download") from None
    try:
        env = {"PATH": PATH_FIXO, "HOME": casa, "TMPDIR": casa, "LC_ALL": "C.UTF-8", "PIP_CONFIG_FILE": os.devnull,
               "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}
        for chave in _REDE:
            for variante in (chave, chave.lower()):
                if os.environ.get(variante):
                    env[variante] = os.environ[variante]
        cmd = [sys.executable, "-I", "-m", "pip", "download", "--require-hashes", "--no-deps", "--only-binary", ":all:",
               "-r", requisitos, "-d", pasta]
        try:
            feito = subprocess.run(cmd, capture_output=True, env=env, cwd=casa, timeout=PRAZO_PIP)
        except (OSError, subprocess.SubprocessError):
            raise _falha("download") from None
        if feito.returncode != 0:
            raise _falha("download")
    finally:
        shutil.rmtree(casa, ignore_errors=True)


def _remover(caminho: str) -> None:
    if os.path.isdir(caminho) and not os.path.islink(caminho):
        shutil.rmtree(caminho, ignore_errors=True)


def provisionar(requisitos: Optional[str] = None, destino: Optional[str] = None, baixar: Optional[Baixar] = None) -> List[str]:
    """Grava no `destino` as rodas da lista, conferidas por hash, e devolve os nomes ordenados."""
    try:
        return _provisionar(requisitos, destino, baixar)
    except RuntimeError:
        raise
    except Exception:
        raise _falha("gravar") from None


def _provisionar(requisitos, destino, baixar) -> List[str]:
    requisitos, lista = _ler_lista(requisitos)
    if baixar is None:
        baixar = baixar_com_pip
    bruto = os.path.join(os.getcwd(), RODAS_PADRAO if destino is None else destino)
    while len(bruto) > 1 and bruto.endswith(os.sep):
        bruto = bruto[:-1]
    nome = os.path.basename(bruto)
    if nome in ("", ".", ".."):
        raise _falha("gravar")
    pai = os.path.realpath(os.path.dirname(bruto))
    destino = os.path.join(pai, nome)

    if os.path.lexists(destino) and (os.path.islink(destino) or not os.path.isdir(destino)):
        raise _falha("gravar")           # link ou arquivo no lugar: nunca é tocado
    if os.path.isdir(destino):
        try:
            return _conferir(destino, lista)     # já provisionado e válido: não baixa
        except RuntimeError:
            pass                                 # outro conteúdo: só muda depois de o download novo passar
    try:
        os.makedirs(pai, exist_ok=True)
        novo = tempfile.mkdtemp(prefix=".rodas-novas-", dir=pai)
    except OSError:
        raise _falha("gravar") from None
    velho = None
    try:
        try:
            baixar(requisitos, novo)
        except Exception:
            raise _falha("download") from None
        nomes = _conferir(novo, lista)
        if os.path.isdir(destino):
            velho = os.path.join(pai, ".rodas-velhas-" + secrets.token_hex(8))
            try:
                os.rename(destino, velho)
            except OSError:
                velho = None
                raise _falha("gravar") from None
        try:
            os.rename(novo, destino)
        except OSError:
            if velho is not None:
                try:
                    os.rename(velho, destino)      # devolve o destino como estava
                    velho = None
                except OSError:
                    pass
            raise _falha("gravar") from None
    finally:
        _remover(novo)
        if velho is not None:
            _remover(velho)
    return nomes


class _Argumentos(argparse.ArgumentParser):
    def error(self, message):            # nada do argumento do usuário vai para a saída
        raise ValueError("argumentos")


def main(argv: Optional[List[str]] = None, baixar: Optional[Baixar] = None) -> int:
    analisador = _Argumentos(prog="provisionar_rodas.py", add_help=False)
    analisador.add_argument("--destino")
    analisador.add_argument("--requisitos")
    try:
        args = analisador.parse_args(sys.argv[1:] if argv is None else argv)
        feitas = provisionar(args.requisitos, args.destino, baixar)
    except ValueError:
        print(CODIGO + " (etapa: lista)")
        return 1
    except RuntimeError as erro:
        print(str(erro))
        return 1
    print("RODAS-PROVISIONADAS " + str(len(feitas)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
