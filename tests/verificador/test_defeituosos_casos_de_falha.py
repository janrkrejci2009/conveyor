"""Casos de falha do card 7/9 (developer): `marcar-defeituoso`, `pacote-plano` e o vínculo/ok do Jan no `registrar`.

Complementa os testes de aceite do Architect (test_defeituosos.py e test_registrar_substituto.py) com entrada torta, dado
do registro ilegível (nunca vira "nada achado"), repetição e caminhos fora do registro. Só dados de teste inventados.
"""
import json
import os
import sys
import time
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


def marca_path(c, card=None):
    return c.registro / f"{card or c.card}.defeituoso.json"


def marcar(c, *extra, motivo="teste contradiz o contrato"):
    return h.cli("marcar-defeituoso", "--repo", c.repo, "--card", c.card, "--registro", c.registro, "--motivo", motivo, *extra)


def pacote(c, agora=h.AGORA, registro=None):
    return h.cli("pacote-plano", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro",
                 registro or c.registro, "--agora", agora)


def registrar(c, aval, *extra):
    return h.cli("registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
                 "--assinantes", c.assinantes, "--agora", h.AGORA, "--aval", aval, *extra)


def aval_de(c, **campos):
    return h.fazer_aval(c.repo.parent / "aval.json", c.chaves, c.card, c.repo, c.T, **campos)


def msha(c):
    return h.sha256(h.manifesto_de(c.repo, c.T, c.card))


def ok_jan(c, ids):
    return h.ok_do_jan(c.chaves, c.repo.parent / "jan.msg", ids, c.card, msha(c))


def lock_path(c):
    return c.registro / f"{c.card}.lock.json"


def lock_escrito(c, nome, relacoes, **extras):
    c.registro.mkdir(exist_ok=True)
    dado = {"card": nome, "relacoes": relacoes}
    dado.update(extras)
    (c.registro / f"{nome}.lock.json").write_text(json.dumps(dado, sort_keys=True) + "\n")


# ---------------------------------------------------------------- marcar-defeituoso
@pytest.mark.parametrize("motivo", ["", "   "])
def test_marcar_motivo_vazio_recusa_sem_gravar(c, motivo):
    com_lock(c)
    codigo, saida = marcar(c, "--agora", h.AGORA, motivo=motivo)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not marca_path(c).exists()


def test_marcar_sem_agora_usa_o_relogio_do_sistema(c):
    com_lock(c)
    antes = int(time.time())
    assert marcar(c)[0] == 0
    depois = int(time.time())
    assert antes <= json.loads(marca_path(c).read_text())["fechado_em"] <= depois


def test_marcar_lock_ilegivel_nao_grava_marca(c):
    c.registro.mkdir()
    lock_path(c).write_text("não é json")
    codigo, saida = marcar(c, "--agora", h.AGORA)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not marca_path(c).exists()


def test_marcar_lock_que_e_link_nao_grava_marca(c, tmp_path):
    real = com_lock(c)
    guardado = tmp_path / "lock-de-fora.json"
    guardado.write_bytes(real.read_bytes())
    real.chmod(0o644)
    real.unlink()
    lock_path(c).symlink_to(guardado)
    codigo, saida = marcar(c, "--agora", h.AGORA)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not marca_path(c).exists()


def test_marcar_lock_de_outro_manifesto_nao_grava_marca(c):
    com_lock(c, manifesto_sha256="0" * 64)
    codigo, saida = marcar(c, "--agora", h.AGORA)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not marca_path(c).exists()


def test_marcar_lock_com_tests_commit_que_nao_existe(c):
    com_lock(c, tests_commit="f" * 40)
    codigo, saida = marcar(c, "--agora", h.AGORA)
    assert codigo == 3, saida
    assert not marca_path(c).exists()


def test_marcar_lock_sem_entrega_nao_grava_marca(c):
    com_lock(c, relacoes={"pais": [], "origem": "o1"})
    codigo, saida = marcar(c, "--agora", h.AGORA)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not marca_path(c).exists()


def test_marcar_com_marca_estranha_no_lugar_nao_diz_que_ja_estava_marcado(c):
    com_lock(c)
    marca_path(c).write_text(json.dumps({"card": "outro", "fechamento": "OUTRA-COISA"}))
    antes = marca_path(c).read_bytes()
    codigo, saida = marcar(c, "--agora", h.AGORA)
    assert codigo == 3 and "já estava marcado" not in saida, saida
    assert marca_path(c).read_bytes() == antes


def test_marcar_registro_que_e_arquivo(c, tmp_path):
    arquivo = tmp_path / "registro-arquivo"
    arquivo.write_text("x")
    codigo, saida = h.cli("marcar-defeituoso", "--repo", c.repo, "--card", c.card, "--registro", arquivo, "--motivo", "m",
                          "--agora", h.AGORA)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert arquivo.read_text() == "x"


def test_marcar_nao_deixa_temporario_no_registro(c):
    com_lock(c)
    assert marcar(c, "--agora", h.AGORA)[0] == 0
    assert sorted(os.listdir(c.registro)) == sorted([f"{c.card}.lock.json", f"{c.card}.defeituoso.json"])


def test_motivo_nao_aparece_na_saida(c):
    com_lock(c)
    codigo, saida = marcar(c, "--agora", h.AGORA, motivo="texto-do-projeto-que-nao-sai")
    assert codigo == 0 and "texto-do-projeto-que-nao-sai" not in saida, saida


# ---------------------------------------------------------------- pacote-plano
def test_pacote_com_marca_ilegivel_falha_em_vez_de_vir_vazio(c):
    c.registro.mkdir()
    (c.registro / "velho.defeituoso.json").write_text("não é json")
    codigo, saida = pacote(c)
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not saida.lstrip().startswith("{")


def test_pacote_com_marca_sem_fechado_em_falha(c):
    h.marcar_na_mao(c.registro, "velho", OUTRO, h.AGORA)
    caminho = c.registro / "velho.defeituoso.json"
    dado = json.loads(caminho.read_text())
    del dado["fechado_em"]
    caminho.chmod(0o644)
    caminho.write_text(json.dumps(dado))
    codigo, saida = pacote(c)
    assert codigo == 3 and "ERRO:" in saida, saida


def test_pacote_com_objetivo_que_e_link_falha(c, tmp_path):
    h.marcar_na_mao(c.registro, "velho", OUTRO, h.AGORA - h.DIA)
    fora = tmp_path / "fora.txt"
    fora.write_text("texto de fora do registro")
    (c.registro / "velho.objetivo.txt").symlink_to(fora)
    codigo, saida = pacote(c)
    assert codigo == 3 and "texto de fora do registro" not in saida, saida


def test_pacote_t_que_nao_existe(c):
    codigo, saida = h.cli("pacote-plano", "--repo", c.repo, "--tests-commit", "f" * 40, "--card", c.card, "--registro",
                          c.registro, "--agora", h.AGORA)
    assert codigo == 3 and "FALHA SEM-MANIFESTO" in saida, saida


def test_pacote_registro_que_e_arquivo(c, tmp_path):
    arquivo = tmp_path / "registro-arquivo"
    arquivo.write_text("x")
    codigo, saida = pacote(c, registro=arquivo)
    assert codigo == 3 and "ERRO:" in saida, saida


def test_pacote_duas_vezes_da_o_mesmo_e_nao_escreve_nada(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 3 * h.DIA)
    antes = sorted(os.listdir(c.registro))
    primeiro, segundo = pacote(c), pacote(c)
    assert primeiro == segundo and primeiro[0] == 0
    assert sorted(os.listdir(c.registro)) == antes


@pytest.mark.parametrize("agora", ["-1", "abc", ""])
def test_pacote_agora_invalido(c, agora):
    codigo, saida = pacote(c, agora=agora)
    assert codigo == 3, saida


# ---------------------------------------------------------------- registrar: vínculos, ok do Jan, caminhos
def test_substitui_com_id_invalido_e_erro_de_uso(c):
    codigo, saida = registrar(c, aval_de(c), "--substitui", "../velho")
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not lock_path(c).exists()


def test_lock_ilegivel_no_registro_nunca_vira_nada_ligado(c):
    c.registro.mkdir()
    (c.registro / "outro.lock.json").write_text("não é json")
    codigo, saida = registrar(c, aval_de(c))
    assert codigo == 3 and "ERRO:" in saida, saida
    assert not lock_path(c).exists()


def test_ascendente_de_lock_ligado_e_defeituoso_exige_o_jan(c):
    h.marcar_na_mao(c.registro, "avo", OUTRO, h.AGORA - 40 * h.DIA)
    lock_escrito(c, "pai-card", {"pais": ["avo"], "origem": "o7", "entrega": "e7"})
    aval = aval_de(c, relacoes={"pais": ["pai-card"], "origem": "o8", "entrega": "e8"})
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida and "avo" in saida, saida
    codigo, saida = registrar(c, aval, "--ok-jan", ok_jan(c, ["avo"]))
    assert codigo == 0, saida
    assert json.loads(lock_path(c).read_text())["substitui"] == ["avo"]


def test_lock_defeituoso_da_mesma_origem_exige_o_jan(c):
    h.marcar_na_mao(c.registro, "irmao", OUTRO, h.AGORA - 40 * h.DIA)
    lock_escrito(c, "irmao", {"pais": [], "origem": "o-comum", "entrega": "e-irmao"})
    codigo, saida = registrar(c, aval_de(c, relacoes={"pais": [], "origem": "o-comum", "entrega": "e-novo"}))
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida and "irmao" in saida, saida


def test_marca_da_mesma_entrega_sem_lock_exige_o_jan(c):
    h.marcar_na_mao(c.registro, "antigo", OUTRO, h.AGORA - 40 * h.DIA, entrega="e-comum")
    codigo, saida = registrar(c, aval_de(c, relacoes={"pais": [], "origem": "o-novo", "entrega": "e-comum"}))
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida and "antigo" in saida, saida


def test_relacao_que_aponta_para_fora_do_registro_nao_vira_caminho(c, tmp_path):
    h.marcar_na_mao(tmp_path, "fora", OUTRO, h.AGORA - 40 * h.DIA)          # tmp_path/fora.defeituoso.json, fora do registro
    c.registro.mkdir()                                  # com a pasta existente, `registro/../fora` resolveria para a marca de fora
    codigo, saida = registrar(c, aval_de(c, relacoes={"pais": [], "origem": "../fora", "entrega": "e1"}))
    assert codigo == 0, saida
    assert "substitui" not in json.loads(lock_path(c).read_text())


@pytest.mark.parametrize("como", ["ausente", "vazio", "namespace-errado"])
def test_ok_do_jan_que_nao_vale(c, tmp_path, como):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    sig = tmp_path / "jan.sig"
    if como == "vazio":
        sig.write_bytes(b"")
    elif como == "namespace-errado":
        msg = tmp_path / "msg"
        msg.write_text(f"substitui:velho->{c.card}:{msha(c)}\n")
        sig = h.assinar(msg, c.chaves / "jan", h.NS_AVAL)
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]), "--ok-jan", sig)
    assert codigo == 1 and "FALHA SUBSTITUTO-SEM-OK-DO-JAN" in saida, saida
    assert not lock_path(c).exists()


def test_substituto_registrado_duas_vezes_nao_troca_o_lock(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    aval = aval_de(c, pacote_defeituosos=["velho"])
    sig = ok_jan(c, ["velho"])
    assert registrar(c, aval, "--ok-jan", sig)[0] == 0
    antes = lock_path(c).read_bytes()
    codigo, saida = registrar(c, aval, "--ok-jan", sig)
    assert codigo == 1 and "FALHA CRITERIO-JA-REGISTRADO" in saida, saida
    assert lock_path(c).read_bytes() == antes


def test_substitui_declarado_soma_com_o_vinculo_por_conteudo(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    h.marcar_na_mao(c.registro, "declarado", OUTRO, h.AGORA - 40 * h.DIA)
    aval = aval_de(c, pacote_defeituosos=["velho"])
    codigo, saida = registrar(c, aval, "--substitui", "declarado", "--ok-jan", ok_jan(c, ["velho"]))
    assert codigo == 1 and f"substitui:declarado,velho->{c.card}:" in saida, saida
    codigo, saida = registrar(c, aval, "--substitui", "declarado", "--ok-jan", ok_jan(c, ["velho", "declarado"]))
    assert codigo == 0, saida
    assert json.loads(lock_path(c).read_text())["substitui"] == ["declarado", "velho"]


def test_a_recusa_nao_traz_o_motivo_da_marca(c):
    h.marcar_na_mao(c.registro, "velho", h.CONTEUDO, h.AGORA - 40 * h.DIA, motivo="texto-do-projeto-que-nao-sai")
    codigo, saida = registrar(c, aval_de(c, pacote_defeituosos=["velho"]))
    assert codigo == 1 and "texto-do-projeto-que-nao-sai" not in saida, saida
