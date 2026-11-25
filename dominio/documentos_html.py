"""Leitura pura de metadados `<meta>` em páginas HTML de artigos (citation_*, dc.identifier, prism.doi)."""
import html
import re
from urllib.parse import urljoin, urlsplit

from dominio.documentos import normalizar_doi

_RE_META = re.compile(r"<meta\b([^>]*)>", re.IGNORECASE)
_RE_ATRIB = re.compile(r"""([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))""")


def _resolver_url(url_base, valor):
    if not valor:
        return None
    resolvida = urljoin(url_base or "", valor)
    esquema = urlsplit(resolvida).scheme.lower()
    return resolvida if esquema in ("http", "https") else None


def metadados_html(html_doc, url_base):
    """Extrai `doi`, `pdf_url` e `texto_completo_url` das tags `<meta>` de `html_doc`."""
    vazio = {"doi": None, "pdf_url": None, "texto_completo_url": None}
    if not isinstance(html_doc, str):
        return vazio

    valores = {}
    for m in _RE_META.finditer(html_doc):
        atributos = {}
        for chave, v_dupla, v_simples, v_sem in _RE_ATRIB.findall(m.group(1)):
            val = html.unescape(v_dupla or v_simples or v_sem).strip()
            atributos[chave.lower()] = val
        nome = atributos.get("name", "").lower()
        conteudo = atributos.get("content", "")
        if nome and conteudo and nome not in valores:
            valores[nome] = conteudo

    doi_bruto = next((valores[k] for k in ("citation_doi", "dc.identifier", "prism.doi") if k in valores), None)
    return {
        "doi": normalizar_doi(doi_bruto) if doi_bruto else None,
        "pdf_url": _resolver_url(url_base, valores.get("citation_pdf_url")),
        "texto_completo_url": _resolver_url(url_base, valores.get("citation_fulltext_html_url")),
    }
