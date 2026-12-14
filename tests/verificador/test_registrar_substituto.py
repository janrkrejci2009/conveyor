# Acceptance tests frozen by the Architect for card t_6f1ef848 (recommitted without helper_lock.py, which main already has).
"""Card 7/9 (Critério v31): o vínculo por conteúdo e o ok do Jan dentro do `registrar` (verificador/registro.py). Testes do Architect.

Este card PORTA para registro.py (código do 6/9; os testes do 6/9 não mudam) a lógica do cmd_registrar do protótipo:
defeituosos_implicados (pai, origem, entrega, mesma origem/entrega de locks, ascendentes), os quitados por descendência de um
lock que já substituiu o defeituoso (lock.substitui), `--ok-jan SIG` (assinatura ssh do Jan, namespace criterio-substituto, sobre
`substitui:<ids ordenados por vírgula>-><card>:<manifesto_sha256>\\n`) e `--substitui ID`.
Códigos: SUBSTITUTO-SEM-OK-DO-JAN (exit 1), SUBSTITUTO-SEM-DEFEITUOSO (exit 1), OK-SEM-SUBSTITUI (exit 3). O lock ganha o campo
`substitui` (lista ordenada) SÓ quando houve substituição; sem ela o lock continua com os campos da D9. As recusas do aval
(AVAL-*, 6/9) vêm ANTES da conferência do Jan. O vínculo por conteúdo não tem janela de tempo (D7).
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

OUTRO = {"arquivos": ["tests/test_outro.py"], "testes": ["tests/test_outro.py::t"], "modulos": ["src/outro.py"]}


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


def msha(c):
    return h.sha256(h.manifesto_de(c.repo, c.T, c.card))


def aval_de(c, **campos):
    return h.fazer_aval(c.repo.parent / "aval.json", c.chaves, c.card, c.repo, c.T, **campos)


def registrar(c, aval, *extra):
    return h.cli("registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
                 "--assinantes", c.assinantes, "--agora", h.AGORA, "--aval", aval, *extra)


def ok_jan(c, ids, nome="jan.msg", card=None, manifesto=None):
    return h.ok_do_jan(c.chaves, c.repo.parent / nome, ids, card or c.card, manifesto or msha(c))


def lock_de(c):
    return json.loads((c.registro / f"{c.card}.lock.json").read_text(encoding="utf-8"))


def lock_do_substituto(c, nome, substitui, relacoes):
    """Lock de um card substituto que o Jan já assinou (escrito à mão: só importam relacoes e substitui)."""
    c.registro.mkdir(exist_ok=True)
    destino = c.registro / f"{nome}.lock.json"
    destino.write_text(json.dumps({"card": nome, "relacoes": relacoes, "substitui": substitui}, sort_keys=True) + "\n")
    return destino


def sem_lock(c):
    assert not (c.registro / f"{c.card}.lock.json").exists()


# ---- c) vínculo por conteúdo, sem card em comum: exige o Jan
def test_vinculo_por_conteudo_sem_ok_do_jan_recusa(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida
    assert "velho" in saida and f"substitui:velho->{c.card}:{msha(c)}" in saida, saida
    sem_lock(c)


def test_vinculo_por_conteudo_com_ok_do_jan_registra_e_grava_substitui(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]), "--ok-jan", ok_jan(c, ["velho"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["velho"]


def test_o_vinculo_por_conteudo_nao_tem_janela_de_tempo(c):
    h.marcar_na_mao(c.registro, "muito-velho", h.CONTEUDO, h.AGORA - 400 * h.DIA)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["muito-velho"]))
    assert codigo == 1 and "SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida


def test_sem_vinculo_o_lock_nao_tem_o_campo_substitui(c):
    h.marcar_na_mao(c.registro, "alheio", OUTRO, h.AGORA - 40 * h.DIA)
    codigo, saida = registrar(c, aval_de(c))
    assert codigo == 0, saida
    assert "substitui" not in lock_de(c)


# ---- c) descendente de substituto assinado: quitado
def test_descendente_de_substituto_assinado_esta_quitado(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    lock_do_substituto(c, "subst", ["velho"], {"pais": [], "origem": "o1", "entrega": "e1"})
    aval = aval_de(c, pacote_defeituosos=["velho"], relacoes={"pais": ["subst"], "origem": "o1", "entrega": "e1"})
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida
    assert "substitui" not in lock_de(c)


# ---- c) segundo clone da mesma entrega: não quitado
def test_segundo_clone_da_mesma_entrega_nao_esta_quitado(c):
    h.marcar_na_mao(c.registro, "velho", OUTRO, h.AGORA - 40 * h.DIA, entrega="velho")
    lock_do_substituto(c, "subst", ["velho"], {"pais": [], "origem": "o1", "entrega": "velho"})
    clone = aval_de(c, relacoes={"pais": [], "origem": "o2", "entrega": "velho"})
    codigo, saida = registrar(c, clone)
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida and "velho" in saida, saida
    sem_lock(c)
    filho = aval_de(c, relacoes={"pais": ["subst"], "origem": "o2", "entrega": "velho"})
    codigo, saida = registrar(c, filho)                 # o descendente do substituto assinado está quitado
    assert codigo == 0, saida


# ---- vínculo por pai, origem e entrega (relações do aval)
@pytest.mark.parametrize("relacoes", [
    {"pais": ["velho"], "origem": "o", "entrega": "e"},
    {"pais": [], "origem": "velho", "entrega": "e"},
    {"pais": [], "origem": "o", "entrega": "velho"},
])
def test_pai_origem_ou_entrega_defeituosos_exigem_o_jan(c, relacoes):
    h.marcar_na_mao(c.registro, "velho", OUTRO, h.AGORA - 40 * h.DIA)
    codigo, saida = registrar(c, aval_de(c, relacoes=relacoes))
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida
    codigo, saida = registrar(c, aval_de(c, relacoes=relacoes), "--ok-jan", ok_jan(c, ["velho"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["velho"]


# ---- d) T10: dois defeituosos implicados
@pytest.fixture
def dois(c):
    h.marcar_na_mao(c.registro, "d1", {"arquivos": ["tests/test_greet.py"], "testes": [], "modulos": []}, h.AGORA - 40 * h.DIA)
    h.marcar_na_mao(c.registro, "d2", {"arquivos": [], "testes": [], "modulos": ["src/greet.py"]}, h.AGORA - 40 * h.DIA)
    return aval_de(c, pacote_defeituosos=["d1", "d2"])


def test_t10_assinatura_nomeando_so_um_dos_dois_recusa(c, dois):
    codigo, saida = registrar(c, dois, "--ok-jan", ok_jan(c, ["d1"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida
    assert f"substitui:d1,d2->{c.card}:{msha(c)}" in saida, saida
    sem_lock(c)


def test_t10_assinatura_nomeando_os_dois_registra(c, dois):
    codigo, saida = registrar(c, dois, "--ok-jan", ok_jan(c, ["d2", "d1"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["d1", "d2"]


# ---- a assinatura do Jan tem de ser do Jan, do card e do manifesto
def test_assinatura_para_outro_card_recusa(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    assinatura = ok_jan(c, ["velho"], card="outro-card")
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]), "--ok-jan", assinatura)
    assert codigo == 1 and "SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida


def test_assinatura_para_outro_manifesto_recusa(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    assinatura = ok_jan(c, ["velho"], manifesto="0" * 64)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]), "--ok-jan", assinatura)
    assert codigo == 1 and "SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida


def test_assinatura_com_a_chave_do_host_nao_vale_como_a_do_jan(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    msg = c.repo.parent / "msg"
    msg.write_text(f"substitui:velho->{c.card}:{msha(c)}\n")
    sig = h.assinar(msg, c.chaves / "host", h.NS_JAN)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]), "--ok-jan", sig)
    assert codigo == 1 and "SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida


# ---- --substitui e --ok-jan soltos
def test_substitui_declarado_de_card_que_nao_e_defeituoso(c):
    codigo, saida = registrar(c, aval_de(c), "--substitui", "nao-e-defeituoso", "--ok-jan", ok_jan(c, ["nao-e-defeituoso"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-DEFEITUOSO" in saida, saida
    sem_lock(c)


def test_substitui_declarado_de_defeituoso_exige_o_jan_e_registra_com_ele(c):
    h.marcar_na_mao(c.registro, "velho", OUTRO, h.AGORA - 40 * h.DIA)
    codigo, saida = registrar(c, aval_de(c), "--substitui", "velho")
    assert codigo == 1 and "SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida
    codigo, saida = registrar(c, aval_de(c), "--substitui", "velho", "--ok-jan", ok_jan(c, ["velho"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["velho"]


def test_ok_jan_sem_nenhum_vinculo(c):
    codigo, saida = registrar(c, aval_de(c), "--ok-jan", ok_jan(c, ["x"]))
    assert codigo == 3 and "FALHA OK-SEM-SUBSTITUI" in saida, saida
    sem_lock(c)


# ---- as recusas do aval (6/9) continuam antes do Jan
def test_recusa_do_aval_vem_antes_da_conferencia_do_jan(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=[]), "--ok-jan", ok_jan(c, ["velho"]))
    assert codigo == 1 and "FALHA AVAL-SEM-PACOTE-DE-DEFEITUOSOS" in saida, saida
    sem_lock(c)
