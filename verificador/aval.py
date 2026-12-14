"""Subcomandos `emitir-aval` e `pacote-digest` (plano "Critério v31", card 5/9, decisão D10). Só biblioteca padrão, Python >= 3.9.

  pacote-digest --repo R --tests-commit T --card C
      Imprime só o sha256 (64 hex) do que o revisor de plano recebe: o manifesto do card, o conteúdo de cada arquivo
      congelado como está em T e o commit T. O corpo do card não entra (T23).

  emitir-aval --repo R --tests-commit T --card C --saida AVAL.json --chave-host KEY
              --revisor-perfil P --revisor-modelo M --familia-revisor F --familia-linhagem L --familia-criterio FC
              [--criterio-perfil P --criterio-modelo M --criterio-provider X] [--veredito APROVA|REPROVA]
              [--registro DIR --agora EPOCH] [--pai ID]... [--origem ID] [--entrega ID]
              --substitui-declarado nenhum|id1,id2 --motivo-declaracao TXT --pacote-revisado SHA
      Escreve AVAL.json (esquema FINAL da D10, json indent=1 sort_keys) e AVAL.json.sig (`ssh-keygen -Y sign -n
      criterio-aval-plano`). O aval é escrito num temporário, assinado e só então renomeado: recusa ou falha deixa a pasta
      de saída como estava (nem aval, nem .sig, nem temporário). REPROVA é assinado como REPROVA (quem recusa é o registrar).
      Com `--registro`, o aval grava os defeituosos do mesmo conteúdo (`pacote_defeituosos`, sem janela de tempo, D7) e os
      fechados em até 30 dias (`pacote_substituto`); o relógio é `--agora` (obrigatório com `--registro`), nunca o ambiente.

Recusas (`FALHA <CODIGO>: <detalhe>`): CARD-INVALIDO e SEM-MANIFESTO saem 3; AVAL-MESMA-FAMILIA,
AVAL-REVISOR-DA-FAMILIA-DO-CRITERIO e AVAL-PACOTE-DIFERENTE saem 1 (integridade). Erro de uso, de git, de arquivo, de dado
do registro ou da assinatura sai 3 com `ERRO: ...`. As mensagens levam só metadados, nunca texto do projeto.

O despachante chama `main(argv)` sem o nome do subcomando; `main` o lê de `sys.argv[1]` (ou, sem ele, de `--saida`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import List, NoReturn, Optional

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import conteudo  # noqa: E402
import gitseguro  # noqa: E402

NS_AVAL = "criterio-aval-plano"
SUBCOMANDOS = ("emitir-aval", "pacote-digest")
VEREDITOS = ("APROVA", "REPROVA")
PRAZO_SSH = 60
MAX_TEXTO = 2000
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ID_RELACAO = re.compile(r"[^\s\x00-\x1f\x7f]{1,200}")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:        # uso errado sai 3, como o resto do CLI (o argparse usaria 2)
        sys.stderr.write("ERRO: argumento invalido (%s)\n" % message.split(":")[0])
        raise SystemExit(3)


def _uso(mensagem: str) -> conteudo.Recusa:
    return conteudo.Recusa("USO", mensagem)


def _epoch(texto: str) -> int:
    if not re.fullmatch(r"[0-9]{1,15}", texto):
        raise argparse.ArgumentTypeError("epoch invalido")
    return int(texto)


def _parser(sub: str) -> argparse.ArgumentParser:
    p = _Parser(prog="verificar_criterios.py " + sub, allow_abbrev=False)
    p.add_argument("--repo", required=True)
    p.add_argument("--tests-commit", required=True)
    p.add_argument("--card", required=True)
    if sub == "pacote-digest":
        return p
    p.add_argument("--saida", required=True)
    p.add_argument("--chave-host", required=True)
    p.add_argument("--revisor-perfil", required=True)
    p.add_argument("--revisor-modelo", required=True)
    p.add_argument("--familia-revisor", required=True)
    p.add_argument("--familia-linhagem", required=True)
    p.add_argument("--familia-criterio", required=True)
    p.add_argument("--criterio-perfil", default="architect")
    p.add_argument("--criterio-modelo", default="")
    p.add_argument("--criterio-provider", default="")
    p.add_argument("--veredito", choices=VEREDITOS, default="APROVA")
    p.add_argument("--registro", default="")
    p.add_argument("--agora", type=_epoch, default=None, help="epoch do relogio do pacote (nunca vem do ambiente)")
    p.add_argument("--pai", action="append", default=[])
    p.add_argument("--origem", default="")
    p.add_argument("--entrega", default="")
    p.add_argument("--substitui-declarado", required=True, help="nenhum ou id1,id2")
    p.add_argument("--motivo-declaracao", required=True)
    p.add_argument("--pacote-revisado", default="", help="o sha256 de `pacote-digest` que o revisor recebeu")
    return p


# ---------------------------------------------------------------- validação de entrada
def _texto_obrigatorio(valor: str, nome: str) -> str:
    valor = valor.strip()
    if not valor or len(valor) > MAX_TEXTO or "\0" in valor:
        raise _uso("%s vazio ou grande demais" % nome)
    return valor


def _relacao(valor: str, nome: str, vazio_ok: bool) -> str:
    if valor == "" and vazio_ok:
        return ""
    if not _ID_RELACAO.fullmatch(valor):
        raise _uso("%s invalido" % nome)
    return valor


def _declarado(texto: str) -> List[str]:
    if texto == "nenhum":
        return []
    ids = texto.split(",")
    if "nenhum" in ids or not all(conteudo.ID_CARD.fullmatch(i) for i in ids):
        raise _uso("--substitui-declarado deve ser `nenhum` ou ids de card separados por virgula")
    return sorted(set(ids))


def _familias(a: argparse.Namespace) -> None:
    """Revisor da mesma família da linhagem ou da que escreveu o critério: recusa no emitir, antes de assinar."""
    revisor, linhagem, criterio = (_texto_obrigatorio(x, n).casefold() for x, n in (
        (a.familia_revisor, "--familia-revisor"), (a.familia_linhagem, "--familia-linhagem"),
        (a.familia_criterio, "--familia-criterio")))
    if revisor == linhagem:
        raise conteudo.Recusa("AVAL-MESMA-FAMILIA", "a familia do revisor e a da linhagem do card", 1)
    if revisor == criterio:
        raise conteudo.Recusa("AVAL-REVISOR-DA-FAMILIA-DO-CRITERIO", "a familia do revisor e a que escreveu o criterio", 1)


# ---------------------------------------------------------------- pacote-digest
def cmd_pacote_digest(a: argparse.Namespace) -> int:
    conteudo.validar_card(a.card)
    t_sha = conteudo.resolver_commit(a.repo, a.tests_commit)
    print(conteudo.pacote_sha256(a.repo, t_sha, a.card))
    return 0


# ---------------------------------------------------------------- emitir-aval
def _assinar_e_publicar(texto: str, chave: str, saida: str) -> None:
    """Escreve o aval num temporário da própria pasta de saída, assina, confere e só então renomeia (.sig primeiro)."""
    pasta = os.path.dirname(saida)
    if os.path.islink(saida) or os.path.isdir(saida):
        raise OSError("saida nao e um arquivo comum")
    tmp = tempfile.mkdtemp(prefix=".aval-", dir=pasta)         # 0700, na mesma pasta: o rename é atômico
    try:
        aval = os.path.join(tmp, "aval.json")
        sig = aval + ".sig"
        fd = os.open(aval, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as arq:
            arq.write(texto.encode("utf-8"))
            arq.flush()
            os.fsync(arq.fileno())
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"}    # sem agente, sem askpass: nunca pergunta
        try:
            feito = subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", chave, "-n", NS_AVAL, aval], env=env,
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=PRAZO_SSH)
        except subprocess.TimeoutExpired:
            raise OSError("ssh-keygen estourou o prazo") from None
        if feito.returncode != 0:
            raise OSError("ssh-keygen sign saiu com status %d" % feito.returncode)
        if not os.path.isfile(sig) or os.path.getsize(sig) == 0:
            raise OSError("ssh-keygen nao gerou a assinatura")
        with open(aval, "rb") as arq:
            conferido = subprocess.run(["ssh-keygen", "-Y", "check-novalidate", "-n", NS_AVAL, "-s", sig], env=env,
                                       stdin=arq, capture_output=True, timeout=PRAZO_SSH)
        if conferido.returncode != 0:
            raise OSError("a assinatura gerada nao confere")
        existia = os.path.lexists(saida)
        os.replace(sig, saida + ".sig")
        try:
            os.replace(aval, saida)
        except OSError:
            if not existia and os.path.lexists(saida + ".sig"):
                os.unlink(saida + ".sig")
            raise
    finally:
        if os.path.realpath(os.path.dirname(tmp)) == os.path.realpath(pasta) and os.path.basename(tmp).startswith(".aval-"):
            shutil.rmtree(tmp, ignore_errors=True)


def cmd_emitir_aval(a: argparse.Namespace) -> int:
    conteudo.validar_card(a.card)
    declarado = _declarado(a.substitui_declarado)
    motivo = _texto_obrigatorio(a.motivo_declaracao, "--motivo-declaracao")
    perfil, modelo = _texto_obrigatorio(a.revisor_perfil, "--revisor-perfil"), _texto_obrigatorio(a.revisor_modelo, "--revisor-modelo")
    pais = sorted(set(_relacao(p, "--pai", False) for p in a.pai))
    origem, entrega = _relacao(a.origem, "--origem", True), _relacao(a.entrega, "--entrega", True)
    if a.registro and a.agora is None:
        raise _uso("--agora e obrigatorio com --registro")
    if a.registro and not os.path.isdir(a.registro):
        raise _uso("--registro nao e uma pasta")
    if not os.path.isdir(os.path.dirname(os.path.abspath(a.saida))):
        raise _uso("a pasta da saida nao existe")
    if not os.path.isfile(a.chave_host):
        raise _uso("--chave-host nao e um arquivo")
    t_sha = conteudo.resolver_commit(a.repo, a.tests_commit)
    bruto, manifesto = conteudo.ler_manifesto(a.repo, t_sha, a.card)
    _familias(a)
    digest = conteudo.pacote_sha256(a.repo, t_sha, a.card)
    if not _SHA256.fullmatch(a.pacote_revisado) or a.pacote_revisado != digest:
        raise conteudo.Recusa("AVAL-PACOTE-DIFERENTE", "o pacote revisado nao e o pacote de T (sem a revisao do pacote atual, sem aval)", 1)
    defeituosos: List[str] = []
    substituto: List[str] = []
    if a.registro:
        achados = conteudo.defeituosos_por_conteudo(a.registro, conteudo.conteudo_do_criterio(a.repo, t_sha, manifesto), a.card)
        defeituosos = sorted(achados)
        substituto = conteudo.pacote_substituto(a.registro, a.agora)
    aval = {
        "card": a.card, "manifesto_sha256": hashlib.sha256(bruto).hexdigest(), "criterios_sha256": manifesto["criterios_sha256"],
        "pacote_sha256": digest, "veredito": a.veredito,
        "revisor": {"perfil": perfil, "modelo": modelo, "familia": a.familia_revisor.strip()},
        "familia_linhagem": a.familia_linhagem.strip(), "familia_criterio": a.familia_criterio.strip(),
        "criterio_autor": {"perfil": a.criterio_perfil, "modelo": a.criterio_modelo, "provider": a.criterio_provider},
        "relacoes": {"pais": pais, "origem": origem, "entrega": entrega},
        "pacote_defeituosos": defeituosos, "pacote_consultado": bool(a.registro), "pacote_substituto": substituto,
        "declaracao_substituto": {"substitui_declarado": declarado, "motivo": motivo},
    }
    _assinar_e_publicar(json.dumps(aval, indent=1, sort_keys=True) + "\n", a.chave_host, os.path.abspath(a.saida))
    print("aval assinado: card=%s veredito=%s defeituosos=%d substituto=%d" % (a.card, a.veredito, len(defeituosos), len(substituto)))
    return 0


# ---------------------------------------------------------------- entrada
def _qual_subcomando(argv: List[str]) -> "tuple[str, List[str]]":
    """O despachante tira o nome do subcomando do argv: ele volta de `sys.argv[1]`, e na falta dele pela presença de --saida."""
    if argv and argv[0] in SUBCOMANDOS:
        return argv[0], argv[1:]
    if sys.argv[1:2] and sys.argv[1] in SUBCOMANDOS and sys.argv[2:] == argv:
        return sys.argv[1], argv
    emite = any(x == "--saida" or x.startswith("--saida=") for x in argv)
    return ("emitir-aval" if emite else "pacote-digest"), argv


def main(argv: Optional[List[str]] = None) -> int:
    sub, resto = _qual_subcomando(list(sys.argv[1:] if argv is None else argv))
    a = _parser(sub).parse_args(resto)
    try:
        return cmd_pacote_digest(a) if sub == "pacote-digest" else cmd_emitir_aval(a)
    except conteudo.Recusa as r:
        print("FALHA %s: %s" % (r.codigo, r.detalhe) if r.codigo != "USO" else "ERRO: " + r.detalhe)
        return r.saida
    except conteudo.DadoInvalido as erro:
        print("ERRO: " + str(erro))
        return 3
    except gitseguro.GitFalhou as erro:
        print("ERRO: " + str(erro))
        return 3
    except OSError as erro:
        print("ERRO: arquivo, pasta ou assinatura inacessivel (%s)" % type(erro).__name__)
        return 3


if __name__ == "__main__":
    sys.exit(main())
