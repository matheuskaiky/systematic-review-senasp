"""Regras puras da vitrine pública preliminar da pesquisa rsl (`PAINEL_VITRINE_RSL=1`, D229)."""

import re

AVISO_PRELIMINAR = (
    "Resultados preliminares. Resultados produzidos por modelos de inteligência artificial "
    "não são considerados resultados validados da pesquisa sem confirmação humana."
)
BANCO = "vies"

_ROTAS_EXATAS = frozenset({
    "/",
    "/sobre",
    "/metodologia",
    "/literatura",
    "/literatura/prisma",
    "/literatura/artigos",
    "/literatura/buscar",
    "/literatura/referencias",
    "/observatorio",
    "/observatorio/obras",
    "/analises",
})
_PADRAO_ID = re.compile(
    r"/(?:literatura/artigos/([1-9][0-9]{0,18})(?:/parecidas)?|literatura/referencias/web/([1-9][0-9]{0,18}))",
    re.ASCII,
)
_SECOES_ANALISES = frozenset({"panorama", "tipos", "temas", "tempo", "consultas", "web"})


def ativa(valor, banco) -> bool:
    """Indica se a vitrine pública preliminar está ligada para `banco`."""
    return type(valor) is str and valor == "1" and type(banco) is str and banco == BANCO


def decisao(metodo, caminho, secoes=()) -> str:
    """Decide se uma requisição anônima pode abrir a vitrine (`liberada`) ou vai para `/entrar` (`entrada`)."""
    if type(metodo) is not str or metodo not in ("GET", "HEAD"):
        return "entrada"
    if type(caminho) is not str:
        return "entrada"
    if caminho == "/analises":
        if secoes == ():
            secoes = []
        if type(secoes) is not list or len(secoes) > 1:
            return "entrada"
        if any(type(s) is not str or s not in _SECOES_ANALISES for s in secoes):
            return "entrada"
        return "liberada"
    if caminho in _ROTAS_EXATAS:
        return "liberada"
    m = _PADRAO_ID.fullmatch(caminho)
    if m:
        ident = m.group(1) or m.group(2)
        if int(ident) <= 9223372036854775807:
            return "liberada"
    return "entrada"
