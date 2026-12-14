"""Card 3/9 (Critério v31): gerar o manifesto por card (verificador/manifesto.py) pelo CLI. Testes de aceite do Architect.

Contrato do subcomando:
  verificar_criterios.py gerar-manifesto --repo R --card ID --corpo-do-card F --base origin/main
                         [--pythonpath P] [--requisitos F] [--venv-cache D]
Lê o HEAD do repositório (git ls-tree, nunca a árvore de trabalho), recusa árvore suja (ARVORE-SUJA, exceto o próprio
.criterio/<card>.json de uma execução anterior) e grava .criterio/<card>.json na árvore de trabalho, para o commit seguinte.
CONGELADO = (arquivos que HEAD adiciona ou altera contra o merge-base de HEAD com --base) ∩ (superfície ∪ test_*.py ∪ tests/**).
testes_esperados = nodeids coletados com --collect-only, só dos arquivos congelados. Esquema (D12): versao, card, arquivos
{caminho: {modo, sha256}}, testes_esperados, comando, env, criterios_sha256, criterios_formato, criterios_texto, n_criterios.
"""
import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

MARCADORES = ["manifesto.py", "verificar_criterios.py", "gitseguro.py"]


def modulo(nome):
    caminho = h.VERIFICADOR / f"{nome}.py"
    assert caminho.is_file(), f"falta {caminho}"
    if str(h.VERIFICADOR) not in sys.path:
        sys.path.insert(0, str(h.VERIFICADOR))
    spec = importlib.util.spec_from_file_location(f"v31_{nome}_sob_teste", caminho)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def preparar_card1(tmp_path, extras=None, executavel=()):
    """Repo com main (stub) e um commit T na branch do card com os testes e os extras."""
    repo = h.novo_repo(tmp_path)
    h.sh(repo, "git", "checkout", "-q", "-b", "card/greet")
    h.escrever(repo, "tests/test_greet.py", h.TESTE)
    for caminho, texto in (extras or {}).items():
        h.escrever(repo, caminho, texto, executavel=caminho in executavel)
    h.commit(repo, "TESTS: testes de aceite")
    corpo = tmp_path / "corpo.txt"
    corpo.write_text(h.CORPO.format(t="cafe123"), encoding="utf-8")
    return repo, corpo


def gerar(repo, card, corpo, *extra, base="origin/main"):
    return h.cli("gerar-manifesto", "--repo", repo, "--card", card, "--corpo-do-card", corpo, "--base", base, *extra)


def ler(repo, card):
    return json.loads((Path(repo) / ".criterio" / f"{card}.json").read_text(encoding="utf-8"))


# ---- a) o que fica no manifesto
def test_grava_so_o_congelado_da_d3_com_modo_e_sha256(tmp_path):
    extras = {
        "tests/fixtures/golden.json": '{"a": 1}\n',                  # arquivo de apoio em tests/: dentro (tests/**)
        "tests/apoio.sh": "#!/bin/sh\nexit 0\n",                      # apoio executável: modo 100755
        "test_raiz.py": "def test_raiz():\n    assert True\n",        # test_*.py fora de tests/: dentro
        "pkg/tests/test_extra.py": "def test_extra():\n    assert 1 + 1 == 2\n",
        "conftest.py": "# conftest da raiz\n",                       # superfície: dentro
        "pytest.ini": "[pytest]\n",
        "src/greet.py": "# stub de produto alterado em T\n" + h.STUB,   # stub alterado em T: FORA
        "src/novo_modulo.py": "def novo():\n    raise NotImplementedError\n",   # stub novo em T: FORA
        "docs/nota.md": "nota\n",                                     # fora
    }
    repo, corpo = preparar_card1(tmp_path, extras, executavel=("tests/apoio.sh",))
    codigo, saida = gerar(repo, "t-greet", corpo, "--pythonpath", "src")
    assert codigo == 0, saida
    m = ler(repo, "t-greet")
    esperado = {"tests/test_greet.py", "tests/fixtures/golden.json", "tests/apoio.sh", "test_raiz.py",
                "pkg/tests/test_extra.py", "conftest.py", "pytest.ini"}
    assert set(m["arquivos"]) == esperado
    assert m["arquivos"]["tests/apoio.sh"]["modo"] == "100755"
    assert m["arquivos"]["tests/test_greet.py"]["modo"] == "100644"
    for caminho, info in m["arquivos"].items():
        assert info["sha256"] == h.sha256((repo / caminho).read_bytes()), caminho
    assert m["testes_esperados"] == sorted(h.IDS + ["pkg/tests/test_extra.py::test_extra", "test_raiz.py::test_raiz"])
    acc = modulo("acceptance")
    texto = acc.secao_acceptance(corpo.read_text(encoding="utf-8"))
    assert m["criterios_texto"] == texto
    assert m["criterios_sha256"] == acc.hash_secao(texto)
    assert m["criterios_formato"] == "secao-v2"
    assert m["n_criterios"] == len(acc.itens_da_secao(texto))
    assert m["card"] == "t-greet" and m["versao"] == 1
    assert m["env"] == {"PYTHONPATH": "src"}
    assert m["comando"] == h.COMANDO


def test_sem_pythonpath_o_env_do_manifesto_e_vazio(tmp_path):
    repo = h.novo_repo(tmp_path)
    h.sh(repo, "git", "checkout", "-q", "-b", "card/x")
    h.escrever(repo, "tests/test_so.py", "def test_so():\n    assert 1 + 1 == 2\n")
    h.commit(repo, "T")
    corpo = tmp_path / "c.txt"
    corpo.write_text(h.CORPO.format(t="cafe123"), encoding="utf-8")
    codigo, saida = gerar(repo, "t-so", corpo)
    assert codigo == 0, saida
    assert ler(repo, "t-so")["env"] == {}


def test_o_manifesto_e_json_estavel_e_a_segunda_execucao_nao_muda_nada(tmp_path):
    repo, corpo = preparar_card1(tmp_path)
    assert gerar(repo, "t-greet", corpo, "--pythonpath", "src")[0] == 0
    caminho = repo / ".criterio" / "t-greet.json"
    primeiro = caminho.read_bytes()
    texto = primeiro.decode("utf-8")
    assert texto == json.dumps(json.loads(texto), indent=1, sort_keys=True) + "\n"
    assert gerar(repo, "t-greet", corpo, "--pythonpath", "src")[0] == 0     # a execução anterior não conta como árvore suja
    assert caminho.read_bytes() == primeiro
    assert h.sha256(caminho.read_bytes()) == h.sha256(primeiro)


# ---- b) dois cards no mesmo repo
def test_dois_cards_no_mesmo_repo_geram_dois_manifestos_sem_tocar_no_outro(tmp_path):
    repo, corpo = preparar_card1(tmp_path)
    assert gerar(repo, "t-greet", corpo, "--pythonpath", "src")[0] == 0
    h.commit(repo, "manifesto do card 1")
    primeiro = (repo / ".criterio" / "t-greet.json").read_bytes()
    h.sh(repo, "git", "checkout", "-q", "main")                      # o card 1 entra na main
    h.sh(repo, "git", "merge", "-q", "--ff-only", "card/greet")
    h.sh(repo, "git", "update-ref", "refs/remotes/origin/main", "HEAD")
    h.sh(repo, "git", "checkout", "-q", "-b", "card/outro")
    h.escrever(repo, "tests/test_outro.py", "def test_outro():\n    assert 2 + 2 == 4\n")
    h.commit(repo, "T do card 2")
    corpo2 = tmp_path / "corpo2.txt"
    corpo2.write_text(h.CORPO.format(t="beef456"), encoding="utf-8")
    codigo, saida = gerar(repo, "t-outro", corpo2, "--pythonpath", "src")
    assert codigo == 0, saida
    m2 = ler(repo, "t-outro")
    assert set(m2["arquivos"]) == {"tests/test_outro.py"}
    assert m2["testes_esperados"] == ["tests/test_outro.py::test_outro"]
    assert (repo / ".criterio" / "t-greet.json").read_bytes() == primeiro
    assert not (repo / ".criterio" / "manifesto.json").exists()


# ---- c) recusas: exit 3, manifesto não gravado
def corpo_sem_itens(tmp_path):
    arq = tmp_path / "sem-itens.txt"
    arq.write_text("GOAL: g\nACCEPTANCE:\nFAKES: None\nTESTS: cafe123\n", encoding="utf-8")
    return arq


def pasta_criterio_vazia(repo):
    pasta = repo / ".criterio"
    return not pasta.exists() or not list(pasta.iterdir())


def test_corpo_sem_itens_recusa_sem_criterios(tmp_path):
    repo, _ = preparar_card1(tmp_path)
    codigo, saida = gerar(repo, "t-greet", corpo_sem_itens(tmp_path), "--pythonpath", "src")
    assert codigo == 3 and "FALHA SEM-CRITERIOS" in saida, saida
    assert pasta_criterio_vazia(repo)


def test_pytest_que_nao_coleta_recusa_sem_testes(tmp_path):
    repo = h.novo_repo(tmp_path)
    h.sh(repo, "git", "checkout", "-q", "-b", "card/x")
    h.escrever(repo, "tests/test_vazio.py", "VALOR = 1\n")
    h.commit(repo, "T")
    corpo = tmp_path / "c.txt"
    corpo.write_text(h.CORPO.format(t="cafe123"), encoding="utf-8")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA SEM-TESTES" in saida, saida
    assert pasta_criterio_vazia(repo)


def test_coleta_com_erro_recusa_e_nao_grava(tmp_path):
    repo = h.novo_repo(tmp_path)
    h.sh(repo, "git", "checkout", "-q", "-b", "card/x")
    h.escrever(repo, "tests/test_ok.py", "def test_ok():\n    assert True\n")
    h.escrever(repo, "tests/test_quebrado.py", "import modulo_que_nao_existe_v31\n\n\ndef test_q():\n    assert True\n")
    h.commit(repo, "T")
    corpo = tmp_path / "c.txt"
    corpo.write_text(h.CORPO.format(t="cafe123"), encoding="utf-8")
    codigo, saida = gerar(repo, "t-x", corpo)
    assert codigo == 3 and "FALHA COLETA-COM-ERRO" in saida, saida
    assert pasta_criterio_vazia(repo)


def test_ambiente_recusado_nao_grava(tmp_path):
    repo, corpo = preparar_card1(tmp_path, {"pytest.py": "raise SystemExit('sombra')\n"})
    codigo, saida = gerar(repo, "t-greet", corpo, "--pythonpath", "src")
    assert codigo == 3 and "FALHA AMBIENTE-DO-PYTEST" in saida and "AMBIENTE-PYTEST-SOMBREADO" in saida, saida
    assert pasta_criterio_vazia(repo)


def test_corpo_ilegivel_recusa(tmp_path):
    repo, _ = preparar_card1(tmp_path)
    dois = tmp_path / "dois.txt"
    dois.write_text(h.CORPO.format(t="x") + "ACCEPTANCE:\n- outro\n", encoding="utf-8")
    codigo, saida = gerar(repo, "t-greet", dois, "--pythonpath", "src")
    assert codigo == 3 and "FALHA CRITERIO-ILEGIVEL" in saida, saida
    assert pasta_criterio_vazia(repo)


def test_base_inexistente_recusa(tmp_path):
    repo, corpo = preparar_card1(tmp_path)
    codigo, saida = gerar(repo, "t-greet", corpo, "--pythonpath", "src", base="refs/heads/nao-existe")
    assert codigo == 3 and "FALHA BASE-INEXISTENTE" in saida, saida
    assert pasta_criterio_vazia(repo)


def test_arvore_suja_recusa(tmp_path):
    repo, corpo = preparar_card1(tmp_path)
    h.escrever(repo, "src/rascunho.py", "x = 1\n")                  # não versionado
    codigo, saida = gerar(repo, "t-greet", corpo, "--pythonpath", "src")
    assert codigo == 3 and "FALHA ARVORE-SUJA" in saida, saida
    assert pasta_criterio_vazia(repo)
    (repo / "src/rascunho.py").unlink()
    (repo / "tests/test_greet.py").write_text(h.TESTE + "# alterado\n", encoding="utf-8")   # versionado e alterado
    codigo, saida = gerar(repo, "t-greet", corpo, "--pythonpath", "src")
    assert codigo == 3 and "FALHA ARVORE-SUJA" in saida, saida


def test_uma_recusa_nao_apaga_nem_altera_o_manifesto_anterior(tmp_path):
    repo, corpo = preparar_card1(tmp_path)
    assert gerar(repo, "t-greet", corpo, "--pythonpath", "src")[0] == 0
    anterior = (repo / ".criterio" / "t-greet.json").read_bytes()
    codigo, _ = gerar(repo, "t-greet", corpo_sem_itens(tmp_path), "--pythonpath", "src")
    assert codigo == 3
    assert (repo / ".criterio" / "t-greet.json").read_bytes() == anterior
    assert [p.name for p in (repo / ".criterio").iterdir()] == ["t-greet.json"]      # sem temporário esquecido


# ---- f) id de card inválido
@pytest.mark.parametrize("card", ["../x", "/x", "a/b", "..", ".oculto", "", "x y", "x\n"])
def test_id_de_card_invalido_recusa_sem_escrever_fora_da_pasta(tmp_path, card):
    repo, corpo = preparar_card1(tmp_path)
    antes = {p for p in tmp_path.rglob("*") if ".git" not in p.parts}
    codigo, saida = gerar(repo, card, corpo, "--pythonpath", "src")
    assert codigo == 3 and "FALHA CARD-INVALIDO" in saida, saida
    depois = {p for p in tmp_path.rglob("*") if ".git" not in p.parts}
    assert depois == antes
    assert pasta_criterio_vazia(repo)


@pytest.mark.parametrize("card", ["t-greet", "a", "T_1.2-x", "9abc"])
def test_id_de_card_valido_passa_da_validacao(tmp_path, card):
    repo, corpo = preparar_card1(tmp_path)
    codigo, saida = gerar(repo, card, corpo, "--pythonpath", "src")
    assert codigo == 0, saida
    assert (repo / ".criterio" / f"{card}.json").is_file()


# ---- e) funções puras da superfície
@pytest.mark.parametrize("caminho", [
    "conftest.py", "a/b/conftest.py", "pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", ".coveragerc",
    "sitecustomize.py", "src/sitecustomize.py", "usercustomize.py", "x.pth", "a/b.pth", "foo-1.0.dist-info/METADATA",
    "src/foo.egg-info/PKG-INFO", "x.egg-link", "a/entry_points.txt", ".github/workflows/ci.yml", ".criterio/outro.json",
])
def test_superficie_padrao_cobre(caminho):
    assert modulo("manifesto").na_superficie(caminho) is True


@pytest.mark.parametrize("caminho", ["src/greet.py", "README.md", "tests/test_x.py", "tests/fixtures/g.json", "docs/x.md", "contest.py"])
def test_superficie_padrao_nao_cobre_codigo_nem_tests(caminho):
    assert modulo("manifesto").na_superficie(caminho) is False


@pytest.mark.parametrize("caminho,esperado", [
    ("test_a.py", True), ("a/b/test_a.py", True), ("a_test.py", True), ("a/b_test.py", True), ("test_a.txt", False),
    ("src/contest.py", False), ("tests/fixtures/g.json", False),
])
def test_arquivo_de_teste(caminho, esperado):
    assert modulo("manifesto").e_arquivo_de_teste(caminho) is esperado


@pytest.mark.parametrize("caminho,esperado", [
    ("tests/fixtures/g.json", True), ("tests/apoio.sh", True), ("conftest.py", True), ("pkg/tests/test_x.py", True),
    ("test_raiz.py", True), ("src/greet.py", False), ("docs/x.md", False), ("README.md", False),
])
def test_congelavel_junta_superficie_testes_e_tests(caminho, esperado):
    assert modulo("manifesto").congelavel(caminho) is esperado


# ---- h) os módulos rodam no Python 3.9 (gramática)
@pytest.mark.parametrize("arquivo", MARCADORES)
def test_modulo_parseia_como_python_3_9(arquivo):
    caminho = h.VERIFICADOR / arquivo
    assert caminho.is_file(), f"falta {caminho}"
    ast.parse(caminho.read_text(encoding="utf-8"), feature_version=(3, 9))
