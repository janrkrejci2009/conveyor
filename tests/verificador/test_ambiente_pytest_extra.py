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
    (vazio / "nota.txt").write_text("nao e roda", encoding="utf-8")
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(vazio))
    novo = tmp_path / "novo"
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(novo))
    assert not novo.exists()
    assert (vazio / "nota.txt").read_text(encoding="utf-8") == "nao e roda"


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
def test_sonda_sem_resposta_e_recusa_visivel(amb, config, py, tmp_path):
    env = amb.env_pytest(str(tmp_path), {}, py)
    inexistente = str(tmp_path / "nao-existe")
    assert amb.conferir(py, config[1], config[0], inexistente, env) == ["AMBIENTE-NAO-CRIOU"]
    assert amb.conferir_sombreamento(py, inexistente, env) == ["AMBIENTE-PYTEST-SOMBREADO"]
    assert amb.conferir(str(tmp_path / "sem-python"), config[1], config[0], str(tmp_path), env) == ["AMBIENTE-NAO-CRIOU"]
    assert amb.conferir_sombreamento(str(tmp_path / "sem-python"), str(tmp_path), env) == ["AMBIENTE-PYTEST-SOMBREADO"]


@pytest.mark.parametrize("corpo", [
    # JSON "bom" mas saída diferente de zero: a resposta não vale
    "import json, sys; print(json.dumps({'fora': False, 'dists': [], 'eps': [], 'ativos': [], 'sitecustomize': '',"
    " 'usercustomize': '', 'venv': [], 'prefix': ''})); sys.exit(3)",
    "print('nao e json')",
    "print('[]')",
    "print('{}')",
    "",
])
def test_resposta_invalida_da_sonda_nunca_vira_ok(amb, config, py, tmp_path, monkeypatch, corpo):
    monkeypatch.setattr(amb, "SONDA", corpo)
    monkeypatch.setattr(amb, "SONDA_SOMBRA", corpo)
    env = amb.env_pytest(str(tmp_path), {}, py)
    assert amb.conferir_sombreamento(py, str(tmp_path), env) == ["AMBIENTE-PYTEST-SOMBREADO"]
    codigos = amb.conferir(py, config[1], config[0], str(tmp_path), env)
    assert codigos and "AMBIENTE-NAO-CRIOU" in codigos


# ---- a conferência nunca executa arquivo do projeto, nem para recusá-lo
def test_conferencia_nao_executa_codigo_do_projeto(amb, config, py, tmp_path):
    efeitos = tmp_path / "efeitos"
    efeitos.mkdir()

    def marca(nome):
        return f"open({str(efeitos / nome)!r}, 'w').close()\n"

    work = tmp_path / "work"
    arquivos = {
        "src/sitecustomize.py": marca("sitecustomize-src"),
        "src/usercustomize.py": marca("usercustomize-src"),
        "src/ligacao.pth": "import os; open(" + repr(str(efeitos / "pth")) + ", 'w').close()\n",
        "sitecustomize.py": marca("sitecustomize-raiz"),
        "pytest.py": marca("pytest-raiz"),
        "src/pluggy.py": marca("pluggy-src"),
        "_pytest/__init__.py": marca("_pytest-raiz"),
        "evilplug.py": marca("evilplug"),
        "evil-1.0.dist-info/METADATA": "Metadata-Version: 2.1\nName: evil\nVersion: 1.0\n",
        "evil-1.0.dist-info/entry_points.txt": "[pytest11]\nevil = evilplug\n",
    }
    for nome, texto in arquivos.items():
        destino = work / nome
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
    env = amb.env_pytest(str(tmp_path / "home"), {"PYTHONPATH": "src"}, py)
    codigos = amb.conferir(py, config[1], config[0], str(work), env)
    sombra = amb.conferir_sombreamento(py, str(work), env)
    for esperado in ("AMBIENTE-SITECUSTOMIZE", "AMBIENTE-DIST-ESTRANHA", "AMBIENTE-PLUGIN-FORA-DA-LISTA",
                     "AMBIENTE-PYTEST-SOMBREADO"):
        assert esperado in codigos, codigos
    assert sombra == ["AMBIENTE-PYTEST-SOMBREADO"]
    assert sorted(x.name for x in efeitos.iterdir()) == [], "a conferência executou arquivo do projeto"


def test_sitecustomize_so_na_raiz_nao_roda_na_partida_e_nao_e_achado(amb, config, py, tmp_path):
    # o `site` não enxerga o cwd em `python -m pytest`: sem PYTHONPATH, o sitecustomize da raiz não executa na partida
    work = tmp_path / "work"
    work.mkdir()
    (work / "sitecustomize.py").write_text("raise SystemExit(9)\n", encoding="utf-8")
    env = amb.env_pytest(str(tmp_path / "home"), {}, py)
    assert "AMBIENTE-SITECUSTOMIZE" not in amb.conferir(py, config[1], config[0], str(work), env)


# ---- o venv tem de ser exatamente a lista: versão, ausência e sobra
def _dist_info(py, nome):
    site = next(Path(py).parent.parent.glob("lib/python*/site-packages"))
    return next(site.glob(nome + "-*.dist-info"))


def test_versao_diferente_da_fixada_e_recusada(amb, config, py, tmp_path):
    metadata = _dist_info(py, "iniconfig") / "METADATA"
    original = metadata.read_bytes()
    try:
        metadata.write_bytes(re.sub(rb"(?m)^Version: .*$", b"Version: 9.9.9", original))
        env = amb.env_pytest(str(tmp_path), {}, py)
        assert "AMBIENTE-NAO-CRIOU" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        metadata.write_bytes(original)
    env = amb.env_pytest(str(tmp_path), {}, py)
    assert amb.conferir(py, config[1], config[0], str(tmp_path), env) == []


def test_dependencia_ausente_do_venv_e_recusada(amb, config, py, tmp_path):
    info = _dist_info(py, "pluggy")
    guardado = tmp_path / "guardado"
    shutil.move(str(info), str(guardado))
    try:
        env = amb.env_pytest(str(tmp_path / "home"), {}, py)
        assert "AMBIENTE-NAO-CRIOU" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        shutil.move(str(guardado), str(info))
    env = amb.env_pytest(str(tmp_path / "home"), {}, py)
    assert amb.conferir(py, config[1], config[0], str(tmp_path), env) == []


def test_requisito_de_marcador_inativo_nao_e_exigido_e_o_ativo_e(amb, config, py, tmp_path):
    # o inventário esperado vem dos requisitos ATIVOS neste Python (marcadores avaliados pelo packaging do venv)
    lista = tmp_path / "lista.txt"
    lista.write_text(Path(config[1]).read_text(encoding="utf-8")
                     + "\nnunca-instalado==1.0 ; python_version < \"2.0\" \\\n    --hash=sha256:" + "b" * 64 + "\n",
                     encoding="utf-8")
    env = amb.env_pytest(str(tmp_path), {}, py)
    assert amb.conferir(py, str(lista), config[0], str(tmp_path), env) == []
    lista.write_text(Path(config[1]).read_text(encoding="utf-8")
                     + "\nnunca-instalado==1.0 \\\n    --hash=sha256:" + "b" * 64 + "\n", encoding="utf-8")
    assert "AMBIENTE-NAO-CRIOU" in amb.conferir(py, str(lista), config[0], str(tmp_path), env)


def test_dist_a_mais_no_venv_fora_da_lista_e_achado(amb, config, py, tmp_path):
    site = next(Path(py).parent.parent.glob("lib/python*/site-packages"))
    extra = site / "intruso-1.0.dist-info"
    extra.mkdir()
    try:
        (extra / "METADATA").write_text("Metadata-Version: 2.1\nName: intruso\nVersion: 1.0\n", encoding="utf-8")
        env = amb.env_pytest(str(tmp_path), {}, py)
        assert "AMBIENTE-NAO-CRIOU" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        shutil.rmtree(extra)


# ---- destino que já existe: recusado sem tocar; falha temporária: some, e a nova tentativa funciona
def test_destino_vazio_preexistente_e_recusado_sem_ser_tocado(amb, config, wheelhouse, tmp_path, monkeypatch):
    destino = tmp_path / "v"
    destino.mkdir()
    chamadas = []
    real = amb.subprocess.run

    def espia(*args, **kwargs):
        chamadas.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(amb.subprocess, "run", espia)
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(destino))
    assert chamadas == [], "nenhum processo pode rodar antes de recusar o destino"
    assert destino.is_dir() and list(destino.iterdir()) == []


def test_arquivo_salvo_no_destino_durante_a_falha_nao_e_apagado(amb, config, tmp_path, monkeypatch):
    # o chamador não pode ter o que é dele apagado: o destino nunca é reaproveitado, e quem aparece nele depois da
    # reserva exclusiva só pode ser esta chamada. Aqui o destino já existe com uma anotação: tem de sobrar intacta.
    destino = tmp_path / "v"
    destino.mkdir()
    (destino / "anotacao.txt").write_text("minha", encoding="utf-8")
    vazio = tmp_path / "vazio"
    vazio.mkdir()
    (vazio / "x.whl").write_bytes(b"")
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(vazio))
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(destino))
    assert (destino / "anotacao.txt").read_text(encoding="utf-8") == "minha"


def test_nova_tentativa_no_mesmo_destino_depois_de_falha(amb, config, tmp_path, monkeypatch):
    destino = tmp_path / "v"
    vazio = tmp_path / "vazio"
    vazio.mkdir()
    (vazio / "x.whl").write_bytes(b"")                  # há uma "roda", mas não as da lista: o pip falha no meio
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(vazio))
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(destino))
    assert not destino.exists()
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(WHEELHOUSE))
    py = amb.criar_venv(config[1], str(destino))
    assert Path(py).is_file()
    env = amb.env_pytest(str(tmp_path / "home"), {}, py)
    assert amb.conferir(py, config[1], config[0], str(tmp_path), env) == []


def test_falha_da_pasta_temporaria_libera_o_destino_e_a_nova_tentativa_instala(amb, config, wheelhouse, tmp_path,
                                                                               monkeypatch):
    # mkdtemp falha DEPOIS da reserva do destino: erro previsto (só código e etapa), destino livre, nova chamada instala
    destino = tmp_path / "v"
    real = amb.tempfile.mkdtemp
    falhas = []

    def mkdtemp_que_falha_uma_vez(*args, **kwargs):
        if not falhas:
            falhas.append(1)
            raise OSError(28, "No space left on device " + MARCADOR)
        return real(*args, **kwargs)

    monkeypatch.setattr(amb.tempfile, "mkdtemp", mkdtemp_que_falha_uma_vez)
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(config[1], str(destino))
    assert str(erro.value) == "AMBIENTE-NAO-CRIOU (etapa: temporario)"
    assert falhas == [1]
    assert not os.path.lexists(str(destino)), "o destino reservado pela chamada tem de ser liberado"
    py = amb.criar_venv(config[1], str(destino))
    assert Path(py).is_file()
    env = amb.env_pytest(str(tmp_path / "home"), {}, py)
    assert amb.conferir(py, config[1], config[0], str(tmp_path), env) == []


# ---- instalação offline por padrão: --no-index e fonte local, nunca o índice
def _espia_pip(amb, monkeypatch):
    comandos = []
    real = amb.subprocess.run

    def espia(cmd, *args, **kwargs):
        if "pip" in cmd:
            comandos.append(list(cmd))
            class Falhou:
                returncode = 1
                stdout = stderr = b""
            return Falhou()
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(amb.subprocess, "run", espia)
    return comandos


def test_instalacao_padrao_e_offline_com_a_pasta_local_de_rodas(amb, config, tmp_path, monkeypatch):
    rodas = tmp_path / "rodas"
    rodas.mkdir()
    (rodas / "x.whl").write_bytes(b"")
    monkeypatch.delenv("CRITERIO_WHEELHOUSE", raising=False)
    monkeypatch.setattr(amb, "RODAS_PADRAO", str(rodas))
    comandos = _espia_pip(amb, monkeypatch)
    with pytest.raises(RuntimeError, match="AMBIENTE-NAO-CRIOU"):
        amb.criar_venv(config[1], str(tmp_path / "v"))
    cmd = comandos[0]
    for opcao in ("--require-hashes", "--no-deps", "--no-index"):
        assert opcao in cmd
    assert cmd[cmd.index("--only-binary") + 1] == ":all:"
    assert cmd[cmd.index("--find-links") + 1] == str(rodas)


@pytest.mark.parametrize("preparo", ["ausente", "vazia", "sem_roda"])
def test_sem_rodas_locais_recusa_antes_de_criar_qualquer_coisa(amb, config, tmp_path, monkeypatch, preparo):
    rodas = tmp_path / "rodas"
    if preparo != "ausente":
        rodas.mkdir()
    if preparo == "sem_roda":
        (rodas / "leia.txt").write_text("x", encoding="utf-8")
    monkeypatch.delenv("CRITERIO_WHEELHOUSE", raising=False)
    monkeypatch.setattr(amb, "RODAS_PADRAO", str(rodas))
    comandos = _espia_pip(amb, monkeypatch)
    with pytest.raises(RuntimeError, match=r"AMBIENTE-NAO-CRIOU \(etapa: rodas\)"):
        amb.criar_venv(config[1], str(tmp_path / "v"))
    assert comandos == [] and not (tmp_path / "v").exists()


# ---- venv incompleto: módulo obrigatório ausente, mesmo com os metadados no lugar
@pytest.mark.parametrize("modulo", ["pytest", "_pytest", "pluggy", "iniconfig", "packaging", "pygments"])
def test_modulo_obrigatorio_ausente_com_metadados_presentes_e_recusado(amb, config, py, tmp_path, modulo):
    site = next(Path(py).parent.parent.glob("lib/python*/site-packages"))
    pasta = site / modulo
    guardada = site / (modulo + ".guardada")
    pasta.rename(guardada)
    try:
        env = amb.env_pytest(str(tmp_path), {}, py)
        assert "AMBIENTE-NAO-CRIOU" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        guardada.rename(pasta)
    env = amb.env_pytest(str(tmp_path), {}, py)
    assert amb.conferir(py, config[1], config[0], str(tmp_path), env) == []


def test_pacote_sem_init_no_venv_nao_conta_como_presente(amb, config, py, tmp_path):
    site = next(Path(py).parent.parent.glob("lib/python*/site-packages"))
    init = site / "iniconfig" / "__init__.py"
    guardado = site / "iniconfig" / "__init__.py.guardado"
    init.rename(guardado)
    try:
        env = amb.env_pytest(str(tmp_path), {}, py)
        assert "AMBIENTE-NAO-CRIOU" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        guardado.rename(init)


# ---- origem do sitecustomize: pertencimento por componentes, não por prefixo de texto
def test_sitecustomize_em_pasta_de_nome_parecido_com_o_venv_e_recusado(amb, config, py, tmp_path):
    venv = Path(py).parent.parent
    vizinha = venv.parent / (venv.name + "-parecida")      # o nome começa igual ao do venv
    vizinha.mkdir()
    try:
        (vizinha / "sitecustomize.py").write_text("x = 1\n", encoding="utf-8")
        env = amb.env_pytest(str(tmp_path / "home"), {"PYTHONPATH": str(vizinha)}, py)
        assert "AMBIENTE-SITECUSTOMIZE" in amb.conferir(py, config[1], config[0], str(tmp_path), env)
    finally:
        shutil.rmtree(vizinha)


def test_dentro_compara_componentes(amb, tmp_path):
    raiz = tmp_path / "v"
    (raiz / "lib").mkdir(parents=True)
    (tmp_path / "v-x").mkdir()
    assert amb._dentro(str(raiz / "lib" / "a.py"), str(raiz))
    assert amb._dentro(str(raiz), str(raiz))
    assert not amb._dentro(str(tmp_path / "v-x" / "a.py"), str(raiz))


def test_conferir_com_lista_invalida_recusa(amb, config, py, tmp_path):
    env = amb.env_pytest(str(tmp_path), {}, py)
    lista = lista_com(tmp_path, "pytest==8.4.2\n")
    assert amb.conferir(py, lista, config[0], str(tmp_path), env) == ["AMBIENTE-NAO-CRIOU"]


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


# ---- a criação do venv não executa código da pasta de onde é chamada (venv.py/pip.py do projeto)
@pytest.mark.parametrize("modulo", ["venv", "pip"])
def test_criar_venv_nao_executa_modulo_do_cwd_do_chamador(amb, config, wheelhouse, tmp_path, monkeypatch, modulo):
    projeto = tmp_path / "projeto"
    projeto.mkdir()
    sinal = tmp_path / ("sinal-" + modulo)
    (projeto / (modulo + ".py")).write_text(
        "import pathlib\npathlib.Path(" + repr(str(sinal)) + ").write_text('" + MARCADOR + "')\n", encoding="utf-8")
    monkeypatch.chdir(projeto)
    py = amb.criar_venv(config[1], str(tmp_path / "v"))
    assert not sinal.exists(), "a criação do venv executou arquivo da pasta do chamador"
    limpo = tmp_path / "limpo"
    limpo.mkdir()
    env = amb.env_pytest(str(tmp_path / "home"), None, py)
    assert amb.conferir(py, config[1], config[0], str(limpo), env) == []


def test_criar_venv_aceita_caminhos_relativos_do_chamador(amb, config, tmp_path, monkeypatch):
    rodas = tmp_path / "rodas"
    shutil.copytree(str(WHEELHOUSE), str(rodas))
    shutil.copy(config[1], str(tmp_path / "lista.txt"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", "rodas")
    py = amb.criar_venv("lista.txt", "v")
    assert os.path.isabs(py) and os.path.isfile(py)


# ---- caminho relativo que passa por link seguido de `..`: o pip recebe o MESMO arquivo/pasta que foi conferido
def test_criar_venv_resolve_link_seguido_de_ponto_ponto(amb, config, tmp_path, monkeypatch):
    sub = tmp_path / "dados" / "sub"
    sub.mkdir(parents=True)
    shutil.copytree(str(WHEELHOUSE), str(tmp_path / "dados" / "rodas"))
    shutil.copy(config[1], str(tmp_path / "dados" / "lista.txt"))
    (tmp_path / "saida").mkdir()
    os.symlink(str(sub), str(tmp_path / "atalho"))
    monkeypatch.chdir(tmp_path)
    # pelo sistema, atalho/.. é dados/; por texto (abspath) seria tmp_path/, onde não há lista nem rodas
    assert os.path.samefile("atalho/../lista.txt", str(tmp_path / "dados" / "lista.txt"))
    assert not (tmp_path / "lista.txt").exists() and not (tmp_path / "rodas").exists()
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", "atalho/../rodas")
    py = amb.criar_venv("atalho/../lista.txt", "atalho/../v")
    assert os.path.isfile(py)
    assert os.path.samefile(os.path.dirname(os.path.dirname(py)), str(tmp_path / "dados" / "v"))
    assert not (tmp_path / "v").exists()
    limpo = tmp_path / "limpo"
    limpo.mkdir()
    env = amb.env_pytest(str(tmp_path / "home"), None, py)
    assert amb.conferir(py, config[1], config[0], str(limpo), env) == []


@pytest.mark.parametrize("nome", [".", "..", "x/..", "x/."])
def test_destino_sem_nome_proprio_e_recusado(amb, config, wheelhouse, tmp_path, monkeypatch, nome):
    (tmp_path / "x").mkdir()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(config[1], nome)
    assert str(erro.value) == "AMBIENTE-NAO-CRIOU (etapa: destino)"
    assert sorted(os.listdir(str(tmp_path))) == ["x"]
    assert os.listdir(str(tmp_path / "x")) == []


def test_destino_que_e_link_continua_recusado_sem_ser_seguido(amb, config, wheelhouse, tmp_path):
    alvo = tmp_path / "alvo"
    os.symlink(str(alvo), str(tmp_path / "v"))      # link pendente: realpath o seguiria até `alvo`
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(config[1], str(tmp_path / "v"))
    assert str(erro.value) == "AMBIENTE-NAO-CRIOU (etapa: destino)"
    assert not alvo.exists() and os.path.islink(str(tmp_path / "v"))
