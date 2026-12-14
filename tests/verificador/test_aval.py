# Acceptance tests frozen by the Architect for card t_d892e0fa (recommitted without helper_lock.py, which main already has).
"""Card 5/9 (Critério v31): o aval assinado da revisão de plano (`emitir-aval`, `pacote-digest`) e verificador/conteudo.py.

Contrato dos subcomandos:
  pacote-digest --repo R --tests-commit T --card C        -> stdout: o sha256 hex (64 chars) e nada mais
  emitir-aval --repo R --tests-commit T --card C --saida AVAL.json --chave-host KEY
              --revisor-perfil P --revisor-modelo M --familia-revisor F --familia-linhagem L --familia-criterio FC
              [--criterio-perfil P --criterio-modelo M --criterio-provider X] [--veredito APROVA|REPROVA]
              [--registro DIR] [--agora EPOCH] [--pai ID]... [--origem ID] [--entrega ID]
              --substitui-declarado nenhum|id1,id2 --motivo-declaracao TXT --pacote-revisado SHA
  Escreve AVAL.json (esquema FINAL da D10, json indent=1 sort_keys) e AVAL.json.sig (ssh-keygen -Y sign -n criterio-aval-plano):
  em arquivo temporário, assina, renomeia. Recusa = nada no disco (nem aval, nem .sig, nem temporário).
verificador/conteudo.py (dono: este card): conteudo_do_criterio(repo, t_sha, manifesto) -> {arquivos, testes, modulos};
defeituosos_por_conteudo(registro, conteudo, card="") -> {id: {cruzou, motivo, ...}};
pacote_substituto(registro, agora, dias=30) -> lista ordenada de ids dos CRITERIO_DEFEITUOSO com fechado_em dentro de `dias`
dias antes de `agora` (inclusive o limite). O relógio é o parâmetro/flag --agora, nunca variável de ambiente.
"""
import ast
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

CAMPOS_D10 = {"card", "manifesto_sha256", "criterios_sha256", "pacote_sha256", "veredito", "revisor", "familia_linhagem",
              "familia_criterio", "criterio_autor", "relacoes", "pacote_defeituosos", "pacote_consultado", "pacote_substituto",
              "declaracao_substituto"}


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


@pytest.fixture(scope="module")
def conteudo_py():
    caminho = h.VERIFICADOR / "conteudo.py"
    assert caminho.is_file(), f"falta {caminho}"
    if str(h.VERIFICADOR) not in sys.path:
        sys.path.insert(0, str(h.VERIFICADOR))          # os módulos importam os irmãos pelo nome, como o despachante faz
    spec = importlib.util.spec_from_file_location("v31_conteudo_sob_teste", caminho)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def digest(c, T=None):
    codigo, saida = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", T or c.T, "--card", c.card)
    assert codigo == 0, saida
    assert re.fullmatch(r"[0-9a-f]{64}", saida), saida
    return saida


def emitir(c, saida, pacote_revisado="auto", **flags):
    """Roda emitir-aval; `flags` troca ou acrescenta opções (valor None apaga a opção)."""
    if pacote_revisado == "auto":
        pacote_revisado = digest(c)
    opcoes = {"--repo": c.repo, "--tests-commit": c.T, "--card": c.card, "--saida": saida, "--chave-host": c.chaves / "host",
              "--revisor-perfil": "qa-reviewer", "--revisor-modelo": "gpt-x", "--familia-revisor": "openai",
              "--familia-linhagem": "anthropic", "--familia-criterio": "anthropic", "--criterio-modelo": "claude-opus-5-5",
              "--criterio-provider": "claude-subscription", "--origem": "intake-1", "--entrega": "entrega-1",
              "--substitui-declarado": "nenhum", "--motivo-declaracao": "plano novo, nada a substituir"}
    if pacote_revisado is not None:
        opcoes["--pacote-revisado"] = pacote_revisado
    for chave, valor in flags.items():
        opcoes["--" + chave.replace("_", "-")] = valor
    args = ["emitir-aval"]
    for chave, valor in opcoes.items():
        if valor is None:
            continue
        for item in (valor if isinstance(valor, list) else [valor]):
            args += [chave, item]
    return h.cli(*args)


def lido(saida):
    return json.loads(Path(saida).read_text(encoding="utf-8"))


def assinatura_ok(c, saida):
    feito = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(c.assinantes), "-I", "host", "-n", "criterio-aval-plano",
                            "-s", str(saida) + ".sig"], input=Path(saida).read_bytes(), capture_output=True)
    return feito.returncode == 0


def pasta_saida(tmp_path):
    pasta = tmp_path / "out"
    pasta.mkdir()
    return pasta


# ---- a) o aval com todos os campos da D10, assinado
def test_aval_com_todos_os_campos_da_d10_assinado_pelo_host(c, tmp_path):
    saida = pasta_saida(tmp_path) / "aval.json"
    codigo, texto = emitir(c, saida, pai=["pai-a", "pai-b"])
    assert codigo == 0, texto
    aval = lido(saida)
    assert set(aval) == CAMPOS_D10
    assert aval["card"] == c.card and aval["veredito"] == "APROVA"
    assert aval["manifesto_sha256"] == h.sha256(h.manifesto_de(c.repo, c.T, c.card))
    assert aval["criterios_sha256"] == json.loads(h.manifesto_de(c.repo, c.T, c.card))["criterios_sha256"]
    assert aval["pacote_sha256"] == digest(c)
    assert aval["revisor"] == {"perfil": "qa-reviewer", "modelo": "gpt-x", "familia": "openai"}
    assert aval["familia_linhagem"] == "anthropic" and aval["familia_criterio"] == "anthropic"
    assert aval["criterio_autor"] == {"perfil": "architect", "modelo": "claude-opus-5-5", "provider": "claude-subscription"}
    assert aval["relacoes"] == {"pais": ["pai-a", "pai-b"], "origem": "intake-1", "entrega": "entrega-1"}
    assert aval["pacote_defeituosos"] == [] and aval["pacote_consultado"] is False
    assert aval["pacote_substituto"] == []
    assert aval["declaracao_substituto"] == {"substitui_declarado": [], "motivo": "plano novo, nada a substituir"}
    texto_json = Path(saida).read_text(encoding="utf-8")
    assert texto_json == json.dumps(aval, indent=1, sort_keys=True) + "\n"
    assert assinatura_ok(c, saida)


def test_declaracao_com_lista_de_ids(c, tmp_path):
    saida = pasta_saida(tmp_path) / "aval.json"
    codigo, texto = emitir(c, saida, substitui_declarado="velho-b,velho-a", motivo_declaracao="refaz o velho")
    assert codigo == 0, texto
    assert lido(saida)["declaracao_substituto"] == {"substitui_declarado": ["velho-a", "velho-b"], "motivo": "refaz o velho"}


def test_flags_da_declaracao_sao_obrigatorias(c, tmp_path):
    for faltando in ("substitui_declarado", "motivo_declaracao"):
        pasta = tmp_path / f"out-{faltando}"
        pasta.mkdir()
        codigo, texto = emitir(c, pasta / "aval.json", **{faltando: None})
        assert codigo != 0, texto
        assert list(pasta.iterdir()) == []


def test_a_assinatura_nao_vale_com_a_chave_do_jan(c, tmp_path):
    pasta = pasta_saida(tmp_path)
    codigo, texto = emitir(c, pasta / "aval.json", chave_host=c.chaves / "jan")
    # a chave do jan é uma chave ssh válida: o aval sai, mas a verificação com a identidade `host` tem de falhar
    if codigo == 0:
        assert not assinatura_ok(c, pasta / "aval.json")


# ---- c) REPROVA é assinado como REPROVA
def test_reprova_e_assinado_como_reprova(c, tmp_path):
    saida = pasta_saida(tmp_path) / "aval.json"
    codigo, texto = emitir(c, saida, veredito="REPROVA")
    assert codigo == 0, texto
    assert lido(saida)["veredito"] == "REPROVA" and assinatura_ok(c, saida)


# ---- d) família do revisor igual à da linhagem ou à do critério: recusa no emitir, sem assinar
@pytest.mark.parametrize("flags,codigo_esperado", [
    ({"familia_revisor": "anthropic"}, "AVAL-MESMA-FAMILIA"),
    ({"familia_revisor": "openai", "familia_criterio": "openai"}, "AVAL-REVISOR-DA-FAMILIA-DO-CRITERIO"),
])
def test_familia_do_revisor_igual_recusa_sem_assinar(c, tmp_path, flags, codigo_esperado):
    pasta = pasta_saida(tmp_path)
    codigo, texto = emitir(c, pasta / "aval.json", **flags)
    assert codigo == 1 and f"FALHA {codigo_esperado}" in texto, texto
    assert list(pasta.iterdir()) == []


# ---- e) chave inválida: exit != 0 e nada no disco
def test_chave_invalida_nao_deixa_nada_no_disco(c, tmp_path):
    pasta = pasta_saida(tmp_path)
    lixo = tmp_path / "chave-lixo"
    lixo.write_text("isto não é uma chave ssh\n")
    codigo, texto = emitir(c, pasta / "aval.json", chave_host=lixo)
    assert codigo != 0, texto
    assert list(pasta.iterdir()) == [], "nem aval.json, nem .sig, nem arquivo temporário"


def test_chave_inexistente_nao_deixa_nada_no_disco(c, tmp_path):
    pasta = pasta_saida(tmp_path)
    codigo, texto = emitir(c, pasta / "aval.json", chave_host=tmp_path / "nao-existe")
    assert codigo != 0, texto
    assert list(pasta.iterdir()) == []


# ---- b) T23: o digest do que o revisor recebeu
def test_digest_e_estavel(c):
    assert digest(c) == digest(c)


def test_digest_muda_se_o_conteudo_congelado_muda_com_os_mesmos_nomes(c):
    antes = digest(c)
    h.sh(c.repo, "git", "checkout", "-q", "-B", "enfraquece", c.T)
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("pytest.raises(TypeError)", "pytest.raises(Exception)"))
    t2 = h.commit(c.repo, "assercao enfraquecida")
    assert digest(c, t2) != antes


def test_digest_muda_com_o_tests_commit_mesmo_sem_mudar_conteudo(c):
    antes = digest(c)
    h.sh(c.repo, "git", "checkout", "-q", "-B", "vazio", c.T)
    h.sh(c.repo, "git", "commit", "-q", "--allow-empty", "-m", "outro commit, mesmo conteudo")
    t2 = h.sh(c.repo, "git", "rev-parse", "HEAD")
    assert digest(c, t2) != antes


def test_aval_com_o_pacote_revisado_certo_grava_o_digest(c, tmp_path):
    saida = pasta_saida(tmp_path) / "aval.json"
    codigo, texto = emitir(c, saida, pacote_revisado=digest(c))
    assert codigo == 0, texto
    assert lido(saida)["pacote_sha256"] == digest(c)


def test_t_trocado_depois_da_revisao_recusa_sem_aval_nem_sig(c, tmp_path):
    revisado = digest(c)                                    # o que o revisor recebeu
    h.sh(c.repo, "git", "checkout", "-q", "-B", "troca", c.T)
    h.escrever(c.repo, "tests/test_greet.py", h.TESTE.replace("pytest.raises(TypeError)", "pytest.raises(Exception)"))
    t2 = h.commit(c.repo, "assercao enfraquecida, nomes iguais")
    pasta = pasta_saida(tmp_path)
    args = ["emitir-aval", "--repo", c.repo, "--tests-commit", t2, "--card", c.card, "--saida", pasta / "aval.json",
            "--chave-host", c.chaves / "host", "--revisor-perfil", "qa", "--revisor-modelo", "m", "--familia-revisor", "openai",
            "--familia-linhagem", "anthropic", "--familia-criterio", "anthropic", "--substitui-declarado", "nenhum",
            "--motivo-declaracao", "x", "--origem", "intake-1", "--entrega", "entrega-1", "--pacote-revisado", revisado]
    codigo, texto = h.cli(*args)
    assert codigo == 1 and "FALHA AVAL-PACOTE-DIFERENTE" in texto, texto
    assert list(pasta.iterdir()) == []


def test_sem_o_parametro_pacote_revisado_recusa(c, tmp_path):
    pasta = pasta_saida(tmp_path)
    codigo, texto = emitir(c, pasta / "aval.json", pacote_revisado=None)
    assert codigo != 0 and "AVAL-PACOTE-DIFERENTE" in texto, texto
    assert list(pasta.iterdir()) == []


# ---- g) id de card inválido
@pytest.mark.parametrize("card", ["../x", "/x", "a/b", ".oculto"])
def test_card_invalido_no_emitir_aval_e_no_digest(c, tmp_path, card):
    pasta = pasta_saida(tmp_path)
    codigo, texto = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", c.T, "--card", card)
    assert codigo == 3 and "FALHA CARD-INVALIDO" in texto, texto
    codigo, texto = emitir(c, pasta / "aval.json", pacote_revisado="0" * 64, card=card)
    assert codigo == 3 and "FALHA CARD-INVALIDO" in texto, texto
    assert list(pasta.iterdir()) == []


def test_t_sem_manifesto_do_card_recusa(c, tmp_path):
    codigo, texto = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", c.M, "--card", c.card)
    assert codigo == 3 and "FALHA SEM-MANIFESTO" in texto, texto


# ---- f) conteudo.py com registro NÃO vazio (dono: este card)
def test_conteudo_do_criterio_le_arquivos_ids_e_modulos_de_t(c, conteudo_py):
    manifesto = json.loads(h.manifesto_de(c.repo, c.T, c.card))
    assert conteudo_py.conteudo_do_criterio(str(c.repo), c.T, manifesto) == h.CONTEUDO


def test_defeituosos_por_conteudo_acha_o_do_mesmo_conteudo_e_ignora_o_outro(c, conteudo_py, tmp_path):
    registro = tmp_path / "registro"
    h.marcar_na_mao(registro, "velho-mesmo", h.CONTEUDO, h.AGORA - 40 * h.DIA)              # mesmo conteúdo, sem tempo
    h.marcar_na_mao(registro, "velho-outro", {"arquivos": ["tests/test_outro.py"], "testes": ["tests/test_outro.py::t"],
                                              "modulos": ["src/outro.py"]}, h.AGORA - 5 * h.DIA)
    h.marcar_na_mao(registro, c.card, h.CONTEUDO, h.AGORA - 1 * h.DIA)                        # o próprio card nunca conta
    achado = conteudo_py.defeituosos_por_conteudo(str(registro), h.CONTEUDO, c.card)
    assert sorted(achado) == ["velho-mesmo"]
    assert achado["velho-mesmo"]["cruzou"]["arquivos"] == ["tests/test_greet.py"]
    assert conteudo_py.defeituosos_por_conteudo(str(tmp_path / "nao-existe"), h.CONTEUDO, c.card) == {}


def test_defeituoso_que_cruza_so_pelo_modulo_ou_so_pelo_id_tambem_aparece(c, conteudo_py, tmp_path):
    registro = tmp_path / "registro"
    h.marcar_na_mao(registro, "so-modulo", {"arquivos": ["tests/outro.py"], "testes": [], "modulos": ["src/greet.py"]}, h.AGORA)
    h.marcar_na_mao(registro, "so-id", {"arquivos": [], "testes": [h.IDS[0]], "modulos": []}, h.AGORA)
    assert sorted(conteudo_py.defeituosos_por_conteudo(str(registro), h.CONTEUDO, c.card)) == ["so-id", "so-modulo"]


# ---- X2: pacote_substituto = ids dos defeituosos fechados em <= 30 dias (função única em conteudo.py)
def test_pacote_substituto_janela_de_30_dias(conteudo_py, tmp_path):
    registro = tmp_path / "registro"
    h.marcar_na_mao(registro, "cinco-dias", h.CONTEUDO, h.AGORA - 5 * h.DIA)
    h.marcar_na_mao(registro, "quarenta-dias", h.CONTEUDO, h.AGORA - 40 * h.DIA)
    h.marcar_na_mao(registro, "limite", h.CONTEUDO, h.AGORA - 30 * h.DIA)
    h.marcar_na_mao(registro, "passou-um-segundo", h.CONTEUDO, h.AGORA - 30 * h.DIA - 1)
    assert conteudo_py.pacote_substituto(str(registro), h.AGORA) == ["cinco-dias", "limite"]
    assert conteudo_py.pacote_substituto(str(registro), h.AGORA, dias=60) == ["cinco-dias", "limite", "passou-um-segundo", "quarenta-dias"]
    assert conteudo_py.pacote_substituto(str(tmp_path / "vazio"), h.AGORA) == []


def test_aval_com_registro_usa_a_mesma_funcao_para_os_dois_pacotes(c, tmp_path):
    registro = tmp_path / "registro-defeituosos"
    h.marcar_na_mao(registro, "velho-mesmo", h.CONTEUDO, h.AGORA - 40 * h.DIA)     # cruza o conteúdo, fora dos 30 dias
    h.marcar_na_mao(registro, "recente-outro", {"arquivos": ["tests/x.py"], "testes": [], "modulos": []}, h.AGORA - 5 * h.DIA)
    h.marcar_na_mao(registro, "recente-mesmo", h.CONTEUDO, h.AGORA - 5 * h.DIA)    # cruza e está nos 30 dias
    saida = pasta_saida(tmp_path) / "aval.json"
    codigo, texto = emitir(c, saida, registro=registro, agora=h.AGORA)
    assert codigo == 0, texto
    aval = lido(saida)
    assert aval["pacote_consultado"] is True
    assert aval["pacote_defeituosos"] == ["recente-mesmo", "velho-mesmo"]          # por conteúdo, sem janela de tempo (D7)
    assert aval["pacote_substituto"] == ["recente-mesmo", "recente-outro"]         # fechados em <= 30 dias antes de --agora


def test_o_relogio_vem_de_agora_e_nunca_do_ambiente(c, tmp_path):
    registro = tmp_path / "registro-defeituosos"
    h.marcar_na_mao(registro, "d", h.CONTEUDO, h.AGORA - 5 * h.DIA)
    saida = pasta_saida(tmp_path) / "aval.json"
    codigo, texto = emitir(c, saida, registro=registro, agora=h.AGORA + 100 * h.DIA)
    assert codigo == 0, texto
    assert lido(saida)["pacote_substituto"] == []                                  # 105 dias depois: fora da janela


# ---- limites
def test_modulos_parseiam_como_python_3_9():
    for nome in ("aval.py", "conteudo.py"):
        caminho = h.VERIFICADOR / nome
        assert caminho.is_file(), f"falta {caminho}"
        ast.parse(caminho.read_text(encoding="utf-8"), feature_version=(3, 9))
