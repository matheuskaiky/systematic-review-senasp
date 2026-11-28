"""Regras puras de normalização e limpeza de títulos para busca em fontes de texto aberto."""
import re
import unicodedata

_RE_ESPECIAIS_CORE = re.compile(r'[:\"()\[\]{}^~*?\\/]')


def titulo_normalizado(titulo):
    """Normaliza um título para comparação (NFKD sem marcas, casefold, apenas alfanuméricos)."""
    if not isinstance(titulo, str):
        return ""
    sem_acentos = "".join(
        ch for ch in unicodedata.normalize("NFKD", titulo) if not unicodedata.combining(ch)
    ).casefold()
    limpo = "".join(ch if ch.isalnum() else " " for ch in sem_acentos)
    return " ".join(limpo.split())


def consulta_titulo_core(titulo):
    """Prepara a consulta `title:"..."` para a API CORE v3 ou devolve `None`."""
    if not isinstance(titulo, str):
        return None
    limpo = " ".join(_RE_ESPECIAIS_CORE.sub(" ", titulo).split()).strip()
    if not limpo:
        return None
    cortado = limpo[:300].strip()
    if not cortado:
        return None
    return f'title:"{cortado}"'
