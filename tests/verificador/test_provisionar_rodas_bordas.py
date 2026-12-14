"""Card 2b/9: casos de borda de verificador/provisionar_rodas.py (do implementador; sem rede)."""
import importlib.util
import os
import shutil
import socket
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
VERIFICADOR = AQUI.parents[1] / "verificador"
WHEELHOUSE = AQUI / "wheelhouse"
CODIGO = "RODAS-NAO-PROVISIONADAS"


def _carregar(nome, caminho):
    spec = importlib.util.spec_from_file_location(nome, caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def prov():
    return _carregar("v31_provisionar_bordas", VERIFICADOR / "provisionar_rodas.py")


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    def proibido(*a, **k):
        raise AssertionError("teste tentou usar a rede")

    monkeypatch.setattr(socket.socket, "connect", proibido)
    monkeypatch.setattr(socket, "getaddrinfo", proibido)


def baixar_so(*prefixos):
    def f(requisitos, pasta):
        for roda in WHEELHOUSE.glob("*.whl"):
            if roda.name.startswith(prefixos):
                shutil.copy(roda, Path(pasta) / roda.name)

    return f


def nomes(pasta):
    return sorted(p.name for p in Path(pasta).iterdir())


def test_falta_um_requisito_sem_marcador_recusa_sem_gravar(prov, tmp_path):
    # pytest e as dependências sem marcador, menos o pluggy
    baixar = baixar_so("pytest-", "iniconfig", "packaging", "pygments")
    with pytest.raises(RuntimeError, match=r"etapa: download"):
        prov.provisionar(None, str(tmp_path / "rodas"), baixar)
    assert nomes(tmp_path) == []


def test_rodar_duas_vezes_nao_duplica_nem_apaga(prov, tmp_path):
    destino = tmp_path / "rodas"
    baixar = baixar_so("")
    primeira = prov.provisionar(None, str(destino), baixar)
    segunda = prov.provisionar(None, str(destino), baixar)
    assert primeira == segunda == nomes(destino)
    assert nomes(tmp_path) == ["rodas"]


def test_destino_que_e_link_nao_e_tocado(prov, tmp_path):
    alvo = tmp_path / "alvo"
    alvo.mkdir()
    (alvo / "meu.txt").write_text("fica", encoding="utf-8")
    link = tmp_path / "rodas"
    os.symlink(alvo, link)
    with pytest.raises(RuntimeError, match=r"etapa: gravar"):
        prov.provisionar(None, str(link), baixar_so(""))
    assert link.is_symlink() and nomes(alvo) == ["meu.txt"]
    assert nomes(tmp_path) == ["alvo", "rodas"]


def test_destino_que_e_arquivo_nao_e_tocado(prov, tmp_path):
    arquivo = tmp_path / "rodas"
    arquivo.write_text("dado do chamador", encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"etapa: gravar"):
        prov.provisionar(None, str(arquivo), baixar_so(""))
    assert arquivo.read_text(encoding="utf-8") == "dado do chamador"
    assert nomes(tmp_path) == ["rodas"]


def test_roda_que_e_link_ou_pasta_e_recusada(prov, tmp_path):
    def com_link(requisitos, pasta):
        baixar_so("")(requisitos, pasta)
        roda = next(Path(pasta).glob("pytest-*.whl"))
        copia = tmp_path / "fora.whl"
        shutil.move(roda, copia)
        os.symlink(copia, roda)

    with pytest.raises(RuntimeError, match=r"etapa: hash"):
        prov.provisionar(None, str(tmp_path / "rodas"), com_link)
    assert nomes(tmp_path) == ["fora.whl"]


def test_falha_na_troca_devolve_o_destino_como_estava(prov, tmp_path, monkeypatch):
    destino = tmp_path / "rodas"
    destino.mkdir()
    (destino / "minha.whl").write_bytes(b"do chamador")
    real = os.rename

    def rename_falha(origem, alvo):
        if os.path.basename(str(origem)).startswith(".rodas-novas-"):
            raise OSError("falha ao gravar")
        return real(origem, alvo)

    monkeypatch.setattr(prov.os, "rename", rename_falha)
    with pytest.raises(RuntimeError, match=r"etapa: gravar"):
        prov.provisionar(None, str(destino), baixar_so(""))
    assert nomes(destino) == ["minha.whl"]
    assert nomes(tmp_path) == ["rodas"]


def test_download_que_levanta_erro_com_segredo_nao_vaza(prov, tmp_path):
    def falha(requisitos, pasta):
        raise ValueError("SEGREDO " + str(tmp_path))

    with pytest.raises(RuntimeError) as erro:
        prov.provisionar(None, str(tmp_path / "rodas"), falha)
    assert str(erro.value) == CODIGO + " (etapa: download)"
    assert erro.value.__cause__ is None and erro.value.__suppress_context__


def test_main_com_argumento_invalido_devolve_um_e_so_o_codigo(prov, tmp_path, capsys):
    assert prov.main(["--nao-existe", "SEGREDO"], baixar=baixar_so("")) == 1
    captura = capsys.readouterr()
    assert captura.out.strip() == CODIGO + " (etapa: lista)" and captura.err == ""


def test_main_duas_vezes_devolve_zero_nas_duas(prov, tmp_path, capsys):
    argv = ["--destino", str(tmp_path / "rodas")]
    assert prov.main(argv, baixar=baixar_so("")) == 0
    assert prov.main(argv, baixar=baixar_so("")) == 0
    saidas = capsys.readouterr().out.split()
    assert saidas[0] == saidas[2] == "RODAS-PROVISIONADAS" and saidas[1] == saidas[3]


def test_duas_rodas_do_mesmo_requisito_sao_recusadas(prov, tmp_path):
    def com_duplicata(requisitos, pasta):
        baixar_so("")(requisitos, pasta)
        modelo = next(Path(pasta).glob("pluggy-*.whl"))
        shutil.copy(modelo, Path(pasta) / "pluggy-1.6.0-1-py3-none-any.whl")

    with pytest.raises(RuntimeError, match=r"etapa: hash"):
        prov.provisionar(None, str(tmp_path / "rodas"), com_duplicata)
    assert nomes(tmp_path) == []
