#!/usr/bin/env python3
"""Ambiente LIMPO de execução do pytest. Só biblioteca padrão, Python >= 3.9.

O que o projeto escreve (src/, tests/, raiz) nunca decide quais plugins, `.pth`, `sitecustomize` ou entry points o
pytest carrega. O ambiente é:

  1. um venv NOVO, fora do projeto, criado a partir de `requisitos-pytest.txt` (lista fixada, com hash de cada roda;
     `pip install --require-hashes --no-deps --only-binary :all:`). `ambiente-pytest.json` diz os únicos plugins permitidos;
  2. `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`: nenhum plugin por entry point `pytest11` carrega sozinho; os permitidos entram
     por `-p` explícito; sempre `-p no:cacheprovider`;
  3. ambiente de processo por LISTA DE PERMISSÃO (PATH, HOME/TMPDIR, LANG, o que o manifesto pede e a lista aceita);
  4. conferência (`conferir`): sonda ISOLADA (`-I -B`; nenhum arquivo do projeto executa antes da recusa) que simula o sys.path
     da execução (cwd + PYTHONPATH, como em `python -m pytest`): os pacotes do venv têm de ser exatamente os requisitos ativos
     da lista, nas versões fixadas; distribuição de fora do venv, entry points `pytest11` fora dos permitidos,
     `sitecustomize`/`usercustomize` de fora do venv/stdlib, módulo do pytest sombreado por arquivo do projeto e
     `.pytest.ini` na raiz são recusados. Sonda que falha nunca vira "sem achados".

Os códigos de falha são fixos e não carregam texto do projeto (o runner os imprime em log público): nenhuma saída de
pip nem da sonda é repassada.

Limite conhecido: produto que registra plugin no momento do import roda no mesmo processo do pytest e nenhuma sonda
daqui o prova; isso fica para a caixa-preta.

A instalação é sempre OFFLINE (`--no-index --find-links`): as rodas vêm da pasta local `rodas/` ao lado deste módulo, que
o provisionamento do card 2b/9 entrega; sem rodas, `criar_venv` recusa com `AMBIENTE-NAO-CRIOU (etapa: rodas)` sem criar
nem reservar nada. Variável CRITERIO_WHEELHOUSE: só em teste; troca essa pasta. O `--require-hashes` vale sempre.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

AQUI = os.path.dirname(os.path.realpath(__file__))

CONFIG = "ambiente-pytest.json"
# Módulos que o pytest importa e que um arquivo do projeto (cwd ou PYTHONPATH) poderia sombrear.
MODULOS_DO_AMBIENTE = ("pytest", "_pytest", "pluggy", "iniconfig", "packaging", "pygments", "py")
PATH_FIXO = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
PRAZO_VENV = 300
PRAZO_PIP = 900
PRAZO_SONDA = 120

# As sondas rodam com `-I -B` (isolado: sem PYTHONPATH, sem cwd, sem site do usuário, sem .pyc): o `site` do interpretador só
# enxerga o venv e a stdlib, então NENHUM arquivo do projeto (sitecustomize, .pth, módulo sombra) é executado antes de
# a sonda o recusar. O sys.path da execução real é SIMULADO aqui (cwd + PYTHONPATH + o caminho do venv) e os módulos
# são procurados pelos localizadores de caminho (find_spec de nível raiz não executa o arquivo achado).
_PREAMBULO = r"""
import importlib.machinery as maq, json, os, re, sys, sysconfig
cwd = os.getcwd()
bruto = os.environ.get("PYTHONPATH", "")
no_pythonpath = [os.path.abspath(p) if p else cwd for p in bruto.split(os.pathsep)] if bruto else []
largada = no_pythonpath + [p for p in sys.path if p]     # sys.path quando o `site` roda (cwd ainda não entrou)
execucao = [cwd] + largada                                # sys.path[0] = cwd, como em `python -m pytest`
venv = {os.path.realpath(p) for k in ("purelib", "platlib") for p in [sysconfig.get_paths()[k]]}
def dentro(caminho):
    real = os.path.realpath(caminho)
    return any(real == raiz or real.startswith(raiz + os.sep) for raiz in venv)
def origem(nome, caminho):
    spec = maq.PathFinder.find_spec(nome, caminho)
    if spec is None:
        return None
    if spec.origin:
        return spec.origin
    return next(iter(spec.submodule_search_locations or []), "")
"""

SONDA = _PREAMBULO + r"""
import importlib.metadata as md
from packaging.markers import Marker
from packaging.version import Version
def norma(v):
    try:
        return str(Version(v))
    except Exception:
        return str(v)
ativos = [[n, norma(v)] for n, v, m in json.loads(sys.argv[1]) if not m or Marker(m).evaluate()]
dists, eps, vistos = [], [], set()
for d in md.distributions(path=execucao):
    try:
        base = os.path.realpath(str(d.locate_file("")))
        meta = d.metadata
        nome = re.sub(r"[-_.]+", "-", ((meta["Name"] if meta is not None else "") or "").lower())
        versao = norma(d.version)
        pontos = list(d.entry_points)
    except Exception:
        dists.append(["", "", False])
        continue
    if (nome, versao, base) in vistos:
        continue
    vistos.add((nome, versao, base))
    dists.append([nome, versao, base in venv])
    for ep in pontos:
        if ep.group == "pytest11":
            eps.append([ep.name, ep.value])
def de_onde(mod):
    achado = origem(mod, largada)
    return os.path.realpath(achado) if achado else ""
def presente(mod):
    # o módulo existe como arquivo (módulo ou pacote com __init__) dentro do venv; pasta sem __init__ não conta
    spec = maq.PathFinder.find_spec(mod, sorted(venv))
    return bool(spec is not None and spec.origin and os.path.isfile(spec.origin) and dentro(spec.origin))
faltam = []
for mod in json.loads(sys.argv[2]):
    try:
        if not presente(mod):
            faltam.append(mod)
    except Exception:
        faltam.append(mod)
print(json.dumps({"dists": dists, "eps": eps, "ativos": ativos, "sitecustomize": de_onde("sitecustomize"),
                  "usercustomize": de_onde("usercustomize"), "venv": sorted(venv), "faltam": faltam,
                  "prefix": os.path.realpath(sys.prefix), "stdlib": os.path.realpath(sysconfig.get_paths()["stdlib"]),
                  "versao": "%d.%d" % sys.version_info[:2]}))
"""

SONDA_SOMBRA = _PREAMBULO + r"""
fora = False
for nome in json.loads(sys.argv[1]):
    try:
        achado = origem(nome, execucao)
    except Exception:
        fora = True
        continue
    if achado is not None and not (achado and dentro(achado)):
        fora = True
print(json.dumps({"fora": fora}))
"""


def _erro_config(categoria: str) -> RuntimeError:
    return RuntimeError("config do ambiente do pytest invalida (categoria: " + categoria + ")")


def carregar_config(requisitos: Optional[str] = None) -> Tuple[dict, str]:
    """(config, caminho dos requisitos). Procura ao lado do módulo; `requisitos` força outro arquivo de lista."""
    try:
        with open(os.path.join(AQUI, CONFIG), encoding="utf-8") as arq:
            cfg = json.load(arq)
    except (OSError, ValueError):
        raise _erro_config("leitura")
    if not isinstance(cfg, dict) or cfg.get("versao") != 1:
        raise _erro_config("versao")
    nome = cfg.get("requisitos")
    if not isinstance(nome, str) or not nome or nome != os.path.basename(nome) or nome in (".", ".."):
        raise _erro_config("requisitos")
    for chave in ("plugins_p", "entry_points_pytest11", "ignorar_dists_do_venv"):
        valor = cfg.get(chave)
        if not isinstance(valor, list) or not all(isinstance(x, str) for x in valor):
            raise _erro_config(chave)
    return cfg, requisitos or os.path.join(AQUI, nome)


_REQUISITO = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9._!+]+)\s*(;[^\n]*?)?\s*((?:--hash=sha256:[0-9a-f]{64}\s*)+)$")


def _itens_da_lista(requisitos: str) -> List[Tuple[str, str, str]]:
    """(nome normalizado, versão, marcador ou "") de cada requisito. Cada requisito tem de ser `nome==versão [; marcador]`
    com ao menos um --hash=sha256.

    Qualquer outra linha (opção como --index-url, -r, requisito sem hash ou sem `==`) levanta ValueError.
    """
    with open(requisitos, encoding="utf-8") as arq:
        texto = arq.read()
    itens: List[Tuple[str, str, str]] = []
    for linha in re.sub(r"\\[ \t]*\r?\n", " ", texto).splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        # o marcador nunca contém --hash; o que vem antes do primeiro --hash é requisito + marcador
        corte = linha.find("--hash=")
        achado = _REQUISITO.match(linha) if corte > 0 else None
        if achado is None:
            raise ValueError("linha de requisito invalida")
        marcador = (achado.group(3) or "").lstrip(";").strip()
        itens.append((re.sub(r"[-_.]+", "-", achado.group(1).lower()), achado.group(2), marcador))
    if not itens:
        raise ValueError("lista vazia")
    return itens


def _requisitos_da_lista(requisitos: str) -> Dict[str, str]:
    """Nome normalizado -> versão (levanta ValueError se a lista não é válida)."""
    return {nome: versao for nome, versao, _ in _itens_da_lista(requisitos)}


def nomes_da_lista(requisitos: str) -> Dict[str, str]:
    """Nome normalizado -> versão dos requisitos da lista (levanta ValueError se a lista não é válida)."""
    return _requisitos_da_lista(requisitos)


def _nao_criou(etapa: str, status: Optional[int] = None) -> RuntimeError:
    # só metadados: a etapa e o status; nada de saída do pip nem do caminho da lista
    extra = "" if status is None else ", status " + str(status)
    return RuntimeError("AMBIENTE-NAO-CRIOU (etapa: " + etapa + extra + ")")


RODAS_PADRAO = os.path.join(AQUI, "rodas")


def _pasta_de_rodas() -> str:
    """Fonte LOCAL das rodas: CRITERIO_WHEELHOUSE (só em teste) ou `rodas/` ao lado deste módulo. Nunca o índice."""
    bruto = os.environ.get("CRITERIO_WHEELHOUSE", "") or RODAS_PADRAO
    # o sistema percorre o caminho ORIGINAL primeiro: `ausente/..` ou `arquivo/..` não se percorre e é recusado, em vez
    # de o realpath (que normaliza o texto) o transformar em outro caminho válido; link seguido de `..` segue valendo
    try:
        os.stat(bruto)
    except (OSError, ValueError):
        raise _nao_criou("rodas")
    # realpath ANTES de conferir: o caminho conferido é o mesmo que o pip recebe
    casa = os.path.realpath(bruto)
    if not os.path.isdir(casa):
        raise _nao_criou("rodas")
    try:
        if not any(nome.endswith(".whl") for nome in os.listdir(casa)):
            raise _nao_criou("rodas")
    except OSError:
        raise _nao_criou("rodas")
    return casa


def _resolver_destino(destino: str) -> str:
    """Pasta de cima resolvida pelo sistema; o último componente fica como está (link nele é recusado na reserva)."""
    bruto = os.path.join(os.getcwd(), destino)
    while len(bruto) > 1 and bruto.endswith(os.sep):
        bruto = bruto[:-1]
    nome = os.path.basename(bruto)
    if nome in ("", ".", ".."):
        raise _nao_criou("destino")
    return os.path.join(os.path.realpath(os.path.dirname(bruto)), nome)


def _reservar(destino: str) -> None:
    """Cria `destino` de forma EXCLUSIVA (só a conta dona). Já existindo (pasta, arquivo ou link), recusa sem tocar nele."""
    try:
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        os.mkdir(destino, 0o700)
    except OSError:
        raise _nao_criou("destino")


def criar_venv(requisitos: str, destino: str) -> str:
    """Cria um venv NOVO em `destino` com a lista fixada e devolve o python dele.

    Qualquer falha (lista sem hash ou inválida, hash errado, roda ausente, pip, venv, prazo) levanta
    RuntimeError("AMBIENTE-NAO-CRIOU ..."). A instalação é OFFLINE: `--no-index --find-links <pasta local de rodas>`
    (`rodas/` ao lado do módulo, entregue pelo provisionamento do card 2b/9; CRITERIO_WHEELHOUSE a substitui, só em
    teste), com `--require-hashes --no-deps --only-binary :all:`; sem rodas locais a chamada recusa com
    `AMBIENTE-NAO-CRIOU (etapa: rodas)` antes de criar ou reservar qualquer coisa.

    `destino` tem de NÃO existir: a chamada o cria de forma exclusiva e só ela o apaga, se qualquer passo depois da
    reserva falhar (pasta temporária do pip, venv, pip): o destino fica livre e uma nova chamada funciona. Destino que já
    existe (mesmo vazio, arquivo ou link) é recusado sem ser tocado: nada que o chamador tenha lá é apagado.
    """
    # O pip e o venv rodam com cwd=home, então todo caminho vira absoluto aqui, resolvido pelo sistema (realpath) e
    # não por texto (abspath apagaria `..` antes de seguir o link): a lista validada é a mesma que o pip lê.
    try:
        os.stat(requisitos)               # caminho original percorrível pelo sistema (ver _pasta_de_rodas)
        requisitos = os.path.realpath(requisitos)
        _requisitos_da_lista(requisitos)
    except (OSError, ValueError, UnicodeDecodeError):
        raise _nao_criou("lista")
    casa = _pasta_de_rodas()
    destino = _resolver_destino(destino)
    _reservar(destino)                    # a partir daqui o destino é nosso: foi criado por esta chamada
    home = None
    py = os.path.join(destino, "bin", "python")
    try:
        try:
            home = tempfile.mkdtemp(prefix="criterio-pip-")
        except OSError:
            raise _nao_criou("temporario") from None
        env = {"PATH": PATH_FIXO, "HOME": home, "TMPDIR": home, "LC_ALL": "C.UTF-8", "PIP_CONFIG_FILE": os.devnull,
               "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}
        # `-I` e cwd=home: com `-m`, o cwd entraria no início do sys.path e um venv.py/pip.py da pasta de quem chama
        # (a cópia do projeto, por exemplo) rodaria no lugar do módulo verdadeiro, antes de qualquer conferência.
        try:
            feito = subprocess.run([sys.executable, "-I", "-m", "venv", destino], capture_output=True, env=env,
                                   cwd=home, timeout=PRAZO_VENV)
        except (OSError, subprocess.SubprocessError):
            raise _nao_criou("venv")
        if feito.returncode != 0:
            raise _nao_criou("venv", feito.returncode)
        cmd = [py, "-I", "-m", "pip", "install", "--quiet", "--require-hashes", "--no-deps", "--only-binary", ":all:",
               "--no-index", "--find-links", casa, "-r", requisitos]
        try:
            feito = subprocess.run(cmd, capture_output=True, env=env, cwd=home, timeout=PRAZO_PIP)
        except (OSError, subprocess.SubprocessError):
            raise _nao_criou("pip")
        if feito.returncode != 0:
            raise _nao_criou("pip", feito.returncode)
        if not os.path.isfile(py):
            raise _nao_criou("venv")
    except BaseException:
        if os.path.isdir(destino) and not os.path.islink(destino):
            shutil.rmtree(destino, ignore_errors=True)      # criado por esta chamada, nunca de outra pessoa
        raise
    finally:
        if home is not None:
            shutil.rmtree(home, ignore_errors=True)
    return py


def env_pytest(home: str, extra: Optional[Dict[str, str]], py: str) -> Dict[str, str]:
    """Lista de PERMISSÃO. Nenhuma PYTEST_* além da que desliga o autoload; nenhum PYTHON* além do PYTHONPATH pedido."""
    env = {"PATH": os.path.dirname(py) + ":" + PATH_FIXO, "HOME": home, "TMPDIR": home,
           "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    for chave, valor in (extra or {}).items():
        if chave == "PYTHONPATH" and isinstance(valor, str):
            env[chave] = valor
    return env


# opções curtas do pytest que levam argumento: o resto do aglomerado (ou o próximo argumento) é o valor
_CURTAS_COM_VALOR = "kmcorWp"


def _plugin_do_p(valor: Optional[str]) -> None:
    if not valor or not valor.startswith("no:"):
        raise RuntimeError("AMBIENTE-COMANDO-COM-PLUGIN")


def comando_pytest(py: str, cfg: dict, comando_manifesto: Optional[List[str]] = None) -> List[str]:
    """python do venv -m pytest -q -p no:cacheprovider [-p <permitido>]... + argumentos do manifesto.

    `-p <plugin>` do manifesto (em qualquer forma: `-p x`, `-px`, `-qpx`) levanta AMBIENTE-COMANDO-COM-PLUGIN; só `-p no:...`.
    """
    base = [py, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    cmd = list(base)
    for plugin in cfg.get("plugins_p", []):
        cmd += ["-p", plugin]
    resto: List[str] = []
    if comando_manifesto and "pytest" in comando_manifesto:
        resto = list(comando_manifesto[comando_manifesto.index("pytest") + 1:])
    i = 0
    while i < len(resto):
        arg = resto[i]
        i += 1
        if arg == "--":
            cmd.extend(resto[i - 1:])
            break
        if not arg.startswith("-") or arg.startswith("--") or len(arg) < 2:
            cmd.append(arg)
            continue
        letras = arg[1:]
        achou = next((n for n, c in enumerate(letras) if c in _CURTAS_COM_VALOR), None)
        if achou is None:
            if arg != "-q":
                cmd.append(arg)
            continue
        valor = letras[achou + 1:]
        if letras[achou] == "p":
            if not valor and i < len(resto):
                valor = resto[i]
                i += 1
            _plugin_do_p(valor)
            if ["-p", valor] != base[4:6]:
                cmd += ["-p", valor]
            antes = letras[:achou].replace("q", "")
            if antes:
                cmd.append("-" + antes)
        else:
            cmd.append(arg)
            if not valor and i < len(resto):      # o próximo argumento é o valor da opção, não uma opção
                cmd.append(resto[i])
                i += 1
    return cmd


def _rodar_sonda(py: str, codigo: str, cwd: str, env: Dict[str, str], argumentos: List[str]) -> Optional[dict]:
    """Roda a sonda isolada (-I -B) e devolve o JSON dela; saída diferente de zero ou resposta inválida = None."""
    try:
        feito = subprocess.run([py, "-I", "-B", "-c", codigo] + argumentos, cwd=cwd, env=env, capture_output=True,
                               text=True, timeout=PRAZO_SONDA)
        if feito.returncode != 0:
            return None
        visto = json.loads(feito.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return visto if isinstance(visto, dict) else None


def conferir_sombreamento(py: str, cwd: str, env: Dict[str, str]) -> List[str]:
    """[] ou ["AMBIENTE-PYTEST-SOMBREADO"]: algum módulo do pytest resolve para fora do venv (cwd e PYTHONPATH no sys.path).

    Sonda que falha ou responde errado também devolve ["AMBIENTE-PYTEST-SOMBREADO"]: sem prova de que nada sombreia,
    o ambiente é recusado (nunca [] por falta de resposta).
    """
    visto = _rodar_sonda(py, SONDA_SOMBRA, cwd, env, [json.dumps(list(MODULOS_DO_AMBIENTE))])
    if visto is None or not isinstance(visto.get("fora"), bool) or visto["fora"]:
        return ["AMBIENTE-PYTEST-SOMBREADO"]
    return []


def _dentro(caminho: str, raiz: str) -> bool:
    """`caminho` é a própria `raiz` ou está dentro dela, comparando COMPONENTES (`/a/v-x` não está dentro de `/a/v`)."""
    try:
        caminho, raiz = os.path.realpath(caminho), os.path.realpath(raiz)
        return os.path.commonpath([caminho, raiz]) == raiz
    except (ValueError, TypeError):
        return False


def _inventario_confere(visto: dict, ignorar: set) -> bool:
    """Os pacotes do venv são exatamente os requisitos ATIVOS da lista neste interpretador, nas versões fixadas."""
    ativos = {}
    for nome, versao in visto["ativos"]:
        ativos[str(nome)] = str(versao)
    achados = []
    for nome, versao, no_venv in visto["dists"]:
        if no_venv and (nome in ativos or nome not in ignorar):
            achados.append((str(nome), str(versao)))
    return sorted(achados) == sorted(ativos.items())


def conferir(py: str, requisitos: str, cfg: dict, cwd: str, env: Dict[str, str]) -> List[str]:
    """Códigos FIXOS (sem texto do projeto) dos problemas do ambiente, ORDENADOS; lista vazia = o ambiente é o da lista.

    A sonda roda isolada (`-I -B`) e simula o sys.path da execução (cwd + PYTHONPATH do manifesto): nenhum sitecustomize,
    .pth ou módulo do projeto executa antes da recusa; o arquivo é acusado pelo caminho onde o localizador o acha.
    Distribuição fora do venv (do projeto) = AMBIENTE-DIST-ESTRANHA. Pacotes do venv diferentes dos requisitos ativos da
    lista (a mais, a menos ou em outra versão) ou sonda sem resposta = AMBIENTE-NAO-CRIOU: o venv não é o da lista.
    """
    problemas: List[str] = []
    try:
        itens = _itens_da_lista(requisitos)
    except (OSError, ValueError, UnicodeDecodeError):
        return ["AMBIENTE-NAO-CRIOU"]
    visto = _rodar_sonda(py, SONDA, cwd, env, [json.dumps(itens), json.dumps(list(MODULOS_DO_AMBIENTE))])
    if visto is None:
        return ["AMBIENTE-NAO-CRIOU"]
    try:
        ignorar = set(cfg.get("ignorar_dists_do_venv", []))
        if any(not no_venv for _nome, _versao, no_venv in visto["dists"]):
            problemas.append("AMBIENTE-DIST-ESTRANHA")          # dist-info/egg-info fora do venv (do projeto, do cwd)
        faltam = visto["faltam"]
        if not isinstance(faltam, list) or faltam or not _inventario_confere(visto, ignorar):
            problemas.append("AMBIENTE-NAO-CRIOU")          # inventário errado ou módulo obrigatório ausente do venv
        permitidos = sorted(x for x in cfg.get("entry_points_pytest11", []))
        achados = sorted(str(n) + "=" + str(v) for n, v in visto["eps"])
        if achados != permitidos:
            problemas.append("AMBIENTE-PLUGIN-FORA-DA-LISTA")
        confiaveis = [os.path.realpath(p) for p in list(visto["venv"]) + [visto["prefix"], visto["stdlib"]]]
        confiaveis.append("/etc/python" + str(visto["versao"]))   # sitecustomize do sistema (Debian/Ubuntu; root)
        for chave in ("sitecustomize", "usercustomize"):
            caminho = visto[chave]
            if caminho and not any(_dentro(caminho, raiz) for raiz in confiaveis):
                problemas.append("AMBIENTE-SITECUSTOMIZE")
    except (KeyError, TypeError, ValueError):
        return ["AMBIENTE-NAO-CRIOU"]
    problemas += conferir_sombreamento(py, cwd, env)
    if os.path.lexists(os.path.join(cwd, ".pytest.ini")):
        problemas.append("AMBIENTE-CONFIG-OCULTA")
    return sorted(set(problemas))
