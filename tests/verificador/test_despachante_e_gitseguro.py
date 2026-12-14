"""Card 3/9 (Critério v31): o despachante (verificar_criterios.py) e o git seguro (gitseguro.py). Testes do Architect.

gitseguro.py: git(repo, *args, check=True, stdin=None) -> CompletedProcess (bytes); levanta GitFalhou(RuntimeError) quando
check e o git falha; roda com --no-replace-objects, GIT_GRAFT_FILE=/dev/null e ambiente sem GIT_*. copiar_arvore(repo, rev, destino) copia a árvore
de `rev` (D11: git ls-tree -r -z + git cat-file --batch, nunca git archive nem checkout-index) e levanta ArvoreComLink
(RuntimeError) para link simbólico (120000) ou submódulo (160000).
O despachante importa o módulo de cada subcomando só quando ele é chamado (importação preguiçosa) e decide ANTES de ler os
argumentos: módulo ausente = `FALHA NAO-IMPLEMENTADO: <subcomando>`, exit 3.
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

SUBCOMANDOS = ["gerar-manifesto", "verificar", "emitir-aval", "pacote-digest", "registrar", "marcar-defeituoso", "pacote-plano"]


@pytest.fixture(scope="module")
def gs():
    caminho = h.VERIFICADOR / "gitseguro.py"
    assert caminho.is_file(), f"falta {caminho}"
    spec = importlib.util.spec_from_file_location("v31_gitseguro_sob_teste", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


# ---- g) subcomando não implementado: o teste NÃO usa a tabela real (um card posterior a implementa)
def test_subcomando_sem_modulo_sai_3_nao_implementado(tmp_path):
    copia = tmp_path / "so_o_despachante"
    copia.mkdir()
    shutil.copy(h.SCRIPT, copia / "verificar_criterios.py")        # nenhum outro módulo ao lado
    for sub in SUBCOMANDOS:
        feito = subprocess.run([h.PY, "-I", str(copia / "verificar_criterios.py"), sub], capture_output=True, text=True,
                               cwd=str(tmp_path), env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        saida = feito.stdout + feito.stderr
        assert feito.returncode == 3, (sub, saida)
        assert "FALHA NAO-IMPLEMENTADO" in saida and sub in saida, (sub, saida)


def test_subcomando_desconhecido_e_uso_errado(tmp_path):
    codigo, saida = h.cli("subcomando-que-nao-existe-v31")
    assert codigo != 0
    assert "NAO-IMPLEMENTADO" not in saida
    codigo, _ = h.cli()
    assert codigo != 0


def test_o_despachante_roda_isolado_de_qualquer_cwd(tmp_path):
    codigo, saida = h.cli("subcomando-que-nao-existe-v31", cwd=tmp_path)
    assert codigo != 0 and "Traceback" not in saida


# ---- h) git seguro
def repo_com_dois_commits(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    h.sh(repo, "git", "init", "-q", "-b", "main")
    h.escrever(repo, "x.txt", "1\n")
    a = h.commit(repo, "a")
    h.escrever(repo, "x.txt", "2\n")
    b = h.commit(repo, "b")
    return repo, a, b


def test_refs_replace_plantado_nao_muda_o_resultado(gs, tmp_path):
    repo, a, b = repo_com_dois_commits(tmp_path)
    h.sh(repo, "git", "replace", a, b)
    assert h.sh(repo, "git", "show", f"{a}:x.txt") == "2"          # o git comum enxerga o commit trocado
    assert gs.git(str(repo), "show", f"{a}:x.txt").stdout.decode().strip() == "1"


def test_info_grafts_plantado_nao_muda_o_resultado(gs, tmp_path):
    # --no-replace-objects NÃO desliga o .git/info/grafts (medido no git 2.50): é preciso GIT_GRAFT_FILE=/dev/null no ambiente
    repo, a, b = repo_com_dois_commits(tmp_path)
    h.sh(repo, "git", "checkout", "-q", "--orphan", "outra")
    h.escrever(repo, "outro.txt", "o\n")
    c = h.commit(repo, "historia sem a nem b")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "grafts").write_text(f"{c} {b}\n")
    assert gs.git(str(repo), "merge-base", "--is-ancestor", b, c, check=False).returncode != 0


def test_ambiente_git_do_chamador_nao_vaza(gs, tmp_path, monkeypatch):
    repo, a, b = repo_com_dois_commits(tmp_path)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nao-existe"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "nao-existe"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "nao-existe.idx"))
    assert gs.git(str(repo), "rev-parse", "HEAD").stdout.decode().strip() == b


def test_git_que_falha_levanta_erro_e_nunca_devolve_saida_vazia(gs, tmp_path):
    repo, _, _ = repo_com_dois_commits(tmp_path)
    with pytest.raises(gs.GitFalhou):
        gs.git(str(repo), "rev-parse", "--verify", "ref-que-nao-existe")
    with pytest.raises(gs.GitFalhou):
        gs.git(str(tmp_path / "nao-e-repo"), "rev-parse", "HEAD")
    feito = gs.git(str(repo), "rev-parse", "--verify", "ref-que-nao-existe", check=False)
    assert feito.returncode != 0


def test_git_aceita_stdin(gs, tmp_path):
    repo, _, _ = repo_com_dois_commits(tmp_path)
    oid = gs.git(str(repo), "hash-object", "--stdin", stdin=b"abc").stdout.decode().strip()
    assert len(oid) == 40


# ---- D11: cópia da árvore pelos blobs
def test_copiar_arvore_e_identica_byte_a_byte_aos_blobs(gs, tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    h.sh(repo, "git", "init", "-q", "-b", "main")
    h.escrever(repo, ".gitattributes", "* text eol=crlf\n*.id ident\n*.bin binary\nsegredo.txt export-ignore\n")
    h.escrever(repo, "a.txt", "linha1\nlinha2\n")
    h.escrever(repo, "versao.id", "$Id$\n")
    h.escrever(repo, "dir com espaço/ação.txt", "olá\n")
    h.escrever(repo, "segredo.txt", "escondido por export-ignore\n")
    h.escrever(repo, "run.sh", "#!/bin/sh\nexit 0\n", executavel=True)
    (repo / "dado.bin").write_bytes(bytes(range(256)))
    h.commit(repo, "c")
    destino = tmp_path / "copia"
    gs.copiar_arvore(str(repo), "HEAD", str(destino))
    nomes = h.sh(repo, "git", "ls-tree", "-r", "--name-only", "-z", "HEAD").split("\0")
    nomes = [n for n in nomes if n]
    assert len(nomes) == 7
    for nome in nomes:
        blob = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"HEAD:{nome}"], capture_output=True, check=True).stdout
        assert (destino / nome).read_bytes() == blob, nome
    assert b"\r" not in (destino / "a.txt").read_bytes()
    assert (destino / "versao.id").read_bytes() == b"$Id$\n"
    assert (destino / "segredo.txt").exists()
    assert os.access(destino / "run.sh", os.X_OK) and not os.access(destino / "a.txt", os.X_OK)
    assert not (destino / ".git").exists()


@pytest.mark.parametrize("tipo", ["link", "submodulo"])
def test_copiar_arvore_recusa_link_simbolico_e_submodulo(gs, tmp_path, tipo):
    repo = tmp_path / "r"
    repo.mkdir()
    h.sh(repo, "git", "init", "-q", "-b", "main")
    h.escrever(repo, "a.txt", "a\n")
    h.commit(repo, "c")
    if tipo == "link":
        os.symlink("a.txt", repo / "atalho")
        h.sh(repo, "git", "add", "atalho")
    else:
        h.sh(repo, "git", "update-index", "--add", "--cacheinfo", f"160000,{h.sh(repo, 'git', 'rev-parse', 'HEAD')},sub")
    h.sh(repo, "git", "commit", "-q", "-m", "com link")
    with pytest.raises(gs.ArvoreComLink):
        gs.copiar_arvore(str(repo), "HEAD", str(tmp_path / "copia"))
