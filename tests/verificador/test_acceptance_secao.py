"""Card 1/9 (Critério v31): a seção ACCEPTANCE v2 (verificador/acceptance.py). Testes de aceite do Architect."""
import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
VERIFICADOR = RAIZ / "verificador"
ARQUIVO = VERIFICADOR / "acceptance.py"

BASE = "GOAL: g\nSCOPE: s\nOUT OF SCOPE: o\nACCEPTANCE:\n- a\n- b\nFAKES: None\nTESTS: cafe123\nVERIFY: v\n"


@pytest.fixture(scope="module")
def acc():
    assert ARQUIVO.is_file(), f"falta {ARQUIVO}"
    spec = importlib.util.spec_from_file_location("v31_acceptance_sob_teste", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def hash_de(acc, corpo):
    return acc.hash_secao(acc.secao_acceptance(corpo))


# a) os casos B15: item indentado, `- CSV: x` e linha solta ficam DENTRO do texto e mudam o hash
def test_b15_item_indentado_fica_dentro_e_muda_o_hash(acc):
    corpo = BASE.replace("- b\n", "- b\n  - sub-item\n")
    assert "  - sub-item" in acc.secao_acceptance(corpo)
    assert hash_de(acc, corpo) != hash_de(acc, BASE)


def test_b15_item_csv_nao_corta_a_secao(acc):
    corpo = BASE.replace("- b\n", "- b\n- CSV: x\n- c\n")
    texto = acc.secao_acceptance(corpo)
    assert "- CSV: x" in texto and "- c" in texto
    assert hash_de(acc, corpo) != hash_de(acc, BASE)


def test_b15_linha_solta_fica_dentro_e_muda_o_hash(acc):
    corpo = BASE.replace("- b\n", "- b\nlinha solta\n")
    assert "linha solta" in acc.secao_acceptance(corpo)
    assert hash_de(acc, corpo) != hash_de(acc, BASE)


# b) dois cabeçalhos ACCEPTANCE: ambíguo
def test_dois_cabecalhos_acceptance_levanta_criterio_ilegivel(acc):
    corpo = BASE + "ACCEPTANCE:\n- outro\n"
    with pytest.raises(acc.CriterioIlegivel):
        acc.secao_acceptance(corpo)


# c) só fim de linha e espaço/tab no fim da linha são normalizados; linha em branco no meio muda
def test_crlf_cr_e_espaco_no_fim_nao_mudam_o_hash(acc):
    esperado = hash_de(acc, BASE)
    assert hash_de(acc, BASE.replace("\n", "\r\n")) == esperado
    assert hash_de(acc, BASE.replace("\n", "\r")) == esperado
    assert hash_de(acc, BASE.replace("- a\n", "- a   \n").replace("- b\n", "- b\t\n")) == esperado


def test_linha_em_branco_no_meio_muda_o_hash(acc):
    assert hash_de(acc, BASE.replace("- a\n- b\n", "- a\n\n- b\n")) != hash_de(acc, BASE)


def test_linha_em_branco_no_fim_da_secao_nao_muda_o_hash(acc):
    assert hash_de(acc, BASE.replace("- b\n", "- b\n\n\n")) == hash_de(acc, BASE)


def test_o_texto_da_secao_comeca_no_cabecalho_e_vai_ate_o_ultimo_item(acc):
    assert acc.secao_acceptance(BASE) == "ACCEPTANCE:\n- a\n- b"


def test_hash_e_sha256_hex_do_texto_utf8(acc):
    import hashlib
    texto = acc.secao_acceptance(BASE)
    assert acc.hash_secao(texto) == hashlib.sha256(texto.encode("utf-8")).hexdigest()


# d) a seção termina só em campo conhecido na coluna 0
@pytest.mark.parametrize("campo", ["GOAL", "SCOPE", "OUT OF SCOPE", "FAKES", "TESTS", "VERIFY", "CONTEXT", "REVIEWER", "FORBIDDEN"])
def test_secao_termina_em_campo_conhecido_na_coluna_zero(acc, campo):
    corpo = f"ACCEPTANCE:\n- a\n{campo}: valor\n- fora\n"
    assert acc.secao_acceptance(corpo) == "ACCEPTANCE:\n- a"


@pytest.mark.parametrize("linha", ["  TESTS: x", "  \tFAKES: x", "\tVERIFY: x", "- TESTS: x", "- GOAL: x"])
def test_campo_indentado_ou_em_lista_nao_termina_a_secao(acc, linha):
    corpo = f"ACCEPTANCE:\n- a\n{linha}\n- depois\nFAKES: None\n"
    texto = acc.secao_acceptance(corpo)
    assert "- depois" in texto
    assert hash_de(acc, corpo) != hash_de(acc, "ACCEPTANCE:\n- a\n- depois\nFAKES: None\n")


# e) sem ACCEPTANCE: vazio
def test_sem_acceptance_devolve_texto_vazio(acc):
    assert acc.secao_acceptance("GOAL: g\nSCOPE: s\n") == ""


# itens_da_secao
def test_itens_da_secao(acc):
    texto = acc.secao_acceptance("ACCEPTANCE:\n- a\n- b\n  continua\n1. numerado\nlinha solta\nFAKES: None\n")
    assert acc.itens_da_secao(texto) == ["a", "b continua", "numerado", "linha solta"]


def test_itens_da_secao_vazia_nao_tem_itens(acc):
    assert acc.itens_da_secao(acc.secao_acceptance("ACCEPTANCE:\nFAKES: None\n")) == []


# g) campo_tests
def test_campo_tests_le_a_linha_na_coluna_zero(acc):
    assert acc.campo_tests(BASE) == "cafe123"


def test_campo_tests_ignora_item_dentro_do_acceptance(acc):
    corpo = "ACCEPTANCE:\n- TESTS: cafe123\n- b\nFAKES: None\n"
    assert acc.campo_tests(corpo) == ""
    corpo2 = corpo + "TESTS: beef456\n"
    assert acc.campo_tests(corpo2) == "beef456"


def test_dois_campos_tests_levanta_criterio_ilegivel(acc):
    with pytest.raises(acc.CriterioIlegivel):
        acc.campo_tests(BASE + "TESTS: beef456\n")


def test_sem_campo_tests_devolve_vazio(acc):
    assert acc.campo_tests("GOAL: g\nACCEPTANCE:\n- a\n") == ""


# f) roda com `python -I`, sem o conveyor no sys.path
def test_importa_com_python_isolado_sem_o_conveyor(acc):
    codigo = (
        "import sys\n"
        f"sys.path.insert(0, {str(VERIFICADOR)!r})\n"
        "import acceptance\n"
        "assert not [m for m in sys.modules if m == 'conveyor' or m.startswith('conveyor.')], 'importou o conveyor'\n"
        "assert acceptance.secao_acceptance('ACCEPTANCE:\\n- a\\n') == 'ACCEPTANCE:\\n- a'\n"
        "print('ok')\n"
    )
    feito = subprocess.run([sys.executable, "-I", "-c", codigo], capture_output=True, text=True, cwd="/")
    assert feito.returncode == 0, feito.stdout + feito.stderr
    assert feito.stdout.strip() == "ok"


def test_o_modulo_nao_importa_o_conveyor():
    arvore = ast.parse(ARQUIVO.read_text(encoding="utf-8"))
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            assert not any(a.name.split(".")[0] == "conveyor" for a in no.names)
        if isinstance(no, ast.ImportFrom):
            assert (no.module or "").split(".")[0] != "conveyor" and no.level == 0


# h) gramática do Python 3.9
def test_modulo_parseia_como_python_3_9():
    ast.parse(ARQUIVO.read_text(encoding="utf-8"), feature_version=(3, 9))
