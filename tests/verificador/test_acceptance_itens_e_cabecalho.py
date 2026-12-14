"""Card 1/9 (Critério v31), QA round 1: indented items count as items, and only `NAME:` is a field header."""
import importlib.util
from pathlib import Path

import pytest

ARQUIVO = Path(__file__).resolve().parents[2] / "verificador" / "acceptance.py"


@pytest.fixture(scope="module")
def acc():
    spec = importlib.util.spec_from_file_location("v31_acceptance_extra", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def test_item_indentado_com_marcador_e_um_item_proprio(acc):
    corpo = "ACCEPTANCE:\n- a\n  - b\n  continua\nFAKES: None\n"
    assert acc.itens_da_secao(acc.secao_acceptance(corpo)) == ["a", "b continua"]


def test_linha_indentada_sem_marcador_continua_o_item_anterior(acc):
    corpo = "ACCEPTANCE:\n- a\n  mais da a\n\t- b\nFAKES: None\n"
    assert acc.itens_da_secao(acc.secao_acceptance(corpo)) == ["a mais da a", "b"]


def test_espaco_antes_dos_dois_pontos_nao_e_cabecalho_acceptance(acc):
    corpo = "ACCEPTANCE:\n- a\nACCEPTANCE : texto\n- b\nFAKES: None\n"
    texto = acc.secao_acceptance(corpo)
    assert texto == "ACCEPTANCE:\n- a\nACCEPTANCE : texto\n- b"


@pytest.mark.parametrize("campo", ["TESTS", "FAKES", "GOAL", "VERIFY"])
def test_espaco_antes_dos_dois_pontos_nao_termina_a_secao(acc, campo):
    corpo = "ACCEPTANCE:\n- a\n%s : x\n- b\nFAKES: None\n" % campo
    assert acc.secao_acceptance(corpo).endswith("%s : x\n- b" % campo)


def test_campo_tests_com_espaco_antes_dos_dois_pontos_nao_conta(acc):
    assert acc.campo_tests("ACCEPTANCE:\n- a\nTESTS : x\nTESTS: cafe123\n") == "cafe123"


def test_continuacao_do_texto_do_cabecalho_nao_vira_item_extra(acc):
    corpo = "ACCEPTANCE: a\n  continua\n- b\nFAKES: None\n"
    assert acc.itens_da_secao(acc.secao_acceptance(corpo)) == ["a continua", "b"]


def test_texto_do_cabecalho_sem_continuacao_segue_como_primeiro_item(acc):
    corpo = "ACCEPTANCE: a\n- b\nFAKES: None\n"
    assert acc.itens_da_secao(acc.secao_acceptance(corpo)) == ["a", "b"]


def test_linha_solta_depois_do_cabecalho_vazio_e_item_proprio(acc):
    corpo = "ACCEPTANCE:\nsolta\n- b\nFAKES: None\n"
    assert acc.itens_da_secao(acc.secao_acceptance(corpo)) == ["solta", "b"]
