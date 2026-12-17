"""Card 9/9 (Critério v31): os casos de falha do medir_deteccao.py (testes do developer, lote sintético no tmp_path)."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
SCRIPT = RAIZ / "verificador" / "medir_deteccao.py"
LOTE = AQUI / "lote_objetivo"


def lado(objetivo, arquivo, teste, modulo):
    return {"objetivo": objetivo, "arquivos": [arquivo], "testes": [teste], "modulos": [modulo]}


PAR_ARQUIVO = {
    "id": "a1", "classe": "mesmo-arquivo", "rotulo": "substitui",
    "defeituoso": lado("GOAL: alfa bravo", "tests/t_um.py", "tests/t_um.py::um", "src/um.py"),
    "novo": lado("GOAL: charlie delta", "tests/t_um.py", "tests/t_um.py::dois", "src/dois.py"),
}
PAR_OUTRO = {
    "id": "o1", "classe": "controle", "rotulo": "outro",
    "defeituoso": lado("GOAL: alfa bravo", "tests/t_um.py", "tests/t_um.py::um", "src/um.py"),
    "novo": lado("GOAL: charlie delta", "tests/t_tres.py", "tests/t_tres.py::tres", "src/tres.py"),
}


def rodar(pasta, *extra):
    return subprocess.run([sys.executable, "-I", str(SCRIPT), "--lote", str(pasta), *extra], cwd=RAIZ,
                          capture_output=True, text=True, timeout=120)


def lote_em(tmp_path, pares):
    pasta = tmp_path / "lote"
    pasta.mkdir()
    (pasta / "lote.json").write_text(json.dumps(pares), encoding="utf-8")
    return pasta


def test_mede_um_lote_pequeno_e_conta_fp_e_fn_pelo_rotulo(tmp_path):
    novo_fn = copy.deepcopy(PAR_ARQUIVO)
    novo_fn.update(id="p1", classe="parafrase")
    novo_fn["novo"] = lado("GOAL: echo foxtrot", "tests/t_x.py", "tests/t_x.py::x", "src/x.py")
    r = rodar(lote_em(tmp_path, [PAR_ARQUIVO, PAR_OUTRO, novo_fn]), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {
        "pares": 3, "fp_total": 0, "fn_detectavel": 0, "fn_parafrase": 1,
        "classes": {"mesmo-arquivo": {"pares": 1, "fp": 0, "fn": 0}, "controle": {"pares": 1, "fp": 0, "fn": 0},
                    "parafrase": {"pares": 1, "fp": 0, "fn": 1}},
    }


def test_a_decisao_nao_depende_do_rotulo(tmp_path):
    invertido = copy.deepcopy(PAR_ARQUIVO)
    invertido["rotulo"] = "outro"          # o mesmo par com o rótulo trocado: detectado igual, agora conta como FP
    r = rodar(lote_em(tmp_path, [invertido]), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["classes"]["mesmo-arquivo"] == {"pares": 1, "fp": 1, "fn": 0}


def test_modulo_em_comum_detecta_mesmo_sem_arquivo_teste_nem_objetivo(tmp_path):
    par = copy.deepcopy(PAR_ARQUIVO)
    par.update(id="m1", classe="mesmo-modulo")
    par["novo"] = lado("GOAL: echo foxtrot", "tests/t_x.py", "tests/t_x.py::x", "src/um.py")
    r = rodar(lote_em(tmp_path, [par]), "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["classes"]["mesmo-modulo"]["fn"] == 0


def test_fn_na_classe_detectavel_sai_com_codigo_1_e_mostra_a_medida(tmp_path):
    par = copy.deepcopy(PAR_ARQUIVO)
    par["novo"] = lado("GOAL: echo foxtrot", "tests/t_x.py", "tests/t_x.py::x", "src/x.py")    # nada em comum
    r = rodar(lote_em(tmp_path, [par]))
    assert r.returncode == 1
    assert "FN detectável: 1" in r.stdout and "FALHA FN-DETECTAVEL" in r.stderr


def test_rodar_duas_vezes_da_a_mesma_saida_e_nao_grava_nada():
    antes = sorted(p.name for p in LOTE.iterdir())
    a, b = rodar(LOTE), rodar(LOTE)
    assert a.returncode == b.returncode == 0 and a.stdout == b.stdout
    assert sorted(p.name for p in LOTE.iterdir()) == antes


@pytest.mark.parametrize("conteudo", [
    None,                                            # sem lote.json
    "",                                              # vazio
    "{nao e json",                                   # malformado
    "{}",                                            # nao e lista
    "[]",                                            # lista vazia
    "[1]",                                           # par que nao e objeto
    json.dumps([{**PAR_ARQUIVO, "rotulo": "talvez"}]),            # rótulo desconhecido
    json.dumps([{k: v for k, v in PAR_ARQUIVO.items() if k != "classe"}]),
    json.dumps([{k: v for k, v in PAR_ARQUIVO.items() if k != "novo"}]),
    json.dumps([{**PAR_ARQUIVO, "novo": {"objetivo": "x", "arquivos": "tests/a.py", "testes": [], "modulos": []}}]),
    json.dumps([{**PAR_ARQUIVO, "novo": {"objetivo": 7, "arquivos": [], "testes": [], "modulos": []}}]),
    json.dumps([PAR_ARQUIVO, {**PAR_OUTRO, "defeituoso": None}]),  # o defeito no segundo par não vira medição parcial
])
def test_lote_ruim_falha_com_codigo_2_sem_imprimir_medida_nem_conteudo(tmp_path, conteudo):
    pasta = tmp_path / "lote"
    pasta.mkdir()
    if conteudo is not None:
        (pasta / "lote.json").write_text(conteudo, encoding="utf-8")
    r = rodar(pasta)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert r.stdout == ""
    assert r.stderr.startswith("FALHA LOTE-INVALIDO:") and "Traceback" not in r.stderr
    assert "alfa" not in r.stderr and "tests/t_um.py" not in r.stderr


def test_lote_que_nao_e_utf8_falha_com_codigo_2(tmp_path):
    pasta = tmp_path / "lote"
    pasta.mkdir()
    (pasta / "lote.json").write_bytes(b"\xff\xfe[")
    r = rodar(pasta)
    assert r.returncode == 2 and r.stdout == "" and "Traceback" not in r.stderr


def test_pasta_inexistente_falha_com_codigo_2(tmp_path):
    r = rodar(tmp_path / "nao-existe")
    assert r.returncode == 2 and r.stdout == "" and "Traceback" not in r.stderr
