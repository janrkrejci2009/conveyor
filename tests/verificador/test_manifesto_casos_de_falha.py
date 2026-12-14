"""Card 3/9 (Critério v31): casos de falha do gerar-manifesto, do despachante e do git seguro, além dos testes do Architect.

Cobre: merge-base (o que a main ganhou depois do ramo não entra), arquivo apagado em T, link simbólico congelado,
árvore com arquivo em stage, repositório que não é repositório, manifesto que não é regravado quando a coleta falha,
despachante com módulo presente, com módulo que não importa e com módulo que levanta, cópia da árvore sobre pasta
ocupada, caminho recusado e mensagens de erro sem texto do projeto.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402


def carregar(nome):
    caminho = h.VERIFICADOR / f"{nome}.py"
    if str(h.VERIFICADOR) not in sys.path:
        sys.path.insert(0, str(h.VERIFICADOR))
    spec = importlib.util.spec_from_file_location(f"v31_{nome}_casos", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def card_simples(tmp_path, nome="card/x"):
    repo = h.novo_repo(tmp_path)
    h.sh(repo, "git", "checkout", "-q", "-b", nome)
    h.escrever(repo, "tests/test_ok.py", "def test_ok():\n    assert 1 + 1 == 2\n")
    corpo = tmp_path / "corpo.txt"
    corpo.write_text(h.CORPO.format(t="cafe123"), encoding="utf-8")
    return repo, corpo


def gerar(repo, card, corpo, *extra, base="origin/main"):
    return h.cli("gerar-manifesto", "--repo", repo, "--card", card, "--corpo-do-card", corpo, "--base", base, *extra)


# ---- merge-base: só o que T traz entra
def test_o_que_a_main_ganhou_depois_do_ramo_nao_entra_no_manifesto(tmp_path):
    repo = h.novo_repo(tmp_path)
    h.escrever(repo, "conftest.py", "# versao 1, da main\n")
    h.commit(repo, "main: conftest")
    h.sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    h.sh(repo, "git", "checkout", "-q", "-b", "card/x")
    h.escrever(repo, "tests/test_ok.py", "def test_ok():\n    assert 1 + 1 == 2\n")
    h.commit(repo, "T")
    corpo = tmp_path / "corpo.txt"
    corpo.write_text(h.CORPO.format(t="cafe123"), encoding="utf-8")
    h.sh(repo, "git", "checkout", "-q", "main")                   # a main avança sem o ramo: muda o conftest e traz um teste novo
    h.escrever(repo, "conftest.py", "# versao 2, so da main\n")
    h.escrever(repo, "tests/test_da_main.py", "def test_da_main():\n    assert True\n")
    h.commit(repo, "main avanca")
    h.sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    h.sh(repo, "git", "checkout", "-q", "card/x")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 0, saida
    m = __import__("json").loads((repo / ".criterio" / "t-x.json").read_text(encoding="utf-8"))
    assert set(m["arquivos"]) == {"tests/test_ok.py"}
    assert m["testes_esperados"] == ["tests/test_ok.py::test_ok"]


def test_arquivo_apagado_em_t_nao_entra_no_manifesto(tmp_path):
    repo = h.novo_repo(tmp_path)
    h.escrever(repo, "conftest.py", "# existe na main\n")
    h.commit(repo, "main: conftest")
    h.sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    h.sh(repo, "git", "checkout", "-q", "-b", "card/x")
    h.sh(repo, "git", "rm", "-q", "conftest.py")
    h.escrever(repo, "tests/test_ok.py", "def test_ok():\n    assert True\n")
    h.commit(repo, "T apaga o conftest")
    corpo = tmp_path / "c.txt"
    corpo.write_text(h.CORPO.format(t="x"), encoding="utf-8")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 0, saida
    m = __import__("json").loads((repo / ".criterio" / "t-x.json").read_text(encoding="utf-8"))
    assert set(m["arquivos"]) == {"tests/test_ok.py"}


# ---- recusas de árvore
def test_arquivo_em_stage_e_arvore_suja(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.commit(repo, "T")
    h.escrever(repo, "src/novo.py", "x = 1\n")
    h.sh(repo, "git", "add", "src/novo.py")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA ARVORE-SUJA" in saida, saida
    assert not (repo / ".criterio").exists()


def test_manifesto_de_outro_card_na_pasta_e_arvore_suja(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.commit(repo, "T")
    h.escrever(repo, ".criterio/outro.json", "{}\n")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA ARVORE-SUJA" in saida, saida
    assert not (repo / ".criterio" / "t-x.json").exists()


def test_link_simbolico_congelado_recusa(tmp_path):
    repo, corpo = card_simples(tmp_path)
    os.symlink("test_ok.py", repo / "tests" / "test_atalho.py")
    h.commit(repo, "T com link")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA ARVORE-COM-LINK" in saida, saida
    assert not (repo / ".criterio").exists()


def test_link_simbolico_fora_do_congelado_tambem_recusa_a_copia(tmp_path):
    repo, corpo = card_simples(tmp_path)
    os.symlink("greet.py", repo / "src" / "atalho.py")
    h.commit(repo, "T com link no produto")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA ARVORE-COM-LINK" in saida, saida
    assert not (repo / ".criterio").exists()


def test_pasta_criterio_que_e_link_recusa_sem_escrever_atraves_dele(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.commit(repo, "T")
    fora = tmp_path / "fora"
    fora.mkdir()
    os.symlink(fora, repo / ".criterio")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3, saida
    assert list(fora.iterdir()) == []


def test_pasta_criterio_ignorada_pelo_git_que_e_link_recusa_sem_escrever_atraves_dele(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.escrever(repo, ".gitignore", ".criterio\n")                # ignorada: o git status não a mostra, o link passaria
    h.commit(repo, "T")
    fora = tmp_path / "fora"
    fora.mkdir()
    os.symlink(fora, repo / ".criterio")
    assert h.sh(repo, "git", "status", "--porcelain") == ""
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA ARVORE-SUJA" in saida, saida
    assert list(fora.iterdir()) == []


# ---- repositório e base
def test_repo_que_nao_e_repositorio_sai_3_com_erro_visivel(tmp_path):
    corpo = tmp_path / "c.txt"
    corpo.write_text(h.CORPO.format(t="x"), encoding="utf-8")
    pasta = tmp_path / "vazia"
    pasta.mkdir()
    codigo, saida = gerar(pasta, "t-x", corpo)
    assert codigo == 3 and "ERRO" in saida and "Traceback" not in saida, saida
    assert list(pasta.iterdir()) == []


def test_subpasta_do_repo_nao_e_aceita_como_raiz(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.commit(repo, "T")
    codigo, saida = gerar(repo / "tests", "t-x", corpo)
    assert codigo == 3 and "ERRO" in saida, saida
    assert not (repo / "tests" / ".criterio").exists() and not (repo / ".criterio").exists()


def test_base_que_comeca_com_traco_nao_vira_opcao_do_git(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.commit(repo, "T")
    codigo, saida = h.cli("gerar-manifesto", "--repo", repo, "--card", "t-x", "--corpo-do-card", corpo, "--base=--output=/tmp/x")
    assert codigo == 3 and "FALHA BASE-INEXISTENTE" in saida, saida


def test_corpo_que_nao_existe_sai_3_sem_gravar(tmp_path):
    repo, _ = card_simples(tmp_path)
    h.commit(repo, "T")
    codigo, saida = gerar(repo, "t-x", tmp_path / "nao-existe.txt")
    assert codigo == 3 and "Traceback" not in saida, saida
    assert not (repo / ".criterio").exists()


def test_corpo_que_nao_e_utf8_recusa_como_ilegivel(tmp_path):
    repo, _ = card_simples(tmp_path)
    h.commit(repo, "T")
    ruim = tmp_path / "ruim.txt"
    ruim.write_bytes(b"ACCEPTANCE:\n- \xff\xfe\n")
    codigo, saida = gerar(repo, "t-x", ruim)
    assert codigo == 3 and "FALHA CRITERIO-ILEGIVEL" in saida, saida
    assert not (repo / ".criterio").exists()


def test_argumento_faltando_sai_3(tmp_path):
    codigo, saida = h.cli("gerar-manifesto", "--repo", tmp_path)
    assert codigo == 3 and "Traceback" not in saida, saida


# ---- a coleta que falha numa segunda execução não mexe no manifesto bom
def test_coleta_com_erro_na_segunda_execucao_deixa_o_manifesto_anterior(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.commit(repo, "T")
    assert gerar(repo, "t-x", corpo)[0] == 0
    anterior = (repo / ".criterio" / "t-x.json").read_bytes()
    h.escrever(repo, "tests/test_quebrado.py", "import modulo_que_nao_existe_v31\n")
    h.commit(repo, "quebra a coleta")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA COLETA-COM-ERRO" in saida, saida
    assert (repo / ".criterio" / "t-x.json").read_bytes() == anterior
    assert [p.name for p in (repo / ".criterio").iterdir()] == ["t-x.json"]


def test_saida_da_coleta_que_nao_confere_com_a_contagem_do_pytest_recusa(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.escrever(repo, "conftest.py", "import sys\n\n\ndef pytest_collection_modifyitems(session, config, items):\n"
                                    "    sys.__stdout__.write('tests/test_falso.py::test_falso\\n')\n")
    h.commit(repo, "T")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA COLETA-COM-ERRO" in saida, saida
    assert not (repo / ".criterio").exists()


def test_a_saida_da_recusa_nao_traz_texto_do_projeto(tmp_path):
    repo, corpo = card_simples(tmp_path)
    h.escrever(repo, "tests/test_segredo.py", "import modulo_segredo_v31_xyz\n")
    h.commit(repo, "T")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "modulo_segredo_v31_xyz" not in saida and "test_segredo" not in saida, saida


# ---- despachante
def copia_do_despachante(tmp_path):
    pasta = tmp_path / "despachante"
    pasta.mkdir()
    shutil.copy(h.SCRIPT, pasta / "verificar_criterios.py")
    return pasta


def rodar(pasta, *args):
    feito = subprocess.run([h.PY, "-I", str(pasta / "verificar_criterios.py"), *args], capture_output=True, text=True,
                           cwd=str(pasta.parent), env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return feito.returncode, feito.stdout + feito.stderr


def test_a_tabela_do_despachante_tem_os_sete_subcomandos_e_os_modulos():
    spec = importlib.util.spec_from_file_location("v31_despachante_tabela", h.SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.SUBCOMANDOS == {
        "gerar-manifesto": "manifesto", "verificar": "verificacao", "emitir-aval": "aval", "pacote-digest": "aval",
        "registrar": "registro", "marcar-defeituoso": "defeituosos", "pacote-plano": "defeituosos"}


def test_modulo_presente_recebe_os_argumentos_depois_do_subcomando(tmp_path):
    pasta = copia_do_despachante(tmp_path)
    (pasta / "registro.py").write_text("def main(argv):\n    print('args=' + ','.join(argv))\n    return 7\n")
    codigo, saida = rodar(pasta, "registrar", "--card", "x")
    assert codigo == 7 and "args=--card,x" in saida, saida


def test_o_despachante_nao_importa_o_modulo_dos_outros_subcomandos(tmp_path):
    pasta = copia_do_despachante(tmp_path)
    (pasta / "registro.py").write_text("def main(argv):\n    return 0\n")
    (pasta / "aval.py").write_text("raise SystemExit('importou o aval sem ser chamado')\n")
    codigo, saida = rodar(pasta, "registrar")
    assert codigo == 0, saida


def test_modulo_que_nao_importa_sai_3_e_nao_vira_nao_implementado(tmp_path):
    pasta = copia_do_despachante(tmp_path)
    (pasta / "registro.py").write_text("import modulo_que_nao_existe_v31\n")
    codigo, saida = rodar(pasta, "registrar")
    assert codigo == 3 and "NAO-IMPLEMENTADO" not in saida and "Traceback" not in saida, saida


def test_modulo_que_levanta_excecao_sai_3_so_com_o_tipo(tmp_path):
    pasta = copia_do_despachante(tmp_path)
    (pasta / "registro.py").write_text("def main(argv):\n    raise ValueError('texto-do-projeto-xyz')\n")
    codigo, saida = rodar(pasta, "registrar")
    assert codigo == 3 and "ValueError" in saida and "texto-do-projeto-xyz" not in saida and "Traceback" not in saida, saida


def test_modulo_com_o_nome_do_subcomando_no_cwd_nao_e_importado(tmp_path):
    pasta = copia_do_despachante(tmp_path)
    (tmp_path / "registro.py").write_text("def main(argv):\n    return 0\n")     # no cwd, não ao lado do despachante
    codigo, saida = rodar(pasta, "registrar")
    assert codigo == 3 and "FALHA NAO-IMPLEMENTADO: registrar" in saida, saida


def test_modulo_achado_so_pelo_pythonpath_nao_e_importado_mesmo_sem_i(tmp_path):
    pasta = copia_do_despachante(tmp_path)
    ao_lado = tmp_path / "pp"
    ao_lado.mkdir()
    (ao_lado / "registro.py").write_text("def main(argv):\n    return 0\n")
    feito = subprocess.run([h.PY, str(pasta / "verificar_criterios.py"), "registrar"], capture_output=True, text=True,
                           cwd=str(tmp_path), env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(ao_lado)})
    assert feito.returncode == 3 and "FALHA NAO-IMPLEMENTADO: registrar" in feito.stdout + feito.stderr


# ---- git seguro
@pytest.fixture(scope="module")
def gs():
    return carregar("gitseguro")


def repo_pequeno(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    h.sh(repo, "git", "init", "-q", "-b", "main")
    h.escrever(repo, "a.txt", "a\n")
    h.commit(repo, "c")
    return repo


def test_erro_do_git_leva_so_subcomando_e_status(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    with pytest.raises(gs.GitFalhou) as achado:
        gs.git(str(repo), "rev-parse", "--verify", "ref-secreta-v31-xyz")
    texto = str(achado.value)
    assert "ref-secreta-v31-xyz" not in texto and "rev-parse" in texto and "status" in texto


def test_git_que_nao_roda_levanta_git_falhou_mesmo_sem_check(gs, tmp_path, monkeypatch):
    repo = repo_pequeno(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "sem-git"))
    monkeypatch.setattr(gs.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(gs.GitFalhou):
        gs.git(str(repo), "rev-parse", "HEAD", check=False)


def test_ls_tree_de_rev_que_comeca_com_traco_e_recusado(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    with pytest.raises(gs.GitFalhou):
        gs.listar_arvore(str(repo), "--help")


def test_copiar_arvore_sobre_pasta_com_conteudo_recusa_e_nao_apaga(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    destino = tmp_path / "ocupado"
    destino.mkdir()
    (destino / "meu.txt").write_text("meu")
    with pytest.raises(gs.GitFalhou):
        gs.copiar_arvore(str(repo), "HEAD", str(destino))
    assert (destino / "meu.txt").read_text() == "meu" and not (destino / "a.txt").exists()


def test_copiar_arvore_em_pasta_vazia_funciona_e_rev_inexistente_levanta(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    destino = tmp_path / "vazia"
    destino.mkdir()
    gs.copiar_arvore(str(repo), "HEAD", str(destino))
    assert (destino / "a.txt").read_text() == "a\n"
    with pytest.raises(gs.GitFalhou):
        gs.copiar_arvore(str(repo), "ref-que-nao-existe", str(tmp_path / "outra"))
    assert not (tmp_path / "outra").exists()


def test_link_na_arvore_recusa_antes_de_escrever_qualquer_arquivo(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    os.symlink("a.txt", repo / "atalho")
    h.commit(repo, "link")
    destino = tmp_path / "copia"
    with pytest.raises(gs.ArvoreComLink):
        gs.copiar_arvore(str(repo), "HEAD", str(destino))
    assert not destino.exists()


@pytest.mark.parametrize("caminho", ["../x", "/x", "a/../b", ".git/config", "a/.git/x", ".GIT/x", "a//b", "", "./a"])
def test_caminho_perigoso_e_recusado(gs, caminho):
    with pytest.raises(gs.CaminhoRecusado):
        gs._componentes_seguros(caminho)


@pytest.mark.parametrize("caminho", ["a", "a/b.txt", ".github/x.yml", ".gitignore", "dir com espaço/ação.txt", "..a/b"])
def test_caminho_comum_passa(gs, caminho):
    assert "/".join(gs._componentes_seguros(caminho)) == caminho


def test_blob_ausente_levanta_git_falhou(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    with pytest.raises(gs.GitFalhou):
        gs.ler_blobs(str(repo), ["0" * 40])
    with pytest.raises(gs.GitFalhou):
        gs.ler_blobs(str(repo), ["nao-e-oid"])


def test_ler_blobs_devolve_na_ordem_pedida_inclusive_repetidos(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    h.escrever(repo, "b.txt", "bb\n")
    h.escrever(repo, "c.txt", "a\n")
    h.commit(repo, "mais")
    arvore = gs.listar_arvore(str(repo), "HEAD")
    pedidos = [arvore["b.txt"][1], arvore["a.txt"][1], arvore["c.txt"][1]]
    assert gs.ler_blobs(str(repo), pedidos) == [b"bb\n", b"a\n", b"a\n"]
    assert gs.ler_blobs(str(repo), []) == []


# ---- superfície
@pytest.mark.parametrize("caminho", ["a\n/conftest.py", "tests/x.pth", "a/.github/x"])
def test_superficie_nao_escapa_por_quebra_de_linha_e_respeita_a_raiz(caminho):
    m = carregar("manifesto")
    esperado = caminho != "a/.github/x"
    assert m.na_superficie(caminho) is esperado


@pytest.mark.parametrize("caminho", ["sub/pytest.ini", "pkg/pyproject.toml", "a/b/tox.ini", "sub/setup.cfg", "sub/.coveragerc",
                                     "sub/.pytest.ini"])
def test_arquivo_de_configuracao_em_subpasta_e_superficie(caminho):
    m = carregar("manifesto")
    assert m.na_superficie(caminho) is True
    assert m.congelavel(caminho) is True


@pytest.mark.parametrize("caminho", ["PYTEST.INI", "Conftest.py", "pyte\u017ft.ini", "SiteCustomize.py", ".GITHUB/w.yml",
                                     "Sub/Tox.INI", "a/B.PTH", "X.Dist-Info/M", ".CRITERIO/c.json"])
def test_superficie_ignora_maiuscula_e_minuscula(caminho):
    m = carregar("manifesto")
    assert m.na_superficie(caminho) is True
    assert m.congelavel(caminho) is True


@pytest.mark.parametrize("caminho", ["Tests/x.json", "TESTS/apoio.py", "a/Test_Foo.py", "a/FOO_TEST.PY", "Pkg/test_\u017f.py"])
def test_tests_e_arquivos_de_teste_ignoram_maiuscula_e_minuscula(caminho):
    m = carregar("manifesto")
    assert m.congelavel(caminho) is True


@pytest.mark.parametrize("caminho", ["src/produto.py", "pytest.ini.bak", "contests/x.py", "testsuite/x.json", "docs/readme.md"])
def test_dobrar_nao_amplia_a_superficie(caminho):
    m = carregar("manifesto")
    assert m.congelavel(caminho) is False


def test_a_lista_publica_da_superficie_e_a_da_d3():
    m = carregar("manifesto")
    for amostra in ("conftest.py", "pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", ".coveragerc",
                    "sitecustomize.py", "usercustomize.py", "x.pth", "a.dist-info/M", "a.egg-info/P", "x.egg-link",
                    "entry_points.txt", ".criterio/c.json", ".github/w.yml"):
        assert any(m._glob(p).match(amostra) for p in m.SUPERFICIE_PADRAO), amostra


def test_fsmonitor_do_repositorio_nao_roda_um_comando(gs, tmp_path):
    repo = repo_pequeno(tmp_path)
    sinal = tmp_path / "sinal-fsmonitor"
    gancho = tmp_path / "gancho.sh"
    gancho.write_text("#!/bin/sh\ntouch '%s'\n" % sinal)
    gancho.chmod(0o755)
    subprocess.run(["git", "-C", str(repo), "config", "core.fsmonitor", str(gancho)], check=True)
    gs.git(str(repo), "status", "--porcelain")
    assert not sinal.exists()
