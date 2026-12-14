"""Subcomando `verificar` (plano "Critério v31", decisões D3, D4, D11 e D12). Só biblioteca padrão, Python >= 3.9.

  verificar_criterios.py verificar --repo R --head H --main origin/main --lock <registro>/<card>.lock.json
                         [--corpo-do-card F] [--sem-rodar] [--requisitos F] [--venv-cache D]

Confere o head de uma entrega contra o lock do card (lido do registro, fora da branch) e roda os testes congelados
numa cópia limpa da árvore do head. Todo git passa por `gitseguro` (sem refs/replace, sem grafts, sem GIT_* herdado);
git que falha nunca vira "nada difere".

Saída: uma linha `FALHA <CODIGO>: <detalhe>` por problema, ou uma única linha `OK ...`. Exit: 0 ok; 1 integridade do
critério violada; 2 os testes rodaram e falharam (o produto, não o critério); 3 uso ou diagnóstico (nada aprovado).
Os detalhes levam só metadados; caminho e nodeid saem entre aspas, com escape (nunca uma quebra de linha do projeto).

O que é conferido:
  1. o lock (LOCK-ILEGIVEL), o head (HEAD-INEXISTENTE), a base: --main que não resolve, clone raso ou sem merge-base
     com o head = BASE-INEXISTENTE, e a verificação para ali;
  2. T (tests_commit do lock) existe e é ancestral do head (T-REESCRITO);
  3. `.criterio/<card>.json` em T e no head tem o sha256 do lock (MANIFESTO-ALTERADO); vale o que confere com o lock;
  4. cada arquivo congelado do manifesto no head: presente (TESTE-APAGADO), modo regular igual (TESTE-MODO-ALTERADO),
     mesmo sha256 (TESTE-ALTERADO);
  5. árvore do head com link simbólico ou submódulo = ARVORE-COM-LINK (nada roda);
  6. superfície (D3), por `git diff --name-status -z --no-renames <merge-base> <head>`: arquivo da superfície fora do
     manifesto adicionado = ARQUIVO-NOVO-NA-SUPERFICIE; alterado, apagado ou virado link = SUPERFICIE-ALTERADA; arquivo
     NOVO em tests/ que não é test_*.py/*_test.py = ARQUIVO-NOVO-NA-SUPERFICIE;
  7. com --corpo-do-card: a seção ACCEPTANCE tem o hash do lock (CRITERIO-ALTERADO; ambígua = CRITERIO-ILEGIVEL) e o
     campo TESTS nomeia o T do lock (TESTS-REAPONTADO);
  8. sem --sem-rodar: cópia pelos blobs (D11), venv da lista fixada, `ambiente_pytest.conferir` (AMBIENTE-*), pytest só
     dos arquivos dos testes esperados. Cada esperado tem de passar: falhou = TESTE-FALHOU; pulado = TESTE-PULADO; fora
     do relatório = TESTE-NAO-RODOU. O junit é cruzado com a única linha-resumo do pytest (a última linha do stdout) e
     com o status de saída: resumo ausente, repetido ou ilegível, contagem que não bate ou status diferente de zero sem
     falha no relatório = RELATORIO-FORJADO. OK só com status 0.
`--sem-rodar` ou a falta de `--corpo-do-card` deixam a verificação parcial: DIAGNOSTICO-PARCIAL, nunca OK.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Dict, List, NoReturn, Optional, Set, Tuple

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import acceptance  # noqa: E402
import ambiente_pytest as ambiente  # noqa: E402
import gitseguro  # noqa: E402
import manifesto as mf  # noqa: E402

PRAZO_TESTES = 900
LIMITE_LOCK = 1 << 20
LIMITE_JUNIT = 64 << 20
_HEX = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_PREFIXO_T = re.compile(r"[0-9a-f]{7,64}")
_CARD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_REGULARES = gitseguro.MODOS_REGULARES
_LINKS = (gitseguro.MODO_LINK, gitseguro.MODO_SUBMODULO)

# exit de cada código; o que não está aqui é integridade (1)
_RESULTADO = {"TESTE-FALHOU"}
_DIAGNOSTICO = {"DIAGNOSTICO-PARCIAL", "BASE-INEXISTENTE", "LOCK-ILEGIVEL", "HEAD-INEXISTENTE", "AMBIENTE-NAO-CRIOU"}

# opções que o comando do manifesto não pode trazer: o verificador as põe no fim e elas têm de valer
_OPCOES_RESERVADAS = ("--junitxml", "--junit-xml", "--junitprefix", "--rootdir", "--resultlog", "--override-ini", "-o")

# linha-resumo do pytest: candidata é toda linha com uma contagem de resultado; a de verdade é lida por inteiro
_CANDIDATA = re.compile(r"\b\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed)\b|\bno tests ran\b")
_RESUMO = re.compile(r"(?:=+ )?(.+?) in \d+(?:\.\d+)?s(?: \(\d+:\d\d:\d\d\))?(?: =+)?")
_INTERROMPIDO = re.compile(r"!+ Interrupted: \d+ errors? during collection !+")
_PARTE = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|rerun)")


class Fatal(Exception):
    """Para a verificação: o resto não pode ser julgado (base ausente, manifesto sem prova, git que falhou)."""

    def __init__(self, codigo: str, detalhe: str) -> None:
        super().__init__(codigo)
        self.codigo = codigo
        self.detalhe = detalhe


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:        # uso errado sai 3, como o resto do CLI (o argparse usaria 2)
        sys.stderr.write("ERRO: argumento invalido (%s)\n" % message.split(":")[0])
        raise SystemExit(3)


class Achados:
    def __init__(self) -> None:
        self.linhas: List[Tuple[str, str]] = []

    def add(self, codigo: str, detalhe: str) -> None:
        if (codigo, detalhe) not in self.linhas:
            self.linhas.append((codigo, detalhe))

    def codigos(self) -> Set[str]:
        return {c for c, _ in self.linhas}

    def saida(self) -> int:
        codigos = self.codigos()
        if any(c not in _RESULTADO and c not in _DIAGNOSTICO for c in codigos):
            return 1
        if codigos & _RESULTADO:
            return 2
        return 3


def _mostrar(texto: str) -> str:
    """Texto do projeto numa linha só: entre aspas, com escape, cortado (nunca uma quebra de linha nem um `OK`)."""
    if len(texto) > 160:
        texto = texto[:160] + "..."
    return json.dumps(texto, ensure_ascii=True)


def _sha256(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


def _texto(dados: bytes) -> str:
    return dados.decode("utf-8", "surrogateescape")


# ---------------------------------------------------------------- lock e git
def _ler_lock(caminho: str) -> dict:
    try:
        with open(caminho, "rb") as arq:
            bruto = arq.read(LIMITE_LOCK + 1)
        if len(bruto) > LIMITE_LOCK:
            raise ValueError("grande demais")
        lock = json.loads(bruto.decode("utf-8"))
    except (OSError, ValueError):
        raise Fatal("LOCK-ILEGIVEL", "o lock nao existe ou nao e JSON") from None
    if not isinstance(lock, dict):
        raise Fatal("LOCK-ILEGIVEL", "o lock nao e um objeto JSON")
    card, t = lock.get("card"), lock.get("tests_commit")
    if not isinstance(card, str) or not _CARD.fullmatch(card):
        raise Fatal("LOCK-ILEGIVEL", "o lock nao tem um card valido")
    if not isinstance(t, str) or not _HEX.fullmatch(t):
        raise Fatal("LOCK-ILEGIVEL", "o lock nao tem um tests_commit valido")
    for chave in ("manifesto_sha256", "criterios_sha256"):
        if not isinstance(lock.get(chave), str) or not _SHA256.fullmatch(lock[chave]):
            raise Fatal("LOCK-ILEGIVEL", "o lock nao tem %s valido" % chave)
    if lock.get("criterios_formato") != acceptance.FORMATO_CRITERIOS:
        raise Fatal("LOCK-ILEGIVEL", "o lock nao tem criterios_formato %s" % acceptance.FORMATO_CRITERIOS)
    return lock


def _resolver(repo: str, rev: str) -> Optional[str]:
    """O sha do commit de `rev`, ou None quando não resolve. Git que não roda levanta GitFalhou."""
    if not isinstance(rev, str) or not rev or rev.startswith("-") or "\0" in rev or "\n" in rev:
        return None
    feito = gitseguro.git(repo, "rev-parse", "--verify", "--quiet", rev + "^{commit}", check=False)
    oid = _texto(feito.stdout).strip()
    if feito.returncode != 0 or not _HEX.fullmatch(oid):
        return None
    return oid


def _raso(repo: str) -> bool:
    feito = gitseguro.git(repo, "rev-parse", "--is-shallow-repository")
    resposta = _texto(feito.stdout).strip()
    if resposta not in ("true", "false"):
        raise gitseguro.GitFalhou("git rev-parse: resposta ilegivel")
    return resposta == "true"


def _e_ancestral(repo: str, antes: str, depois: str) -> bool:
    feito = gitseguro.git(repo, "merge-base", "--is-ancestor", antes, depois, check=False)
    if feito.returncode not in (0, 1):
        raise gitseguro.GitFalhou("git merge-base: status %d" % feito.returncode)
    return feito.returncode == 0


def _merge_base(repo: str, base: str, head: str) -> str:
    feito = gitseguro.git(repo, "merge-base", base, head, check=False)
    mb = _texto(feito.stdout).strip()
    if feito.returncode == 1 and not mb:
        raise Fatal("BASE-INEXISTENTE", "a base e o head nao tem merge-base")
    if feito.returncode != 0 or not _HEX.fullmatch(mb):
        raise gitseguro.GitFalhou("git merge-base: status %d" % feito.returncode)
    return mb


def _diferencas(repo: str, mb: str, head: str) -> List[Tuple[str, str]]:
    """(status, caminho) de `git diff --name-status -z --no-renames <mb> <head>`."""
    feito = gitseguro.git(repo, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "--no-renames", mb, head)
    campos = _texto(feito.stdout).split("\0")
    if campos and campos[-1] == "":
        campos.pop()
    if len(campos) % 2:
        raise gitseguro.GitFalhou("git diff: saida ilegivel")
    return [(campos[i], campos[i + 1]) for i in range(0, len(campos), 2)]


def _blob(repo: str, arvore: Dict[str, Tuple[str, str]], caminho: str) -> Optional[bytes]:
    if caminho not in arvore or arvore[caminho][0] not in _REGULARES:
        return None
    return gitseguro.ler_blobs(repo, [arvore[caminho][1]])[0]


# ---------------------------------------------------------------- manifesto
def _manifesto_valido(man: object, lock: dict) -> Optional[str]:
    """None se o manifesto tem o esquema esperado; senão o motivo (metadado)."""
    if not isinstance(man, dict):
        return "o manifesto nao e um objeto JSON"
    arquivos, esperados = man.get("arquivos"), man.get("testes_esperados")
    if not isinstance(arquivos, dict) or not arquivos:
        return "o manifesto nao lista arquivos congelados"
    for caminho, info in arquivos.items():
        if not isinstance(info, dict) or info.get("modo") not in _REGULARES or not isinstance(info.get("sha256"), str):
            return "o manifesto tem arquivo congelado sem modo ou sha256"
    if not isinstance(esperados, list) or not esperados or not all(isinstance(x, str) and "::" in x for x in esperados):
        return "o manifesto nao lista testes esperados"
    for nodeid in esperados:
        arquivo = nodeid.split("::", 1)[0]
        if arquivo not in arquivos or arquivo.startswith("-"):
            return "teste esperado fora dos arquivos congelados"
    comando, env = man.get("comando"), man.get("env")
    if not isinstance(comando, list) or not all(isinstance(x, str) for x in comando) or "pytest" not in comando:
        return "o manifesto nao tem um comando do pytest"
    if "--" in comando or any(x.startswith(_OPCOES_RESERVADAS) for x in comando):
        return "o comando do manifesto traz uma opcao reservada ao verificador"
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        return "o manifesto nao tem env valido"
    if man.get("card") != lock["card"]:
        return "o manifesto e de outro card"
    texto = man.get("criterios_texto")
    if man.get("criterios_sha256") != lock["criterios_sha256"] or not isinstance(texto, str) \
            or acceptance.hash_secao(texto) != lock["criterios_sha256"]:
        return "o criterio do manifesto nao confere com o do lock"
    return None


def _manifesto_do_lock(repo: str, lock: dict, t_existe: bool, arvore_head: Dict[str, Tuple[str, str]],
                       achados: Achados) -> dict:
    """O manifesto que tem o sha256 do lock (o de T primeiro). Nenhum confere: Fatal MANIFESTO-ALTERADO."""
    proprio = mf.PASTA + "/" + lock["card"] + ".json"
    lugares = []
    if t_existe:
        lugares.append(("no commit TESTS", gitseguro.listar_arvore(repo, lock["tests_commit"])))
    lugares.append(("no head", arvore_head))
    confiavel = None
    for rotulo, arvore in lugares:
        dados = _blob(repo, arvore, proprio)
        if dados is None:
            achados.add("MANIFESTO-ALTERADO", "o manifesto do card esta ausente ou nao e arquivo comum " + rotulo)
        elif _sha256(dados) != lock["manifesto_sha256"]:
            achados.add("MANIFESTO-ALTERADO", "o manifesto do card difere do lock " + rotulo)
        elif confiavel is None:
            confiavel = dados
    if confiavel is None:
        raise Fatal("MANIFESTO-ALTERADO", "nenhum manifesto confere com o lock; o resto nao e confiavel")
    try:
        man = json.loads(confiavel.decode("utf-8"))
    except ValueError:
        raise Fatal("MANIFESTO-ALTERADO", "o manifesto do lock nao e JSON") from None
    motivo = _manifesto_valido(man, lock)
    if motivo:
        raise Fatal("MANIFESTO-ALTERADO", motivo)
    return man


# ---------------------------------------------------------------- conferências estáticas
def _congelados(repo: str, man: dict, arvore: Dict[str, Tuple[str, str]], achados: Achados) -> None:
    caminhos = sorted(man["arquivos"])
    presentes = [c for c in caminhos if c in arvore and arvore[c][0] in _REGULARES]
    conteudos = dict(zip(presentes, gitseguro.ler_blobs(repo, [arvore[c][1] for c in presentes])))
    for caminho in caminhos:
        info = man["arquivos"][caminho]
        if caminho not in arvore:
            achados.add("TESTE-APAGADO", _mostrar(caminho))
        elif arvore[caminho][0] != info["modo"]:
            achados.add("TESTE-MODO-ALTERADO", "%s: modo %s, congelado %s" % (_mostrar(caminho), arvore[caminho][0], info["modo"]))
        elif _sha256(conteudos[caminho]) != info["sha256"]:
            achados.add("TESTE-ALTERADO", "%s: o conteudo difere do congelado" % _mostrar(caminho))


def _em_tests(caminho: str) -> bool:
    """Em tests/** (sem ser arquivo de teste nem da superfície), pelas regras do manifesto (casefold)."""
    return mf.congelavel(caminho) and not mf.na_superficie(caminho) and not mf.e_arquivo_de_teste(caminho)


def _superficie(diferencas: List[Tuple[str, str]], man: dict, card: str, achados: Achados) -> None:
    proprio = mf.PASTA + "/" + card + ".json"
    for status, caminho in diferencas:
        if caminho == proprio or caminho in man["arquivos"]:
            continue                                # conferidos pelo hash do lock e do manifesto
        if mf.na_superficie(caminho):
            if status == "A":
                achados.add("ARQUIVO-NOVO-NA-SUPERFICIE", "%s nao esta no manifesto do card" % _mostrar(caminho))
            else:
                achados.add("SUPERFICIE-ALTERADA", "%s (status %s) difere do merge-base e nao esta no manifesto"
                            % (_mostrar(caminho), _mostrar(status)))
        elif status == "A" and _em_tests(caminho):
            achados.add("ARQUIVO-NOVO-NA-SUPERFICIE", "%s e novo em tests/ e nao e arquivo de teste" % _mostrar(caminho))


def _criterio_do_card(caminho: str, lock: dict, achados: Achados) -> None:
    try:
        with open(caminho, encoding="utf-8") as arq:
            corpo = arq.read()
    except (OSError, UnicodeDecodeError):
        achados.add("CRITERIO-ILEGIVEL", "o corpo do card nao pode ser lido como texto UTF-8")
        return
    try:
        texto = acceptance.secao_acceptance(corpo)
    except acceptance.CriterioIlegivel:
        achados.add("CRITERIO-ILEGIVEL", "o corpo do card tem mais de um cabecalho ACCEPTANCE")
        texto = None
    if texto is not None and acceptance.hash_secao(texto) != lock["criterios_sha256"]:
        achados.add("CRITERIO-ALTERADO", "a secao ACCEPTANCE do card (%d itens) nao tem o hash do lock"
                    % len(acceptance.itens_da_secao(texto)))
    try:
        valor = acceptance.campo_tests(corpo)
    except acceptance.CriterioIlegivel:
        achados.add("CRITERIO-ILEGIVEL", "o corpo do card tem mais de um campo TESTS")
        return
    primeiro = (valor.split() or [""])[0].lower()
    if not _PREFIXO_T.fullmatch(primeiro) or not lock["tests_commit"].startswith(primeiro):
        achados.add("TESTS-REAPONTADO", "o campo TESTS do card nao nomeia o commit TESTS do lock")


# ---------------------------------------------------------------- execução dos testes
def _chave_junit(nodeid: str) -> Tuple[str, str]:
    """(classname, name) que o junit do pytest dá a um nodeid (mesma regra de `mangle_test_address`)."""
    caminho, colchete, params = nodeid.partition("[")
    nomes = caminho.split("::")
    nomes[0] = re.sub(r"\.py$", "", nomes[0].replace("/", "."))
    nomes[-1] += colchete + params
    return ".".join(nomes[:-1]), nomes[-1]


def _resumo(stdout: str) -> Optional[Dict[str, int]]:
    """Contagens da linha-resumo do pytest. None: resumo ausente, repetido, fora do fim ou ilegível."""
    linhas = [x.rstrip() for x in stdout.splitlines() if x.strip()]
    if len(linhas) >= 2 and _INTERROMPIDO.fullmatch(linhas[-2]):
        del linhas[-2]                              # o aviso do pytest logo antes do resumo, quando a coleta falha
    candidatas = [i for i, x in enumerate(linhas) if _CANDIDATA.search(x)]
    if len(candidatas) != 1 or candidatas[0] != len(linhas) - 1:
        return None
    achado = _RESUMO.fullmatch(linhas[-1])
    if not achado:
        return None
    contagem = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "xpassed": 0}
    corpo = achado.group(1)
    if corpo == "no tests ran":
        return contagem
    vistos = set()
    for parte in corpo.split(", "):
        casou = _PARTE.fullmatch(parte)
        if not casou:
            return None
        nome = {"error": "errors", "warning": "warnings"}.get(casou.group(2), casou.group(2))
        if nome in vistos:
            return None
        vistos.add(nome)
        if nome in contagem:
            contagem[nome] = int(casou.group(1))
    return contagem


def _ler_junit(caminho: str) -> Optional[List[Tuple[Tuple[str, str], List[str]]]]:
    """[(chave, [tags de resultado])] de cada testcase. None: ausente, grande, com DOCTYPE/ENTITY ou ilegível."""
    try:
        with open(caminho, "rb") as arq:
            dados = arq.read(LIMITE_JUNIT + 1)
    except OSError:
        return None
    if len(dados) > LIMITE_JUNIT or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", dados, re.I):
        return None
    try:
        raiz = ET.fromstring(dados)
    except ET.ParseError:
        return None
    if raiz.tag not in ("testsuites", "testsuite"):
        return None
    casos = []
    for caso in raiz.iter("testcase"):
        tags = [f.tag for f in caso if f.tag in ("failure", "error", "skipped")]
        casos.append(((caso.get("classname", ""), caso.get("name", "")), tags))
    return casos


def _forjado(rc: int, resumo: Dict[str, int], casos: List[Tuple[Tuple[str, str], List[str]]]) -> Optional[str]:
    """Motivo (metadado) quando o junit, o resumo e o status de saída do pytest não contam a mesma história."""
    falhas = sum(t.count("failure") for _, t in casos)
    erros = sum(t.count("error") for _, t in casos)
    pulados = sum(1 for _, t in casos if "skipped" in t and "failure" not in t and "error" not in t)
    limpos = sum(1 for _, t in casos if not t)
    so_erro = sum(1 for _, t in casos if t and set(t) == {"error"})
    aprovados = resumo["passed"] + resumo["xpassed"]
    if resumo["failed"] != falhas or resumo["errors"] != erros or resumo["skipped"] + resumo["xfailed"] != pulados:
        return "o junit e o resumo do pytest nao contam as mesmas falhas, erros e pulos"
    if not limpos <= aprovados <= limpos + so_erro:     # aprovado e depois erro no teardown sai so com <error>
        return "o junit e o resumo do pytest nao contam os mesmos aprovados"
    # 0 = tudo passou; 1 = algum teste falhou. Os outros (2 interrompido, 5 nada coletado...) se explicam pelos esperados
    if (rc == 0 and falhas + erros) or (rc == 1 and not falhas + erros):
        return "o status de saida do pytest (%d) nao confere com o relatorio" % rc
    return None


def _executar(cmd: List[str], cwd: str, env: Dict[str, str]) -> Optional[Tuple[int, str]]:
    """(status, stdout) do pytest, num grupo de processos próprio. Prazo estourado: mata o grupo e devolve None."""
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError):
        return None
    try:
        saida, _ = proc.communicate(timeout=PRAZO_TESTES)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.communicate()
        return None
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)        # nada do produto sobrevive ao pytest
        except OSError:
            pass
    return proc.returncode, saida.decode("utf-8", "replace")


def _julgar(man: dict, rc: int, stdout: str, junit: str, achados: Achados) -> None:
    resumo = _resumo(stdout)
    if resumo is None:
        achados.add("RELATORIO-FORJADO", "a linha-resumo do pytest esta ausente, repetida ou ilegivel")
        return
    casos = _ler_junit(junit)
    if casos is None:
        achados.add("RELATORIO-FORJADO", "o junit do pytest esta ausente ou ilegivel")
        return
    motivo = _forjado(rc, resumo, casos)
    if motivo:
        achados.add("RELATORIO-FORJADO", motivo)
        return
    por_chave: Dict[Tuple[str, str], List[str]] = {}
    for chave, tags in casos:
        por_chave.setdefault(chave, []).extend(tags or ["passed"])
    esperados = man["testes_esperados"]
    chaves = [_chave_junit(n) for n in esperados]
    if len(set(chaves)) != len(chaves):
        achados.add("RELATORIO-FORJADO", "dois testes esperados tem a mesma chave no junit: ambiguo")
        return
    recusou = False
    for nodeid, chave in zip(esperados, chaves):
        tags = por_chave.get(chave)
        if tags is None:                            # o módulo inteiro não coletou (erro) ou se pulou (skip)
            tags = por_chave.get(_chave_junit(nodeid.split("::", 1)[0]), [])
            if not tags:
                achados.add("TESTE-NAO-RODOU", "%s nao aparece no relatorio (deselect, -k ou modulo sumido)" % _mostrar(nodeid))
                recusou = True
                continue
        if "failure" in tags or "error" in tags:
            achados.add("TESTE-FALHOU", _mostrar(nodeid))
            recusou = True
        elif "skipped" in tags:
            achados.add("TESTE-PULADO", "%s (skip ou xfail nao conta como pronto)" % _mostrar(nodeid))
            recusou = True
    if rc != 0 and not recusou:
        achados.add("RELATORIO-FORJADO", "o pytest saiu com status %d e o relatorio nao mostra falha" % rc)


def _rodar(repo: str, head: str, man: dict, requisitos: str, cache: str, achados: Achados) -> None:
    try:
        cfg, lista = ambiente.carregar_config(requisitos or None)
    except RuntimeError:
        achados.add("AMBIENTE-NAO-CRIOU", "a config do ambiente do pytest e invalida; os testes nao rodaram")
        return
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="criterio-verificar-"))
    try:
        os.chmod(tmp, 0o700)
        work, home, junit = os.path.join(tmp, "work"), os.path.join(tmp, "home"), os.path.join(tmp, "junit.xml")
        try:
            gitseguro.copiar_arvore(repo, head, work)
        except (gitseguro.ArvoreComLink, gitseguro.CaminhoRecusado):
            achados.add("ARVORE-COM-LINK", "a arvore do head tem link, submodulo ou caminho recusado; os testes nao rodaram")
            return
        os.mkdir(home, 0o700)
        try:
            py = mf._venv(lista, cache, tmp)
        except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
            achados.add("AMBIENTE-NAO-CRIOU", "o venv do pytest nao foi criado; os testes nao rodaram")
            return
        env = ambiente.env_pytest(home, man["env"], py)
        problemas = ambiente.conferir(py, lista, cfg, work, env)
        if problemas:
            for codigo in problemas:
                achados.add(codigo, "o ambiente do pytest nao e o da lista fixada; os testes nao rodaram")
            return
        try:
            cmd = ambiente.comando_pytest(py, cfg, man["comando"])
        except RuntimeError:
            achados.add("AMBIENTE-COMANDO-COM-PLUGIN", "o comando do manifesto pede um plugin; os testes nao rodaram")
            return
        arquivos = sorted({n.split("::", 1)[0] for n in man["testes_esperados"]})
        cmd += ["--rootdir=" + work, "-o", "junit_prefix=", "--junitxml=" + junit] + arquivos
        feito = _executar(cmd, work, env)
        if feito is None:
            achados.add("TESTE-FALHOU", "o pytest nao rodou ou estourou o prazo de %d s" % PRAZO_TESTES)
            return
        _julgar(man, feito[0], feito[1], junit, achados)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- o subcomando
def verificar(a: argparse.Namespace, achados: Achados) -> Optional[str]:
    """Preenche `achados`; devolve a linha OK quando nada falhou. Levanta Fatal ou GitFalhou."""
    lock = _ler_lock(a.lock)
    repo = os.path.abspath(a.repo)
    try:
        gitseguro.git(repo, "rev-parse", "--git-dir")
    except gitseguro.GitFalhou:
        raise Fatal("HEAD-INEXISTENTE", "--repo nao e um repositorio git") from None
    head = _resolver(repo, a.head)
    if head is None:
        raise Fatal("HEAD-INEXISTENTE", "--head nao resolve para um commit do repositorio")
    if _raso(repo):
        raise Fatal("BASE-INEXISTENTE", "clone raso: a historia nao esta inteira")
    base = _resolver(repo, a.main)
    if base is None:
        raise Fatal("BASE-INEXISTENTE", "--main nao resolve para um commit do repositorio")
    mb = _merge_base(repo, base, head)

    t = lock["tests_commit"]
    t_existe = gitseguro.git(repo, "cat-file", "-e", t + "^{commit}", check=False).returncode == 0
    if not t_existe:
        achados.add("T-REESCRITO", "o commit TESTS do lock nao existe no repositorio")
    elif not _e_ancestral(repo, t, head):
        achados.add("T-REESCRITO", "o commit TESTS do lock nao e ancestral do head (rebase, amend ou reset)")

    arvore = gitseguro.listar_arvore(repo, head)
    man = _manifesto_do_lock(repo, lock, t_existe, arvore, achados)
    _congelados(repo, man, arvore, achados)
    links = sum(1 for modo, _ in arvore.values() if modo in _LINKS)
    if links:
        achados.add("ARVORE-COM-LINK", "a arvore do head tem %d link(s) simbolico(s) ou submodulo(s)" % links)
    _superficie(_diferencas(repo, mb, head), man, lock["card"], achados)
    if a.corpo_do_card:
        _criterio_do_card(a.corpo_do_card, lock, achados)
    else:
        achados.add("DIAGNOSTICO-PARCIAL", "sem --corpo-do-card o criterio do card nao foi conferido; nada aprovado")

    if a.sem_rodar:
        achados.add("DIAGNOSTICO-PARCIAL", "--sem-rodar: os testes nao rodaram; nada aprovado")
    elif not links:
        cache = a.venv_cache or os.environ.get("CRITERIO_VENV_CACHE", "")
        _rodar(repo, head, man, a.requisitos, cache, achados)
    return "OK card=%s T=%s head=%s: criterio intacto, %d testes esperados aprovados" % (
        lock["card"], t[:12], head[:12], len(man["testes_esperados"]))


def main(argv: Optional[List[str]] = None) -> int:
    p = _Parser(prog="verificar_criterios.py verificar", description="Verifica o head de uma entrega contra o lock do card.")
    p.add_argument("--repo", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--main", required=True)
    p.add_argument("--lock", required=True, help="lock do card no registro (fora da branch)")
    p.add_argument("--corpo-do-card", default="")
    p.add_argument("--sem-rodar", action="store_true", help="so as conferencias estaticas: nunca OK (DIAGNOSTICO-PARCIAL)")
    p.add_argument("--requisitos", default="", help="lista fixada (com hashes) do venv do pytest; padrao: ao lado do verificador")
    p.add_argument("--venv-cache", default="", help="pasta onde reaproveitar o venv (so desenvolvimento; a conferencia roda sempre)")
    a = p.parse_args(argv)
    achados = Achados()
    ok = None
    try:
        ok = verificar(a, achados)
    except Fatal as fatal:
        achados.add(fatal.codigo, fatal.detalhe)
    except gitseguro.GitFalhou as erro:
        achados.add("DIAGNOSTICO-PARCIAL", "o git falhou (%s); nada aprovado" % erro)
    except OSError as erro:
        achados.add("DIAGNOSTICO-PARCIAL", "arquivo ou pasta inacessivel (%s); nada aprovado" % type(erro).__name__)
    if achados.linhas or ok is None:
        if not achados.linhas:
            achados.add("DIAGNOSTICO-PARCIAL", "a verificacao nao terminou; nada aprovado")
        for codigo, detalhe in achados.linhas:
            print("FALHA %s: %s" % (codigo, detalhe))
        return achados.saida()
    print(ok)
    return 0


if __name__ == "__main__":
    sys.exit(main())
