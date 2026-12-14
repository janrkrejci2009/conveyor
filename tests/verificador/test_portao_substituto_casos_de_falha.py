"""Casos de falha do portão do substituto disfarçado (card 8/9), escritos pelo developer além dos testes congelados.

Cobre: --corpo-do-card ausente, vazio, link, não UTF-8, ambíguo ou com outro ACCEPTANCE; objetivo de defeituoso ilegível;
objetivo do card que já existe como link; rodar duas vezes; quitação por descendência; o limite de 30 dias e o limiar
de 0,6; escape do texto do projeto na mensagem. Toda recusa deixa o registro como estava.
"""
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

OUTRO = {"arquivos": ["tests/test_outro.py"], "testes": ["tests/test_outro.py::t"], "modulos": ["src/outro.py"]}


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


@pytest.fixture(scope="module")
def portao():
    caminho = h.VERIFICADOR / "portao_substituto.py"
    if str(h.VERIFICADOR) not in sys.path:
        sys.path.insert(0, str(h.VERIFICADOR))
    spec = importlib.util.spec_from_file_location("v31_portao_casos_de_falha", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def objetivo_do_card(c):
    corpo = c.corpo.read_text(encoding="utf-8")
    gols = "\n".join(linha for linha in corpo.splitlines() if linha.upper().startswith("GOAL:"))
    return gols + "\n" + h._acceptance().secao_acceptance(corpo)


def msha(c):
    return h.sha256(h.manifesto_de(c.repo, c.T, c.card))


def semear(c, nome, dias, objetivo, conteudo=OUTRO):
    h.marcar_na_mao(c.registro, nome, conteudo, h.AGORA - dias * h.DIA)
    if objetivo is not None:
        (c.registro / f"{nome}.objetivo.txt").write_text(objetivo, encoding="utf-8")


def aval_de(c, pacote_substituto, substitui_declarado=(), **campos):
    return h.fazer_aval(c.repo.parent / "aval.json", c.chaves, c.card, c.repo, c.T, pacote_substituto=sorted(pacote_substituto),
                        declaracao_substituto={"substitui_declarado": sorted(substitui_declarado), "motivo": "motivo"},
                        **campos)


def registrar(c, aval, *extra, corpo=None):
    args = ["registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
            "--assinantes", c.assinantes, "--agora", h.AGORA, "--aval", aval, "--corpo-do-card", corpo or c.corpo]
    return h.cli(*args, *extra)


def retrato(registro):
    if not registro.exists():
        return None
    return sorted((p.name, p.read_bytes() if p.is_file() and not p.is_symlink() else b"") for p in registro.iterdir())


def lock(c):
    return c.registro / f"{c.card}.lock.json"


# ---- --corpo-do-card de entrada ruim: recusa visível, registro intocado
@pytest.mark.parametrize("bruto", [b"", b"sem cabecalho nenhum\n", b"GOAL: x\nACCEPTANCE:\n- outra coisa\n"])
def test_corpo_vazio_ou_com_outro_acceptance_e_criterio_alterado(c, tmp_path, bruto):
    corpo = tmp_path / "corpo-ruim.txt"
    corpo.write_bytes(bruto)
    aval = aval_de(c, [])
    codigo, saida = registrar(c, aval, corpo=corpo)
    assert codigo == 1 and "FALHA CRITERIO-ALTERADO" in saida, saida
    assert retrato(c.registro) is None


def test_corpo_com_dois_acceptance_e_criterio_ilegivel(c, tmp_path):
    corpo = tmp_path / "dois.txt"
    corpo.write_text(c.corpo.read_text(encoding="utf-8") + "ACCEPTANCE:\n- de novo\n", encoding="utf-8")
    codigo, saida = registrar(c, aval_de(c, []), corpo=corpo)
    assert codigo == 1 and "FALHA CRITERIO-ILEGIVEL" in saida, saida
    assert retrato(c.registro) is None


def test_corpo_que_nao_e_utf8_e_criterio_ilegivel(c, tmp_path):
    corpo = tmp_path / "latin1.txt"
    corpo.write_bytes(c.corpo.read_bytes() + b"\xff\xfe")
    codigo, saida = registrar(c, aval_de(c, []), corpo=corpo)
    assert codigo == 1 and "FALHA CRITERIO-ILEGIVEL" in saida, saida
    assert retrato(c.registro) is None


@pytest.mark.parametrize("tipo", ["ausente", "link", "pasta"])
def test_corpo_ausente_link_ou_pasta_e_erro_de_uso(c, tmp_path, tipo):
    corpo = tmp_path / "corpo-x"
    if tipo == "link":
        corpo.symlink_to(c.corpo)
    elif tipo == "pasta":
        corpo.mkdir()
    codigo, saida = registrar(c, aval_de(c, []), corpo=corpo)
    assert codigo == 3 and saida.startswith("ERRO:"), saida
    assert retrato(c.registro) is None


# ---- objetivo de defeituoso ilegível nunca vira "nada detectado"
@pytest.mark.parametrize("tipo", ["link", "binario", "pasta"])
def test_objetivo_ilegivel_de_defeituoso_e_erro_visivel(c, tmp_path, tipo):
    semear(c, "d1", 5, None)
    destino = c.registro / "d1.objetivo.txt"
    if tipo == "link":
        alvo = tmp_path / "fora.txt"
        alvo.write_text(objetivo_do_card(c), encoding="utf-8")
        destino.symlink_to(alvo)
    elif tipo == "binario":
        destino.write_bytes(b"\xff\xfe\x00")
    else:
        destino.mkdir()
    antes = retrato(c.registro)
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 3 and saida.startswith("ERRO:"), saida
    assert retrato(c.registro) == antes and not lock(c).exists()


def test_sem_objetivo_txt_o_objetivo_vem_do_criterios_texto_da_marca(c):
    semear(c, "d1", 5, None)
    marca = c.registro / "d1.defeituoso.json"
    dado = json.loads(marca.read_text(encoding="utf-8"))
    dado["criterios_texto"] = h._acceptance().secao_acceptance(c.corpo.read_text(encoding="utf-8"))
    marca.chmod(0o644)
    marca.write_text(json.dumps(dado), encoding="utf-8")
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida and "mesmo objetivo" in saida, saida


# ---- o objetivo do card novo: só-cria
def test_objetivo_do_card_ja_existente_como_link_e_conflitante(c, tmp_path):
    c.registro.mkdir()
    alvo = tmp_path / "alvo.txt"
    alvo.write_text(objetivo_do_card(c), encoding="utf-8")
    (c.registro / f"{c.card}.objetivo.txt").symlink_to(alvo)
    codigo, saida = registrar(c, aval_de(c, []))
    assert codigo == 1 and "FALHA REGISTRO-CONFLITANTE" in saida, saida
    assert not lock(c).exists() and alvo.read_text(encoding="utf-8") == objetivo_do_card(c)


def test_rodar_duas_vezes_nao_duplica_nem_troca_nada(c):
    aval = aval_de(c, [])
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida
    antes = retrato(c.registro)
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA CRITERIO-JA-REGISTRADO" in saida, saida
    assert retrato(c.registro) == antes


# ---- quitação por descendência, janela e limiar
def test_defeituoso_quitado_por_lock_pai_nao_barra(c):
    semear(c, "d1", 5, objetivo_do_card(c))
    pai = {"relacoes": {"pais": [], "origem": "intake-pai", "entrega": "entrega-pai"}, "substitui": ["d1"]}
    (c.registro / "pai.lock.json").write_text(json.dumps(pai), encoding="utf-8")
    rel = {"pais": ["pai"], "origem": f"intake-{c.card}", "entrega": f"entrega-{c.card}"}
    codigo, saida = registrar(c, aval_de(c, ["d1"], relacoes=rel))
    assert codigo == 0, saida
    assert "substitui" not in json.loads(lock(c).read_text(encoding="utf-8"))


def test_lock_que_nao_e_ascendente_nao_quita_o_defeituoso(c):
    semear(c, "d1", 5, objetivo_do_card(c))
    irmao = {"relacoes": {"pais": [], "origem": "intake-irmao", "entrega": "entrega-outra"}, "substitui": ["d1"]}
    (c.registro / "irmao.lock.json").write_text(json.dumps(irmao), encoding="utf-8")
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida, saida


def test_defeituoso_de_exatamente_30_dias_entra_no_portao(c):
    semear(c, "d1", 30, objetivo_do_card(c))
    codigo, saida = registrar(c, aval_de(c, ["d1"]))
    assert codigo == 1 and "FALHA SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN" in saida, saida


def test_ok_do_jan_sem_nada_implicado_segue_ok_sem_substitui(c):
    semear(c, "d1", 5, "GOAL: despedida\nACCEPTANCE:\n- farewell devolve Goodbye")
    ok = h.ok_do_jan(c.chaves, c.repo.parent / "jan.msg", ["d1"], c.card, msha(c))
    codigo, saida = registrar(c, aval_de(c, ["d1"]), "--ok-jan", ok)
    assert codigo == 3 and "FALHA OK-SEM-SUBSTITUI" in saida, saida
    assert not lock(c).exists()


def test_limiar_de_objetivo(portao):
    pac = {"x": {"arquivos_de_teste": [], "testes": [], "objetivo": "alfa beta gama delta epsilon"}}
    assert portao.detectar(pac, {}, "alfa beta gama zeta omega") == {"x": "mesmo objetivo (sobreposicao 0.60)"}
    assert portao.detectar(pac, {}, "alfa beta zeta omega") == {}
    assert portao.mesmo_objetivo("deve quando para", "deve quando para") == 0.0
    assert portao.palavras(None) == set()


def test_implicados_declarado_fora_do_pacote_fica_fora(portao):
    pac = {"d1": {"arquivos_de_teste": [], "testes": [], "objetivo": ""}}
    assert portao.implicados(pac, ["fantasma", "d1"], {}, "") == {"d1": "declarado pelo revisor de plano"}


def test_motivo_escapa_controle_e_bidi_do_projeto(portao):
    caminho = "tests/test_\x1b[31m\u202e.py"
    pac = {"d1": {"arquivos_de_teste": [caminho], "testes": [], "objetivo": ""}}
    motivo = portao.detectar(pac, {"arquivos": [caminho]}, "")["d1"]
    assert "\x1b" not in motivo and "\u202e" not in motivo and "\\x1b" in motivo and "\\u202e" in motivo
    assert all(" " <= ch <= "~" for ch in motivo)


def test_objetivo_do_corpo_com_crlf_e_goal_minusculo(portao):
    corpo = "goal: um\r\nACCEPTANCE:\r\n- item  \r\nFAKES: None\r\n"
    assert portao.objetivo_do_corpo(corpo) == "goal: um\nACCEPTANCE:\n- item"


def test_registro_nao_existe_e_pacote_vazio(portao, tmp_path):
    assert portao.pacote(str(tmp_path / "nao-existe"), h.AGORA) == {}


def test_objetivo_grande_demais_e_dado_invalido(portao, tmp_path):
    h.marcar_na_mao(tmp_path, "d1", OUTRO, h.AGORA)
    with open(tmp_path / "d1.objetivo.txt", "wb") as arq:
        arq.truncate(portao.LIMITE_OBJETIVO + 1)
    with pytest.raises(portao.conteudo.DadoInvalido):
        portao.pacote(str(tmp_path), h.AGORA)
    assert os.path.getsize(tmp_path / "d1.objetivo.txt") == portao.LIMITE_OBJETIVO + 1
