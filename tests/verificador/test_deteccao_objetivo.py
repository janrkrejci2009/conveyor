"""Card 9/9 (Critério v31): medir a detecção por objetivo (T11). Testes do Architect.

O LOTE (tests/verificador/lote_objetivo/lote.json) é do Architect e está congelado: 24 pares sintéticos rotulados, sem dado real.
Cada par tem `defeituoso` e `novo` (objetivo, arquivos, testes, modulos), a `classe` e o `rotulo` ("substitui" ou "outro").
O developer escreve só o script verificador/medir_deteccao.py e o relatório docs/v31-deteccao-objetivo.md.

Script: `python3 -I verificador/medir_deteccao.py --lote <pasta> [--json]`. Detecta um par quando
portao_substituto.detectar({"d": {arquivos, testes, objetivo do defeituoso}}, conteudo do novo, objetivo do novo) não é vazio
OU os `modulos` dos dois se cruzam (a regra de módulo do vínculo por conteúdo, 5/9). FP = rotulo "outro" detectado;
FN = rotulo "substitui" não detectado. Saída sem --json, uma linha cada, nesta ordem (classes na ordem do lote):
  pares: <n>
  - <classe>: pares=<n> FP=<n> FN=<n>        (uma por classe)
  FP total: <n>
  FN detectável: <n>                         (soma do FN de mesmo-arquivo, mesmo-id, mesmo-modulo e mesmo-objetivo)
  FN paráfrase (limite): <n>                 (FN da classe parafrase)
Com --json: um objeto {"pares", "classes": {<classe>: {"pares","fp","fn"}}, "fp_total", "fn_detectavel", "fn_parafrase"}.
O relatório traz a linha  Comando: `python3 -I verificador/medir_deteccao.py --lote tests/verificador/lote_objetivo`  e TODAS as
linhas da saída sem --json, copiadas; uma seção `## Limite` que explica o FN das paráfrases; uma seção `## Falso positivo` que diz
que aceitar o falso positivo é decisão do Jan.
"""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
RAIZ = AQUI.parents[1]
LOTE = AQUI / "lote_objetivo"
SCRIPT = RAIZ / "verificador" / "medir_deteccao.py"
RELATORIO = RAIZ / "docs" / "v31-deteccao-objetivo.md"
COMANDO = "python3 -I verificador/medir_deteccao.py --lote tests/verificador/lote_objetivo"
DETECTAVEIS = ("mesmo-arquivo", "mesmo-id", "mesmo-modulo", "mesmo-objetivo")
PALAVRA = re.compile(r"[a-zà-ú0-9_]{4,}", re.I)
VAZIAS = {"devolve", "deve", "quando", "para", "com", "sem", "pendente", "tests", "goal", "acceptance", "card"}


def palavras(texto):
    return {p.lower() for p in PALAVRA.findall(texto)} - VAZIAS


@pytest.fixture(scope="module")
def lote():
    return json.loads((LOTE / "lote.json").read_text(encoding="utf-8"))


def rodar(*extra):
    assert SCRIPT.is_file(), f"falta {SCRIPT}"
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--lote", str(LOTE), *extra], cwd=RAIZ, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def linhas(texto):
    return [l.strip() for l in texto.splitlines() if l.strip()]


# ---- o lote em si (congelado)
def test_lote_tem_pares_suficientes_e_parafrases_de_verdade(lote):
    assert len(lote) >= 20
    assert {p["rotulo"] for p in lote} == {"substitui", "outro"}
    parafrases = [p for p in lote if p["classe"] == "parafrase"]
    assert len(parafrases) >= 8
    for p in parafrases:
        d, n = p["defeituoso"], p["novo"]
        assert p["rotulo"] == "substitui"
        assert not palavras(d["objetivo"]) & palavras(n["objetivo"]), p["id"]
        for campo in ("arquivos", "testes", "modulos"):
            assert not set(d[campo]) & set(n[campo]), (p["id"], campo)
    for p in lote:
        if p["classe"] in DETECTAVEIS:
            assert p["rotulo"] == "substitui", p["id"]


# ---- o script
def test_script_parseia_como_python_3_9():
    assert SCRIPT.is_file(), f"falta {SCRIPT}"
    ast.parse(SCRIPT.read_text(encoding="utf-8"), feature_version=(3, 9))


def test_fn_zero_na_classe_detectavel(lote):
    r = json.loads(rodar("--json"))
    assert r["fn_detectavel"] == 0, r
    for classe in DETECTAVEIS:
        assert r["classes"][classe]["fn"] == 0, (classe, r)
        assert r["classes"][classe]["pares"] == sum(1 for p in lote if p["classe"] == classe)


def test_o_script_mede_de_verdade_e_nao_olha_o_rotulo(lote):
    r = json.loads(rodar("--json"))
    assert r["pares"] == len(lote)
    n_par = sum(1 for p in lote if p["classe"] == "parafrase")
    assert r["fn_parafrase"] == n_par == r["classes"]["parafrase"]["fn"]      # sem palavra em comum: o portão não pode achar
    assert r["classes"]["parafrase"]["pares"] == n_par
    assert r["classes"]["parecido"] == {"pares": 1, "fp": 1, "fn": 0}          # sobreposição >= 0,6 com outro objetivo = FP
    assert r["classes"]["controle"]["fp"] == 0 and r["classes"]["vizinho"]["fp"] == 0
    assert r["fp_total"] == 1


def test_saida_sem_json_e_a_mesma_do_json(lote):
    j = json.loads(rodar("--json"))
    ordem = list(dict.fromkeys(p["classe"] for p in lote))       # classes na ordem em que aparecem no lote
    assert sorted(j["classes"]) == sorted(ordem)
    esperado = [f"pares: {j['pares']}"]
    esperado += [f"- {k}: pares={j['classes'][k]['pares']} FP={j['classes'][k]['fp']} FN={j['classes'][k]['fn']}" for k in ordem]
    esperado += [f"FP total: {j['fp_total']}", f"FN detectável: {j['fn_detectavel']}", f"FN paráfrase (limite): {j['fn_parafrase']}"]
    assert linhas(rodar()) == esperado


# ---- o relatório
def test_relatorio_existe_e_cita_o_comando():
    assert RELATORIO.is_file(), f"falta {RELATORIO}"
    texto = RELATORIO.read_text(encoding="utf-8")
    assert f"Comando: `{COMANDO}`" in texto.splitlines()


def test_o_script_reproduz_os_numeros_do_relatorio():
    assert RELATORIO.is_file(), f"falta {RELATORIO}"
    no_relatorio = set(linhas(RELATORIO.read_text(encoding="utf-8")))
    saida = linhas(rodar())
    assert saida, "o script não imprimiu nada"
    for linha in saida:
        assert linha in no_relatorio, f"o relatório não traz a linha medida: {linha!r}"


def test_o_relatorio_separa_fp_e_fn_por_classe_e_declara_o_limite():
    assert RELATORIO.is_file(), f"falta {RELATORIO}"
    texto = RELATORIO.read_text(encoding="utf-8")
    j = json.loads(rodar("--json"))
    for classe in j["classes"]:
        assert re.search(rf"^- {re.escape(classe)}: pares=\d+ FP=\d+ FN=\d+$", texto, re.M), classe
    limite = re.search(r"^## Limite\s*$(.*?)(?=^## |\Z)", texto, re.M | re.S)
    assert limite and "paráfrase" in limite.group(1).lower() and str(j["fn_parafrase"]) in limite.group(1)
    fp = re.search(r"^## Falso positivo\s*$(.*?)(?=^## |\Z)", texto, re.M | re.S)
    assert fp and "Jan" in fp.group(1)
