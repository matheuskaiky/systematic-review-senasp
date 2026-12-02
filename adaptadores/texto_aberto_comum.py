"""Regras comuns dos adaptadores de texto aberto por DOI: validação de URL/texto, DOI seguro e mascaramento."""
import json
from urllib.parse import urlsplit

from dominio.documentos import normalizar_doi


def url_http(valor):
    """Valida e apara uma URL HTTP(S) com servidor válido, devolvendo `None` se malformada."""
    if not isinstance(valor, str):
        return None
    s = valor.strip()
    if not s or not s.lower().startswith(("http://", "https://")):
        return None
    try:
        partes = urlsplit(s)
        _ = partes.port
    except ValueError:
        return None
    return s if partes.netloc else None


def texto_aparado(valor):
    """Devolve `valor` aparado quando é texto não vazio, ou `None`."""
    if not isinstance(valor, str):
        return None
    s = valor.strip()
    return s if s else None


def doi_seguro(doi):
    """Normaliza o DOI e recusa caracteres ou segmentos que alterariam o caminho da URL."""
    doi_norm = normalizar_doi(doi)
    if doi_norm is None or "?" in doi_norm or "#" in doi_norm or any(s in (".", "..") for s in doi_norm.split("/")):
        return None
    return doi_norm


def mascarar_registro(reg, segredo, resp=None):
    """Mascara ocorrências de `segredo` no corpo bruto, no erro e no histórico da chamada."""
    if resp is not None:
        bruto = resp.content
        if segredo:
            bruto = bruto.replace(segredo.encode(), b"***")
        reg.raw = bruto
    if not segredo:
        return
    if isinstance(reg.erro, str):
        reg.erro = reg.erro.replace(segredo, "***")
    if isinstance(reg.extras.get("historico"), list):
        reg.extras["historico"] = [
            {**h, "erro": h["erro"].replace(segredo, "***")}
            if isinstance(h, dict) and isinstance(h.get("erro"), str)
            else h
            for h in reg.extras["historico"]
        ]


def ler_corpo_objeto(reg):
    """Decodifica `reg.raw` como objeto JSON; marca `corpo_invalido` e devolve `None` se inválido."""
    try:
        d = json.loads(reg.raw.decode("utf-8", errors="replace")) if reg.raw is not None else None
    except (ValueError, TypeError):
        reg.erro = "resposta_inesperada: corpo_invalido"
        return None
    if not isinstance(d, dict):
        reg.erro = "resposta_inesperada: corpo_invalido"
        return None
    return d
