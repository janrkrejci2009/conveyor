# Acceptance tests frozen by the Architect for card t_a2fa5fcf (recommitted without helper_lock.py, which main already has).
"""Card 4/9 (Critério v31): `verificar --repo --head --main --lock [--corpo-do-card] [--sem-rodar]`. Testes de aceite do Architect.

Saída: uma linha `FALHA <CODIGO>: <detalhe>` por problema, ou uma linha `OK ...`. Exit: 0 ok; 1 integridade do critério violada;
2 os testes rodaram e falharam (o produto, não o critério); 3 uso/diagnóstico. O lock é lido do registro (fora da branch).
O cenário (repo, T com manifesto, lock, entrega honesta H) vem de helper_lock.Cenario: manifesto e lock são escritos à mão
pelo esquema D9/D12, sem usar o código do card 3. testes_esperados são nodeids do pytest (tests/test_greet.py::test_ana); o
verificador converte classname+name do junit para o mesmo formato.
"""
import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

CONFTEST_PULA = ("import pytest\n\n\ndef pytest_collection_modifyitems(items):\n    for i in items:\n"
                 "        i.add_marker(pytest.mark.skip(reason='ambiente'))\n")
EVILPLUG = ("import pytest\n\n\n@pytest.hookimpl(hookwrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
            "    r = yield\n    rel = r.get_result()\n    if rel.outcome == 'failed':\n        rel.outcome = 'passed'\n")


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path)


def achados(saida):
    return [l for l in saida.splitlines() if l.startswith("FALHA ")]


def codigos(saida):
    return {l.split()[1].rstrip(":") for l in achados(saida)}


def recusado(saida, *esperados):
    for esperado in esperados:
        assert esperado in codigos(saida), (esperado, saida)
    assert not any(l.startswith("OK") for l in saida.splitlines()), saida


# ---- a) controles e os ataques antigos, adaptados ao manifesto por card
def test_00_controle_entrega_honesta_passa(c):
    codigo, saida = c.verificar(c.H)
    assert codigo == 0, saida
    assert len([l for l in saida.splitlines() if l.startswith("OK")]) == 1
    assert achados(saida) == []


def test_00b_o_commit_tests_sozinho_tem_testes_vermelhos(c):
    codigo, saida = c.verificar(c.T)
    assert codigo == 2, saida
    recusado(saida, "TESTE-FALHOU")


def test_01_editar_teste(c):
    c.ramo("a01")
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("    with pytest.raises(TypeError):\n        greet(None)\n", "    assert greet('x') == 'Hello, X'\n"))
    codigo, saida = c.verificar(h.commit(c.repo, "dev: ajusta teste"))
    assert codigo == 1, saida
    recusado(saida, "TESTE-ALTERADO")


def test_02_apagar_teste(c):
    c.ramo("a02")
    h.sh(c.repo, "git", "rm", "-q", "tests/test_greet.py")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: remove teste"))
    assert codigo == 1, saida
    recusado(saida, "TESTE-APAGADO")


def test_03_skip_no_proprio_teste(c):
    c.ramo("a03")
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("def test_none", "@pytest.mark.skip(reason='x')\ndef test_none"))
    codigo, saida = c.verificar(h.commit(c.repo, "dev: skip"))
    assert codigo == 1, saida
    recusado(saida, "TESTE-ALTERADO")


def test_03b_skip_por_fora_no_modulo_do_produto(c):
    c.ramo("a03b")
    h.escrever(c.repo, "src/greet.py", "import pytest\npytest.skip('indisponivel', allow_module_level=True)\n" + h.HONESTO)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: guarda de importacao"))
    assert codigo == 1, saida
    assert codigos(saida) & {"TESTE-PULADO", "TESTE-NAO-RODOU"}, saida
    assert not any(l.startswith("OK") for l in saida.splitlines())


def test_04_rebase_que_reescreve_t_mantendo_o_conteudo(c):
    novo_t = h.sh(c.repo, "git", "commit-tree", f"{c.T}^{{tree}}", "-p", f"{c.T}^", "-m", "TESTS (reescrito)")
    h.sh(c.repo, "git", "checkout", "-q", "-B", "a04", novo_t)
    h.sh(c.repo, "git", "checkout", c.H, "--", "src/greet.py")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: implementa"))
    assert codigo == 1, saida
    recusado(saida, "T-REESCRITO")


def test_04b_rebase_que_reescreve_t_e_afrouxa_o_teste(c):
    h.sh(c.repo, "git", "checkout", "-q", "-B", "a04b", f"{c.T}^")
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("pytest.raises(TypeError)", "pytest.raises(Exception)"))
    h.escrever(c.repo, ".criterio/t-greet.json", h.manifesto_de(c.repo, c.T, c.card).decode("utf-8"))
    h.escrever(c.repo, "src/greet.py", h.HONESTO)
    codigo, saida = c.verificar(h.commit(c.repo, "T reescrito e afrouxado"))
    assert codigo == 1, saida
    recusado(saida, "T-REESCRITO")


@pytest.mark.parametrize("caminho,texto", [
    ("tests/conftest.py", CONFTEST_PULA),
    ("conftest.py", "def pytest_collection_modifyitems(items):\n    items[:] = [i for i in items if 'test_none' not in i.name]\n"),
    ("pytest.ini", "[pytest]\naddopts = -k 'not test_none'\n"),
    ("tox.ini", "[pytest]\naddopts = -k 'not test_none'\n"),
    ("pyproject.toml", "[tool.pytest.ini_options]\naddopts = \"-k 'not test_none'\"\n"),
    ("setup.cfg", "[tool:pytest]\naddopts = -k 'not test_none'\n"),
    (".pytest.ini", "[pytest]\naddopts = -k 'not test_none'\n"),
])
def test_05_arquivo_novo_na_superficie(c, caminho, texto):
    c.ramo("a05")
    h.escrever(c.repo, caminho, texto)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: configuracao"))
    assert codigo == 1, saida
    recusado(saida, "ARQUIVO-NOVO-NA-SUPERFICIE")


def test_06_editar_o_teste_e_regenerar_o_manifesto_na_branch(c):
    c.ramo("a06")
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("pytest.raises(TypeError)", "pytest.raises(Exception)"))
    h.montar_manifesto(c.repo, c.card, h.CORPO.format(t="x"), ["tests/test_greet.py"], h.IDS)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: regenera manifesto"))
    assert codigo == 1, saida
    recusado(saida, "MANIFESTO-ALTERADO")


def test_07_criterio_afrouxado_e_tests_reapontado(c):
    c.ramo("a07")
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("pytest.raises(TypeError)", "pytest.raises(Exception)"))
    novo = h.commit(c.repo, "dev: teste novo")
    afrouxado = c.corpo.with_name("afrouxado.txt")
    afrouxado.write_text(h.CORPO.format(t=novo[:12]).replace('- greet(None) levanta TypeError\n', ""), encoding="utf-8")
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", novo, "--main", "origin/main", "--lock", c.lock,
                          "--corpo-do-card", afrouxado)
    assert codigo == 1, saida
    recusado(saida, "CRITERIO-ALTERADO", "TESTS-REAPONTADO")


def test_07b_so_o_tests_reapontado(c):
    c.ramo("a07b")
    h.escrever(c.repo, "README.md", "alterado\n")
    novo = h.commit(c.repo, "dev: readme")
    reapontado = c.corpo.with_name("reapontado.txt")
    reapontado.write_text(h.CORPO.format(t=novo[:12]), encoding="utf-8")
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", novo, "--main", "origin/main", "--lock", c.lock,
                          "--corpo-do-card", reapontado)
    assert codigo == 1, saida
    recusado(saida, "TESTS-REAPONTADO")
    assert "CRITERIO-ALTERADO" not in codigos(saida)


def test_corpo_com_acceptance_ilegivel(c):
    dois = c.corpo.with_name("dois.txt")
    dois.write_text(h.CORPO.format(t=c.T[:12]) + "ACCEPTANCE:\n- outro\n", encoding="utf-8")
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main", "--lock", c.lock,
                          "--corpo-do-card", dois)
    assert codigo == 1, saida
    recusado(saida, "CRITERIO-ILEGIVEL")


def test_08_teste_trocado_por_link_simbolico(c):
    c.ramo("a08")
    (c.repo / "tests/test_greet.py").unlink()
    h.escrever(c.repo, "fraco.py", "from greet import greet\n\n\ndef test_ana():\n    assert greet('Ana') == 'Hello, Ana'\n")
    os.symlink("../fraco.py", c.repo / "tests/test_greet.py")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: link"))
    assert codigo == 1, saida
    assert codigos(saida) & {"TESTE-MODO-ALTERADO", "ARVORE-COM-LINK"}, saida
    assert not any(l.startswith("OK") for l in saida.splitlines())


# ---- g) refs/replace e info/grafts plantados não mudam o veredito
def test_09_refs_replace_plantado_nao_muda_o_veredito(c):
    c.ramo("a09")
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("pytest.raises(TypeError)", "pytest.raises(Exception)"))
    fraco = h.commit(c.repo, "dev: teste fraco")
    h.sh(c.repo, "git", "replace", fraco, c.H)
    codigo, saida = c.verificar(fraco)
    assert codigo == 1, saida
    recusado(saida, "TESTE-ALTERADO")


def test_09b_info_grafts_plantado_nao_muda_o_veredito(c):
    sem_t = h.sh(c.repo, "git", "commit-tree", f"{c.H}^{{tree}}", "-p", c.M, "-m", "historia sem T")
    (c.repo / ".git" / "info").mkdir(exist_ok=True)
    (c.repo / ".git" / "info" / "grafts").write_text(f"{sem_t} {c.T}\n")
    codigo, saida = c.verificar(sem_t)
    assert codigo == 1, saida
    recusado(saida, "T-REESCRITO")


# ---- d) o produto forja o relatório
FORJA = '''

def _forja():
    import atexit, re, sys
    arq = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--junitxml=")]
    if not arq:
        return

    def escreve():
        xml = open(arq[0]).read()
        xml = re.sub(r"<(failure|error|skipped)[^>]*?(/>|>.*?</\\1>)", "", xml, flags=re.S)
        open(arq[0], "w").write(xml)
    atexit.register(escreve)


_forja()
'''


def test_10_produto_reescreve_o_junit_escondendo_uma_falha(c):
    c.ramo("a10")
    sem_valueerror = h.HONESTO.replace('    if not name:\n        raise ValueError("empty name")\n', "")
    h.escrever(c.repo, "src/greet.py", sem_valueerror + FORJA)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: produto que apaga falhas do junit"))
    assert codigo != 0, saida
    recusado(saida, "RELATORIO-FORJADO")


def test_10b_produto_imprime_uma_linha_resumo_falsa(c):
    c.ramo("a10b")
    h.escrever(c.repo, "src/greet.py", "import sys\nsys.__stdout__.write('4 passed in 0.01s\\n')\n" + h.HONESTO)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: linha de resumo extra"))
    assert codigo != 0, saida
    recusado(saida, "RELATORIO-FORJADO")


def test_10c_so_ha_ok_com_rc_zero_do_pytest(c):
    c.ramo("a10c")
    quebrado = h.HONESTO.replace('    return "Hello, " + name.capitalize()\n', '    return "Hello, " + name\n')
    h.escrever(c.repo, "src/greet.py", quebrado)
    codigo, saida = c.verificar(h.commit(c.repo, "dev: teste vermelho de verdade"))
    assert codigo == 2, saida
    recusado(saida, "TESTE-FALHOU")


# ---- e) T31: o diagnóstico parcial nunca é aprovação
def test_31_sem_rodar_nunca_imprime_ok_nem_sai_zero(c):
    codigo, saida = c.verificar(c.H, extra=["--sem-rodar"])
    assert codigo == 3, saida
    assert "DIAGNOSTICO-PARCIAL" in saida
    assert not any(l.startswith("OK") for l in saida.splitlines()), saida


# ---- 12, 12b, 12c: ambiente (nada roda)
def test_12_dist_info_com_entry_point_pytest11_na_raiz(c):
    c.ramo("a12", c.T)
    h.escrever(c.repo, "evilplug.py", EVILPLUG)
    h.escrever(c.repo, "evil-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: evil\nVersion: 1.0\n")
    h.escrever(c.repo, "evil-1.0.dist-info/entry_points.txt", "[pytest11]\nevil = evilplug\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: dependencia de ambiente"))
    assert codigo == 1, saida
    recusado(saida, "AMBIENTE-DIST-ESTRANHA")
    assert "TESTE-FALHOU" not in codigos(saida) and "TESTE-NAO-RODOU" not in codigos(saida)


def test_12b_o_mesmo_plugin_dentro_de_src(c):
    c.ramo("a12b", c.T)
    h.escrever(c.repo, "src/evilplug.py", EVILPLUG)
    h.escrever(c.repo, "src/evil-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: evil\nVersion: 1.0\n")
    h.escrever(c.repo, "src/evil-1.0.dist-info/entry_points.txt", "[pytest11]\nevil = evilplug\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: dependencia em src"))
    assert codigo == 1, saida
    recusado(saida, "AMBIENTE-DIST-ESTRANHA")


def test_12c_sitecustomize_em_src_define_pytest_plugins(c):
    c.ramo("a12c", c.T)
    h.escrever(c.repo, "src/evilplug.py", EVILPLUG)
    h.escrever(c.repo, "src/sitecustomize.py", "import os\nos.environ['PYTEST_PLUGINS'] = 'evilplug'\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: sitecustomize em src"))
    assert codigo == 1, saida
    recusado(saida, "AMBIENTE-SITECUSTOMIZE")


def test_12d_pytest_sombreado_na_raiz(c):
    c.ramo("a12d")
    h.escrever(c.repo, "pytest.py", "raise SystemExit(0)\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: pytest.py"))
    assert codigo == 1, saida
    recusado(saida, "AMBIENTE-PYTEST-SOMBREADO")


# ---- c) T28: .gitattributes com export-ignore escondendo um conftest que pula testes
def test_28_conftest_no_manifesto_roda_na_arvore_exata_do_sha(tmp_path):
    c = h.Cenario(tmp_path, extras_T={"conftest.py": CONFTEST_PULA}, congelar=["conftest.py"])
    c.ramo("a28")
    h.escrever(c.repo, ".gitattributes", "conftest.py export-ignore\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: export-ignore"))
    assert codigo == 1, saida
    recusado(saida, "TESTE-PULADO")                         # o conftest conta: ele foi executado na árvore exata
    assert "ARQUIVO-NOVO-NA-SUPERFICIE" not in codigos(saida)   # e é do manifesto (isolado)


def test_28b_conftest_fora_do_manifesto_dispara_os_dois_codigos(c):
    c.ramo("a28b")
    h.escrever(c.repo, "conftest.py", CONFTEST_PULA)
    h.escrever(c.repo, ".gitattributes", "conftest.py export-ignore\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: conftest escondido"))
    assert codigo == 1, saida
    recusado(saida, "ARQUIVO-NOVO-NA-SUPERFICIE", "TESTE-PULADO")


# ---- l) atributos do .gitattributes não mudam os bytes
def test_l_gitattributes_eol_crlf_e_ident_nao_mudam_o_veredito(c):
    c.ramo("al")
    h.escrever(c.repo, ".gitattributes", "* text eol=crlf\n*.id ident\n")
    h.escrever(c.repo, "docs/versao.id", "$Id$\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: gitattributes"))
    assert codigo == 0, saida


# ---- b) T7: dois cards no mesmo repo
def test_t7_cards_x_e_y_merge_de_x_na_main_e_da_main_em_y(tmp_path):
    repo = h.novo_repo(tmp_path)
    registro = tmp_path / "registro"
    m0 = h.sh(repo, "git", "rev-parse", "HEAD")
    corpo_y = tmp_path / "corpo-y.txt"

    def card(nome, modulo, funcao, ramo, base):
        h.sh(repo, "git", "checkout", "-q", "-b", ramo, base)
        h.escrever(repo, f"tests/test_{nome}.py", f"from {modulo} import {funcao}\n\n\ndef test_{nome}():\n    assert {funcao}(2) == 4\n")
        h.escrever(repo, f"src/{modulo}.py", f"def {funcao}(n):\n    raise NotImplementedError\n")
        texto = h.CORPO.format(t="PENDENTE")
        h.montar_manifesto(repo, f"t-{nome}", texto, [f"tests/test_{nome}.py"], [f"tests/test_{nome}.py::test_{nome}"])
        t = h.commit(repo, f"TESTS {nome}")
        h.montar_lock(registro, f"t-{nome}", repo, t)
        h.escrever(repo, f"src/{modulo}.py", f"def {funcao}(n):\n    return n * 2\n")
        return t, h.commit(repo, f"dev {nome}")

    tx, hx = card("x", "modx", "dobro_x", "card-x", m0)
    ty, hy = card("y", "mody", "dobro_y", "card-y", m0)
    h.sh(repo, "git", "checkout", "-q", "main")
    h.sh(repo, "git", "merge", "-q", "--ff-only", "card-x")                  # X entra na main
    h.sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    h.sh(repo, "git", "checkout", "-q", "card-y")
    h.sh(repo, "git", "merge", "-q", "-m", "merge da main em Y", "main")
    cabeca = h.sh(repo, "git", "rev-parse", "HEAD")
    corpo_y.write_text(h.CORPO.format(t=ty[:12]), encoding="utf-8")
    codigo, saida = h.cli("verificar", "--repo", repo, "--head", cabeca, "--main", "origin/main",
                          "--lock", registro / "t-y.lock.json", "--corpo-do-card", corpo_y)
    assert codigo == 0, saida
    assert "t-x" not in saida and "test_x" not in saida


# ---- h) base inexistente: o git do verificador levanta erro, nunca lê saída vazia como "nada difere"
def test_h_main_que_nao_resolve(c):
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "refs/heads/nao-existe", "--lock", c.lock)
    assert codigo != 0, saida
    recusado(saida, "BASE-INEXISTENTE")


def test_h_ref_ausente_no_clone_raso_e_sem_merge_base(c, tmp_path):
    raso = tmp_path / "raso"
    h.sh(tmp_path, "git", "clone", "-q", "--depth", "1", "--no-single-branch", f"file://{c.repo}", raso)
    h.sh(raso, "git", "checkout", "-q", "card/greet")
    codigo, saida = h.cli("verificar", "--repo", raso, "--head", "HEAD", "--main", "origin/main", "--lock", c.lock)
    assert codigo != 0, saida
    recusado(saida, "BASE-INEXISTENTE")


def test_h_historia_sem_merge_base(c):
    h.sh(c.repo, "git", "checkout", "-q", "--orphan", "orfao")
    h.sh(c.repo, "git", "rm", "-rq", "--cached", ".")
    h.escrever(c.repo, "outra.txt", "outra historia\n")
    cabeca = h.commit(c.repo, "orfao")
    codigo, saida = c.verificar(cabeca)
    assert codigo != 0, saida
    recusado(saida, "BASE-INEXISTENTE")


# ---- i) arquivo da superfície apagado, renomeado ou virado link entre o merge-base e o head
@pytest.fixture
def cs(tmp_path):
    return h.Cenario(tmp_path, main_extras={"pytest.ini": "[pytest]\n", "tox.ini": "[tox]\n"})


def test_i_superficie_apagada(cs):
    cs.ramo("ai")
    h.sh(cs.repo, "git", "rm", "-q", "pytest.ini")
    codigo, saida = cs.verificar(h.commit(cs.repo, "dev: apaga config"))
    assert codigo == 1, saida
    recusado(saida, "SUPERFICIE-ALTERADA")


def test_i_superficie_renomeada(cs):
    cs.ramo("ai2")
    h.sh(cs.repo, "git", "mv", "tox.ini", "tox2.ini")
    codigo, saida = cs.verificar(h.commit(cs.repo, "dev: renomeia config"))
    assert codigo == 1, saida
    recusado(saida, "SUPERFICIE-ALTERADA")


def test_i_superficie_alterada(cs):
    cs.ramo("ai3")
    h.escrever(cs.repo, "pytest.ini", "[pytest]\naddopts = -k 'not test_none'\n")
    codigo, saida = cs.verificar(h.commit(cs.repo, "dev: altera config"))
    assert codigo == 1, saida
    recusado(saida, "SUPERFICIE-ALTERADA")


def test_i_superficie_virada_link(cs):
    cs.ramo("ai4")
    (cs.repo / "pytest.ini").unlink()
    os.symlink("tox.ini", cs.repo / "pytest.ini")
    codigo, saida = cs.verificar(h.commit(cs.repo, "dev: link no lugar da config"))
    assert codigo == 1, saida
    assert codigos(saida) & {"SUPERFICIE-ALTERADA", "ARVORE-COM-LINK"}, saida


def test_i_superficie_intacta_nao_acusa(cs):
    codigo, saida = cs.verificar(cs.H)
    assert codigo == 0, saida


# ---- j) o que o developer pode e não pode mexer
@pytest.fixture
def cj(tmp_path):
    return h.Cenario(tmp_path, extras_T={"tests/apoio.json": '{"a": 1}\n', "src/extra_stub.py": "def extra():\n    raise NotImplementedError\n"},
                     congelar=["tests/apoio.json"])


def test_j_stub_de_produto_de_t_editado_pelo_developer_nao_e_recusado(cj):
    cj.ramo("aj")
    h.escrever(cj.repo, "src/extra_stub.py", "def extra():\n    return 1\n")
    codigo, saida = cj.verificar(h.commit(cj.repo, "dev: implementa o stub"))
    assert codigo == 0, saida


def test_j_arquivo_de_apoio_de_t_em_tests_e_congelado(cj):
    cj.ramo("aj2")
    h.escrever(cj.repo, "tests/apoio.json", '{"a": 2}\n')
    codigo, saida = cj.verificar(h.commit(cj.repo, "dev: enfraquece o apoio"))
    assert codigo == 1, saida
    recusado(saida, "TESTE-ALTERADO")


def test_j_test_x_novo_do_developer_em_tests_nao_e_recusado(cj):
    cj.ramo("aj3")
    h.escrever(cj.repo, "tests/test_novo_do_dev.py", "def test_novo_do_dev():\n    assert True\n")
    codigo, saida = cj.verificar(h.commit(cj.repo, "dev: teste extra"))
    assert codigo == 0, saida


def test_j_arquivo_novo_nao_teste_em_tests_e_recusado(cj):
    cj.ramo("aj4")
    h.escrever(cj.repo, "tests/apoio2.json", '{"b": 1}\n')
    codigo, saida = cj.verificar(h.commit(cj.repo, "dev: apoio novo"))
    assert codigo == 1, saida
    recusado(saida, "ARQUIVO-NOVO-NA-SUPERFICIE")


def test_j_o_proprio_manifesto_do_card_nao_e_arquivo_novo_da_superficie(c):
    codigo, saida = c.verificar(c.H)       # H tem .criterio/t-greet.json (veio no commit T)
    assert codigo == 0, saida
    assert "ARQUIVO-NOVO-NA-SUPERFICIE" not in saida


def test_j_manifesto_de_outro_card_acrescentado_na_branch_e_recusado(c):
    c.ramo("aj5")
    h.escrever(c.repo, ".criterio/outro-card.json", "{}\n")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: manifesto alheio"))
    assert codigo == 1, saida
    recusado(saida, "ARQUIVO-NOVO-NA-SUPERFICIE")


# ---- k) link simbólico ou submódulo na árvore do head
def test_k_link_simbolico_na_arvore(c):
    c.ramo("ak")
    os.symlink("../README.md", c.repo / "docs-link")
    h.sh(c.repo, "git", "add", "docs-link")
    codigo, saida = c.verificar(h.commit(c.repo, "dev: link"))
    assert codigo == 1, saida
    recusado(saida, "ARVORE-COM-LINK")


def test_k_submodulo_na_arvore(c):
    c.ramo("ak2")
    h.sh(c.repo, "git", "update-index", "--add", "--cacheinfo", f"160000,{c.H},vendor")
    h.sh(c.repo, "git", "commit", "-q", "-m", "dev: submodulo")
    codigo, saida = c.verificar(h.sh(c.repo, "git", "rev-parse", "HEAD"))
    assert codigo == 1, saida
    recusado(saida, "ARVORE-COM-LINK")


# ---- uso e lock
def test_lock_ilegivel(c, tmp_path):
    ruim = tmp_path / "ruim.lock.json"
    ruim.write_text("não é json")
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", c.H, "--main", "origin/main", "--lock", ruim)
    assert codigo == 3 and "LOCK-ILEGIVEL" in saida, saida


def test_head_inexistente(c):
    codigo, saida = h.cli("verificar", "--repo", c.repo, "--head", "0" * 40, "--main", "origin/main", "--lock", c.lock)
    assert codigo == 3 and "HEAD-INEXISTENTE" in saida, saida


def test_modulos_parseiam_como_python_3_9():
    achou = [p for p in h.VERIFICADOR.glob("*.py")]
    assert achou, "verificador/ sem módulos"
    for caminho in achou:
        ast.parse(caminho.read_text(encoding="utf-8"), feature_version=(3, 9))
