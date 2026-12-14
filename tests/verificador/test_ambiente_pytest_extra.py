"""Card 2/9 (Critério v31): casos de falha do ambiente do pytest além dos testes de aceite do Architect.

Cobre: lista inválida de formas que o pip sozinho não pegaria antes de criar o venv, destino que já existe,
rodar duas vezes, falha no meio, configuração malformada, `-p` escondido em aglomerado de opções e sonda sem resposta.
"""
import importlib.util
import json
import os
import re
import shutil
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
VERIFICADOR = RAIZ / "verificador"
ARQUIVO = VERIFICADOR / "ambiente_pytest.py"
WHEELHOUSE = AQUI / "wheelhouse"
MARCADOR = "MARCADOR_ABC"


@pytest.fixture(scope="module")
def amb():
    spec = importlib.util.spec_from_file_location("v31_ambiente_extra", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def wheelhouse():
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


def lista_com(tmp_path, texto):
    caminho = tmp_path / "lista.txt"
    caminho.write_text(texto, encoding="utf-8")
    return str(caminho)


# ---- lista inválida: recusada antes de criar qualquer coisa
@pytest.mark.parametrize("texto", [
    "",
    "# so comentario\n",
    "pytest>=8\n",
    "pytest==8.4.2\n",
    # um requisito com hash esconde o outro sem hash (contar hashes não basta)
    "pluggy==1.6.0 \\\n    --hash=sha256:" + "a" * 64 + "\niniconfig==2.1.0\n",
    # opção que muda o índice ou inclui outra lista
    "--index-url http://127.0.0.1:9/\npluggy==1.6.0 \\\n    --hash=sha256:" + "a" * 64 + "\n",
    "-r outra.txt\npluggy==1.6.0 \\\n    --hash=sha256:" + "a" * 64 + "\n",
    "pluggy==1.6.0 --hash=sha256:curto\n",
])
def test_lista_invalida_nao_cria_nem_deixa_rastro(amb, wheelhouse, tmp_path, texto):
    destino = tmp_path / "v"
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(lista_com(tmp_path, texto), str(destino))
    assert not destino.exists()


def test_lista_inexistente_nao_cria(amb, wheelhouse, tmp_path):
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(str(tmp_path / "nao-existe.txt"), str(tmp_path / "v"))


# ---- destino que já existe nunca é apagado; rodar duas vezes não destrói o venv bom
def test_destino_com_conteudo_e_recusado_e_fica_intacto(amb, config, wheelhouse, tmp_path):
    destino = tmp_path / "v"
    destino.mkdir()
    (destino / "dado.txt").write_text("bom", encoding="utf-8")
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(destino))
    assert (destino / "dado.txt").read_text(encoding="utf-8") == "bom"


def test_destino_que_e_arquivo_ou_link_e_recusado(amb, config, wheelhouse, tmp_path):
    arquivo = tmp_path / "arq"
    arquivo.write_text("x", encoding="utf-8")
    pasta = tmp_path / "real"
    pasta.mkdir()
    link = tmp_path / "link"
    link.symlink_to(pasta)
    for alvo in (arquivo, link):
        with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
            amb.criar_venv(config[1], str(alvo))
    assert arquivo.read_text(encoding="utf-8") == "x" and pasta.is_dir() and not list(pasta.iterdir())


def test_segunda_criacao_no_mesmo_destino_nao_apaga_o_primeiro(amb, config, py):
    venv = Path(py).parent.parent
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(venv))
    assert Path(py).is_file()


def test_falha_no_meio_remove_so_o_que_a_chamada_criou(amb, config, tmp_path, monkeypatch):
    vazio = tmp_path / "vazio"
    vazio.mkdir()
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(vazio))
    novo = tmp_path / "novo"
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(novo))
    assert not novo.exists()
    existente = tmp_path / "existente-vazia"
    existente.mkdir()
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(existente))
    assert existente.is_dir()          # a pasta vazia do chamador continua (a chamada não a criou)


def test_mensagem_de_falha_so_tem_metadados(amb, config, tmp_path, monkeypatch):
    vazio = tmp_path / f"vazio_{MARCADOR}"
    vazio.mkdir()
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(vazio))
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(config[1], str(tmp_path / "v"))
    mensagem = str(erro.value)
    assert MARCADOR not in mensagem and str(tmp_path) not in mensagem
    assert re.fullmatch(r"AMBIENTE-NAO-CRIOU \(etapa: [a-z]+(, status \d+)?\)", mensagem), mensagem


# ---- configuração malformada: erro, nunca valor por omissão
def _config_em(amb, tmp_path, monkeypatch, texto):
    pasta = tmp_path / "cfg"
    pasta.mkdir()
    if texto is not None:
        (pasta / "ambiente-pytest.json").write_text(texto, encoding="utf-8")
    monkeypatch.setattr(amb, "AQUI", str(pasta))


def _cfg(**mudancas):
    base = {"versao": 1, "requisitos": "x.txt", "plugins_p": [], "entry_points_pytest11": [], "ignorar_dists_do_venv": []}
    base.update(mudancas)
    return {k: v for k, v in base.items() if v is not None}


@pytest.mark.parametrize("texto", [
    None,
    "{nao e json",
    "[]",
    json.dumps(_cfg(versao=2)),
    json.dumps(_cfg(requisitos="../fora.txt")),
    json.dumps(_cfg(requisitos="/abs.txt")),
    json.dumps(_cfg(plugins_p="evil")),
    json.dumps(_cfg(plugins_p=None)),
])
def test_config_malformada_levanta(amb, tmp_path, monkeypatch, texto):
    _config_em(amb, tmp_path, monkeypatch, texto)
    with pytest.raises(RuntimeError, match="config do ambiente do pytest invalida"):
        amb.carregar_config()


def test_config_do_repo_e_valida_e_aceita_lista_alternativa(amb):
    cfg, requisitos = amb.carregar_config()
    assert cfg["versao"] == 1 and requisitos.endswith("requisitos-pytest.txt")
    assert amb.carregar_config("/tmp/outra.txt")[1] == "/tmp/outra.txt"


# ---- comando: -p escondido em aglomerado de opções
@pytest.mark.parametrize("args", [
    ["-p"],
    ["-qp", "evilplug"],
    ["-qpevilplug"],
    ["-xpevilplug"],
    ["-x", "-p", "evilplug"],
    ["-p", "-x"],
])
def test_comando_recusa_plugin_escondido(amb, config, args):
    with pytest.raises(RuntimeError, match="AMBIENTE-COMANDO-COM-PLUGIN"):
        amb.comando_pytest("/venv/bin/python", config[0], ["python3", "-m", "pytest"] + args)


def test_comando_mantem_opcoes_que_nao_sao_plugin(amb, config):
    cmd = amb.comando_pytest("/v/bin/python", config[0], ["python3", "-m", "pytest", "-rA", "-k", "-p", "-qp", "no:x", "tests"])
    assert cmd[:6] == ["/v/bin/python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert cmd[6:] == ["-rA", "-k", "-p", "-p", "no:x", "tests"]
    assert cmd.count("-q") == 1


def test_comando_sem_pytest_no_manifesto_so_tem_o_basico(amb, config):
    assert amb.comando_pytest("/v/bin/python", config[0], ["make", "test"]) == [
        "/v/bin/python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert amb.comando_pytest("/v/bin/python", config[0], None)[-2:] == ["-p", "no:cacheprovider"]


def test_comando_acrescenta_plugin_permitido_pela_config(amb):
    cfg = {"plugins_p": ["permitido"]}
    assert amb.comando_pytest("/v/bin/python", cfg, ["pytest"])[6:] == ["-p", "permitido"]


# ---- env: valor que não é texto não entra
def test_env_ignora_pythonpath_que_nao_e_texto(amb, tmp_path):
    env = amb.env_pytest(str(tmp_path), {"PYTHONPATH": ["x"]}, "/v/bin/python")
    assert "PYTHONPATH" not in env
    assert amb.env_pytest(str(tmp_path), None, "/v/bin/python")["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"


# ---- sonda sem resposta ou lista inválida: nunca "sem achados"
def test_sonda_sem_resposta_e_falha_visivel(amb, config, py, tmp_path):
    env = amb.env_pytest(str(tmp_path), {}, py)
    inexistente = str(tmp_path / "nao-existe")
    assert amb.conferir(py, config[1], config[0], inexistente, env) == ["AMBIENTE-SONDA-SEM-RESPOSTA"]
    assert amb.conferir_sombreamento(py, inexistente, env) == ["AMBIENTE-SONDA-SEM-RESPOSTA"]
    assert amb.conferir(str(tmp_path / "sem-python"), config[1], config[0], str(tmp_path), env) == [
        "AMBIENTE-SONDA-SEM-RESPOSTA"]


def test_sonda_com_saida_que_nao_e_json_e_falha_visivel(amb, config, py, tmp_path):
    work = tmp_path / "work"
    (work / "src").mkdir(parents=True)
    (work / "src" / "sitecustomize.py").write_text(f"print('{MARCADOR}')\n", encoding="utf-8")
    env = amb.env_pytest(str(tmp_path), {"PYTHONPATH": "src"}, py)
    codigos = amb.conferir(py, config[1], config[0], str(work), env)
    assert codigos and all(re.fullmatch(r"AMBIENTE-[A-Z0-9-]+", c) for c in codigos)


def test_conferir_com_lista_invalida_recusa(amb, config, py, tmp_path):
    env = amb.env_pytest(str(tmp_path), {}, py)
    lista = lista_com(tmp_path, "pytest==8.4.2\n")
    assert amb.conferir(py, lista, config[0], str(tmp_path), env) == ["AMBIENTE-NAO-CRIOU"]


def test_dist_a_mais_no_venv_fora_da_lista_e_achado(amb, config, py, tmp_path):
    site = next(Path(py).parent.parent.glob("lib/python*/site-packages"))
    extra = site / "intruso-1.0.dist-info"
    extra.mkdir()
    try:
        (extra / "METADATA").write_text("Metadata-Version: 2.1\nName: intruso\nVersion: 1.0\n", encoding="utf-8")
        env = amb.env_pytest(str(tmp_path), {}, py)
        assert "AMBIENTE-DIST-FORA-DA-LISTA" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        shutil.rmtree(extra)


def test_dist_sem_metadata_na_raiz_e_estranha_sem_derrubar_a_sonda(amb, config, py, tmp_path):
    work = tmp_path / "work"
    (work / "quebrada-1.0.dist-info").mkdir(parents=True)
    env = amb.env_pytest(str(tmp_path), {}, py)
    assert "AMBIENTE-DIST-ESTRANHA" in amb.conferir(py, config[1], config[0], str(work), env)


def test_pacote_sem_init_na_raiz_nao_e_sombra(amb, config, py, tmp_path):
    # pasta sem __init__.py é pacote de namespace: o pacote de verdade do venv vence
    work = tmp_path / "work"
    (work / "pluggy").mkdir(parents=True)
    env = amb.env_pytest(str(tmp_path), {}, py)
    assert amb.conferir_sombreamento(py, str(work), env) == []
