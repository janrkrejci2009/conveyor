"""Card 9/9 (Critério v31), rodada 1 do QA: o nome da classe sai em UMA linha; classe com quebra de linha ou controle é lote inválido."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
SCRIPT = RAIZ / "verificador" / "medir_deteccao.py"

PAR = {
    "id": "a1", "classe": "mesmo-arquivo", "rotulo": "substitui",
    "defeituoso": {"objetivo": "GOAL: alfa bravo", "arquivos": ["tests/t_um.py"], "testes": ["tests/t_um.py::um"], "modulos": ["src/um.py"]},
    "novo": {"objetivo": "GOAL: charlie delta", "arquivos": ["tests/t_um.py"], "testes": ["tests/t_um.py::dois"], "modulos": ["src/dois.py"]},
}


def rodar(tmp_path, pares, *extra):
    pasta = tmp_path / "lote"
    pasta.mkdir(exist_ok=True)
    (pasta / "lote.json").write_text(json.dumps(pares), encoding="utf-8")
    return subprocess.run([sys.executable, "-I", str(SCRIPT), "--lote", str(pasta), *extra], cwd=RAIZ,
                          capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("classe", ["mesmo\narquivo", "mesmo\rarquivo", "mesmo\x1b[31marquivo", "mesmo\u2028arquivo", "a\tb"])
@pytest.mark.parametrize("extra", [(), ("--json",)])
def test_classe_com_quebra_de_linha_ou_controle_e_lote_invalido(tmp_path, classe, extra):
    par = copy.deepcopy(PAR)
    par["classe"] = classe
    r = rodar(tmp_path, [par], *extra)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert r.stdout == ""
    assert "FALHA" in r.stderr and "Traceback" not in r.stderr
    assert "arquivo" not in r.stderr and "\x1b" not in r.stderr    # só a categoria, nunca o conteúdo


def test_classe_normal_continua_em_uma_linha(tmp_path):
    r = rodar(tmp_path, [PAR])
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[1] == "- mesmo-arquivo: pares=1 FP=0 FN=0"
