# Acceptance tests frozen by the Architect for card t_d6ead1e8 (recommitted without helper_lock.py, which main already has).
"""Card 6/9 (Critério v31): registrar o lock só-cria (`registrar`, verificador/registro.py). Testes de aceite do Architect.

  registrar --repo R --tests-commit T --card C --registro DIR --aval AVAL.json --assinantes ALLOWED_SIGNERS
            [--ok-jan SIG] [--substitui ID] [--ocultos-json F] [--agora EPOCH]
Ordem de escrita no registro: <card>.aval.json e <card>.aval.json.sig primeiro (O_EXCL, 0444; numa reexecução só vale se o
conteúdo existente for IDÊNTICO, senão `FALHA REGISTRO-CONFLITANTE`, exit 1), <card>.lock.json por ÚLTIMO (O_EXCL, 0444).
Recusa = nenhum lock. Exit: 1 integridade; 3 uso (CARD-INVALIDO, T-INEXISTENTE, SEM-MANIFESTO, CRITERIO-FORMATO-ANTIGO).
`--agora` é o relógio (epoch); o lock grava registrado_em = esse valor.
Decisões: AVAL-SEM-PACOTE-SUBSTITUTO = campo ausente OU diferente do que conteudo.pacote_substituto(registro, agora) recalcula
(o aval é recusado pelo registrar, não pelo emitir); AVAL-SEM-PACOTE-DE-DEFEITUOSOS = defeituoso do mesmo conteúdo (por
conteúdo, sem janela de tempo) fora de pacote_defeituosos, ou registro com defeituoso do mesmo conteúdo e pacote_consultado falso.
Nenhum teste deste card registra com sucesso tendo defeituoso do mesmo conteúdo ou ligado ao card (essa parte é do card 7/9).
"""
import ast
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

D9 = {"card", "tests_commit", "manifesto_sha256", "criterios_sha256", "criterios_formato", "relacoes", "aval_sha256",
      "familia_criterio", "criterio_autor", "familia_linhagem_no_lock", "conteudo", "caixa_preta_novos", "registrado_em"}


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


def aval_de(c, nome="aval.json", T=None, **campos):
    return h.fazer_aval(c.repo.parent / nome, c.chaves, c.card, c.repo, T or c.T, **campos)


def registrar(c, aval, *extra, card=None, T=None, agora=h.AGORA):
    args = ["registrar", "--repo", c.repo, "--tests-commit", T or c.T, "--card", card or c.card, "--registro", c.registro,
            "--assinantes", c.assinantes, "--agora", agora]
    if aval is not None:
        args += ["--aval", aval]
    return h.cli(*args, *extra)


def listagem(registro):
    registro = Path(registro)
    return sorted(p.name for p in registro.iterdir()) if registro.exists() else []


def lock_de(c):
    return json.loads((c.registro / f"{c.card}.lock.json").read_text(encoding="utf-8"))


def modo(caminho):
    return stat.S_IMODE(os.stat(caminho).st_mode)


# ---- caminho feliz e os campos do lock (D9)
def test_registra_o_lock_com_todos_os_campos_da_d9(c):
    aval = aval_de(c, relacoes={"pais": ["pai-a"], "origem": "intake-9", "entrega": "entrega-9"},
                   criterio_autor={"perfil": "architect", "modelo": "claude-opus-5-5", "provider": "claude-sub"})
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida
    lock = lock_de(c)
    assert set(lock) == D9
    assert lock["card"] == c.card and lock["tests_commit"] == c.T and len(c.T) == 40
    assert lock["manifesto_sha256"] == h.sha256(h.manifesto_de(c.repo, c.T, c.card))
    assert lock["criterios_sha256"] == json.loads(h.manifesto_de(c.repo, c.T, c.card))["criterios_sha256"]
    assert lock["criterios_formato"] == "secao-v2"
    assert lock["relacoes"] == {"pais": ["pai-a"], "origem": "intake-9", "entrega": "entrega-9"}
    assert lock["aval_sha256"] == h.sha256(Path(aval).read_bytes())
    assert lock["familia_criterio"] == "anthropic" and lock["familia_linhagem_no_lock"] == "anthropic"
    assert lock["criterio_autor"] == {"perfil": "architect", "modelo": "claude-opus-5-5", "provider": "claude-sub"}
    assert lock["conteudo"] == h.CONTEUDO
    assert lock["caixa_preta_novos"] == []
    assert lock["registrado_em"] == h.AGORA
    texto = (c.registro / f"{c.card}.lock.json").read_text(encoding="utf-8")
    assert texto == json.dumps(lock, indent=1, sort_keys=True) + "\n"


def test_o_aval_e_a_assinatura_vao_para_o_registro_com_os_mesmos_bytes_e_modo_0444(c):
    aval = aval_de(c)
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida
    for sufixo, origem in (("aval.json", aval), ("aval.json.sig", Path(str(aval) + ".sig"))):
        destino = c.registro / f"{c.card}.{sufixo}"
        assert destino.read_bytes() == Path(origem).read_bytes()
        assert modo(destino) == 0o444
    assert modo(c.registro / f"{c.card}.lock.json") == 0o444
    assert listagem(c.registro) == sorted([f"{c.card}.aval.json", f"{c.card}.aval.json.sig", f"{c.card}.lock.json"])


def test_ocultos_json_vira_caixa_preta_novos(c, tmp_path):
    ocultos = tmp_path / "ocultos.json"
    ocultos.write_text(json.dumps(["oculto-1", "oculto-2"]))
    codigo, saida = registrar(c, aval_de(c), "--ocultos-json", ocultos)
    assert codigo == 0, saida
    assert lock_de(c)["caixa_preta_novos"] == ["oculto-1", "oculto-2"]


def test_sem_agora_o_registro_usa_o_relogio_do_sistema(c):
    aval = aval_de(c)
    args = ["registrar", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--registro", c.registro,
            "--assinantes", c.assinantes, "--aval", aval]
    antes = int(time.time())
    codigo, saida = h.cli(*args)
    assert codigo == 0, saida
    assert antes <= lock_de(c)["registrado_em"] <= int(time.time()) + 1


# ---- a) recusas: exit 1, código, e nada gravado no registro
def recusa(c, aval, codigo_esperado, **kw):
    antes = listagem(c.registro)
    codigo, saida = registrar(c, aval, **kw)
    assert codigo == 1 and f"FALHA {codigo_esperado}" in saida, saida
    assert listagem(c.registro) == antes, "nenhum lock, nenhum aval copiado"
    assert not (c.registro / f"{c.card}.lock.json").exists()


def test_sem_aval(c):
    recusa(c, None, "SEM-AVAL-DA-REVISAO")


def test_aval_ilegivel(c, tmp_path):
    ruim = tmp_path / "ruim.json"
    ruim.write_text("não é json")
    recusa(c, ruim, "AVAL-ILEGIVEL")
    recusa(c, tmp_path / "nao-existe.json", "AVAL-ILEGIVEL")


def test_assinatura_de_outra_chave(c, tmp_path):
    aval = aval_de(c)
    h.assinar(aval, c.chaves / "jan", h.NS_AVAL)                  # a chave do Jan não é a do host
    recusa(c, aval, "AVAL-ASSINATURA-INVALIDA")


def test_assinatura_ausente(c):
    aval = aval_de(c)
    Path(str(aval) + ".sig").unlink()
    recusa(c, aval, "AVAL-ASSINATURA-INVALIDA")


def test_aval_adulterado_depois_de_assinado(c):
    aval = aval_de(c)
    aval.write_text(aval.read_text().replace("APROVA", "APROVA "))
    recusa(c, aval, "AVAL-ASSINATURA-INVALIDA")


@pytest.mark.parametrize("campo,valor", [("card", "outro-card"), ("manifesto_sha256", "0" * 64), ("criterios_sha256", "1" * 64)])
def test_aval_nao_confere(c, campo, valor):
    recusa(c, aval_de(c, **{campo: valor}), "AVAL-NAO-CONFERE")


def test_aval_nao_aprovado(c):
    recusa(c, aval_de(c, veredito="REPROVA"), "AVAL-NAO-APROVADO")


def test_aval_da_mesma_familia_da_linhagem(c):
    recusa(c, aval_de(c, revisor={"perfil": "qa", "modelo": "m", "familia": "anthropic"}, familia_linhagem="anthropic"),
           "AVAL-MESMA-FAMILIA")


@pytest.mark.parametrize("valor", [None, ""])
def test_aval_sem_familia_do_criterio(c, valor):
    recusa(c, aval_de(c, familia_criterio=valor), "AVAL-SEM-FAMILIA-CRITERIO")


def test_revisor_da_familia_do_criterio(c):
    recusa(c, aval_de(c, revisor={"perfil": "qa", "modelo": "m", "familia": "openai"}, familia_linhagem="anthropic",
                      familia_criterio="openai"), "AVAL-REVISOR-DA-FAMILIA-DO-CRITERIO")


@pytest.mark.parametrize("relacoes", [None, {"pais": "nao-e-lista", "origem": "o", "entrega": "e"}, {"pais": [], "entrega": "e"},
                                      {"pais": [], "origem": "o"}])
def test_aval_sem_relacoes(c, relacoes):
    recusa(c, aval_de(c, relacoes=relacoes), "AVAL-SEM-RELACOES")


def test_aval_sem_entrega(c):
    recusa(c, aval_de(c, relacoes={"pais": [], "origem": "o", "entrega": ""}), "AVAL-SEM-ENTREGA")


def test_criterio_formato_antigo(c):
    h.sh(c.repo, "git", "checkout", "-q", "-B", "antigo", c.T)
    manifesto = json.loads(h.manifesto_de(c.repo, c.T, c.card))
    manifesto["criterios_formato"] = "itens-v1"
    h.escrever(c.repo, f".criterio/{c.card}.json", json.dumps(manifesto, indent=1, sort_keys=True) + "\n")
    t2 = h.commit(c.repo, "T com formato antigo")
    codigo, saida = registrar(c, aval_de(c, T=t2), T=t2)
    assert codigo == 3 and "FALHA CRITERIO-FORMATO-ANTIGO" in saida, saida
    assert not (c.registro / f"{c.card}.lock.json").exists()


# ---- B3/X2: o pacote do registro (por conteúdo e dos 30 dias) recalculado pelo registrar
def seed_defeituoso(c, nome, conteudo, dias):
    return h.marcar_na_mao(c.registro, nome, conteudo, h.AGORA - dias * h.DIA)


OUTRO = {"arquivos": ["tests/test_outro.py"], "testes": ["tests/test_outro.py::t"], "modulos": ["src/outro.py"]}


def test_sem_pacote_de_defeituosos_do_mesmo_conteudo(c):
    seed_defeituoso(c, "velho-mesmo", h.CONTEUDO, 40)              # fora dos 30 dias: só o vínculo por conteúdo o pega
    recusa(c, aval_de(c, pacote_defeituosos=[], pacote_consultado=True), "AVAL-SEM-PACOTE-DE-DEFEITUOSOS")


def test_aval_que_nao_consultou_o_registro_com_defeituoso_do_mesmo_conteudo(c):
    seed_defeituoso(c, "velho-mesmo", h.CONTEUDO, 40)
    recusa(c, aval_de(c, pacote_defeituosos=[], pacote_consultado=False), "AVAL-SEM-PACOTE-DE-DEFEITUOSOS")


def test_pacote_substituto_ausente(c):
    seed_defeituoso(c, "recente-outro", OUTRO, 5)
    recusa(c, aval_de(c, pacote_substituto=None), "AVAL-SEM-PACOTE-SUBSTITUTO")


def test_pacote_substituto_diferente_do_recalculado(c):
    seed_defeituoso(c, "recente-outro", OUTRO, 5)
    seed_defeituoso(c, "velho-outro", OUTRO, 40)                    # fora dos 30 dias: não entra
    recusa(c, aval_de(c, pacote_substituto=[]), "AVAL-SEM-PACOTE-SUBSTITUTO")
    recusa(c, aval_de(c, pacote_substituto=["recente-outro", "velho-outro"]), "AVAL-SEM-PACOTE-SUBSTITUTO")


def test_o_recalculo_usa_o_agora_do_registrar(c):
    seed_defeituoso(c, "recente-outro", OUTRO, 5)
    # no relógio do aval (h.AGORA) o defeituoso está dentro da janela; 100 dias depois (--agora do registrar) não está mais
    aval = aval_de(c, pacote_substituto=["recente-outro"])
    recusa(c, aval, "AVAL-SEM-PACOTE-SUBSTITUTO", agora=h.AGORA + 100 * h.DIA)


@pytest.mark.parametrize("declaracao", [None, {"substitui_declarado": "nenhum", "motivo": "x"},
                                        {"substitui_declarado": [], "motivo": ""}, {"substitui_declarado": [], "motivo": "   "},
                                        {"motivo": "x"}])
def test_aval_sem_declaracao_do_substituto(c, declaracao):
    recusa(c, aval_de(c, declaracao_substituto=declaracao), "AVAL-SEM-DECLARACAO-SUBSTITUTO")


# ---- b) só-cria
def test_segundo_registrar_do_mesmo_card(c):
    aval = aval_de(c)
    assert registrar(c, aval)[0] == 0
    antes = (c.registro / f"{c.card}.lock.json").read_bytes()
    antes_listagem = listagem(c.registro)
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA CRITERIO-JA-REGISTRADO" in saida, saida
    assert (c.registro / f"{c.card}.lock.json").read_bytes() == antes
    assert modo(c.registro / f"{c.card}.lock.json") == 0o444
    assert listagem(c.registro) == antes_listagem


def test_segundo_registrar_com_outro_aval_tambem_recusa(c):
    assert registrar(c, aval_de(c))[0] == 0
    outro = aval_de(c, nome="aval2.json", pacote_sha256="f" * 64)
    codigo, saida = registrar(c, outro)
    assert codigo == 1 and "FALHA CRITERIO-JA-REGISTRADO" in saida, saida


# ---- d) dois registrar simultâneos do mesmo card: exatamente um lock
def test_dois_registrar_simultaneos(c):
    aval = aval_de(c)
    args = ["registrar", "--repo", str(c.repo), "--tests-commit", c.T, "--card", c.card, "--registro", str(c.registro),
            "--assinantes", str(c.assinantes), "--agora", str(h.AGORA), "--aval", str(aval)]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "CRITERIO_WHEELHOUSE": str(h.WHEELHOUSE)}
    procs = [subprocess.Popen([h.PY, "-I", str(h.SCRIPT), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
             for _ in range(2)]
    saidas = [p.communicate(timeout=300)[0] for p in procs]
    codigos = sorted(p.returncode for p in procs)
    assert codigos == [0, 1], saidas
    assert any("CRITERIO-JA-REGISTRADO" in s for s in saidas), saidas
    assert [n for n in listagem(c.registro) if n.endswith(".lock.json")] == [f"{c.card}.lock.json"]
    assert (c.registro / f"{c.card}.aval.json").read_bytes() == Path(aval).read_bytes()


# ---- e) falha no meio da gravação: nenhum lock; um novo registrar conclui
def test_aval_conflitante_no_registro_recusa_sem_lock_e_depois_conclui(c):
    aval = aval_de(c)
    c.registro.mkdir()
    conflito = c.registro / f"{c.card}.aval.json"
    conflito.write_text("outro conteúdo\n")
    conflito.chmod(0o444)
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA REGISTRO-CONFLITANTE" in saida, saida
    assert not (c.registro / f"{c.card}.lock.json").exists()
    conflito.chmod(0o644)
    conflito.unlink()
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida
    assert (c.registro / f"{c.card}.lock.json").exists()


def test_sig_conflitante_deixa_o_aval_gravado_mas_nenhum_lock_e_o_novo_registrar_conclui(c):
    aval = aval_de(c)
    c.registro.mkdir()
    conflito = c.registro / f"{c.card}.aval.json.sig"
    conflito.write_text("outra assinatura\n")
    conflito.chmod(0o444)
    codigo, saida = registrar(c, aval)
    assert codigo == 1 and "FALHA REGISTRO-CONFLITANTE" in saida, saida
    assert not (c.registro / f"{c.card}.lock.json").exists()
    assert (c.registro / f"{c.card}.aval.json").read_bytes() == Path(aval).read_bytes(), "o aval vem primeiro"
    conflito.chmod(0o644)
    conflito.unlink()
    codigo, saida = registrar(c, aval)                       # conteúdo idêntico ao já gravado: vale
    assert codigo == 0, saida
    assert (c.registro / f"{c.card}.aval.json.sig").read_bytes() == Path(str(aval) + ".sig").read_bytes()
    assert (c.registro / f"{c.card}.lock.json").exists()


def test_registro_sem_permissao_de_escrita_nao_deixa_lock(c):
    aval = aval_de(c)
    c.registro.mkdir()
    c.registro.chmod(0o555)
    try:
        codigo, saida = registrar(c, aval)
        assert codigo != 0, saida
        assert not (c.registro / f"{c.card}.lock.json").exists()
    finally:
        c.registro.chmod(0o755)
    codigo, saida = registrar(c, aval)
    assert codigo == 0, saida


# ---- f) id de card inválido; uso
@pytest.mark.parametrize("card", ["../x", "/x", "a/b", ".oculto"])
def test_card_invalido(c, tmp_path, card):
    aval = aval_de(c)
    antes = {p for p in tmp_path.rglob("*") if ".git" not in p.parts}
    codigo, saida = registrar(c, aval, card=card)
    depois = {p for p in tmp_path.rglob("*") if ".git" not in p.parts}
    assert codigo == 3 and "FALHA CARD-INVALIDO" in saida, saida
    assert depois == antes, "nada escrito, nem fora da pasta do registro"
    # escape check on the exact places an invalid id could reach, not the whole pytest session folder
    assert not (tmp_path.parent / "x.lock.json").exists()
    assert not Path("/x.lock.json").exists()


def test_tests_commit_inexistente(c):
    codigo, saida = registrar(c, aval_de(c), T="0" * 40)
    assert codigo == 3 and "FALHA T-INEXISTENTE" in saida, saida


def test_tests_commit_sem_manifesto_do_card(c):
    codigo, saida = registrar(c, aval_de(c), T=c.M)
    assert codigo == 3 and "FALHA SEM-MANIFESTO" in saida, saida


def test_modulo_parseia_como_python_3_9():
    caminho = h.VERIFICADOR / "registro.py"
    assert caminho.is_file(), f"falta {caminho}"
    ast.parse(caminho.read_text(encoding="utf-8"), feature_version=(3, 9))
