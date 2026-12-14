"""Card 2b/9 (Critério v31): provisionar as rodas offline do pytest (verificador/provisionar_rodas.py). Testes de aceite do Architect.

Contrato do módulo `verificador/provisionar_rodas.py` (só biblioteca padrão; carregado por caminho de arquivo):
  RODAS_PADRAO                       = <pasta do módulo>/rodas (a MESMA de ambiente_pytest.RODAS_PADRAO; lida na hora da chamada)
  provisionar(requisitos=None, destino=None, baixar=None) -> list[str]
      nomes (ordenados) das rodas gravadas em `destino`. requisitos=None: a lista fixada do ambiente (ambiente-pytest.json);
      destino=None: RODAS_PADRAO; baixar=None: baixar_com_pip.
      `baixar(requisitos, pasta)` coloca as rodas baixadas em `pasta` (uma pasta temporária NOVA, irmã do destino).
      Nada é gravado no destino até TODAS as rodas passarem na conferência (nome ∈ lista, sha256 ∈ hashes daquele requisito,
      só arquivos .whl). Falha: RuntimeError("RODAS-NAO-PROVISIONADAS (etapa: lista|download|hash|gravar)"), texto fixo
      (sem caminho, sem hash, sem saída do pip), destino como estava e nenhuma pasta temporária sobrando ao lado dele.
      Destino já provisionado e válido (todas as rodas batem com a lista): não baixa de novo.
      Destino com outro conteúdo: só é substituído depois de o download novo passar na conferência.
  baixar_com_pip(requisitos, pasta)  -> `<python> -I -m pip download --require-hashes --no-deps --only-binary :all: -r <lista> -d <pasta>`
      (subprocess.run, ambiente por lista de permissão, cwd fora do projeto); status != 0 ou erro de execução: etapa download.
  main(argv=None, baixar=None) -> int : --destino <pasta> e --requisitos <lista> opcionais; 0 = ok (imprime
      `RODAS-PROVISIONADAS <n>`); falha = 1 (imprime o código fixo da falha). Sem --destino usa RODAS_PADRAO.
Nenhum teste aqui usa rede: o download é um fake que copia as rodas do wheelhouse congelado de tests/verificador/.
"""
import ast
import hashlib
import importlib.util
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
VERIFICADOR = RAIZ / "verificador"
ARQUIVO = VERIFICADOR / "provisionar_rodas.py"
AMBIENTE = VERIFICADOR / "ambiente_pytest.py"
WHEELHOUSE = AQUI / "wheelhouse"
CODIGO = "RODAS-NAO-PROVISIONADAS"


def _carregar(nome, caminho):
    assert caminho.is_file(), f"falta {caminho}"
    spec = importlib.util.spec_from_file_location(nome, caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def prov():
    return _carregar("v31_provisionar_sob_teste", ARQUIVO)


@pytest.fixture(scope="module")
def amb():
    return _carregar("v31_ambiente_para_provisionar", AMBIENTE)


@pytest.fixture(scope="module")
def config(amb):
    return amb.carregar_config()


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("teste tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", proibido)
    monkeypatch.setattr(socket.socket, "connect_ex", proibido)
    monkeypatch.setattr(socket, "getaddrinfo", proibido)
    monkeypatch.delenv("CRITERIO_WHEELHOUSE", raising=False)


def baixar_fake(requisitos, pasta):
    """Simula o download: entrega as rodas do wheelhouse congelado (a fonte real é a rede; aqui nunca)."""
    for roda in WHEELHOUSE.glob("*.whl"):
        shutil.copy(roda, Path(pasta) / roda.name)


def baixar_que_falha(requisitos, pasta):
    raise OSError("sem rede")


def baixar_vazio(requisitos, pasta):
    return None


def baixar_chama(chamadas, interno=baixar_fake):
    def f(requisitos, pasta):
        chamadas.append(pasta)
        interno(requisitos, pasta)

    return f


def adulterada(requisitos, pasta):
    baixar_fake(requisitos, pasta)
    roda = next(Path(pasta).glob("pytest-*.whl"))
    roda.write_bytes(roda.read_bytes() + b"\0")


def com_roda_extra(requisitos, pasta):
    baixar_fake(requisitos, pasta)
    modelo = next(Path(pasta).glob("pluggy-*.whl"))
    shutil.copy(modelo, Path(pasta) / "intrusa-1.0-py3-none-any.whl")


def com_arquivo_nao_whl(requisitos, pasta):
    baixar_fake(requisitos, pasta)
    (Path(pasta) / "LEIAME.txt").write_text("x", encoding="utf-8")


def sha(caminho):
    return hashlib.sha256(Path(caminho).read_bytes()).hexdigest()


def nomes(pasta):
    return sorted(p.name for p in Path(pasta).iterdir())


def lista_com_hash_errado(config, destino):
    texto = Path(config[1]).read_text(encoding="utf-8")
    trocado = re.sub(r"(pytest==8\.4\.2[^\n]*\n(?:[^\n]*\\\n)*[^\n]*?--hash=sha256:)[0-9a-f]{64}", r"\g<1>" + "0" * 64, texto, count=1)
    if trocado == texto:  # formato de lista diferente: troca o primeiro hash que existe
        trocado = re.sub(r"--hash=sha256:[0-9a-f]{64}", "--hash=sha256:" + "0" * 64, texto)
    assert trocado != texto
    lista = Path(destino) / "lista-errada.txt"
    lista.write_text(trocado, encoding="utf-8")
    return str(lista)


# ---- o módulo
def test_modulo_so_usa_biblioteca_padrao_e_o_ambiente_irmao(prov):
    arvore = ast.parse(ARQUIVO.read_text(encoding="utf-8"))
    importados = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            importados |= {a.name.split(".")[0] for a in no.names}
        elif isinstance(no, ast.ImportFrom) and no.module and no.level == 0:
            importados.add(no.module.split(".")[0])
    permitido = set(sys.stdlib_module_names) | {"ambiente_pytest"}
    assert importados <= permitido, f"fora da biblioteca padrão: {sorted(importados - permitido)}"
    for nome in ("provisionar", "baixar_com_pip", "main"):
        assert callable(getattr(prov, nome)), nome


def test_pasta_padrao_e_a_mesma_do_ambiente(prov, amb):
    assert os.path.realpath(prov.RODAS_PADRAO) == os.path.realpath(amb.RODAS_PADRAO)
    assert os.path.realpath(prov.RODAS_PADRAO) == os.path.realpath(VERIFICADOR / "rodas")


# ---- provisionar
def test_grava_as_rodas_conferidas_por_hash(prov, config, tmp_path):
    destino = tmp_path / "rodas"
    feitas = prov.provisionar(config[1], str(destino), baixar_fake)
    esperado = sorted(p.name for p in WHEELHOUSE.glob("*.whl"))
    assert feitas == esperado
    assert nomes(destino) == esperado
    for nome in esperado:
        assert sha(destino / nome) == sha(WHEELHOUSE / nome)
    assert nomes(tmp_path) == ["rodas"], "nenhuma pasta temporária sobra ao lado do destino"


def test_o_download_recebe_a_lista_e_uma_pasta_nova_vazia(prov, config, tmp_path):
    vistos = []

    def espia(requisitos, pasta):
        vistos.append((os.path.realpath(requisitos), os.path.realpath(pasta), os.listdir(pasta)))
        baixar_fake(requisitos, pasta)

    prov.provisionar(config[1], str(tmp_path / "rodas"), espia)
    assert len(vistos) == 1
    assert vistos[0][0] == os.path.realpath(config[1])
    assert vistos[0][2] == [], "a pasta de download começa vazia"
    assert vistos[0][1] != os.path.realpath(tmp_path / "rodas"), "o download não escreve direto no destino"


def test_sem_requisitos_usa_a_lista_fixada_do_ambiente(prov, tmp_path):
    destino = tmp_path / "rodas"
    assert prov.provisionar(None, str(destino), baixar_fake) == sorted(p.name for p in WHEELHOUSE.glob("*.whl"))


def test_destino_ja_provisionado_nao_baixa_de_novo(prov, config, tmp_path):
    destino = tmp_path / "rodas"
    prov.provisionar(config[1], str(destino), baixar_fake)
    chamadas = []
    feitas = prov.provisionar(config[1], str(destino), baixar_chama(chamadas, baixar_que_falha))
    assert chamadas == []
    assert feitas == nomes(destino)


def test_destino_com_outro_conteudo_e_substituido_so_apos_conferir(prov, config, tmp_path):
    destino = tmp_path / "rodas"
    destino.mkdir()
    (destino / "velha-0.1-py3-none-any.whl").write_bytes(b"lixo")
    prov.provisionar(config[1], str(destino), baixar_fake)
    assert nomes(destino) == sorted(p.name for p in WHEELHOUSE.glob("*.whl"))
    assert nomes(tmp_path) == ["rodas"]


@pytest.mark.parametrize("baixar", [adulterada, com_roda_extra, com_arquivo_nao_whl, baixar_que_falha, baixar_vazio],
                         ids=["hash-errado", "roda-fora-da-lista", "arquivo-nao-whl", "download-falhou", "nada-baixado"])
def test_download_ruim_recusa_sem_gravar_nada(prov, config, tmp_path, baixar):
    destino = tmp_path / "rodas"
    with pytest.raises(RuntimeError) as erro:
        prov.provisionar(config[1], str(destino), baixar)
    texto = str(erro.value)
    assert CODIGO in texto and "etapa:" in texto
    assert str(tmp_path) not in texto and "0" * 20 not in texto, "o erro tem texto fixo"
    assert nomes(tmp_path) == [], "nem destino nem pasta temporária ficam"


def test_hash_errado_e_etapa_hash_e_download_que_falha_e_etapa_download(prov, config, tmp_path):
    with pytest.raises(RuntimeError, match=r"etapa: hash"):
        prov.provisionar(config[1], str(tmp_path / "a"), adulterada)
    with pytest.raises(RuntimeError, match=r"etapa: download"):
        prov.provisionar(config[1], str(tmp_path / "b"), baixar_que_falha)


def test_lista_com_hash_errado_recusa_sem_gravar_nada(prov, config, tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    lista = lista_com_hash_errado(config, base)
    destino = base / "rodas"
    with pytest.raises(RuntimeError, match=CODIGO):
        prov.provisionar(lista, str(destino), baixar_fake)
    assert nomes(base) == ["lista-errada.txt"]


def test_falha_nao_toca_no_destino_que_ja_existia(prov, config, tmp_path):
    destino = tmp_path / "rodas"
    destino.mkdir()
    (destino / "minha.whl").write_bytes(b"conteudo do chamador")
    (destino / "nota.txt").write_text("fica", encoding="utf-8")
    with pytest.raises(RuntimeError, match=CODIGO):
        prov.provisionar(config[1], str(destino), adulterada)
    assert nomes(destino) == ["minha.whl", "nota.txt"]
    assert (destino / "minha.whl").read_bytes() == b"conteudo do chamador"
    assert nomes(tmp_path) == ["rodas"]


def test_lista_sem_hash_recusa_antes_de_baixar(prov, tmp_path):
    lista = tmp_path / "sem-hash.txt"
    lista.write_text("pytest==8.4.2\n", encoding="utf-8")
    chamadas = []
    with pytest.raises(RuntimeError, match=r"etapa: lista"):
        prov.provisionar(str(lista), str(tmp_path / "rodas"), baixar_chama(chamadas))
    assert chamadas == []
    assert nomes(tmp_path) == ["sem-hash.txt"]


def test_lista_inexistente_recusa(prov, tmp_path):
    with pytest.raises(RuntimeError, match=r"etapa: lista"):
        prov.provisionar(str(tmp_path / "nao-existe.txt"), str(tmp_path / "rodas"), baixar_fake)
    assert nomes(tmp_path) == []


# ---- ponta a ponta: sem CRITERIO_WHEELHOUSE
def test_depois_de_provisionar_criar_venv_instala_e_conferir_devolve_vazio(prov, amb, config, tmp_path, monkeypatch):
    rodas = tmp_path / "rodas"
    monkeypatch.setattr(amb, "RODAS_PADRAO", str(tmp_path / "ainda-nao-provisionada"))
    with pytest.raises(RuntimeError, match=r"AMBIENTE-NAO-CRIOU \(etapa: rodas\)"):
        amb.criar_venv(config[1], str(tmp_path / "venv-antes"))
    assert not (tmp_path / "venv-antes").exists()

    prov.provisionar(config[1], str(rodas), baixar_fake)
    monkeypatch.setattr(amb, "RODAS_PADRAO", str(rodas))
    assert "CRITERIO_WHEELHOUSE" not in os.environ
    py = amb.criar_venv(config[1], str(tmp_path / "venv"))
    home = tmp_path / "home"
    home.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    env = amb.env_pytest(str(home), {}, py)
    assert amb.conferir(py, config[1], config[0], str(work), env) == []
    feito = subprocess.run([py, "-I", "-c", "import pytest; print(pytest.__version__)"], capture_output=True, text=True, env=env, cwd=str(home))
    assert feito.returncode == 0 and feito.stdout.strip() == "8.4.2"


# ---- baixar_com_pip (sem rede: o subprocess é trocado)
class Feito:
    returncode = 0
    stdout = b""
    stderr = b""


def test_baixar_com_pip_roda_pip_download_fixado_por_hash(prov, config, tmp_path, monkeypatch):
    visto = {}

    def falso(cmd, **kw):
        visto["cmd"], visto["kw"] = list(cmd), kw
        return Feito()

    monkeypatch.setattr(prov.subprocess, "run", falso)
    pasta = tmp_path / "baixadas"
    pasta.mkdir()
    prov.baixar_com_pip(config[1], str(pasta))
    cmd = visto["cmd"]
    assert cmd[cmd.index("-m") + 1] == "pip" and "-I" in cmd[: cmd.index("-m")]
    assert cmd[cmd.index("-m") + 2] == "download"
    for flag in ("--require-hashes", "--no-deps", "--only-binary"):
        assert flag in cmd, flag
    assert cmd[cmd.index("--only-binary") + 1] == ":all:"
    assert os.path.realpath(cmd[cmd.index("-r") + 1]) == os.path.realpath(config[1])
    assert os.path.realpath(cmd[cmd.index("-d") + 1]) == os.path.realpath(pasta)
    for proibido in ("--index-url", "-i", "--extra-index-url", "--trusted-host", "--no-verify"):
        assert proibido not in cmd, proibido
    env = visto["kw"].get("env")
    assert isinstance(env, dict) and env.get("PIP_CONFIG_FILE") == os.devnull, "pip sem configuração do usuário"
    assert not any(k.startswith("PIP_") and k not in ("PIP_CONFIG_FILE", "PIP_DISABLE_PIP_VERSION_CHECK", "PIP_NO_INPUT") for k in env)
    assert os.path.realpath(str(visto["kw"].get("cwd"))) != os.path.realpath(RAIZ), "cwd fora do projeto"
    assert visto["kw"].get("timeout"), "com prazo"


@pytest.mark.parametrize("falha", ["status", "oserror"])
def test_baixar_com_pip_que_falha_e_etapa_download(prov, config, tmp_path, monkeypatch, falha):
    def falso(cmd, **kw):
        if falha == "oserror":
            raise OSError("sem pip")
        feito = Feito()
        feito.returncode = 1
        feito.stderr = b"SEGREDO-DO-PIP https://exemplo.invalido/x"
        return feito

    monkeypatch.setattr(prov.subprocess, "run", falso)
    with pytest.raises(RuntimeError) as erro:
        prov.provisionar(config[1], str(tmp_path / "rodas"), prov.baixar_com_pip)
    assert CODIGO in str(erro.value) and "etapa: download" in str(erro.value)
    assert "SEGREDO-DO-PIP" not in str(erro.value) and "exemplo.invalido" not in str(erro.value)
    assert nomes(tmp_path) == []


# ---- main
def test_main_com_destino_grava_e_devolve_zero(prov, config, tmp_path, capsys):
    destino = tmp_path / "rodas"
    codigo = prov.main(["--destino", str(destino), "--requisitos", config[1]], baixar=baixar_fake)
    saida = capsys.readouterr().out
    assert codigo == 0
    assert f"RODAS-PROVISIONADAS {len(list(WHEELHOUSE.glob('*.whl')))}" in saida
    assert nomes(destino) == sorted(p.name for p in WHEELHOUSE.glob("*.whl"))


def test_main_sem_destino_usa_a_pasta_padrao(prov, tmp_path, monkeypatch):
    padrao = tmp_path / "padrao"
    monkeypatch.setattr(prov, "RODAS_PADRAO", str(padrao))
    assert prov.main([], baixar=baixar_fake) == 0
    assert nomes(padrao) == sorted(p.name for p in WHEELHOUSE.glob("*.whl"))


def test_main_com_falha_devolve_um_e_imprime_so_o_codigo(prov, config, tmp_path, capsys):
    codigo = prov.main(["--destino", str(tmp_path / "rodas")], baixar=adulterada)
    captura = capsys.readouterr()
    assert codigo == 1
    assert CODIGO in captura.out + captura.err
    assert str(tmp_path) not in captura.out + captura.err
    assert nomes(tmp_path) == []


# ---- fora do git
def git(*args):
    return subprocess.run(["git", "-C", str(RAIZ), *args], capture_output=True, text=True)


def test_rodas_esta_no_gitignore():
    linhas = [x.strip() for x in (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()]
    assert "verificador/rodas/" in linhas
    assert git("check-ignore", "-q", "--", "verificador/rodas/pytest-8.4.2-py3-none-any.whl").returncode == 0
    assert git("ls-files", "--", "verificador/rodas").stdout.strip() == "", "nenhuma roda versionada"


def test_o_wheelhouse_congelado_dos_testes_continua_versionado():
    assert git("check-ignore", "-q", "--", "tests/verificador/wheelhouse/pytest-8.4.2-py3-none-any.whl").returncode == 1
    assert git("ls-files", "--", "tests/verificador/wheelhouse").stdout.strip() != ""
