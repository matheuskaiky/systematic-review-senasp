"""Regras puras de metadados bibliográficos: limpeza de resumo e casamento estrito de candidatos."""
import html
import re

from dominio import titulos
from dominio.documentos import normalizar_doi

_RE_TITULO_JATS = re.compile(r"<jats:title\b[^>]*>.*?</jats:title>", re.S | re.I)
_RE_TAG = re.compile(r"<[^<>]*>")


def resumo_de_jats(texto: object) -> str | None:
    """Limpa um resumo em XML JATS (Crossref) e devolve o texto normalizado ou `None`."""
    if not isinstance(texto, str):
        return None
    sem_titulos = _RE_TITULO_JATS.sub(" ", texto)
    sem_tags = _RE_TAG.sub(" ", sem_titulos)
    desescapado = html.unescape(sem_tags)
    limpo = " ".join(desescapado.split())
    return limpo if limpo else None


def resumo_de_indice_invertido(indice: object) -> str | None:
    """Reconstrói o resumo a partir do índice invertido do OpenAlex ou devolve `None` se inválido."""
    if not isinstance(indice, dict) or not indice:
        return None
    pares: dict[int, str] = {}
    for palavra, posicoes in indice.items():
        if not isinstance(palavra, str) or not palavra or any(ch.isspace() for ch in palavra):
            return None
        if not isinstance(posicoes, list) or not posicoes:
            return None
        for pos in posicoes:
            if isinstance(pos, bool) or not isinstance(pos, int) or pos < 0:
                return None
            if pos in pares:
                return None
            pares[pos] = palavra
    return " ".join(pares[pos] for pos in sorted(pares))


def escolher_metadados(titulo: object, ano: object, candidatos: object) -> dict | None:
    """Escolhe o candidato com título normalizado idêntico, ano compatível (±1) e DOI único."""
    alvo = titulos.titulo_normalizado(titulo)
    if not alvo:
        return None
    if isinstance(ano, bool) or not isinstance(ano, int):
        return None
    if not isinstance(candidatos, list):
        return None

    primeiro = None
    dois_distintos: set[str] = set()
    for cand in candidatos:
        if not isinstance(cand, dict):
            continue
        doi_bruto = cand.get("doi")
        if not isinstance(doi_bruto, str):
            continue
        doi = normalizar_doi(doi_bruto)
        if doi is None:
            continue
        ano_cand = cand.get("ano")
        if isinstance(ano_cand, bool) or not isinstance(ano_cand, int):
            continue
        if abs(ano_cand - ano) > 1:
            continue
        if titulos.titulo_normalizado(cand.get("titulo")) != alvo:
            continue
        if primeiro is None:
            primeiro = cand
        dois_distintos.add(doi)
        if len(dois_distintos) > 1:
            return None

    return primeiro
