"""Subcomando `registrar` (plano "Critério v31", card 6/9, decisões D5, D9 e D10). Só biblioteca padrão, Python >= 3.9.

  registrar --repo R --tests-commit T --card C --registro DIR --aval AVAL.json --assinantes ALLOWED_SIGNERS
            [--ok-jan SIG] [--substitui ID] [--ocultos-json F] [--agora EPOCH] [--corpo-do-card F]

Grava o lock do critério de um card no registro (pasta local, só-cria). Todo lock novo exige o aval da revisão de plano
(`emitir-aval`), assinado pelo host (`ssh-keygen -Y verify -I host -n criterio-aval-plano`). O registrar confere o aval
contra T e contra o registro: recusa = nenhum arquivo gravado.

Ordem de escrita no registro: `<card>.aval.json` e `<card>.aval.json.sig` primeiro, `<card>.lock.json` por ÚLTIMO. Cada
arquivo nasce completo e 0444 (temporário na mesma pasta + `os.link`, que falha se o destino já existe: o arquivo nunca
aparece pela metade e nunca se sobrescreve). Numa reexecução, aval ou .sig que já existem só valem com conteúdo IDÊNTICO;
senão `FALHA REGISTRO-CONFLITANTE`, saída 1, e nenhum lock. O lock já existente é `FALHA CRITERIO-JA-REGISTRADO`.

O lock tem os campos da D9 (card, tests_commit, manifesto_sha256, criterios_sha256, criterios_formato, relacoes,
aval_sha256, familia_criterio, criterio_autor, familia_linhagem_no_lock, conteudo, caixa_preta_novos, registrado_em).
`--agora` é o relógio (epoch; sem ele, o relógio do sistema) e vira registrado_em; é também o relógio do pacote
substituto que o aval tem de trazer igual ao recalculado aqui. `--ocultos-json` é uma lista JSON de ids (caixa_preta_novos).

Defeituosos e o ok do Jan (card 7/9), conferidos DEPOIS das recusas do aval: o card novo está ligado a um card fechado
como CRITERIO_DEFEITUOSO (`<id>.defeituoso.json` no registro) quando o defeituoso é pai, origem ou entrega do aval; é um
lock do registro da mesma origem ou da mesma entrega; é ascendente (pais, origem, entrega) de um desses locks; cruza o
conteúdo do critério (sem janela de tempo, D7); ou foi nomeado em `--substitui ID`. Um defeituoso
que um lock já substituiu (campo `substitui` do lock) está quitado só para quem DESCENDE desse lock pelos pais; um segundo
clone da mesma entrega não está. Com defeituoso ligado e não quitado, o lock exige `--ok-jan SIG`: a assinatura do Jan
(`ssh-keygen -Y verify -I jan -n criterio-substituto`) sobre `substitui:<ids ordenados por vírgula>-><card>:<manifesto_sha256>\\n`
com TODOS os ids ligados; sem ela `FALHA SUBSTITUTO-SEM-OK-DO-JAN` (saída 1, a mensagem traz o texto a assinar). O lock
ganha `substitui` (lista ordenada) só quando houve substituição. `--substitui` de card que não é defeituoso é
`FALHA SUBSTITUTO-SEM-DEFEITUOSO` (saída 1); `--ok-jan` sem nenhum defeituoso ligado é `FALHA OK-SEM-SUBSTITUI` (saída 3).
Lock ou marca ilegível no registro nunca vira "nada ligado": `ERRO: ...`, saída 3.

Portão do substituto disfarçado (card 8/9, `portao_substituto.py`), na mesma conferência e sem mudar o aval (D10): o
objetivo do plano novo é `portao_substituto.objetivo_do_corpo` do `--corpo-do-card F` (linhas GOAL: + seção ACCEPTANCE,
que tem de ter o hash do manifesto: senão `FALHA CRITERIO-ALTERADO`; corpo que não é texto UTF-8 ou com dois cabeçalhos
ACCEPTANCE é `FALHA CRITERIO-ILEGIVEL`); sem a flag, é o `criterios_texto` do manifesto. Cada defeituoso do
`pacote_substituto` (fechado em <= 30 dias) que não está quitado por descendência e tem o mesmo arquivo de teste, o mesmo
ID de teste ou objetivo com sobreposição >= 0,6 (objetivo do defeituoso: `<id>.objetivo.txt`, senão o `criterios_texto`
da marca), mais os ids da `declaracao_substituto.substitui_declarado` que estão no pacote, entra na UNIÃO com os ligados
do 7/9 e exige o mesmo ok do Jan sobre a mesma mensagem. Sem ele, com o portão contribuindo:
`FALHA SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN` (saída 1); só com os do 7/9 segue `FALHA SUBSTITUTO-SEM-OK-DO-JAN`. Com
`--corpo-do-card`, `<card>.objetivo.txt` (o objetivo, só-cria, 0444) é gravado antes do aval; já existente vale só com
conteúdo idêntico, senão `FALHA REGISTRO-CONFLITANTE`. O lock continua por último. `--corpo-do-card` com caminho vazio
e objetivo acima de `portao_substituto.LIMITE_OBJETIVO` bytes (o limite com que o portão o lê de volta) são erro de uso
(saída 3), antes de qualquer gravação: só a omissão da flag usa o `criterios_texto` do manifesto.

Saída 0 ok; 1 integridade (recusas do aval, CRITERIO-JA-REGISTRADO, REGISTRO-CONFLITANTE, CRITERIO-ALTERADO,
CRITERIO-ILEGIVEL, SUBSTITUTO-*); 3 uso (CARD-INVALIDO,
T-INEXISTENTE, SEM-MANIFESTO, CRITERIO-FORMATO-ANTIGO, OK-SEM-SUBSTITUI e `ERRO: ...` de argumento, git, arquivo ou
assinatura). As mensagens levam só metadados (códigos, ids de card, hashes, e no portão os caminhos e IDs de teste
em comum, entre aspas e com escape), nunca outro texto do projeto. O despachante chama
`main(argv)` sem o nome do subcomando.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from typing import Any, Dict, List, NoReturn, Optional, Set

_AQUI = os.path.dirname(os.path.realpath(__file__))
if _AQUI not in sys.path:       # `python3 -I` não põe a pasta do script no sys.path
    sys.path.insert(0, _AQUI)
import acceptance  # noqa: E402
import conteudo  # noqa: E402
import gitseguro  # noqa: E402
import portao_substituto  # noqa: E402

NS_AVAL = "criterio-aval-plano"
IDENTIDADE_HOST = "host"
NS_JAN = "criterio-substituto"
IDENTIDADE_JAN = "jan"
PRAZO_SSH = 60
LIMITE_ARQUIVO = 4 * 1024 * 1024
MAX_OCULTOS = 10000


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:        # uso errado sai 3, como o resto do CLI (o argparse usaria 2)
        sys.stderr.write("ERRO: argumento invalido (%s)\n" % message.split(":")[0])
        raise SystemExit(3)


def _epoch(texto: str) -> int:
    if not re.fullmatch(r"[0-9]{1,15}", texto):
        raise argparse.ArgumentTypeError("epoch invalido")
    return int(texto)


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="verificar_criterios.py registrar", allow_abbrev=False)
    p.add_argument("--repo", required=True)
    p.add_argument("--tests-commit", required=True)
    p.add_argument("--card", required=True)
    p.add_argument("--registro", required=True)
    p.add_argument("--assinantes", required=True)
    p.add_argument("--aval", default="")
    p.add_argument("--ok-jan", default="")
    p.add_argument("--substitui", default="")
    p.add_argument("--ocultos-json", default="")
    p.add_argument("--corpo-do-card", default=None)   # None = flag omitida; "" = caminho vazio, erro de uso
    p.add_argument("--agora", type=_epoch, default=None, help="epoch do relogio (sem ele, o relogio do sistema)")
    return p


def _uso(mensagem: str) -> conteudo.Recusa:
    return conteudo.Recusa("USO", mensagem)


def _recusa(codigo: str, detalhe: str) -> conteudo.Recusa:
    return conteudo.Recusa(codigo, detalhe, 1)


def _sha256(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


# ---------------------------------------------------------------- leitura de arquivos
def _ler_comum(caminho: str) -> bytes:
    """Os bytes de um arquivo comum (nunca link, nunca pasta) com limite de tamanho. Qualquer defeito: OSError."""
    fd = os.open(caminho, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as arq:
        if not stat.S_ISREG(os.fstat(arq.fileno()).st_mode):
            raise OSError("nao e um arquivo comum")
        bruto = arq.read(LIMITE_ARQUIVO + 1)
    if len(bruto) > LIMITE_ARQUIVO:
        raise OSError("arquivo grande demais")
    return bruto


def _ocultos(caminho: str) -> List[str]:
    """`--ocultos-json`: lista JSON de ids (texto não vazio). Sem a flag, lista vazia; arquivo torto é erro de uso."""
    if not caminho:
        return []
    try:
        dado = json.loads(_ler_comum(caminho).decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise _uso("--ocultos-json ilegivel ou nao e JSON") from None
    if (not isinstance(dado, list) or len(dado) > MAX_OCULTOS
            or not all(isinstance(x, str) and x.strip() and "\0" not in x for x in dado)):
        raise _uso("--ocultos-json deve ser uma lista de ids")
    return list(dado)


# ---------------------------------------------------------------- T e manifesto
def _resolver_t(repo: str, rev: str) -> str:
    if not rev or rev.startswith("-") or "\0" in rev or "\n" in rev:
        raise conteudo.Recusa("T-INEXISTENTE", "o tests-commit nao resolve para um commit")
    feito = gitseguro.git(repo, "rev-parse", "--verify", "--quiet", rev + "^{commit}", check=False)
    oid = feito.stdout.decode("ascii", "replace").strip()
    if feito.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
        raise conteudo.Recusa("T-INEXISTENTE", "o tests-commit nao resolve para um commit")
    return oid


def _formato_atual(manifesto: dict) -> bool:
    texto = manifesto.get("criterios_texto")
    return (manifesto.get("criterios_formato") == acceptance.FORMATO_CRITERIOS and isinstance(texto, str)
            and acceptance.hash_secao(texto) == manifesto.get("criterios_sha256"))


def _objetivo_do_plano(caminho: Optional[str], manifesto: dict) -> str:
    """O objetivo do plano novo (8/9): objetivo_do_corpo do `--corpo-do-card`, cuja seção ACCEPTANCE tem de ser a do
    manifesto; sem a flag, o criterios_texto do manifesto. Caminho vazio é erro de uso (só a omissão usa o manifesto)
    e o objetivo tem de caber no limite com que o portão o lê de volta (portao_substituto.LIMITE_OBJETIVO)."""
    if caminho is None:
        return manifesto["criterios_texto"]
    if not caminho:
        raise _uso("--corpo-do-card vazio; omita a flag para usar o criterio do manifesto")
    try:
        bruto = _ler_comum(caminho)
    except OSError:
        raise _uso("--corpo-do-card nao e um arquivo comum legivel") from None
    try:
        corpo = bruto.decode("utf-8")
        texto = acceptance.secao_acceptance(corpo)
        objetivo = portao_substituto.objetivo_do_corpo(corpo)
    except UnicodeDecodeError:
        raise _recusa("CRITERIO-ILEGIVEL", "o corpo do card nao pode ser lido como texto UTF-8") from None
    except acceptance.CriterioIlegivel:
        raise _recusa("CRITERIO-ILEGIVEL", "o corpo do card tem mais de um cabecalho ACCEPTANCE") from None
    if acceptance.hash_secao(texto) != manifesto["criterios_sha256"]:
        raise _recusa("CRITERIO-ALTERADO", "a secao ACCEPTANCE do corpo do card nao tem o hash do manifesto")
    if len(objetivo.encode("utf-8")) > portao_substituto.LIMITE_OBJETIVO:
        raise _uso("o objetivo do --corpo-do-card passa do limite que o portao le no registro")
    return objetivo


# ---------------------------------------------------------------- o aval
def _assinatura_do_host(dados: bytes, assinatura: str, assinantes: str) -> bytes:
    """Confere a assinatura do host sobre `dados` e devolve os bytes do .sig conferido. Inválida ou ausente: recusa."""
    invalida = _recusa("AVAL-ASSINATURA-INVALIDA", "o aval nao tem assinatura valida do host")
    try:
        sig = _ler_comum(assinatura)
    except OSError:
        raise invalida from None
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"}      # sem agente, sem askpass: nunca pergunta
    try:
        feito = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", assinantes, "-I", IDENTIDADE_HOST, "-n", NS_AVAL,
                                "-s", assinatura], input=dados, env=env, capture_output=True, timeout=PRAZO_SSH)
    except subprocess.TimeoutExpired:
        raise OSError("ssh-keygen estourou o prazo") from None
    if feito.returncode != 0:
        raise invalida
    try:
        if _ler_comum(assinatura) != sig:       # o .sig que foi conferido é o que vai para o registro
            raise invalida
    except OSError:
        raise invalida from None
    return sig


def _familia(valor: Any) -> str:
    """A família de modelo para comparar: sem espaço, sem caractere de formato (U+200B...), largura cheia e caixa iguais."""
    if not isinstance(valor, str):
        return ""
    texto = unicodedata.normalize("NFKC", valor)
    return "".join(c for c in texto if unicodedata.category(c) != "Cf").strip().casefold()


def _texto_nao_vazio(valor: Any) -> bool:
    return isinstance(valor, str) and bool(valor.strip())


def _conferir_aval(aval: dict, card: str, manifesto_sha: str, criterios_sha: str) -> None:
    if (aval.get("card"), aval.get("manifesto_sha256"), aval.get("criterios_sha256")) != (card, manifesto_sha, criterios_sha):
        raise _recusa("AVAL-NAO-CONFERE", "o aval foi dado a outro card, a outro manifesto ou a outro ACCEPTANCE")
    if aval.get("veredito") != "APROVA":
        raise _recusa("AVAL-NAO-APROVADO", "o veredito da revisao de plano nao e APROVA")
    revisor = aval.get("revisor")
    fam_r = _familia(revisor.get("familia")) if isinstance(revisor, dict) else ""
    fam_l = _familia(aval.get("familia_linhagem"))
    if not fam_r or not fam_l or fam_r == fam_l:
        raise _recusa("AVAL-MESMA-FAMILIA", "o revisor de plano tem de ser de outra familia que a linhagem do card")
    fam_c = _familia(aval.get("familia_criterio"))
    if not fam_c:
        raise _recusa("AVAL-SEM-FAMILIA-CRITERIO", "o aval nao diz a familia que escreveu o criterio")
    if fam_r == fam_c:
        raise _recusa("AVAL-REVISOR-DA-FAMILIA-DO-CRITERIO", "o revisor de plano e da familia que escreveu o criterio")
    rel = aval.get("relacoes")
    if (not isinstance(rel, dict) or not isinstance(rel.get("pais"), list) or not all(isinstance(p, str) for p in rel["pais"])
            or not isinstance(rel.get("origem"), str) or not isinstance(rel.get("entrega"), str)):
        raise _recusa("AVAL-SEM-RELACOES", "o aval nao traz pais, origem e entrega do card")
    if not rel["entrega"].strip():
        raise _recusa("AVAL-SEM-ENTREGA", "o aval nao traz a raiz da entrega")
    if not isinstance(aval.get("criterio_autor"), dict):
        raise _recusa("AVAL-ILEGIVEL", "o aval nao traz o autor do criterio")


def _conferir_pacotes(aval: dict, registro: str, card: str, conteudo_t: dict, agora: int) -> Dict[str, dict]:
    """O pacote do revisor recalculado aqui, sobre o registro: defeituosos do mesmo conteúdo e os dos últimos 30 dias.
    Devolve os defeituosos do mesmo conteúdo (o vínculo por conteúdo do 7/9 parte deles)."""
    achados = conteudo.defeituosos_por_conteudo(registro, conteudo_t, card)
    dados = aval.get("pacote_defeituosos")
    if not isinstance(dados, list) or not all(isinstance(x, str) for x in dados):
        raise _recusa("AVAL-SEM-PACOTE-DE-DEFEITUOSOS", "o aval nao traz o pacote de defeituosos")
    if (set(achados) - set(dados)) or (achados and aval.get("pacote_consultado") is not True):
        raise _recusa("AVAL-SEM-PACOTE-DE-DEFEITUOSOS",
                      "o revisor de plano nao recebeu os defeituosos do mesmo conteudo (%d no registro)" % len(achados))
    if aval.get("pacote_substituto") != conteudo.pacote_substituto(registro, agora):
        raise _recusa("AVAL-SEM-PACOTE-SUBSTITUTO", "o pacote substituto do aval difere do recalculado do registro")
    decl = aval.get("declaracao_substituto")
    declarado = decl.get("substitui_declarado") if isinstance(decl, dict) else None
    if (not isinstance(declarado, list) or not all(isinstance(x, str) and conteudo.ID_CARD.fullmatch(x) for x in declarado)
            or not _texto_nao_vazio(decl.get("motivo"))):
        raise _recusa("AVAL-SEM-DECLARACAO-SUBSTITUTO", "o aval nao traz a declaracao do substituto com motivo")
    return achados


# ---------------------------------------------------------------- defeituosos ligados e o ok do Jan (7/9)
def _lista_de_textos(valor: Any) -> bool:
    return isinstance(valor, list) and all(isinstance(x, str) for x in valor)


def _locks_do_registro(registro: str) -> Dict[str, dict]:
    """{id: {relacoes, substitui}} de cada `<id>.lock.json` do registro. Lock ilegível ou torto: DadoInvalido (um lock
    que não se lê nunca some da conta dos vínculos em silêncio)."""
    if not os.path.isdir(registro):
        return {}
    locks: Dict[str, dict] = {}
    for nome in sorted(os.listdir(registro)):
        if not nome.endswith(conteudo.SUFIXO_LOCK):
            continue
        cid = nome[:-len(conteudo.SUFIXO_LOCK)]
        if not conteudo.ID_CARD.fullmatch(cid):
            raise conteudo.DadoInvalido("lock com nome de card invalido no registro")
        dado = conteudo._ler_json(os.path.join(registro, nome))
        rel = dado.get("relacoes")
        substitui = dado.get("substitui", [])
        if (not isinstance(rel, dict) or not _lista_de_textos(rel.get("pais")) or not isinstance(rel.get("origem"), str)
                or not isinstance(rel.get("entrega"), str) or not _lista_de_textos(substitui)):
            raise conteudo.DadoInvalido("lock do registro com relacoes ou substitui invalidos")
        locks[cid] = {"relacoes": rel, "substitui": substitui}
    return locks


def _quitados_por_descendencia(rel: dict, locks: Dict[str, dict]) -> Set[str]:
    """Os defeituosos que um lock ascendente (pelos pais) já substituiu com o ok do Jan: quitados para este card.
    Só a descendência quita; a mesma entrega, a mesma origem ou o mesmo conteúdo não."""
    vistos: Set[str] = set()
    fila = list(rel["pais"])
    while fila:
        cid = fila.pop()
        if cid in vistos:
            continue
        vistos.add(cid)
        fila.extend(locks.get(cid, {}).get("relacoes", {}).get("pais", []))
    return {x for cid in vistos for x in locks.get(cid, {}).get("substitui", [])}


def _e_defeituoso(registro: str, cid: str) -> bool:
    """`cid` tem marca CRITERIO_DEFEITUOSO no registro. Id fora do formato de card nunca vira caminho."""
    return bool(conteudo.ID_CARD.fullmatch(cid)) and os.path.lexists(os.path.join(registro, cid + conteudo.SUFIXO_MARCA))


def _defeituosos_implicados(registro: str, card: str, rel: dict, por_conteudo: Dict[str, dict],
                             locks: Dict[str, dict]) -> Dict[str, str]:
    """{id: categoria do vínculo} dos CRITERIO_DEFEITUOSO ligados ao card novo e ainda não quitados.

    Parte das relações do AVAL (assinadas pelo host): pais, origem e entrega; junta os locks da mesma origem ou da mesma
    entrega; sobe pelos pais, origem e entrega de cada lock até não achar mais nada; soma
    os defeituosos do mesmo conteúdo (sem janela de tempo, D7)."""
    motivo: Dict[str, str] = {}
    for pai in rel["pais"]:
        motivo.setdefault(pai, "pai")
    for chave in ("origem", "entrega"):
        if rel[chave]:
            motivo.setdefault(rel[chave], chave)
    for cid, outro in locks.items():
        for chave in ("origem", "entrega"):
            if rel[chave] and outro["relacoes"][chave] == rel[chave]:
                motivo.setdefault(cid, "mesma " + chave)
    mudou = True
    while mudou:
        mudou = False
        for cid in list(motivo):
            acima = locks.get(cid, {}).get("relacoes")
            if not acima:
                continue
            for ascendente in [*acima["pais"], acima["origem"], acima["entrega"]]:
                if ascendente and ascendente not in motivo:
                    motivo[ascendente] = "ascendente"
                    mudou = True
    for cid in por_conteudo:
        motivo.setdefault(cid, "mesmo conteudo")
    quitados = _quitados_por_descendencia(rel, locks)
    return {cid: m for cid, m in motivo.items() if cid != card and cid not in quitados and _e_defeituoso(registro, cid)}


def _ok_do_jan(mensagem: bytes, assinatura: str, assinantes: str) -> bool:
    """A assinatura do Jan sobre `mensagem` confere. O .sig é copiado para uma pasta privada antes do ssh-keygen ler:
    o arquivo conferido é o que foi lido (sem troca no meio). .sig ilegível ou que não confere: False."""
    try:
        sig = _ler_comum(assinatura)
    except OSError:
        return False
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"}      # sem agente, sem askpass: nunca pergunta
    with tempfile.TemporaryDirectory(prefix="criterio-ok-jan-") as pasta:          # 0700, só da conta dona
        copia = os.path.join(pasta, "ok-jan.sig")
        fd = os.open(copia, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as arq:
            arq.write(sig)
        try:
            feito = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", assinantes, "-I", IDENTIDADE_JAN, "-n", NS_JAN,
                                    "-s", copia], input=mensagem, env=env, capture_output=True, timeout=PRAZO_SSH)
        except subprocess.TimeoutExpired:
            raise OSError("ssh-keygen estourou o prazo") from None
    return feito.returncode == 0


def _conferir_substituicao(a: argparse.Namespace, registro: str, card: str, rel: dict, por_conteudo: Dict[str, dict],
                           manifesto_sha: str, do_portao: Dict[str, str]) -> List[str]:
    """Os ids que o lock novo substitui (lista ordenada, vazia sem substituição), ou a recusa. `do_portao` são os
    defeituosos do pacote substituto que o portão do 8/9 detectou ou que o revisor declarou: entram na UNIÃO com os
    ligados do 7/9, menos os quitados por descendência."""
    locks = _locks_do_registro(registro)
    implicados = _defeituosos_implicados(registro, card, rel, por_conteudo, locks)
    quitados = _quitados_por_descendencia(rel, locks)
    disfarcados = {cid: m for cid, m in do_portao.items()
                   if cid != card and cid not in quitados and _e_defeituoso(registro, cid)}
    for cid, motivo in disfarcados.items():
        implicados[cid] = implicados[cid] + "; " + motivo if cid in implicados else motivo
    if a.substitui:
        if not conteudo.ID_CARD.fullmatch(a.substitui):
            raise _uso("--substitui nao e um id de card")
        if not _e_defeituoso(registro, a.substitui):
            raise _recusa("SUBSTITUTO-SEM-DEFEITUOSO", "o card de --substitui nao foi fechado como CRITERIO_DEFEITUOSO")
        implicados.setdefault(a.substitui, "--substitui")
    if not implicados:
        if a.ok_jan:
            raise conteudo.Recusa("OK-SEM-SUBSTITUI", "--ok-jan so vale para card ligado a um CRITERIO_DEFEITUOSO")
        return []
    ids = sorted(implicados)
    mensagem = "substitui:%s->%s:%s\n" % (",".join(ids), card, manifesto_sha)
    if not a.ok_jan or not _ok_do_jan(mensagem.encode("utf-8"), a.ok_jan, a.assinantes):
        ligacao = ", ".join("%s (%s)" % (cid, implicados[cid]) for cid in ids)
        if disfarcados:
            raise _recusa("SUBSTITUTO-DISFARCADO-SEM-OK-DO-JAN",
                          "o plano substitui card fechado como CRITERIO_DEFEITUOSO: %s; falta a assinatura do Jan "
                          "(ssh-keygen -Y sign -n %s) sobre `%s`" % (ligacao, NS_JAN, mensagem.strip()))
        raise _recusa("SUBSTITUTO-SEM-OK-DO-JAN",
                      "o card esta ligado a card fechado como CRITERIO_DEFEITUOSO: %s; falta a assinatura do Jan "
                      "(ssh-keygen -Y sign -n %s) sobre `%s`" % (ligacao, NS_JAN, mensagem.strip()))
    return ids


# ---------------------------------------------------------------- escrita só-cria
def _publicar(pasta: str, nome: str, dados: bytes) -> bool:
    """Cria `pasta/nome` (0444) com `dados` completos, sem nunca sobrescrever. False se o destino já existe."""
    destino = os.path.join(pasta, nome)
    fd, tmp = tempfile.mkstemp(prefix=".registrar-", dir=pasta)          # 0600, exclusivo, na mesma pasta
    try:
        with os.fdopen(fd, "wb") as arq:
            arq.write(dados)
            arq.flush()
            os.fsync(arq.fileno())
        os.chmod(tmp, 0o444)
        try:
            os.link(tmp, destino)       # atômico e só-cria: o destino já existente falha em vez de ser trocado
        except FileExistsError:
            return False
        return True
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _gravar_aval_ou_conferir(pasta: str, nome: str, dados: bytes, qual: str = "do aval") -> None:
    """Grava o aval, o .sig ou o objetivo; se já existe, só vale com conteúdo idêntico."""
    if _publicar(pasta, nome, dados):
        return
    try:
        existente = _ler_comum(os.path.join(pasta, nome))
    except OSError:
        raise _recusa("REGISTRO-CONFLITANTE", "o registro ja tem um arquivo %s que nao e comum" % qual) from None
    if existente != dados:
        raise _recusa("REGISTRO-CONFLITANTE", "o registro ja tem um arquivo %s com conteudo diferente" % qual)


# ---------------------------------------------------------------- registrar
def cmd_registrar(a: argparse.Namespace) -> int:
    card = conteudo.validar_card(a.card)
    agora = int(time.time()) if a.agora is None else a.agora
    caixa_preta = _ocultos(a.ocultos_json)
    if not os.path.isfile(a.assinantes):
        raise _uso("--assinantes nao e um arquivo")
    if os.path.lexists(a.registro) and not os.path.isdir(a.registro):
        raise _uso("--registro nao e uma pasta")
    t_sha = _resolver_t(a.repo, a.tests_commit)
    bruto_manifesto, manifesto = conteudo.ler_manifesto(a.repo, t_sha, card)
    if not _formato_atual(manifesto):
        raise conteudo.Recusa("CRITERIO-FORMATO-ANTIGO", "o manifesto nao congela a secao ACCEPTANCE inteira (%s)"
                              % acceptance.FORMATO_CRITERIOS)
    manifesto_sha = _sha256(bruto_manifesto)
    objetivo = _objetivo_do_plano(a.corpo_do_card, manifesto)

    # 1. o aval da revisão de plano, assinado pelo host: sem ele não há lock
    if not a.aval:
        raise _recusa("SEM-AVAL-DA-REVISAO", "todo lock novo exige o aval da revisao de plano assinado pelo host")
    try:
        bruto_aval = _ler_comum(a.aval)
        aval = json.loads(bruto_aval.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        raise _recusa("AVAL-ILEGIVEL", "o arquivo do aval nao existe ou nao e JSON") from None
    if not isinstance(aval, dict):
        raise _recusa("AVAL-ILEGIVEL", "o aval nao e um objeto JSON")
    sig = _assinatura_do_host(bruto_aval, a.aval + ".sig", a.assinantes)
    _conferir_aval(aval, card, manifesto_sha, manifesto["criterios_sha256"])

    # 2. só-cria: card com lock não ganha outro
    registro = os.path.abspath(a.registro)
    if os.path.lexists(os.path.join(registro, card + conteudo.SUFIXO_LOCK)):
        raise _recusa("CRITERIO-JA-REGISTRADO", "o card ja tem lock; o criterio e imutavel")

    # 3. o pacote do revisor, recalculado sobre o registro
    conteudo_t = conteudo.conteudo_do_criterio(a.repo, t_sha, manifesto)
    por_conteudo = _conferir_pacotes(aval, registro, card, conteudo_t, agora)

    # 4. defeituoso ligado ao card (relações, conteúdo, --substitui ou o portão do 8/9): só com o ok do Jan
    rel = aval["relacoes"]
    pacote = portao_substituto.pacote(registro, agora)
    do_portao = portao_substituto.implicados(pacote, aval["declaracao_substituto"]["substitui_declarado"], conteudo_t,
                                             objetivo)
    substitui = _conferir_substituicao(a, registro, card, rel, por_conteudo, manifesto_sha, do_portao)
    lock = {
        "card": card, "tests_commit": t_sha, "manifesto_sha256": manifesto_sha,
        "criterios_sha256": manifesto["criterios_sha256"], "criterios_formato": manifesto["criterios_formato"],
        "relacoes": {"pais": list(rel["pais"]), "origem": rel["origem"], "entrega": rel["entrega"]},
        "aval_sha256": _sha256(bruto_aval), "familia_criterio": aval["familia_criterio"].strip(),
        "criterio_autor": aval["criterio_autor"], "familia_linhagem_no_lock": aval["familia_linhagem"].strip(),
        "conteudo": conteudo_t, "caixa_preta_novos": caixa_preta, "registrado_em": agora,
    }
    if substitui:
        lock["substitui"] = substitui

    # 5. objetivo, aval e .sig primeiro, lock por ÚLTIMO; falha no meio deixa nenhum lock
    os.makedirs(registro, exist_ok=True)
    if a.corpo_do_card is not None:
        _gravar_aval_ou_conferir(registro, card + portao_substituto.SUFIXO_OBJETIVO, objetivo.encode("utf-8"),
                                 "do objetivo")
    _gravar_aval_ou_conferir(registro, card + ".aval.json", bruto_aval)
    _gravar_aval_ou_conferir(registro, card + ".aval.json.sig", sig)
    texto = json.dumps(lock, indent=1, sort_keys=True) + "\n"
    if not _publicar(registro, card + conteudo.SUFIXO_LOCK, texto.encode("utf-8")):
        raise _recusa("CRITERIO-JA-REGISTRADO", "o card ja tem lock; o criterio e imutavel")
    print("lock gravado: card=%s tests_commit=%s manifesto=%s" % (card, t_sha[:12], manifesto_sha[:12]))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    a = _parser().parse_args(list(sys.argv[2:] if argv is None else argv))
    try:
        return cmd_registrar(a)
    except conteudo.Recusa as r:
        print("FALHA %s: %s" % (r.codigo, r.detalhe) if r.codigo != "USO" else "ERRO: " + r.detalhe)
        return r.saida
    except conteudo.DadoInvalido as erro:
        print("ERRO: " + str(erro))
        return 3
    except gitseguro.GitFalhou as erro:
        print("ERRO: " + str(erro))
        return 3
    except (OSError, subprocess.SubprocessError) as erro:
        print("ERRO: arquivo, pasta ou assinatura inacessivel (%s)" % type(erro).__name__)
        return 3


if __name__ == "__main__":
    sys.exit(main())
