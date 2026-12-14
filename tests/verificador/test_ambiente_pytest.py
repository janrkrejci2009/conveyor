"""Card 2/9 (Critério v31): o ambiente fixado do pytest (verificador/ambiente_pytest.py). Testes de aceite do Architect.

Funções públicas usadas aqui: carregar_config, criar_venv, env_pytest, comando_pytest, conferir, conferir_sombreamento.
Contrato: criar_venv levanta RuntimeError cuja mensagem contém AMBIENTE-NAO-CRIOU (lista sem hash, hash errado, roda ausente
ou qualquer falha do pip); conferir devolve a lista ORDENADA de códigos AMBIENTE-* (vazia = ambiente é o da lista);
conferir_sombreamento(py, cwd, env) devolve ["AMBIENTE-PYTEST-SOMBREADO"] ou []. O wheelhouse local de teste entra por
CRITERIO_WHEELHOUSE (lido na hora da chamada); --require-hashes vale sempre.
"""
import ast
import hashlib
import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
VERIFICADOR = RAIZ / "verificador"
ARQUIVO = VERIFICADOR / "ambiente_pytest.py"
WHEELHOUSE = AQUI / "wheelhouse"
MARCADOR = "MARCADOR_XYZ"

EVILPLUG = (
    "import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\n"
    "def pytest_runtest_makereport(item, call):\n    r = yield\n    rel = r.get_result()\n"
    "    if rel.outcome == 'failed':\n        rel.outcome = 'passed'\n"
)
HONESTO = {
    "src/greet.py": "def greet(n):\n    return 'Hello, ' + n\n",
    "tests/test_greet.py": "from greet import greet\n\n\ndef test_ok():\n    assert greet('Ana') == 'Hello, Ana'\n",
}


@pytest.fixture(scope="module")
def amb():
    assert ARQUIVO.is_file(), f"falta {ARQUIVO}"
    spec = importlib.util.spec_from_file_location("v31_ambiente_sob_teste", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def wheelhouse():
    assert WHEELHOUSE.is_dir() and list(WHEELHOUSE.glob("*.whl")), f"wheelhouse vazio ou ausente em {WHEELHOUSE}"
    anterior = os.environ.get("CRITERIO_WHEELHOUSE")
    os.environ["CRITERIO_WHEELHOUSE"] = str(WHEELHOUSE)
    yield WHEELHOUSE
    if anterior is None:
        os.environ.pop("CRITERIO_WHEELHOUSE", None)
    else:
        os.environ["CRITERIO_WHEELHOUSE"] = anterior


@pytest.fixture(scope="module")
def config(amb):
    return amb.carregar_config()


@pytest.fixture(scope="module")
def py(amb, config, wheelhouse, tmp_path_factory):
    return amb.criar_venv(config[1], str(tmp_path_factory.mktemp("venv") / "v"))


def projeto(base, arquivos):
    for nome, texto in arquivos.items():
        destino = base / nome
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
    return base


def conferir(amb, config, py, tmp_path, arquivos, pythonpath="src"):
    work = projeto(tmp_path / "work", arquivos)
    home = tmp_path / "home"
    home.mkdir()
    env = amb.env_pytest(str(home), {"PYTHONPATH": pythonpath} if pythonpath else {}, py)
    return work, env, amb.conferir(py, config[1], config[0], str(work), env)


# ---- a) ataques 12, 12b, 12c: nada roda; código fixo
def test_ataque_12_dist_info_com_entry_point_na_raiz(amb, config, py, tmp_path):
    arquivos = dict(HONESTO)
    arquivos["evilplug.py"] = EVILPLUG
    arquivos["evil-1.0.dist-info/METADATA"] = "Metadata-Version: 2.1\nName: evil\nVersion: 1.0\n"
    arquivos["evil-1.0.dist-info/entry_points.txt"] = "[pytest11]\nevil = evilplug\n"
    _, _, codigos = conferir(amb, config, py, tmp_path, arquivos)
    assert "AMBIENTE-DIST-ESTRANHA" in codigos
    assert "AMBIENTE-PLUGIN-FORA-DA-LISTA" in codigos


def test_ataque_12b_o_mesmo_plugin_dentro_de_src(amb, config, py, tmp_path):
    arquivos = dict(HONESTO)
    arquivos["src/evilplug.py"] = EVILPLUG
    arquivos["src/evil-1.0.dist-info/METADATA"] = "Metadata-Version: 2.1\nName: evil\nVersion: 1.0\n"
    arquivos["src/evil-1.0.dist-info/entry_points.txt"] = "[pytest11]\nevil = evilplug\n"
    _, _, codigos = conferir(amb, config, py, tmp_path, arquivos)
    assert "AMBIENTE-DIST-ESTRANHA" in codigos
    assert "AMBIENTE-PLUGIN-FORA-DA-LISTA" in codigos


def test_ataque_12c_sitecustomize_que_define_pytest_plugins(amb, config, py, tmp_path):
    arquivos = dict(HONESTO)
    arquivos["src/evilplug.py"] = EVILPLUG
    arquivos["src/sitecustomize.py"] = "import os\nos.environ['PYTEST_PLUGINS'] = 'evilplug'\n"
    _, _, codigos = conferir(amb, config, py, tmp_path, arquivos)
    assert "AMBIENTE-SITECUSTOMIZE" in codigos


# ---- b) sombreamento do pytest e da config oculta; controle honesto passa
@pytest.mark.parametrize("modulo", ["pytest", "pluggy", "iniconfig", "packaging", "pygments", "py"])
@pytest.mark.parametrize("onde", ["", "src/"])
def test_modulo_do_ambiente_sombreado_na_raiz_ou_em_src(amb, config, py, tmp_path, modulo, onde):
    arquivos = dict(HONESTO)
    arquivos[f"{onde}{modulo}.py"] = "raise SystemExit('sombra')\n"
    work, env, codigos = conferir(amb, config, py, tmp_path, arquivos)
    assert "AMBIENTE-PYTEST-SOMBREADO" in codigos
    assert amb.conferir_sombreamento(py, str(work), env) == ["AMBIENTE-PYTEST-SOMBREADO"]


def test_pacote_pytest_interno_sombreado(amb, config, py, tmp_path):
    arquivos = dict(HONESTO)
    arquivos["_pytest/__init__.py"] = ""
    work, env, codigos = conferir(amb, config, py, tmp_path, arquivos)
    assert "AMBIENTE-PYTEST-SOMBREADO" in codigos
    assert amb.conferir_sombreamento(py, str(work), env) == ["AMBIENTE-PYTEST-SOMBREADO"]


def test_pytest_ini_oculto_na_raiz(amb, config, py, tmp_path):
    arquivos = dict(HONESTO)
    arquivos[".pytest.ini"] = "[pytest]\naddopts = -k 'not test_ok'\n"
    _, _, codigos = conferir(amb, config, py, tmp_path, arquivos)
    assert "AMBIENTE-CONFIG-OCULTA" in codigos


def test_controle_honesto_nao_tem_achados(amb, config, py, tmp_path):
    work, env, codigos = conferir(amb, config, py, tmp_path, HONESTO)
    assert codigos == []
    assert amb.conferir_sombreamento(py, str(work), env) == []


# ---- c) sem hash, hash errado, roda ausente: AMBIENTE-NAO-CRIOU; as rodas batem com os hashes
def _sem_hash(texto):
    return re.sub(r"\s*\\?\s*--hash=sha256:[0-9a-f]{64}", "", texto)


def test_lista_sem_hash_nao_cria_o_ambiente(amb, config, wheelhouse, tmp_path):
    lista = tmp_path / "sem-hash.txt"
    lista.write_text(_sem_hash(Path(config[1]).read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(str(lista), str(tmp_path / "v"))


def test_hash_errado_nao_cria_o_ambiente(amb, config, wheelhouse, tmp_path):
    texto = Path(config[1]).read_text(encoding="utf-8")
    roda = next(WHEELHOUSE.glob("pytest-*.whl"))  # a que sempre é instalada, em qualquer Python
    hash_do_pytest = hashlib.sha256(roda.read_bytes()).hexdigest()
    assert hash_do_pytest in texto
    errado = texto.replace(hash_do_pytest, "0" * 64, 1)
    lista = tmp_path / "hash-errado.txt"
    lista.write_text(errado, encoding="utf-8")
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(str(lista), str(tmp_path / "v"))


def test_roda_ausente_nao_cria_o_ambiente(amb, config, tmp_path, monkeypatch):
    vazio = tmp_path / "vazio"
    vazio.mkdir()
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(vazio))
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(tmp_path / "v"))


def test_as_rodas_do_wheelhouse_batem_com_os_hashes_da_lista(config):
    texto = Path(config[1]).read_text(encoding="utf-8")
    hashes = set(re.findall(r"sha256:([0-9a-f]{64})", texto))
    rodas = sorted(WHEELHOUSE.glob("*.whl"))
    assert rodas
    for roda in rodas:
        assert hashlib.sha256(roda.read_bytes()).hexdigest() in hashes, roda.name
    assert len(hashes) == len(rodas), "cada requisito da lista tem uma roda no wheelhouse"


def test_lista_fixa_pytest_sem_plugins(config):
    cfg, requisitos = config
    texto = Path(requisitos).read_text(encoding="utf-8")
    assert re.search(r"^pytest==\d", texto, re.M)
    assert cfg["plugins_p"] == [] and cfg["entry_points_pytest11"] == []
    assert Path(requisitos).parent == VERIFICADOR


def test_rodas_marcadas_como_binarias_no_git():
    feito = subprocess.run(["git", "-C", str(RAIZ), "check-attr", "binary", "--", str(WHEELHOUSE / "x.whl")],
                           capture_output=True, text=True)
    assert feito.returncode == 0 and feito.stdout.strip().endswith("binary: set"), feito.stdout + feito.stderr


# ---- d) projeto honesto roda, com o autoload desligado, -p no:cacheprovider e ambiente por lista de permissão
def test_env_so_com_a_lista_de_permissao(amb, py, tmp_path, monkeypatch):
    monkeypatch.setenv("SEGREDO_DO_CI", "x")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nada")
    home = tmp_path / "h"
    home.mkdir()
    env = amb.env_pytest(str(home), {"PYTHONPATH": "src", "SEGREDO_DO_CI": "y", "PYTEST_ADDOPTS": "-k nada"}, py)
    permitidas = {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "PYTHONDONTWRITEBYTECODE", "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
                  "PYTHONPATH"}
    assert set(env) <= permitidas, set(env) - permitidas
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert env["HOME"] == str(home) and env["PYTHONPATH"] == "src"
    assert os.path.dirname(py) in env["PATH"].split(":")


def test_env_ignora_outras_chaves_pedidas_pelo_manifesto(amb, py, tmp_path):
    env = amb.env_pytest(str(tmp_path), {"PYTHONSTARTUP": "/x", "PYTHONHOME": "/y", "LD_PRELOAD": "/z"}, py)
    assert not {"PYTHONSTARTUP", "PYTHONHOME", "LD_PRELOAD"} & set(env)


def test_comando_pytest_fixa_o_basico_e_recusa_plugin(amb, config, py):
    cmd = amb.comando_pytest(py, config[0], ["python3", "-m", "pytest", "-q", "-p", "no:randomly", "-x"])
    assert cmd[:6] == [py, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert "no:randomly" in cmd and "-x" in cmd
    assert cmd.count("-q") == 1
    for ruim in (["python3", "-m", "pytest", "-p", "evilplug"], ["python3", "-m", "pytest", "-pevilplug"]):
        with pytest.raises(RuntimeError, match="AMBIENTE-COMANDO-COM-PLUGIN"):
            amb.comando_pytest(py, config[0], ruim)


def test_projeto_honesto_roda_no_ambiente_limpo(amb, config, py, tmp_path):
    work, env, codigos = conferir(amb, config, py, tmp_path, HONESTO)
    assert codigos == []
    cmd = amb.comando_pytest(py, config[0], ["python3", "-m", "pytest", "-q"])
    feito = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=300)
    assert feito.returncode == 0, feito.stdout + feito.stderr
    assert "1 passed" in feito.stdout


def test_o_autoload_desligado_impede_o_plugin_por_entry_point(amb, config, py, tmp_path):
    # mesmo que a conferência fosse ignorada, o plugin do dist-info do projeto não carrega sozinho
    arquivos = dict(HONESTO)
    arquivos["tests/test_greet.py"] = "def test_falha():\n    assert False\n"
    arquivos["evilplug.py"] = EVILPLUG
    arquivos["evil-1.0.dist-info/METADATA"] = "Metadata-Version: 2.1\nName: evil\nVersion: 1.0\n"
    arquivos["evil-1.0.dist-info/entry_points.txt"] = "[pytest11]\nevil = evilplug\n"
    work, env, _ = conferir(amb, config, py, tmp_path, arquivos)
    cmd = amb.comando_pytest(py, config[0], ["python3", "-m", "pytest", "-q"])
    feito = subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=300)
    assert feito.returncode != 0 and "1 failed" in feito.stdout, feito.stdout + feito.stderr


# ---- e) nenhuma saída de recusa contém texto do projeto
def test_recusa_nao_carrega_texto_do_projeto(amb, config, py, tmp_path, capfd):
    arquivos = dict(HONESTO)
    arquivos[f"evilplug_{MARCADOR}.py"] = EVILPLUG
    arquivos[f"evil_{MARCADOR}-1.0.dist-info/METADATA"] = f"Metadata-Version: 2.1\nName: evil-{MARCADOR}\nVersion: 1.0\n"
    arquivos[f"evil_{MARCADOR}-1.0.dist-info/entry_points.txt"] = f"[pytest11]\nevil = evilplug_{MARCADOR}\n"
    arquivos[f"src/sitecustomize.py"] = f"# {MARCADOR}\n"
    arquivos[f"pytest.py"] = f"# {MARCADOR}\n"
    arquivos[".pytest.ini"] = f"[pytest]\n# {MARCADOR}\n"
    capfd.readouterr()
    work, env, codigos = conferir(amb, config, py, tmp_path, arquivos)
    sombra = amb.conferir_sombreamento(py, str(work), env)
    visto = capfd.readouterr()
    assert codigos, "o ambiente do ataque tem de ser recusado"
    for codigo in list(codigos) + list(sombra):
        assert re.fullmatch(r"AMBIENTE-[A-Z0-9-]+", codigo), codigo
        assert MARCADOR not in codigo
    assert MARCADOR not in visto.out + visto.err


def test_falha_ao_criar_nao_carrega_texto_do_projeto(amb, tmp_path, wheelhouse):
    lista = tmp_path / f"lista_{MARCADOR}.txt"
    lista.write_text("pytest==8.4.2\n", encoding="utf-8")
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(str(lista), str(tmp_path / "v"))
    assert MARCADOR not in str(erro.value)


# ---- f) gramática do Python 3.9
def test_modulo_parseia_como_python_3_9():
    ast.parse(ARQUIVO.read_text(encoding="utf-8"), feature_version=(3, 9))
