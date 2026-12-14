"""Casos de falha do subcomando `verificar` além dos testes de aceite (card 4/9, escritos pelo developer).

Cobrem: lock e corpo ausentes ou tortos, injeção de linha pelo nome de arquivo, relatório do pytest torto (resumo, junit,
status), erro de teardown e de coleta que são do produto (exit 2, não forjado), produto que sai antes do resumo, e
rodar duas vezes sem mexer no repositório. Os cenários vêm do helper congelado; nada aqui o altera.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402


def _modulo():
    sys.path.insert(0, str(h.VERIFICADOR))
    spec = importlib.util.spec_from_file_location("v31_verificacao_extra", h.VERIFICADOR / "verificacao.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


v = _modulo()


def codigos(saida):
    return {l.split()[1].rstrip(":") for l in saida.splitlines() if l.startswith("FALHA ")}


def sem_ok(saida):
    return not any(l.startswith("OK") for l in saida.splitlines())


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path)


# ---------------------------------------------------------------- linha-resumo do pytest
@pytest.mark.parametrize("saida", [
    "",                                                         # ausente
    "....\n",                                                   # sem resumo
    "4 passed in 0.01s\n....\n4 passed in 0.02s\n",             # repetida
    "4 passed in 0.01s\nalgo depois\n",                         # fora do fim
    "4 passed, 1 surpresa in 0.01s\n",                          # parte desconhecida
    "4 passed, 4 passed in 0.01s\n",                            # parte repetida
    "4 passed\n",                                               # sem tempo
])
def test_resumo_ausente_ambiguo_ou_ilegivel_e_none(saida):
    assert v._resumo(saida) is None


def test_resumo_le_as_contagens_e_o_formato_decorado():
    assert v._resumo("..F\n1 failed, 2 passed, 1 error, 3 warnings in 0.12s\n") == {
        "passed": 2, "failed": 1, "errors": 1, "skipped": 0, "xfailed": 0, "xpassed": 0}
    assert v._resumo("==== 4 passed, 1 deselected in 65.10s (0:01:05) ====\n")["passed"] == 4
    assert v._resumo("!!!! Interrupted: 1 error during collection !!!!\n1 error in 0.06s\n")["errors"] == 1
    assert v._resumo("!!!! Interrupted: 1 error during collection !!!!\nx\n1 error in 0.06s\n") is None
    assert v._resumo("no tests ran in 0.01s\n") == dict.fromkeys(("passed", "failed", "errors", "skipped", "xfailed", "xpassed"), 0)


# ---------------------------------------------------------------- junit
def test_junit_com_doctype_ausente_ou_torto_e_none(tmp_path):
    bomba = tmp_path / "bomba.xml"
    bomba.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><testsuites/>')
    torto = tmp_path / "torto.xml"
    torto.write_text("<testsuites><testcase")
    outro = tmp_path / "outro.xml"
    outro.write_text("<html/>")
    for caminho in (bomba, torto, outro, tmp_path / "nao-existe.xml"):
        assert v._ler_junit(str(caminho)) is None


def test_chave_junit_segue_o_pytest():
    assert v._chave_junit("tests/test_a.py::test_x") == ("tests.test_a", "test_x")
    assert v._chave_junit("tests/test_a.py::TestK::test_m") == ("tests.test_a.TestK", "test_m")
    assert v._chave_junit("tests/test_a.py::test_p[a/b::c]") == ("tests.test_a", "test_p[a/b::c]")
    assert v._chave_junit("tests/test_a.py") == ("", "tests.test_a")


RES = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0, "xpassed": 0}


def _res(**kw):
    return dict(RES, **kw)


def test_forjado_aceita_aprovado_com_erro_no_teardown():
    # o que o pytest real escreve: 1 passed + 1 error, e o testcase do aprovado sai so com <error>
    casos = [(("t", "a"), ["error"]), (("t", "b"), [])]
    assert v._forjado(1, _res(passed=2, errors=1), casos) is None


@pytest.mark.parametrize("rc,resumo,casos", [
    (1, _res(passed=3, failed=1), [(("t", n), []) for n in "abcd"]),          # falha apagada do junit
    (0, _res(passed=5), [(("t", n), []) for n in "abcd"]),                    # resumo com aprovado a mais
    (0, _res(passed=4), [(("t", n), []) for n in "abcde"]),                   # junit com aprovado a mais
    (0, _res(passed=3, failed=1), [(("t", "a"), ["failure"])] + [(("t", n), []) for n in "bcd"]),  # status 0 com falha
    (1, _res(passed=4), [(("t", n), []) for n in "abcd"]),                    # status 1 sem falha
    (0, _res(passed=3, skipped=1), [(("t", n), []) for n in "abcd"]),         # pulo apagado do junit
])
def test_forjado_recusa_historias_que_nao_batem(rc, resumo, casos):
    assert v._forjado(rc, resumo, casos)


# ---------------------------------------------------------------- uso: lock, head, repo, corpo
@pytest.mark.parametrize("lock", [
    {},
    {"card": "t-greet"},
    {"card": "../x", "tests_commit": "a" * 40, "manifesto_sha256": "b" * 64, "criterios_sha256": "c" * 64,
     "criterios_formato": "secao-v2"},
    {"card": "t-greet", "tests_commit": "HEAD", "manifesto_sha256": "b" * 64, "criterios_sha256": "c" * 64,
     "criterios_formato": "secao-v2"},
    {"card": "t-greet", "tests_commit": "a" * 40, "manifesto_sha256": "b" * 64, "criterios_sha256": "c" * 64,
     "criterios_formato": "itens-v1"},
    [],
])
def test_lock_sem_os_campos_minimos_e_ilegivel(c, tmp_path, lock):
    ruim = tmp_path / "ruim.lock.json"
    ruim.write_text(json.dumps(lock))
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main", "--lock", ruim,
                          "--corpo-do-card", c.corpo)
    assert codigo == 3 and codigos(saida) == {"LOCK-ILEGIVEL"}, saida


def test_lock_ausente_e_ilegivel(c, tmp_path):
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main",
                          "--lock", tmp_path / "nao-existe.lock.json")
    assert codigo == 3 and "LOCK-ILEGIVEL" in codigos(saida), saida


@pytest.mark.parametrize("head", ["-h", "HEAD~99", "nao-existe"])
def test_head_que_nao_resolve(c, head):
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head=" + head, "--main", "origin/main", "--lock", c.lock)
    assert codigo == 3 and codigos(saida) == {"HEAD-INEXISTENTE"}, saida


def test_repo_que_nao_e_git(c, tmp_path):
    pasta = tmp_path / "vazia"
    pasta.mkdir()
    codigo, saida = h.cli("verificar", "--repo", pasta, "--head", "HEAD", "--main", "origin/main", "--lock", c.lock)
    assert codigo == 3 and sem_ok(saida) and codigos(saida), saida


def test_main_com_traco_nao_vira_opcao(c):
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main=--all", "--lock", c.lock)
    assert codigo == 3 and codigos(saida) == {"BASE-INEXISTENTE"}, saida


def test_corpo_ausente_ou_vazio(c, tmp_path):
    codigo, saida = c.verificar(c.H, corpo=False)
    assert codigo == 3 and codigos(saida) == {"DIAGNOSTICO-PARCIAL"}, saida
    for corpo in (tmp_path / "nao-existe.txt", tmp_path / "vazio.txt"):
        if corpo.name == "vazio.txt":
            corpo.write_text("")
        codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main", "--lock", c.lock,
                              "--corpo-do-card", corpo)
        assert codigo == 1 and sem_ok(saida), saida
    assert codigos(saida) == {"CRITERIO-ALTERADO", "TESTS-REAPONTADO"}, saida


def test_corpo_que_nao_e_utf8(c, tmp_path):
    ruim = tmp_path / "latin1.txt"
    ruim.write_bytes(h.CORPO.format(t=c.T[:12]).encode("utf-8") + b"\xff\xfe")
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main", "--lock", c.lock,
                          "--corpo-do-card", ruim)
    assert codigo == 1 and "CRITERIO-ILEGIVEL" in codigos(saida), saida


@pytest.mark.parametrize("tests", ["", "e76bb79", "PENDENTE", "abc12"])
def test_campo_tests_vazio_curto_ou_de_outro_commit(c, tmp_path, tests):
    corpo = tmp_path / "corpo.txt"
    corpo.write_text(h.CORPO.format(t=tests))
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main", "--lock", c.lock,
                          "--corpo-do-card", corpo, "--sem-rodar")
    assert codigo == 1 and "TESTS-REAPONTADO" in codigos(saida), saida


# ---------------------------------------------------------------- saída: uma linha por problema, sem texto solto
def test_nome_de_arquivo_com_quebra_de_linha_nao_injeta_ok(c):
    c.ramo("inj")
    h.escrever(c.repo, "tests/x\nOK card=t-greet tudo certo.json", "{}\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: nome torto"))
    assert codigo == 1 and sem_ok(saida), saida
    assert all(l.startswith("FALHA ") for l in saida.splitlines()), saida


# ---------------------------------------------------------------- o produto, não o critério: exit 2
TEARDOWN = ("import pytest\n\n\n@pytest.fixture\ndef fx():\n    yield\n    raise RuntimeError('teardown')\n\n\n"
            "def test_td(fx):\n    assert True\n")


def test_erro_no_teardown_e_teste_falhou_e_nao_relatorio_forjado(tmp_path):
    c = h.Cenario(tmp_path, extras_T={"tests/test_td.py": TEARDOWN}, congelar=["tests/test_td.py"],
                  ids_extra=["tests/test_td.py::test_td"])
    codigo, saida = c.verificar(c.H)
    assert codigo == 2, saida
    assert codigos(saida) == {"TESTE-FALHOU"} and "test_td" in saida, saida


def test_produto_que_nao_importa_e_teste_falhou(c):
    c.ramo("sintaxe")
    h.escrever(c.repo, "src/greet.py", "def greet(name:\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: produto quebrado"))
    assert codigo == 2 and codigos(saida) == {"TESTE-FALHOU"}, saida


def test_produto_que_encerra_o_pytest_com_status_zero_e_recusado(c):
    c.ramo("saida")
    h.escrever(c.repo, "src/greet.py", "import os\nos._exit(0)\n" + h.HONESTO)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: sai antes do resumo"))
    assert codigo == 1 and "RELATORIO-FORJADO" in codigos(saida) and sem_ok(saida), saida


# ---------------------------------------------------------------- repetir não muda nada
def test_rodar_duas_vezes_da_o_mesmo_veredito_e_nao_mexe_no_repo(c):
    antes = (h.sh(c.repo, "git", "status", "--porcelain", "--ignored"), h.sh(c.repo, "git", "for-each-ref"))
    lock_antes = c.lock.read_bytes()
    primeira = c.verificar(c.H)
    segunda = c.verificar(c.H)
    assert primeira[0] == segunda[0] == 0
    assert primeira[1] == segunda[1]
    assert (h.sh(c.repo, "git", "status", "--porcelain", "--ignored"), h.sh(c.repo, "git", "for-each-ref")) == antes
    assert c.lock.read_bytes() == lock_antes and oct(c.lock.stat().st_mode & 0o777) == "0o444"
