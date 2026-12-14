# Acceptance tests frozen by the Architect for card t_6f1ef848 (recommitted without helper_lock.py, which main already has).
"""Card 7/9 (Critério v31): `marcar-defeituoso` e `pacote-plano` (verificador/defeituosos.py). Testes de aceite do Architect.

  marcar-defeituoso --repo R --card C --registro DIR --motivo TXT [--agora EPOCH]
      grava <C>.defeituoso.json (O_EXCL, 0444) = {card, fechamento: "CRITERIO_DEFEITUOSO", motivo, conteudo (do lock), criterios_texto
      (da seção ACCEPTANCE do manifesto em lock.tests_commit), entrega (lock.relacoes.entrega), fechado_em (--agora)}.
      Sem lock: `FALHA SEM-LOCK` (exit 3). Repetido: exit 0, "já estava marcado", arquivo intacto.
  pacote-plano --repo R --tests-commit T --card C --registro DIR [--agora EPOCH]
      stdout = JSON {card, conteudo, pacote_sha256 (= pacote-digest do 5/9), defeituosos_do_mesmo_conteudo: {id: entrada},
      defeituosos_30_dias: {id: entrada}}; entrada = {motivo, acceptance, arquivos_de_teste, testes, objetivo} (+ cruzou nos do
      mesmo conteúdo; + fechado_ha_dias nos de 30 dias). `objetivo` = conteúdo de <id>.objetivo.txt se existir, senão o acceptance.
      Mesmo conteúdo = sem janela de tempo (D7); 30 dias = fechado_em até 30 dias antes de --agora (inclusive). O relógio é a flag.
"""
import ast
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

OUTRO = {"arquivos": ["tests/test_outro.py"], "testes": ["tests/test_outro.py::t"], "modulos": ["src/outro.py"]}


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


def com_lock(c, **extras):
    return h.montar_lock(c.registro, c.card, c.repo, c.T, conteudo=h.CONTEUDO, **extras)


def marcar(c, card=None, motivo="teste contradiz o contrato", agora=h.AGORA):
    return h.cli("marcar-defeituoso", "--repo", c.repo, "--card", card or c.card, "--registro", c.registro, "--motivo", motivo,
                 "--agora", agora)


def marca_de(c):
    return json.loads((c.registro / f"{c.card}.defeituoso.json").read_text(encoding="utf-8"))


# ---- a) marcar-defeituoso: só-cria, grava fechado_em
def test_marcar_grava_o_conteudo_do_lock_e_fechado_em(c):
    com_lock(c, relacoes={"pais": [], "origem": "o1", "entrega": "e1"})
    codigo, saida = marcar(c)
    assert codigo == 0, saida
    marca = marca_de(c)
    assert set(marca) == {"card", "fechamento", "motivo", "conteudo", "criterios_texto", "entrega", "fechado_em"}
    assert marca["card"] == c.card and marca["fechamento"] == "CRITERIO_DEFEITUOSO"
    assert marca["motivo"] == "teste contradiz o contrato"
    assert marca["conteudo"] == h.CONTEUDO
    assert marca["criterios_texto"] == json.loads(h.manifesto_de(c.repo, c.T, c.card))["criterios_texto"]
    assert marca["entrega"] == "e1" and marca["fechado_em"] == h.AGORA
    assert (c.registro / f"{c.card}.defeituoso.json").stat().st_mode & 0o777 == 0o444


def test_marcar_de_novo_nao_sobrescreve(c):
    com_lock(c)
    assert marcar(c)[0] == 0
    antes = (c.registro / f"{c.card}.defeituoso.json").read_bytes()
    codigo, saida = marcar(c, motivo="outro motivo", agora=h.AGORA + h.DIA)
    assert codigo == 0 and "já estava marcado" in saida, saida
    assert (c.registro / f"{c.card}.defeituoso.json").read_bytes() == antes


def test_marcar_card_sem_lock_recusa(c):
    codigo, saida = marcar(c)
    assert codigo == 3 and "FALHA SEM-LOCK" in saida, saida
    assert not (c.registro / f"{c.card}.defeituoso.json").exists()


@pytest.mark.parametrize("card", ["../x", "/x", "a/b", ".oculto"])
def test_marcar_card_invalido(c, tmp_path, card):
    com_lock(c)
    antes = {p for p in tmp_path.rglob("*") if ".git" not in p.parts}
    codigo, saida = marcar(c, card=card)
    assert codigo == 3 and "FALHA CARD-INVALIDO" in saida, saida
    assert {p for p in tmp_path.rglob("*") if ".git" not in p.parts} == antes


# ---- b) pacote-plano
@pytest.fixture
def registro_cheio(c):
    h.marcar_na_mao(c.registro, "d40-mesmo", h.CONTEUDO, h.AGORA - 40 * h.DIA, motivo="motivo de 40 dias")
    h.marcar_na_mao(c.registro, "d5-outro", OUTRO, h.AGORA - 5 * h.DIA, motivo="motivo de 5 dias")
    h.marcar_na_mao(c.registro, "d5-mesmo", h.CONTEUDO, h.AGORA - 5 * h.DIA, motivo="motivo do mesmo, 5 dias")
    h.marcar_na_mao(c.registro, "d400-outro", OUTRO, h.AGORA - 400 * h.DIA)
    (c.registro / "d5-outro.objetivo.txt").write_text("objetivo registrado do d5-outro\n")
    return c


def pacote(c, agora=h.AGORA):
    codigo, saida = h.cli("pacote-plano", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
                          "--agora", agora)
    assert codigo == 0, saida
    return json.loads(saida)


def test_pacote_traz_mesmo_conteudo_sem_janela_e_os_ultimos_30_dias(registro_cheio):
    c = registro_cheio
    dados = pacote(c)
    assert dados["card"] == c.card and dados["conteudo"] == h.CONTEUDO
    assert sorted(dados["defeituosos_do_mesmo_conteudo"]) == ["d40-mesmo", "d5-mesmo"]
    assert sorted(dados["defeituosos_30_dias"]) == ["d5-mesmo", "d5-outro"]
    mesmo = dados["defeituosos_do_mesmo_conteudo"]["d40-mesmo"]
    assert mesmo["motivo"] == "motivo de 40 dias"
    assert mesmo["cruzou"] == {"arquivos": ["tests/test_greet.py"], "testes": sorted(h.IDS), "modulos": ["src/greet.py"]}
    assert mesmo["arquivos_de_teste"] == h.CONTEUDO["arquivos"] and mesmo["testes"] == h.CONTEUDO["testes"]
    assert mesmo["acceptance"] == "ACCEPTANCE:\n- x"
    recente = dados["defeituosos_30_dias"]["d5-outro"]
    assert recente["motivo"] == "motivo de 5 dias" and recente["fechado_ha_dias"] == 5.0
    assert recente["arquivos_de_teste"] == OUTRO["arquivos"] and recente["testes"] == OUTRO["testes"]
    assert recente["acceptance"] == "ACCEPTANCE:\n- x"


def test_objetivo_vem_do_arquivo_do_registro_ou_do_acceptance(registro_cheio):
    c = registro_cheio
    dados = pacote(c)
    assert dados["defeituosos_30_dias"]["d5-outro"]["objetivo"].strip() == "objetivo registrado do d5-outro"
    assert dados["defeituosos_30_dias"]["d5-mesmo"]["objetivo"] == "ACCEPTANCE:\n- x"


def test_o_pacote_chama_o_pacote_digest_do_5_9(registro_cheio):
    c = registro_cheio
    codigo, digest = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card)
    assert codigo == 0 and re.fullmatch(r"[0-9a-f]{64}", digest), digest
    assert pacote(c)["pacote_sha256"] == digest


def test_o_relogio_e_a_flag_agora(registro_cheio):
    c = registro_cheio
    dados = pacote(c, agora=h.AGORA + 100 * h.DIA)
    assert dados["defeituosos_30_dias"] == {}                                  # tudo fechou há mais de 30 dias
    assert sorted(dados["defeituosos_do_mesmo_conteudo"]) == ["d40-mesmo", "d5-mesmo"]    # o conteúdo não tem janela
    dados = pacote(c, agora=h.AGORA - 20 * h.DIA + 30 * h.DIA)
    assert "d40-mesmo" not in dados["defeituosos_30_dias"]


def test_o_limite_de_30_dias_e_inclusivo(c):
    h.marcar_na_mao(c.registro, "no-limite", OUTRO, h.AGORA - 30 * h.DIA)
    h.marcar_na_mao(c.registro, "um-segundo-alem", OUTRO, h.AGORA - 30 * h.DIA - 1)
    assert sorted(pacote(c)["defeituosos_30_dias"]) == ["no-limite"]


def test_registro_vazio_ou_inexistente_da_pacote_vazio(c):
    dados = pacote(c)
    assert dados["defeituosos_do_mesmo_conteudo"] == {} and dados["defeituosos_30_dias"] == {}


def test_pacote_card_invalido(c):
    codigo, saida = h.cli("pacote-plano", "--repo", c.repo, "--tests-commit", c.T, "--card", "../x", "--registro", c.registro,
                          "--agora", h.AGORA)
    assert codigo == 3 and "FALHA CARD-INVALIDO" in saida, saida


def test_o_proprio_card_nunca_aparece_no_pacote_de_mesmo_conteudo(c):
    h.marcar_na_mao(c.registro, c.card, h.CONTEUDO, h.AGORA - 1 * h.DIA)
    assert pacote(c)["defeituosos_do_mesmo_conteudo"] == {}


def test_modulo_parseia_como_python_3_9():
    caminho = h.VERIFICADOR / "defeituosos.py"
    assert caminho.is_file(), f"falta {caminho}"
    ast.parse(caminho.read_text(encoding="utf-8"), feature_version=(3, 9))
