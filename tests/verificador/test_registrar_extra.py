"""Card 6/9 (Critério v31): casos de falha do `registrar` que os testes do Architect não cobrem (escritos pelo developer).

Família com caractere invisível ou largura cheia, aval fora do esquema, aval ou .sig que é link, argumentos tortos
(--ocultos-json, --assinantes, --registro), reexecução sem mudança e o lock que nunca aparece pela metade.
"""
import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


def aval_de(c, nome="aval.json", **campos):
    return h.fazer_aval(c.repo.parent / nome, c.chaves, c.card, c.repo, c.T, **campos)


def registrar(c, aval, *extra, registro=None):
    args = ["registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", registro or c.registro,
            "--assinantes", c.assinantes, "--agora", h.AGORA]
    if aval is not None:
        args += ["--aval", aval]
    return h.cli(*args, *extra)


def listagem(registro):
    registro = Path(registro)
    return sorted(p.name for p in registro.iterdir()) if registro.exists() else []


def recusa(c, aval, codigo_esperado, saida_esperada=1):
    codigo, saida = registrar(c, aval)
    assert codigo == saida_esperada and f"FALHA {codigo_esperado}" in saida, saida
    assert listagem(c.registro) == []


# ---- família: o revisor não escapa da comparação por caractere invisível, largura cheia ou caixa
@pytest.mark.parametrize("familia", ["Anthropic", " anthropic ", "anthro\u200bpic", "\uff41nthropic", "ANTHROPIC\u200d"])
def test_familia_do_revisor_igual_a_da_linhagem_com_disfarce(c, familia):
    recusa(c, aval_de(c, revisor={"perfil": "qa", "modelo": "m", "familia": familia}, familia_linhagem="anthropic"),
           "AVAL-MESMA-FAMILIA")


@pytest.mark.parametrize("familia", ["openai\u200b", "OpenAI", "\uff4fpenai"])
def test_familia_do_revisor_igual_a_do_criterio_com_disfarce(c, familia):
    recusa(c, aval_de(c, revisor={"perfil": "qa", "modelo": "m", "familia": familia}, familia_linhagem="anthropic",
                      familia_criterio="openai"), "AVAL-REVISOR-DA-FAMILIA-DO-CRITERIO")


@pytest.mark.parametrize("revisor", [None, "texto", {"perfil": "qa"}, {"familia": 7}, {"familia": "\u200b"}, {"familia": "  "}])
def test_revisor_sem_familia_legivel(c, revisor):
    recusa(c, aval_de(c, revisor=revisor), "AVAL-MESMA-FAMILIA")


def test_familia_do_criterio_so_com_caractere_invisivel(c):
    recusa(c, aval_de(c, familia_criterio="\u200b"), "AVAL-SEM-FAMILIA-CRITERIO")


# ---- aval fora do esquema
def test_aval_que_nao_e_objeto_json(c, tmp_path):
    lista = tmp_path / "lista.json"
    lista.write_text("[1, 2]\n")
    recusa(c, lista, "AVAL-ILEGIVEL")


def test_aval_sem_autor_do_criterio(c):
    recusa(c, aval_de(c, criterio_autor="architect"), "AVAL-ILEGIVEL")


@pytest.mark.parametrize("campo,valor", [("pacote_defeituosos", "nenhum"), ("pacote_defeituosos", [1])])
def test_pacote_de_defeituosos_torto(c, campo, valor):
    recusa(c, aval_de(c, **{campo: valor}), "AVAL-SEM-PACOTE-DE-DEFEITUOSOS")


def test_substituto_declarado_com_id_invalido(c):
    recusa(c, aval_de(c, declaracao_substituto={"substitui_declarado": ["../x"], "motivo": "m"}), "AVAL-SEM-DECLARACAO-SUBSTITUTO")


@pytest.mark.parametrize("relacoes", [{"pais": [1], "origem": "o", "entrega": "e"}, {"pais": [], "origem": 1, "entrega": "e"},
                                      {"pais": [], "origem": "o", "entrega": 5}])
def test_relacoes_com_tipo_errado(c, relacoes):
    recusa(c, aval_de(c, relacoes=relacoes), "AVAL-SEM-RELACOES")


# ---- link no lugar do aval ou do .sig
def test_aval_que_e_link_simbolico(c, tmp_path):
    real = aval_de(c, nome="real.json")
    elo = tmp_path / "elo.json"
    elo.symlink_to(real)
    Path(str(elo) + ".sig").symlink_to(str(real) + ".sig")
    recusa(c, elo, "AVAL-ILEGIVEL")


def test_sig_que_e_link_simbolico(c, tmp_path):
    aval = aval_de(c)
    sig = Path(str(aval) + ".sig")
    guardado = tmp_path / "guardado.sig"
    sig.rename(guardado)
    sig.symlink_to(guardado)
    recusa(c, aval, "AVAL-ASSINATURA-INVALIDA")


def test_aval_conflitante_que_e_link_no_registro(c, tmp_path):
    aval = aval_de(c)
    c.registro.mkdir()
    (c.registro / f"{c.card}.aval.json").symlink_to(tmp_path / "alvo-do-link")
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA REGISTRO-CONFLITANTE" in saida, saida
    assert not (tmp_path / "alvo-do-link").exists()
    assert not (c.registro / f"{c.card}.lock.json").exists()


# ---- argumentos tortos: erro de uso, nada gravado
@pytest.mark.parametrize("conteudo_ocultos", ["não é json", '{"a": 1}', '["ok", 3]', '["ok", ""]'])
def test_ocultos_json_torto(c, tmp_path, conteudo_ocultos):
    ocultos = tmp_path / "ocultos.json"
    ocultos.write_text(conteudo_ocultos)
    codigo, saida = registrar(c, aval_de(c), "--ocultos-json", ocultos)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert listagem(c.registro) == []


def test_ocultos_json_inexistente(c, tmp_path):
    codigo, saida = registrar(c, aval_de(c), "--ocultos-json", tmp_path / "nao-existe.json")
    assert codigo == 3 and "ERRO:" in saida, saida
    assert listagem(c.registro) == []


def test_assinantes_inexistente(c, tmp_path):
    codigo, saida = h.cli("registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
                          "--assinantes", tmp_path / "nao-existe", "--aval", aval_de(c), "--agora", h.AGORA)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert listagem(c.registro) == []


def test_registro_que_e_um_arquivo(c, tmp_path):
    arquivo = tmp_path / "registro-arquivo"
    arquivo.write_text("x")
    codigo, saida = registrar(c, aval_de(c), registro=arquivo)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert arquivo.read_text() == "x"


@pytest.mark.parametrize("agora", ["-1", "abc", "1.5", ""])
def test_agora_invalido(c, agora):
    codigo, saida = h.cli("registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
                          "--assinantes", c.assinantes, "--aval", aval_de(c), "--agora", agora)
    assert codigo == 3, saida
    assert listagem(c.registro) == []


def test_repo_que_nao_e_repositorio(c, tmp_path):
    codigo, saida = h.cli("registrar", "--repo", tmp_path / "chaves", "--tests-commit", c.T, "--card", c.card, "--registro",
                          c.registro, "--assinantes", c.assinantes, "--aval", aval_de(c), "--agora", h.AGORA)
    assert codigo == 3, saida
    assert listagem(c.registro) == []


def test_marca_ilegivel_no_registro_nunca_vira_nada_achado(c):
    c.registro.mkdir()
    (c.registro / "velho.defeituoso.json").write_text("não é json")
    codigo, saida = registrar(c, aval_de(c))
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not (c.registro / f"{c.card}.lock.json").exists()


# ---- reexecução e escrita
def test_reexecucao_depois_de_um_aval_gravado_so_acrescenta_o_que_falta(c):
    aval = aval_de(c)
    assert registrar(c, aval)[0] == 0
    (c.registro / f"{c.card}.lock.json").chmod(0o644)
    (c.registro / f"{c.card}.lock.json").unlink()                  # simula a queda antes do lock
    antes = {n: (c.registro / n).read_bytes() for n in listagem(c.registro)}
    assert registrar(c, aval)[0] == 0
    for nome, dados in antes.items():
        assert (c.registro / nome).read_bytes() == dados
    assert listagem(c.registro) == sorted([f"{c.card}.aval.json", f"{c.card}.aval.json.sig", f"{c.card}.lock.json"])


def test_nenhum_temporario_fica_no_registro_nem_arquivo_gravavel(c):
    assert registrar(c, aval_de(c))[0] == 0
    for nome in listagem(c.registro):
        assert not nome.startswith("."), nome
        assert stat.S_IMODE(os.stat(c.registro / nome).st_mode) == 0o444


def test_lock_recusado_nao_cria_a_pasta_do_registro(c):
    recusa(c, aval_de(c, veredito="REPROVA"), "AVAL-NAO-APROVADO")
    assert not c.registro.exists()


def test_aval_assinado_e_gravado_com_a_mesma_assinatura_conferida(c):
    aval = aval_de(c)
    assert registrar(c, aval)[0] == 0
    lock = json.loads((c.registro / f"{c.card}.lock.json").read_text())
    assert lock["aval_sha256"] == h.sha256((c.registro / f"{c.card}.aval.json").read_bytes())


def test_o_registrar_roda_no_python_3_9_do_sistema(c):
    """O código tem de rodar no python3 do PATH (3.9): importa `registro` com o interpretador do sistema, se existir."""
    import subprocess
    py = "/usr/bin/python3"
    if not os.path.exists(py):
        pytest.skip("sem /usr/bin/python3")
    feito = subprocess.run([py, "-I", str(h.SCRIPT), "registrar", "--repo", str(c.repo), "--tests-commit", c.T, "--card",
                            "../x", "--registro", str(c.registro), "--assinantes", str(c.assinantes)],
                           capture_output=True, text=True, env={"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"})
    assert feito.returncode == 3 and "FALHA CARD-INVALIDO" in feito.stdout, feito.stdout + feito.stderr
