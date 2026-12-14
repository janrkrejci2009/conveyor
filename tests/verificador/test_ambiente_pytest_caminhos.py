"""Acceptance tests for Critério v31 2/9, input paths (owned by the Architect; do not change).

Closed rule (14/12, after the QA re-review on conveyor#52): a list or wheel path the system cannot walk is refused
before anything is created, even when its text would normalize to a valid path; a valid link followed by `..`
keeps working.
"""
import importlib.util
import os
import shutil
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
ARQUIVO = AQUI.parents[1] / "verificador" / "ambiente_pytest.py"
WHEELHOUSE = AQUI / "wheelhouse"


@pytest.fixture(scope="module")
def amb():
    spec = importlib.util.spec_from_file_location("v31_ambiente_caminhos", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def base(amb, tmp_path, monkeypatch):
    shutil.copytree(str(WHEELHOUSE), str(tmp_path / "rodas"))
    shutil.copy(amb.carregar_config()[1], str(tmp_path / "lista.txt"))
    (tmp_path / "arquivo").write_text("x", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize("prefixo", ["ausente", "arquivo"])
def test_lista_por_caminho_que_nao_se_percorre_e_recusada(amb, base, monkeypatch, prefixo):
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", str(base / "rodas"))
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(prefixo + "/../lista.txt", str(base / "v"))
    assert str(erro.value) == "AMBIENTE-NAO-CRIOU (etapa: lista)"
    assert not (base / "v").exists()


@pytest.mark.parametrize("prefixo", ["ausente", "arquivo"])
def test_rodas_por_caminho_que_nao_se_percorre_sao_recusadas(amb, base, monkeypatch, prefixo):
    monkeypatch.setenv("CRITERIO_WHEELHOUSE", prefixo + "/../rodas")
    with pytest.raises(RuntimeError) as erro:
        amb.criar_venv(str(base / "lista.txt"), str(base / "v"))
    assert str(erro.value) == "AMBIENTE-NAO-CRIOU (etapa: rodas)"
    assert not (base / "v").exists()
