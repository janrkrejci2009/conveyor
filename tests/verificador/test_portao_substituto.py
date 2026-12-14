# Acceptance tests frozen by the Architect for card t_fb3a692c (recommitted without helper_lock.py, which main already has).
"""Card 8/9 (Critério v31): o portão do substituto disfarçado, ligado ao `registrar` (verificador/portao_substituto.py + registro.py).

Funde o protótipo fluxo/portao_substituto.py em verificador/ (módulo portao_substituto.py; funções palavras, mesmo_objetivo,
objetivo_do_corpo, detectar) e liga ao `registrar` do 6/9 e 7/9, SEM mudar o esquema do aval (D10) nem os testes dos cards 5, 6 e 7.
`registrar` ganha `--corpo-do-card F`: o objetivo do plano novo = as linhas `GOAL:` do corpo + "\\n" + a seção ACCEPTANCE (acceptance.py);
sem a flag, o objetivo é o criterios_texto do manifesto. Com a flag, antes do lock o registrar grava <card>.objetivo.txt com esse
objetivo (O_EXCL, 0444; já existente com conteúdo diferente = `FALHA REGISTRO-CONFLITANTE`, idêntico = vale; lock sempre por último).
Detecção (determinística, sem modelo): para cada defeituoso do pacote_substituto (fechado em <= 30 dias) que não está quitado por
descendência: mesmo arquivo de teste, mesmo ID de teste (conteudo do defeituoso x conteudo do plano novo) ou objetivo com
sobreposição >= 0,6 (|palavras comuns| / min(|A|, |B|); palavra = [a-zà-ú0-9_]{4,} em minúsculas, menos as vazias:
devolve deve quando para com sem pendente tests goal acceptance card). O objetivo do defeituoso vem de <id>.objetivo.txt, senão do
criterios_texto da marca. Mais os ids que o revisor declarou (declaracao_substituto.substitui_declarado) e que estão no pacote.
Detectado ou declarado, sem a assinatura do Jan sobre `substitui:<ids>-><card>:<manifesto_sha256>\\n` = `FALHA
SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN` (exit 1), com a MESMA mensagem a assinar do 7/9; o conjunto implicado é a UNIÃO com os do
7/9 (vínculo por conteúdo, pai, origem, entrega). Com o ok, o lock grava `substitui`.
"""
import ast
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

OUTRO = {"arquivos": ["tests/test_outro.py"], "testes": ["tests/test_outro.py::t"], "modulos": ["src/outro.py"]}
OBJ_DESPEDIDA = ("GOAL: despedida\nACCEPTANCE:\n- farewell devolve Goodbye capitalizado\n- farewell vazio levanta KeyError\n"
                 "- farewell numero levanta OverflowError")
DISFARCADO = re.compile(r"FALHA SUBSTITUTO(-DISFARCADO)?-SEM-OK-DO-JAN")


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


@pytest.fixture(scope="module")
def portao():
    caminho = h.VERIFICADOR / "portao_substituto.py"
    assert caminho.is_file(), f"falta {caminho}"
    if str(h.VERIFICADOR) not in sys.path:
        sys.path.insert(0, str(h.VERIFICADOR))
    spec = importlib.util.spec_from_file_location("v31_portao_sob_teste", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def objetivo_do_card(c):
    corpo = c.corpo.read_text(encoding="utf-8")
    acc = h._acceptance()
    gols = "\n".join(l for l in corpo.splitlines() if l.upper().startswith("GOAL:"))
    return gols + "\n" + acc.secao_acceptance(corpo)


def msha(c):
    return h.sha256(h.manifesto_de(c.repo, c.T, c.card))


def semear(c, nome, dias, objetivo, conteudo=OUTRO):
    h.marcar_na_mao(c.registro, nome, conteudo, h.AGORA - dias * h.DIA)
    (c.registro / f"{nome}.objetivo.txt").write_text(objetivo, encoding="utf-8")


def aval_de(c, pacote_substituto, substitui_declarado=(), **campos):
    return h.fazer_aval(c.repo.parent / "aval.json", c.chaves, c.card, c.repo, c.T, pacote_substituto=sorted(pacote_substituto),
                        declaracao_substituto={"substitui_declarado": sorted(substitui_declarado), "motivo": "motivo do revisor"}, **campos)


def registrar(c, aval, *extra, corpo=True):
    args = ["registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
            "--assinantes", c.assinantes, "--agora", h.AGORA, "--aval", aval]
    if corpo:
        args += ["--corpo-do-card", c.corpo]
    return h.cli(*args, *extra)


def ok_jan(c, ids, nome="jan.msg", card=None):
    return h.ok_do_jan(c.chaves, c.repo.parent / nome, ids, card or c.card, msha(c))


def lock_de(c):
    return json.loads((c.registro / f"{c.card}.lock.json").read_text(encoding="utf-8"))


def sem_lock(c):
    assert not (c.registro / f"{c.card}.lock.json").exists()


# ---- a) N1 a N7 do fluxo-v31 §6
def test_n3_revisor_declara_nenhum_mas_o_objetivo_e_o_mesmo(c):
    semear(c, "d1", 5, objetivo_do_card(c))
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida, saida
    assert "d1" in saida and "mesmo objetivo" in saida, saida
    assert f"substitui:d1->{c.card}:{msha(c)}" in saida, saida
    sem_lock(c)


def test_n3b_objetivo_parecido_mas_com_acceptance_mais_fraco_tambem_e_barrado(c):
    # o `Ideia:` novo troca nomes mas repete o objetivo: GOAL + ACCEPTANCE com a mesma maioria das palavras
    parecido = objetivo_do_card(c).replace("saudacao", "cumprimento").replace('- greet("") levanta ValueError\n', "")
    semear(c, "d1", 5, parecido)
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 1 and "SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida, saida


def test_n4_revisor_declara_que_substitui_o_d1_sem_o_jan(c):
    semear(c, "d1", 5, OBJ_DESPEDIDA)                       # nada em comum: só a declaração implica o d1
    codigo, saida = registrar(c, aval_de(c, ["d1"], substitui_declarado=["d1"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida, saida
    assert "d1" in saida and "declarado" in saida, saida
    sem_lock(c)


def test_n5_assinatura_do_jan_para_outro_card(c):
    semear(c, "d1", 5, objetivo_do_card(c))
    codigo, saida = registrar(c, aval_de(c, ["d1"]), "--ok-jan", ok_jan(c, ["d1"], card="outro-card"))
    assert codigo == 1 and "SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida, saida
    sem_lock(c)


def test_n6_com_a_assinatura_do_jan_registra_e_grava_substitui(c):
    semear(c, "d1", 5, objetivo_do_card(c))
    codigo, saida = registrar(c, aval_de(c, ["d1"]), "--ok-jan", ok_jan(c, ["d1"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["d1"]


def test_n7_controle_outro_objetivo_e_declarando_nenhum_registra_sem_o_jan(c):
    semear(c, "d1", 5, OBJ_DESPEDIDA)
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 0, saida
    assert "substitui" not in lock_de(c)


# ---- b) a declaração do revisor com lista nomeada exige o ok do Jan por nome
def test_declaracao_com_lista_exige_o_ok_do_jan_por_nome(c):
    semear(c, "d1", 5, OBJ_DESPEDIDA)
    semear(c, "d2", 6, OBJ_DESPEDIDA)
    aval = aval_de(c, ["d1", "d2"], substitui_declarado=["d1", "d2"])
    codigo, saida = registrar(c, aval, "--ok-jan", ok_jan(c, ["d1"]))
    assert codigo == 1 and DISFARCADO.search(saida), saida
    assert f"substitui:d1,d2->{c.card}:{msha(c)}" in saida, saida
    codigo, saida = registrar(c, aval, "--ok-jan", ok_jan(c, ["d2", "d1"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["d1", "d2"]


def test_id_declarado_fora_do_pacote_nao_vira_substituicao(c):
    semear(c, "d1", 5, OBJ_DESPEDIDA)
    codigo, saida = registrar(c, aval_de(c, ["d1"], substitui_declarado=["fantasma"]))
    assert codigo == 0, saida
    assert "substitui" not in lock_de(c)


# ---- c) detecção por objetivo barra mesmo com a declaração "nenhum"; também por arquivo e por ID de teste
def test_detecao_por_mesmo_arquivo_de_teste(c):
    semear(c, "d1", 5, OBJ_DESPEDIDA, conteudo={"arquivos": ["tests/test_greet.py"], "testes": [], "modulos": []})
    codigo, saida = registrar(c, aval_de(c, ["d1"], pacote_defeituosos=["d1"]))      # o 7/9 também liga d1 por conteúdo
    assert codigo == 1 and DISFARCADO.search(saida) and "tests/test_greet.py" in saida, saida


def test_detecao_por_mesmo_id_de_teste(c):
    semear(c, "d1", 5, OBJ_DESPEDIDA, conteudo={"arquivos": [], "testes": [h.IDS[0]], "modulos": []})
    codigo, saida = registrar(c, aval_de(c, ["d1"], pacote_defeituosos=["d1"]))
    assert codigo == 1 and DISFARCADO.search(saida), saida


def test_o_defeituoso_de_mais_de_30_dias_fica_fora_do_pacote_e_da_detecao(c):
    semear(c, "velho", 40, objetivo_do_card(c))
    codigo, saida = registrar(c, aval_de(c, []))
    assert codigo == 0, saida                               # só o vínculo por conteúdo (7/9) seria sem janela
    assert "substitui" not in lock_de(c)


def test_sem_corpo_do_card_o_objetivo_vem_do_manifesto(c):
    semear(c, "d1", 5, h._acceptance().secao_acceptance(c.corpo.read_text(encoding="utf-8")))
    codigo, saida = registrar(c, aval_de(c, ["d1"]), corpo=False)
    assert codigo == 1 and DISFARCADO.search(saida), saida
    assert not (c.registro / f"{c.card}.objetivo.txt").exists()


# ---- união com o vínculo do 7/9
def test_uniao_do_vinculo_por_conteudo_com_a_deteccao_na_mesma_mensagem(c):
    h.marcar_na_mao(c.registro, "d1", h.CONTEUDO, h.AGORA - 40 * h.DIA)          # vínculo por conteúdo (7/9)
    semear(c, "d2", 5, objetivo_do_card(c))                                          # detectado pelo objetivo (8/9)
    aval = aval_de(c, ["d2"], pacote_defeituosos=["d1"])
    codigo, saida = registrar(c, aval, "--ok-jan", ok_jan(c, ["d1"]))
    assert codigo == 1 and DISFARCADO.search(saida), saida
    assert f"substitui:d1,d2->{c.card}:{msha(c)}" in saida, saida
    codigo, saida = registrar(c, aval, "--ok-jan", ok_jan(c, ["d1", "d2"]))
    assert codigo == 0, saida
    assert lock_de(c)["substitui"] == ["d1", "d2"]


# ---- d) objetivo.txt só-cria (O_EXCL); falha no meio não deixa lock
def test_registrar_grava_o_objetivo_do_plano(c):
    codigo, saida = registrar(c, aval_de(c, []))
    assert codigo == 0, saida
    arquivo = c.registro / f"{c.card}.objetivo.txt"
    assert arquivo.read_text(encoding="utf-8") == objetivo_do_card(c)
    assert arquivo.stat().st_mode & 0o777 == 0o444


def test_objetivo_ja_existente_com_outro_conteudo_recusa_sem_lock_e_depois_conclui(c):
    c.registro.mkdir()
    conflito = c.registro / f"{c.card}.objetivo.txt"
    conflito.write_text("outro objetivo\n")
    conflito.chmod(0o444)
    aval = aval_de(c, [])
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA REGISTRO-CONFLITANTE" in saida, saida
    sem_lock(c)
    conflito.chmod(0o644)
    conflito.unlink()
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida
    assert (c.registro / f"{c.card}.lock.json").exists()


def test_objetivo_ja_existente_identico_vale(c):
    c.registro.mkdir()
    (c.registro / f"{c.card}.objetivo.txt").write_text(objetivo_do_card(c), encoding="utf-8")
    codigo, saida = registrar(c, aval_de(c, []))
    assert codigo == 0, saida


def test_recusa_do_portao_nao_deixa_objetivo_nem_aval_no_registro(c):
    semear(c, "d1", 5, objetivo_do_card(c))
    antes = sorted(p.name for p in c.registro.iterdir())
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 1, saida
    assert sorted(p.name for p in c.registro.iterdir()) == antes


# ---- e) o esquema do aval (D10) não muda
def test_o_aval_do_teste_segue_o_esquema_d10_e_continua_aceito(c):
    aval = aval_de(c, [])
    assert set(json.loads(aval.read_text())) == {"card", "manifesto_sha256", "criterios_sha256", "pacote_sha256", "veredito", "revisor",
                                                  "familia_linhagem", "familia_criterio", "criterio_autor", "relacoes",
                                                  "pacote_defeituosos", "pacote_consultado", "pacote_substituto",
                                                  "declaracao_substituto"}
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida


# ---- funções puras do módulo
def test_palavras_e_sobreposicao(portao):
    assert portao.palavras("O greet DEVOLVE Hello, Ana!") == {"greet", "hello"}
    assert portao.mesmo_objetivo("greet hello saudacao amigavel", "greet hello saudacao amigavel") == 1.0
    assert portao.mesmo_objetivo("greet hello saudacao amigavel", "farewell goodbye") == 0.0
    assert portao.mesmo_objetivo("", "greet") == 0.0
    assert portao.mesmo_objetivo("alfa beta gama delta", "alfa beta gama zeta omega") == pytest.approx(0.75)


def test_objetivo_do_corpo(portao, c):
    corpo = c.corpo.read_text(encoding="utf-8")
    assert portao.objetivo_do_corpo(corpo) == objetivo_do_card(c)


def test_modulo_parseia_como_python_3_9():
    for nome in ("portao_substituto.py", "registro.py"):
        caminho = h.VERIFICADOR / nome
        assert caminho.is_file(), f"falta {caminho}"
        ast.parse(caminho.read_text(encoding="utf-8"), feature_version=(3, 9))
