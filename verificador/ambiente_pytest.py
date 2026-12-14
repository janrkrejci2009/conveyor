#!/usr/bin/env python3
"""Ambiente LIMPO de execução do pytest. Só biblioteca padrão, Python >= 3.9.

O que o projeto escreve (src/, tests/, raiz) nunca decide quais plugins, `.pth`, `sitecustomize` ou entry points o
pytest carrega. O ambiente é:

  1. um venv NOVO, fora do projeto, criado a partir de `requisitos-pytest.txt` (lista fixada, com hash de cada roda;
     `pip install --require-hashes --no-deps --only-binary :all:`). `ambiente-pytest.json` diz os únicos plugins permitidos;
  2. `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`: nenhum plugin por entry point `pytest11` carrega sozinho; os permitidos entram
     por `-p` explícito; sempre `-p no:cacheprovider`;
  3. ambiente de processo por LISTA DE PERMISSÃO (PATH, HOME/TMPDIR, LANG, o que o manifesto pede e a lista aceita);
  4. conferência (`conferir`): no MESMO ambiente e diretório da execução, com o cwd no sys.path como em `python -m pytest`,
     toda distribuição visível ao `importlib.metadata` tem de estar no venv e na lista, os entry points `pytest11` têm de
     ser exatamente os permitidos, `sitecustomize`/`usercustomize` não podem vir de fora do venv/stdlib, nenhum módulo do
     pytest pode ser sombreado por arquivo do projeto e não pode haver `.pytest.ini` na raiz.

Os códigos de falha são fixos e não carregam texto do projeto (o runner os imprime em log público): nenhuma saída de
pip nem da sonda é repassada.

Limite conhecido: produto que registra plugin no momento do import roda no mesmo processo do pytest e nenhuma sonda
daqui o prova; isso fica para a caixa-preta.

Variável CRITERIO_WHEELHOUSE: só em teste; faz o pip instalar offline de uma pasta de rodas (--no-index --find-links).
O `--require-hashes` vale sempre.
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

SONDA = r"""
import json, os, re, sys, sysconfig, importlib.metadata as md
sys.path.insert(0, os.getcwd())     # como `python -m pytest` (cwd ABSOLUTO no sys.path); o '' do `-c` o Python 3.9 nem lista
venv = {os.path.realpath(p) for k in ("purelib", "platlib") for p in [sysconfig.get_paths()[k]]}
dists, eps = [], []
for d in md.distributions():
    try:
        base = os.path.realpath(str(d.locate_file("")))
        meta = d.metadata
        nome = re.sub(r"[-_.]+", "-", ((meta["Name"] if meta is not None else "") or "").lower())
        versao = d.version
        pontos = list(d.entry_points)
    except Exception:
        dists.append(["", "", False])
        continue
    dists.append([nome, versao, base in venv])
    for ep in pontos:
        if ep.group == "pytest11":
            eps.append([ep.name, ep.value])
def de_onde(mod):
    m = sys.modules.get(mod)
    return os.path.realpath(getattr(m, "__file__", "") or "") if m else ""
print(json.dumps({"dists": dists, "eps": eps, "sitecustomize": de_onde("sitecustomize"),
                  "usercustomize": de_onde("usercustomize"), "venv": sorted(venv),
                  "prefix": os.path.realpath(sys.prefix)}))
"""

SONDA_SOMBRA = r"""
import importlib.util, json, os, sys, sysconfig
sys.path.insert(0, os.getcwd())     # como `python -m pytest`; PYTHONPATH já está no sys.path desde a partida
venv = [os.path.realpath(sysconfig.get_paths()[k]) for k in ("purelib", "platlib")]
def dentro(caminho):
    real = os.path.realpath(caminho)
    return any(real == raiz or real.startswith(raiz + os.sep) for raiz in venv)
fora = False
for nome in json.loads(sys.argv[1]):
    try:
        spec = importlib.util.find_spec(nome)
    except Exception:
        fora = True
        continue
    if spec is None:
        continue
    locais = [spec.origin] if spec.origin else []
    locais += list(spec.submodule_search_locations or [])
    if not locais or not all(dentro(x) for x in locais):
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


def _requisitos_da_lista(requisitos: str) -> Dict[str, str]:
    """Nome normalizado -> versão. Cada requisito tem de ser `nome==versão [; marcador]` com ao menos um --hash=sha256.

    Qualquer outra linha (opção como --index-url, -r, requisito sem hash ou sem `==`) levanta ValueError.
    """
    with open(requisitos, encoding="utf-8") as arq:
        texto = arq.read()
    achados: Dict[str, str] = {}
    for linha in re.sub(r"\\[ \t]*\r?\n", " ", texto).splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        # o marcador nunca contém --hash; o que vem antes do primeiro --hash é requisito + marcador
        corte = linha.find("--hash=")
        achado = _REQUISITO.match(linha) if corte > 0 else None
        if achado is None:
            raise ValueError("linha de requisito invalida")
        achados[re.sub(r"[-_.]+", "-", achado.group(1).lower())] = achado.group(2)
    if not achados:
        raise ValueError("lista vazia")
    return achados


def nomes_da_lista(requisitos: str) -> Dict[str, str]:
    """Nome normalizado -> versão dos requisitos da lista (levanta ValueError se a lista não é válida)."""
    return _requisitos_da_lista(requisitos)


def _nao_criou(etapa: str, status: Optional[int] = None) -> RuntimeError:
    # só metadados: a etapa e o status; nada de saída do pip nem do caminho da lista
    extra = "" if status is None else ", status " + str(status)
    return RuntimeError("AMBIENTE-NAO-CRIOU (etapa: " + etapa + extra + ")")


def criar_venv(requisitos: str, destino: str) -> str:
    """Cria um venv NOVO em `destino` com a lista fixada e devolve o python dele.

    Qualquer falha (lista sem hash ou inválida, hash errado, roda ausente, pip, venv, prazo) levanta
    RuntimeError("AMBIENTE-NAO-CRIOU ..."). `destino` que já existe e não está vazio é recusado e nunca é apagado.
    """
    try:
        _requisitos_da_lista(requisitos)
    except (OSError, ValueError, UnicodeDecodeError):
        raise _nao_criou("lista")
    destino = os.path.abspath(destino)
    if os.path.lexists(destino) and (os.path.islink(destino) or not os.path.isdir(destino) or os.listdir(destino)):
        raise _nao_criou("destino")
    criado_por_nos = not os.path.lexists(destino)
    home = tempfile.mkdtemp(prefix="criterio-pip-")
    env = {"PATH": PATH_FIXO, "HOME": home, "TMPDIR": home, "LC_ALL": "C.UTF-8", "PIP_CONFIG_FILE": os.devnull,
           "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1"}
    py = os.path.join(destino, "bin", "python")
    try:
        try:
            feito = subprocess.run([sys.executable, "-m", "venv", destino], capture_output=True, env=env,
                                   timeout=PRAZO_VENV)
        except (OSError, subprocess.SubprocessError):
            raise _nao_criou("venv")
        if feito.returncode != 0:
            raise _nao_criou("venv", feito.returncode)
        cmd = [py, "-m", "pip", "install", "--quiet", "--require-hashes", "--no-deps", "--only-binary", ":all:",
               "-r", requisitos]
        casa = os.environ.get("CRITERIO_WHEELHOUSE", "")      # só para testes offline; fora deles vai ao índice, com hash
        if casa:
            cmd += ["--no-index", "--find-links", casa]
        try:
            feito = subprocess.run(cmd, capture_output=True, env=env, timeout=PRAZO_PIP)
        except (OSError, subprocess.SubprocessError):
            raise _nao_criou("pip")
        if feito.returncode != 0:
            raise _nao_criou("pip", feito.returncode)
        if not os.path.isfile(py):
            raise _nao_criou("venv")
    except RuntimeError:
        if criado_por_nos and os.path.isdir(destino) and not os.path.islink(destino):
            shutil.rmtree(destino, ignore_errors=True)      # só o que esta chamada criou
        raise
    finally:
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


def _rodar_sonda(py: str, codigo: str, cwd: str, env: Dict[str, str], argumentos: Optional[List[str]] = None) -> Optional[dict]:
    try:
        feito = subprocess.run([py, "-c", codigo] + (argumentos or []), cwd=cwd, env=env, capture_output=True,
                               text=True, timeout=PRAZO_SONDA)
        visto = json.loads(feito.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return visto if isinstance(visto, dict) else None


def conferir_sombreamento(py: str, cwd: str, env: Dict[str, str]) -> List[str]:
    """["AMBIENTE-PYTEST-SOMBREADO"] se algum módulo do pytest resolve para fora do venv (cwd e PYTHONPATH no sys.path)."""
    visto = _rodar_sonda(py, SONDA_SOMBRA, cwd, env, [json.dumps(list(MODULOS_DO_AMBIENTE))])
    if visto is None or not isinstance(visto.get("fora"), bool):
        return ["AMBIENTE-SONDA-SEM-RESPOSTA"]
    return ["AMBIENTE-PYTEST-SOMBREADO"] if visto["fora"] else []


def conferir(py: str, requisitos: str, cfg: dict, cwd: str, env: Dict[str, str]) -> List[str]:
    """Códigos FIXOS (sem texto do projeto) dos problemas do ambiente, ORDENADOS; lista vazia = o ambiente é o da lista.

    O PYTHONPATH do manifesto aponta para o src do projeto: um sitecustomize.py nele já executa código do projeto
    ANTES de a sonda o enxergar; por isso a sonda o acusa pelo caminho de onde veio.
    """
    problemas: List[str] = []
    try:
        lista = _requisitos_da_lista(requisitos)
    except (OSError, ValueError, UnicodeDecodeError):
        return ["AMBIENTE-NAO-CRIOU"]
    visto = _rodar_sonda(py, SONDA, cwd, env)
    if visto is None:
        return ["AMBIENTE-SONDA-SEM-RESPOSTA"]
    try:
        ignorar = set(cfg.get("ignorar_dists_do_venv", []))
        nomes_vistos = set()
        for nome, _versao, no_venv in visto["dists"]:
            if not no_venv:
                problemas.append("AMBIENTE-DIST-ESTRANHA")          # dist-info/egg-info fora do venv (do projeto, do cwd)
            elif nome not in lista and nome not in ignorar:
                problemas.append("AMBIENTE-DIST-FORA-DA-LISTA")
            if no_venv:
                nomes_vistos.add(nome)
        for obrigatorio in ("pytest", "pluggy", "iniconfig", "packaging"):
            if obrigatorio in lista and obrigatorio not in nomes_vistos:
                problemas.append("AMBIENTE-DIST-FALTANDO")
        permitidos = sorted(x for x in cfg.get("entry_points_pytest11", []))
        achados = sorted(str(n) + "=" + str(v) for n, v in visto["eps"])
        if achados != permitidos:
            problemas.append("AMBIENTE-PLUGIN-FORA-DA-LISTA")
        prefixos = tuple(os.path.realpath(p) for p in list(visto["venv"]) + [visto["prefix"]])
        stdlib = os.path.realpath(os.path.dirname(os.__file__))
        for chave in ("sitecustomize", "usercustomize"):
            caminho = visto[chave]
            # /etc/python3.X/sitecustomize.py é do sistema (Debian/Ubuntu; root; o código do projeto não chega lá).
            if caminho and not caminho.startswith(prefixos + (stdlib, "/etc/python")):
                problemas.append("AMBIENTE-SITECUSTOMIZE")
    except (KeyError, TypeError, ValueError):
        return ["AMBIENTE-SONDA-SEM-RESPOSTA"]
    problemas += conferir_sombreamento(py, cwd, env)
    if os.path.lexists(os.path.join(cwd, ".pytest.ini")):
        problemas.append("AMBIENTE-CONFIG-OCULTA")
    return sorted(set(problemas))
