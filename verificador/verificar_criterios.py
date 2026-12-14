#!/usr/bin/env python3
"""Despachante do verificador de critérios (plano "Critério v31"). Só biblioteca padrão, Python >= 3.9.

Uso: python3 -I verificar_criterios.py <subcomando> [argumentos do subcomando]

Cada subcomando mora no seu módulo, ao lado deste arquivo, e o módulo expõe `main(argv) -> int` (argv sem o nome do
subcomando; devolve o código de saída). O módulo só é importado quando o subcomando é chamado. O subcomando existe na
tabela mas o módulo ainda não existe: `FALHA NAO-IMPLEMENTADO: <subcomando>`, saída 3, decidido ANTES de ler os
argumentos.

Saída: uma linha `FALHA <CODIGO>: <detalhe>` por recusa. Códigos de saída: 0 ok; 1 integridade do critério violada;
2 testes rodaram e falharam (o produto, não o critério); 3 uso ou recusa de entrada.
"""
from __future__ import annotations

import importlib
import importlib.machinery
import os
import sys
from typing import List, Optional

AQUI = os.path.dirname(os.path.realpath(__file__))

# subcomando -> módulo (um card posterior cria cada módulo que ainda falta)
SUBCOMANDOS = {
    "gerar-manifesto": "manifesto",
    "verificar": "verificacao",
    "emitir-aval": "aval",
    "pacote-digest": "aval",
    "registrar": "registro",
    "marcar-defeituoso": "defeituosos",
    "pacote-plano": "defeituosos",
}


def _uso() -> int:
    sys.stderr.write("uso: verificar_criterios.py <subcomando> [argumentos]\nsubcomandos: %s\n" % ", ".join(SUBCOMANDOS))
    return 3


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in SUBCOMANDOS:
        return _uso()
    sub, modulo = argv[0], SUBCOMANDOS[argv[0]]
    # `python3 -I` não põe a pasta do script no sys.path: o módulo é procurado só ao lado deste arquivo
    if importlib.machinery.PathFinder.find_spec(modulo, [AQUI]) is None:
        print("FALHA NAO-IMPLEMENTADO: " + sub)
        return 3
    if AQUI not in sys.path:
        sys.path.insert(0, AQUI)
    try:
        mod = importlib.import_module(modulo)
    except Exception as erro:       # módulo que existe mas não importa: visível, nunca um traceback com código 1
        sys.stderr.write("ERRO: o modulo %s nao carregou (%s)\n" % (modulo, type(erro).__name__))
        return 3
    try:
        return int(mod.main(argv[1:]))
    except Exception as erro:       # só o tipo: nunca texto de exceção, que pode trazer dado do projeto
        sys.stderr.write("ERRO: falha interna em %s (%s)\n" % (sub, type(erro).__name__))
        return 3


if __name__ == "__main__":
    sys.exit(main())
