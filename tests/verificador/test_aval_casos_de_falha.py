"""Card 5/9 (Critério v31): casos de falha do `emitir-aval`, do `pacote-digest` e de verificador/conteudo.py (testes do developer).

Cobre o que os testes do Architect (test_aval.py) não alcançam: registro com marca torta, relógio ausente, repetir a
emissão, falha no meio sem perder um aval bom, declaração malformada, T sem arquivo congelado e saída só com metadados.
"""
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import helper_lock as h  # noqa: E402

SEGREDO = "SEGREDO-DE-TESTE-123"


@pytest.fixture
def c(tmp_path):
    return h.Cenario(tmp_path, com_lock=False)


@pytest.fixture(scope="module")
def conteudo_py():
    if str(h.VERIFICADOR) not in sys.path:
        sys.path.insert(0, str(h.VERIFICADOR))
    spec = importlib.util.spec_from_file_location("v31_conteudo_casos_de_falha", h.VERIFICADOR / "conteudo.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def digest(c):
    codigo, saida = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card)
    assert codigo == 0, saida
    return saida


def emitir(c, saida, **flags):
    opcoes = {"--repo": c.repo, "--tests-commit": c.T, "--card": c.card, "--saida": saida, "--chave-host": c.chaves / "host",
              "--revisor-perfil": "qa-reviewer", "--revisor-modelo": "gpt-x", "--familia-revisor": "openai",
              "--familia-linhagem": "anthropic", "--familia-criterio": "anthropic", "--origem": "intake-1",
              "--entrega": "entrega-1", "--substitui-declarado": "nenhum", "--motivo-declaracao": "plano novo",
              "--pacote-revisado": digest(c)}
    for chave, valor in flags.items():
        opcoes["--" + chave.replace("_", "-")] = valor
    args = ["emitir-aval"]
    for chave, valor in opcoes.items():
        if valor is not None:
            args += [chave, valor]
    return h.cli(*args)


def pasta(tmp_path, nome="out"):
    destino = tmp_path / nome
    destino.mkdir()
    return destino


def nomes(destino):
    return sorted(p.name for p in Path(destino).iterdir())


# ---- registro torto nunca vira "nada achado" e nunca deixa aval
@pytest.mark.parametrize("nome,texto", [
    ("lixo", SEGREDO + " isto nao e json"),
    ("lista", "[1, 2]"),
    ("sem-fechado", json.dumps({"conteudo": h.CONTEUDO})),
    ("fechado-texto", json.dumps({"conteudo": h.CONTEUDO, "fechado_em": "ontem"})),
    ("fechado-booleano", json.dumps({"conteudo": h.CONTEUDO, "fechado_em": True})),
    ("sem-conteudo", json.dumps({"fechado_em": h.AGORA})),
    ("conteudo-torto", json.dumps({"conteudo": {"arquivos": "tests/x.py"}, "fechado_em": h.AGORA})),
])
def test_marca_torta_no_registro_recusa_sem_aval_e_sem_vazar_texto(c, tmp_path, nome, texto):
    registro = tmp_path / "registro"
    registro.mkdir()
    (registro / "velho.defeituoso.json").write_text(texto, encoding="utf-8")
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", registro=registro, agora=str(h.AGORA))
    assert codigo == 3 and saida.startswith("ERRO:"), saida
    assert SEGREDO not in saida and "velho" not in saida
    assert nomes(out) == []


def test_marca_com_nome_de_card_invalido_recusa(c, tmp_path):
    registro = tmp_path / "registro"
    registro.mkdir()
    (registro / ".oculto.defeituoso.json").write_text("{}", encoding="utf-8")
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", registro=registro, agora=str(h.AGORA))
    assert codigo == 3 and nomes(out) == [], saida


def test_marca_que_e_link_recusa(c, tmp_path):
    registro = tmp_path / "registro"
    registro.mkdir()
    real = tmp_path / "fora.json"
    real.write_text(json.dumps({"conteudo": h.CONTEUDO, "fechado_em": h.AGORA}), encoding="utf-8")
    os.symlink(real, registro / "velho.defeituoso.json")
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", registro=registro, agora=str(h.AGORA))
    assert codigo == 3 and nomes(out) == [], saida


def test_marca_sem_conteudo_usa_o_do_lock_do_mesmo_card(c, conteudo_py, tmp_path):
    registro = tmp_path / "registro"
    registro.mkdir()
    (registro / "velho.defeituoso.json").write_text(json.dumps({"fechado_em": h.AGORA}), encoding="utf-8")
    (registro / "velho.lock.json").write_text(json.dumps({"conteudo": h.CONTEUDO}), encoding="utf-8")
    assert sorted(conteudo_py.defeituosos_por_conteudo(str(registro), h.CONTEUDO, c.card)) == ["velho"]


def test_registro_so_com_arquivos_de_outro_tipo_e_registro_vazio(c, conteudo_py, tmp_path):
    registro = tmp_path / "registro"
    registro.mkdir()
    (registro / "x.lock.json").write_text("nao e lido", encoding="utf-8")
    assert conteudo_py.defeituosos_por_conteudo(str(registro), h.CONTEUDO, c.card) == {}
    assert conteudo_py.pacote_substituto(str(registro), h.AGORA) == []


def test_registro_inexistente_no_emitir_recusa_em_vez_de_dizer_consultado(c, tmp_path):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", registro=tmp_path / "nao-existe", agora=str(h.AGORA))
    assert codigo == 3 and nomes(out) == [], saida


# ---- o relógio é a flag
def test_registro_sem_agora_recusa(c, tmp_path):
    registro = tmp_path / "registro"
    h.marcar_na_mao(registro, "d", h.CONTEUDO, h.AGORA)
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", registro=registro)
    assert codigo == 3 and "--agora" in saida and nomes(out) == [], saida


@pytest.mark.parametrize("agora", ["ontem", "-5", "1.5", "", "1e9"])
def test_agora_malformado_recusa(c, tmp_path, agora):
    registro = tmp_path / "registro"
    h.marcar_na_mao(registro, "d", h.CONTEUDO, h.AGORA)
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", registro=registro, agora=agora)
    assert codigo == 3 and nomes(out) == [], saida


def test_variavel_de_ambiente_nao_muda_o_relogio(c, tmp_path):
    registro = tmp_path / "registro"
    h.marcar_na_mao(registro, "d", h.CONTEUDO, h.AGORA - 5 * h.DIA)
    out = pasta(tmp_path)
    args = ["emitir-aval", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--saida", out / "aval.json",
            "--chave-host", c.chaves / "host", "--revisor-perfil", "qa", "--revisor-modelo", "m", "--familia-revisor", "openai",
            "--familia-linhagem", "anthropic", "--familia-criterio", "anthropic", "--substitui-declarado", "nenhum",
            "--motivo-declaracao", "x", "--pacote-revisado", digest(c), "--registro", registro, "--agora", str(h.AGORA)]
    codigo, saida = h.cli(*args, env_extra={"AGORA": "1", "FAKETIME": "1", "SOURCE_DATE_EPOCH": "1"})
    assert codigo == 0, saida
    assert json.loads((out / "aval.json").read_text())["pacote_substituto"] == ["d"]


# ---- repetir e falhar no meio
def test_emitir_duas_vezes_deixa_um_aval_e_uma_assinatura(c, tmp_path):
    out = pasta(tmp_path)
    assert emitir(c, out / "aval.json")[0] == 0
    primeiro = (out / "aval.json").read_bytes()
    assert emitir(c, out / "aval.json")[0] == 0
    assert nomes(out) == ["aval.json", "aval.json.sig"]
    assert (out / "aval.json").read_bytes() == primeiro


def test_falha_na_assinatura_nao_apaga_o_aval_bom_que_ja_existe(c, tmp_path):
    out = pasta(tmp_path)
    assert emitir(c, out / "aval.json")[0] == 0
    aval, sig = (out / "aval.json").read_bytes(), (out / "aval.json.sig").read_bytes()
    lixo = tmp_path / "chave-lixo"
    lixo.write_text("nao e chave\n")
    codigo, saida = emitir(c, out / "aval.json", chave_host=lixo, veredito="REPROVA")
    assert codigo != 0 and saida.startswith("ERRO:"), saida
    assert nomes(out) == ["aval.json", "aval.json.sig"]
    assert (out / "aval.json").read_bytes() == aval and (out / "aval.json.sig").read_bytes() == sig


def test_recusa_de_familia_nao_apaga_o_aval_bom_que_ja_existe(c, tmp_path):
    out = pasta(tmp_path)
    assert emitir(c, out / "aval.json")[0] == 0
    aval = (out / "aval.json").read_bytes()
    assert emitir(c, out / "aval.json", familia_revisor="anthropic")[0] == 1
    assert (out / "aval.json").read_bytes() == aval and nomes(out) == ["aval.json", "aval.json.sig"]


def test_saida_que_e_link_recusa(c, tmp_path):
    out = pasta(tmp_path)
    alvo = tmp_path / "alvo.txt"
    alvo.write_text("intacto")
    os.symlink(alvo, out / "aval.json")
    codigo, saida = emitir(c, out / "aval.json")
    assert codigo == 3, saida
    assert alvo.read_text() == "intacto" and nomes(out) == ["aval.json"]


def test_pasta_de_saida_inexistente_recusa_sem_criar_nada(c, tmp_path):
    codigo, saida = emitir(c, tmp_path / "nao-existe" / "aval.json")
    assert codigo == 3 and not (tmp_path / "nao-existe").exists(), saida


def test_chave_que_e_pasta_recusa(c, tmp_path):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", chave_host=tmp_path)
    assert codigo == 3 and nomes(out) == [], saida


# ---- pacote revisado
@pytest.mark.parametrize("revisado", ["", "abc", "Z" * 64, "0" * 64, "0" * 63, None])
def test_pacote_revisado_errado_ou_malformado_recusa(c, tmp_path, revisado):
    out = pasta(tmp_path)
    flags = {} if revisado is None else {"pacote_revisado": revisado}
    if revisado is None:                       # ausente: a função emitir() põe o certo, então tira
        codigo, saida = h.cli("emitir-aval", "--repo", c.repo, "--tests-commit", c.T, "--card", c.card, "--saida", out / "aval.json",
                              "--chave-host", c.chaves / "host", "--revisor-perfil", "qa", "--revisor-modelo", "m",
                              "--familia-revisor", "openai", "--familia-linhagem", "anthropic", "--familia-criterio", "anthropic",
                              "--substitui-declarado", "nenhum", "--motivo-declaracao", "x")
    else:
        codigo, saida = emitir(c, out / "aval.json", **flags)
    assert codigo == 1 and "FALHA AVAL-PACOTE-DIFERENTE" in saida, saida
    assert nomes(out) == []


def test_digest_do_corpo_do_card_nao_muda_o_pacote(c):
    antes = digest(c)
    c.corpo.write_text("corpo totalmente outro\n", encoding="utf-8")
    assert digest(c) == antes


def test_digest_ignora_a_arvore_de_trabalho(c):
    antes = digest(c)
    h.escrever(c.repo, "tests/test_greet.py", "alterado so no disco\n")
    assert digest(c) == antes


def test_digest_com_arquivo_congelado_que_falta_em_t_recusa(c, tmp_path):
    h.sh(c.repo, "git", "checkout", "-q", "-B", "sem-teste", c.T)
    h.sh(c.repo, "git", "rm", "-q", "tests/test_greet.py")
    t2 = h.commit(c.repo, "tira o teste congelado")
    codigo, saida = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", t2, "--card", c.card)
    assert codigo == 3 and saida.startswith("ERRO:") and not re.search(r"[0-9a-f]{64}", saida), saida


@pytest.mark.parametrize("rev", ["nao-existe", "--help", "0" * 40, ""])
def test_tests_commit_que_nao_resolve_recusa(c, rev):
    codigo, saida = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", rev, "--card", c.card)
    assert codigo == 3 and ("FALHA SEM-MANIFESTO" in saida or saida.startswith("ERRO:")), saida


def test_manifesto_que_nao_e_json_recusa(c):
    h.sh(c.repo, "git", "checkout", "-q", "-B", "torto", c.T)
    h.escrever(c.repo, f".criterio/{c.card}.json", "{ isto nao e json " + SEGREDO)
    t2 = h.commit(c.repo, "manifesto torto")
    codigo, saida = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", t2, "--card", c.card)
    assert codigo == 3 and saida.startswith("ERRO:") and SEGREDO not in saida, saida


def test_manifesto_de_outro_card_recusa(c):
    h.sh(c.repo, "git", "checkout", "-q", "-B", "outro", c.T)
    texto = h.manifesto_de(c.repo, c.T, c.card).decode().replace(f'"card": "{c.card}"', '"card": "outro-card"')
    h.escrever(c.repo, f".criterio/{c.card}.json", texto)
    t2 = h.commit(c.repo, "manifesto de outro card")
    codigo, saida = h.cli("pacote-digest", "--repo", c.repo, "--tests-commit", t2, "--card", c.card)
    assert codigo == 3 and saida.startswith("ERRO:"), saida


# ---- entradas do emitir
@pytest.mark.parametrize("declarado", ["", "nenhum,velho-a", "../x", "a b", "velho-a,", ",velho-a", "a/b"])
def test_declaracao_malformada_recusa(c, tmp_path, declarado):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", substitui_declarado=declarado)
    assert codigo == 3 and nomes(out) == [], saida


def test_declaracao_com_ids_repetidos_sai_sem_repeticao(c, tmp_path):
    out = pasta(tmp_path)
    assert emitir(c, out / "aval.json", substitui_declarado="b,a,b")[0] == 0
    assert json.loads((out / "aval.json").read_text())["declaracao_substituto"]["substitui_declarado"] == ["a", "b"]


@pytest.mark.parametrize("flag,valor", [("motivo_declaracao", "   "), ("revisor_perfil", ""), ("revisor_modelo", " "),
                                        ("familia_revisor", ""), ("familia_linhagem", "  "), ("familia_criterio", ""),
                                        ("pai", "tem espaco"), ("origem", "x\ny"), ("entrega", "a" * 201)])
def test_campo_vazio_ou_malformado_recusa(c, tmp_path, flag, valor):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", **{flag: valor})
    assert codigo == 3 and nomes(out) == [], saida


def test_veredito_fora_da_lista_recusa(c, tmp_path):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", veredito="TALVEZ")
    assert codigo == 3 and nomes(out) == [], saida


def test_familia_compara_sem_diferenciar_maiuscula(c, tmp_path):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", familia_revisor="  Anthropic ")
    assert codigo == 1 and "FALHA AVAL-MESMA-FAMILIA" in saida and nomes(out) == [], saida


def test_saida_so_leva_metadados(c, tmp_path):
    out = pasta(tmp_path)
    codigo, saida = emitir(c, out / "aval.json", motivo_declaracao="motivo com " + SEGREDO)
    assert codigo == 0 and SEGREDO not in saida and str(tmp_path) not in saida, saida


# ---- conteudo.py
def test_pacote_substituto_recusa_relogio_que_nao_e_numero(conteudo_py, tmp_path):
    h.marcar_na_mao(tmp_path / "registro", "d", h.CONTEUDO, h.AGORA)
    for ruim in (None, "1800000000", True, float("nan"), float("inf")):
        with pytest.raises(conteudo_py.DadoInvalido):
            conteudo_py.pacote_substituto(str(tmp_path / "registro"), ruim)


def test_pacote_substituto_com_fechamento_no_futuro_entra(conteudo_py, tmp_path):
    h.marcar_na_mao(tmp_path / "registro", "futuro", h.CONTEUDO, h.AGORA + 5 * h.DIA)
    assert conteudo_py.pacote_substituto(str(tmp_path / "registro"), h.AGORA) == ["futuro"]


def test_modulos_vem_do_import_mesmo_com_sintaxe_que_o_ast_nao_le(conteudo_py):
    assert conteudo_py._importados("import os, greet\nfrom pkg.sub import x\n") == {"os", "greet", "pkg.sub", "pkg.sub.x"}
    assert {"greet", "pkg.sub"} <= conteudo_py._importados("from greet import (\nimport pkg.sub\n")     # sintaxe quebrada: regex
    assert conteudo_py._importados("x = '\x00'") == set()


def test_conteudo_acha_o_modulo_do_produto_e_nao_o_de_teste(c, conteudo_py):
    h.sh(c.repo, "git", "checkout", "-q", "-B", "mods", c.T)
    h.escrever(c.repo, "src/pkg/__init__.py", "")
    h.escrever(c.repo, "src/pkg/util.py", "x = 1\n")
    h.escrever(c.repo, "tests/test_greet.py", "import pkg.util\nfrom greet import greet\n\n\ndef test_ana():\n    assert greet('a')\n")
    t2 = h.commit(c.repo, "teste importa mais um modulo")
    manifesto = json.loads(h.manifesto_de(c.repo, t2, c.card))
    achado = conteudo_py.conteudo_do_criterio(str(c.repo), t2, manifesto)
    assert achado["modulos"] == ["src/greet.py", "src/pkg/util.py"]
    assert achado["arquivos"] == ["tests/test_greet.py"]


def test_conteudo_com_arquivo_de_teste_ausente_em_t_levanta(c, conteudo_py):
    manifesto = json.loads(h.manifesto_de(c.repo, c.T, c.card))
    manifesto["arquivos"]["tests/test_fantasma.py"] = {"modo": "100644", "sha256": "0" * 64}
    with pytest.raises(conteudo_py.DadoInvalido):
        conteudo_py.conteudo_do_criterio(str(c.repo), c.T, manifesto)
