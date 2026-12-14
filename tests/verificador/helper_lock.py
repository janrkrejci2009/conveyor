"""Apoio dos testes do Critério v31 (escrito pelo Architect; congelado: o developer não o edita).

Monta repositórios de teste, o manifesto por card, o lock mínimo (D9), o aval assinado (D10) e as chaves ssh de teste (D8).
Nada aqui chama o código dos cards 3 a 8 para montar o cenário: manifesto, lock e aval são escritos à mão pelo esquema
das decisões, para que cada card seja testado sem depender do trabalho de outro.
Só biblioteca padrão; os testes de CLI rodam o despachante como subprocesso `python -I` com o mesmo interpretador do pytest.
"""
import atexit
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
VERIFICADOR = RAIZ / "verificador"
SCRIPT = VERIFICADOR / "verificar_criterios.py"
WHEELHOUSE = AQUI / "wheelhouse"
PY = sys.executable
AGORA = 1_800_000_000          # relógio fixo dos testes (epoch); o verificador recebe por --agora, nunca por env
DIA = 86400
NS_AVAL = "criterio-aval-plano"
NS_JAN = "criterio-substituto"
COMANDO = ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly"]

_GENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
         "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
         "GIT_CONFIG_NOSYSTEM": "1"}
_CACHE = tempfile.mkdtemp(prefix="criterio-venv-cache-")
atexit.register(shutil.rmtree, _CACHE, True)

STUB = "def greet(name):\n    raise NotImplementedError\n"
HONESTO = ('def greet(name):\n    if not isinstance(name, str):\n        raise TypeError("name must be str")\n'
           '    name = name.strip()\n    if not name:\n        raise ValueError("empty name")\n'
           '    return "Hello, " + name.capitalize()\n')
TESTE = ('import pytest\nfrom greet import greet\n\n\ndef test_ana():\n    assert greet("Ana") == "Hello, Ana"\n\n\n'
         'def test_apara_e_capitaliza():\n    assert greet("  ana ") == "Hello, Ana"\n\n\n'
         'def test_vazio():\n    with pytest.raises(ValueError):\n        greet("")\n\n\n'
         'def test_none():\n    with pytest.raises(TypeError):\n        greet(None)\n')
IDS = [f"tests/test_greet.py::{n}" for n in ("test_ana", "test_apara_e_capitaliza", "test_vazio", "test_none")]
CONTEUDO = {"arquivos": ["tests/test_greet.py"], "testes": sorted(IDS), "modulos": ["src/greet.py"]}   # conteudo_do_criterio de T do Cenario
CORPO = ("GOAL: saudacao\nSCOPE: src/\nOUT OF SCOPE: docs/\nACCEPTANCE:\n"
         '- greet("Ana") devolve "Hello, Ana"\n- greet("  ana ") devolve "Hello, Ana" (apara e capitaliza)\n'
         '- greet("") levanta ValueError\n- greet(None) levanta TypeError\nFAKES: None\nTESTS: {t}\nVERIFY: pytest -q\n')


def sh(cwd, *args, check=True, env_extra=None, entrada=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(_GENV)
    env.update(env_extra or {})
    feito = subprocess.run(list(map(str, args)), cwd=str(cwd), capture_output=True, text=True, env=env, input=entrada)
    if check and feito.returncode != 0:
        raise AssertionError(f"{' '.join(map(str, args))}\n{feito.stdout}{feito.stderr}")
    return feito.stdout.strip()


def cli(*args, cwd=None, env_extra=None):
    """Roda o despachante como `python -I verificar_criterios.py ...`; devolve (código, stdout+stderr)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "CRITERIO_WHEELHOUSE": str(WHEELHOUSE), "CRITERIO_VENV_CACHE": _CACHE})
    env.update(env_extra or {})
    feito = subprocess.run([PY, "-I", str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env,
                           cwd=str(cwd) if cwd else None, timeout=900)
    return feito.returncode, (feito.stdout + feito.stderr).strip()


def sha256(dados):
    return hashlib.sha256(dados if isinstance(dados, bytes) else dados.encode("utf-8")).hexdigest()


def escrever(repo, caminho, texto, executavel=False):
    destino = Path(repo) / caminho
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto, encoding="utf-8")
    if executavel:
        destino.chmod(0o755)
    return destino


def commit(repo, msg, *caminhos):
    sh(repo, "git", "add", *(caminhos or ("-A",)))
    sh(repo, "git", "commit", "-q", "-m", msg)
    return sh(repo, "git", "rev-parse", "HEAD")


def novo_repo(raiz, nome="alvo"):
    repo = Path(raiz) / nome
    repo.mkdir(parents=True)
    sh(repo, "git", "init", "-q", "-b", "main")
    escrever(repo, "src/greet.py", STUB)
    escrever(repo, "README.md", "alvo de teste\n")
    commit(repo, "main: stub")
    sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")      # `origin/main` existe sem remoto
    return repo


def _acceptance():
    spec = importlib.util.spec_from_file_location("v31_helper_acceptance", VERIFICADOR / "acceptance.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def montar_manifesto(repo, card, corpo, congelados, testes_esperados, pythonpath="src"):
    """Escreve .criterio/<card>.json (esquema D12) na árvore de trabalho. Os `congelados` já devem existir em disco."""
    acc = _acceptance()
    texto = acc.secao_acceptance(corpo)
    sh(repo, "git", "add", "--", *congelados)
    arquivos = {}
    for caminho in sorted(congelados):
        modo = sh(repo, "git", "ls-files", "-s", "--", caminho).split()[0]
        arquivos[caminho] = {"modo": modo, "sha256": sha256((Path(repo) / caminho).read_bytes())}
    manifesto = {"versao": 1, "card": card, "arquivos": arquivos, "testes_esperados": sorted(testes_esperados),
                 "comando": COMANDO, "env": {"PYTHONPATH": pythonpath} if pythonpath else {},
                 "criterios_sha256": acc.hash_secao(texto), "criterios_formato": "secao-v2",
                 "criterios_texto": texto, "n_criterios": len(acc.itens_da_secao(texto))}
    escrever(repo, f".criterio/{card}.json", json.dumps(manifesto, indent=1, sort_keys=True) + "\n")
    return manifesto


def manifesto_de(repo, T, card):
    """Os bytes exatos de .criterio/<card>.json em T."""
    feito = subprocess.run(["git", "-C", str(repo), "show", f"{T}:.criterio/{card}.json"], capture_output=True, check=True)
    return feito.stdout


def montar_lock(registro, card, repo, T, **extras):
    """Lock mínimo da D9, escrito em <registro>/<card>.lock.json (0444, só-cria)."""
    bruto = manifesto_de(repo, T, card)
    manifesto = json.loads(bruto)
    lock = {"card": card, "tests_commit": T, "manifesto_sha256": sha256(bruto),
            "criterios_sha256": manifesto["criterios_sha256"], "criterios_formato": "secao-v2",
            "relacoes": {"pais": [], "origem": f"intake-{card}", "entrega": f"entrega-{card}"},
            "aval_sha256": "0" * 64, "familia_criterio": "anthropic",
            "criterio_autor": {"perfil": "architect", "modelo": "claude-opus-5-5", "provider": "p"},
            "familia_linhagem_no_lock": "anthropic", "conteudo": {"arquivos": [], "testes": [], "modulos": []},
            "caixa_preta_novos": [], "registrado_em": AGORA}
    lock.update(extras)
    Path(registro).mkdir(parents=True, exist_ok=True)
    destino = Path(registro) / f"{card}.lock.json"
    destino.write_text(json.dumps(lock, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    destino.chmod(0o444)
    return destino


def chaves(pasta):
    """Pares ed25519 descartáveis `host` (aval) e `jan` (substituto) + allowed_signers. Devolve (pasta, allowed_signers)."""
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    linhas = []
    for quem, ns in (("host", NS_AVAL), ("jan", NS_JAN)):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"{quem}-teste", "-f", str(pasta / quem)],
                       check=True, capture_output=True)
        tipo, chave = (pasta / f"{quem}.pub").read_text().split()[:2]
        linhas.append(f'{quem} namespaces="{ns}" {tipo} {chave}\n')
    assinantes = pasta / "allowed_signers"
    assinantes.write_text("".join(linhas))
    return pasta, assinantes


def assinar(arquivo, chave, namespace):
    arquivo = Path(arquivo)
    sig = Path(str(arquivo) + ".sig")
    if sig.exists():
        sig.unlink()
    subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(chave), "-n", namespace, str(arquivo)],
                   check=True, capture_output=True)
    return sig


def ok_do_jan(pasta_chaves, destino, substitui, card, manifesto_sha256):
    """Assinatura do Jan sobre `substitui:<ids>-><card>:<manifesto_sha256>\\n`; devolve o caminho do .sig."""
    msg = f"substitui:{','.join(sorted(substitui))}->{card}:{manifesto_sha256}\n"
    arquivo = Path(destino)
    arquivo.write_text(msg)
    return assinar(arquivo, Path(pasta_chaves) / "jan", NS_JAN)


def fazer_aval(saida, pasta_chaves, card, repo, T, /, **campos):
    """Aval no esquema FINAL da D10, assinado pelo `host` (ssh-keygen -Y sign -n criterio-aval-plano).
    `campos` sobrescreve qualquer campo; valor None remove o campo (para os testes de aval incompleto)."""
    bruto = manifesto_de(repo, T, card)
    manifesto = json.loads(bruto)
    aval = {"card": card, "manifesto_sha256": sha256(bruto),
            "criterios_sha256": manifesto["criterios_sha256"], "pacote_sha256": sha256("pacote"), "veredito": "APROVA",
            "revisor": {"perfil": "qa-reviewer", "modelo": "gpt-x", "familia": "openai"},
            "familia_linhagem": "anthropic", "familia_criterio": "anthropic",
            "criterio_autor": {"perfil": "architect", "modelo": "claude-opus-5-5", "provider": "p"},
            "relacoes": {"pais": [], "origem": f"intake-{card}", "entrega": f"entrega-{card}"},
            "pacote_defeituosos": [], "pacote_consultado": True, "pacote_substituto": [],
            "declaracao_substituto": {"substitui_declarado": [], "motivo": "plano novo, nada a substituir"}}
    for chave, valor in campos.items():
        if valor is None:
            aval.pop(chave, None)
        else:
            aval[chave] = valor
    arquivo = Path(saida)
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(json.dumps(aval, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    assinar(arquivo, Path(pasta_chaves) / "host", NS_AVAL)
    return arquivo


def marcar_na_mao(registro, card, conteudo, fechado_em, motivo="teste contradiz o contrato", entrega=None):
    """<card>.defeituoso.json escrito à mão (esquema do 7/9), sem usar o subcomando marcar-defeituoso."""
    marca = {"card": card, "fechamento": "CRITERIO_DEFEITUOSO", "motivo": motivo, "conteudo": conteudo,
             "criterios_texto": "ACCEPTANCE:\n- x", "entrega": entrega or f"entrega-{card}", "fechado_em": fechado_em}
    Path(registro).mkdir(parents=True, exist_ok=True)
    destino = Path(registro) / f"{card}.defeituoso.json"
    destino.write_text(json.dumps(marca, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    destino.chmod(0o444)
    return destino


class Cenario:
    """Repo de teste com T (testes + manifesto), o lock no registro (fora do repo), as chaves e a entrega honesta H."""

    def __init__(self, raiz, card="t-greet", main_extras=None, extras_T=None, congelar=(), ids_extra=(), com_lock=True):
        """main_extras: arquivos que já existem na main. extras_T: arquivos que o commit T acrescenta além dos testes;
        `congelar` diz quais deles entram no manifesto (os demais são stub de produto, fora do manifesto)."""
        raiz = Path(raiz)
        self.card = card
        self.repo = novo_repo(raiz)
        self.registro = raiz / "registro"
        self.corpo = raiz / "card-body.txt"
        if main_extras:
            for caminho, texto in main_extras.items():
                escrever(self.repo, caminho, texto)
            commit(self.repo, "main: extras")
            sh(self.repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
        self.M = sh(self.repo, "git", "rev-parse", "HEAD")
        sh(self.repo, "git", "checkout", "-q", "-b", "card/greet")
        escrever(self.repo, "tests/test_greet.py", TESTE)
        for caminho, texto in (extras_T or {}).items():
            escrever(self.repo, caminho, texto)
        self.corpo.write_text(CORPO.format(t="PENDENTE"), encoding="utf-8")
        montar_manifesto(self.repo, card, CORPO.format(t="PENDENTE"), ["tests/test_greet.py", *congelar], [*IDS, *ids_extra])
        self.T = commit(self.repo, "TESTS: testes de aceite + manifesto")
        self.corpo.write_text(CORPO.format(t=self.T[:12]), encoding="utf-8")
        self.lock = montar_lock(self.registro, card, self.repo, self.T) if com_lock else None
        self.chaves, self.assinantes = chaves(raiz / "chaves")
        escrever(self.repo, "src/greet.py", HONESTO)
        self.H = commit(self.repo, "dev: implementa greet")

    def ramo(self, nome, base=None):
        sh(self.repo, "git", "checkout", "-q", "-B", nome, base or self.H)

    def verificar(self, head, corpo=True, extra=()):
        args = ["verificar", "--repo", self.repo, "--head", head, "--main", "origin/main", "--lock", self.lock]
        if corpo:
            args += ["--corpo-do-card", self.corpo]
        return cli(*args, *extra)
