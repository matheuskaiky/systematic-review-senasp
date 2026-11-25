"""Metadados de uma página HTML de artigo (citation_*): DOI, link do PDF e endereço do texto completo, lidos sem
biblioteca nova, para decidir se o texto completo está no próprio HTML ou se é preciso seguir para o PDF."""
import pytest

from dominio import documentos as D
from dominio import documentos_html as H

OJS = """<html><head>
<meta name="citation_title" content="Reconhecimento facial">
<meta name="citation_doi" content="10.1590/ABC.2024">
<meta name="citation_pdf_url" content="https://revista.br/article/download/12/34">
<meta content="https://revista.br/article/view/12/full" name="citation_fulltext_html_url" />
</head><body>...</body></html>"""


def test_metadados_de_pagina_ojs():
    assert H.metadados_html(OJS, "https://revista.br/article/view/12") == {
        "doi": "10.1590/abc.2024", "pdf_url": "https://revista.br/article/download/12/34",
        "texto_completo_url": "https://revista.br/article/view/12/full"}


@pytest.mark.parametrize("html, esperado", [
    ("<meta name='citation_pdf_url' content='/pdf/1.pdf'>", {"doi": None, "pdf_url": "https://x.org/pdf/1.pdf", "texto_completo_url": None}),
    ('<META NAME="CITATION_PDF_URL" CONTENT="../a.pdf">', {"doi": None, "pdf_url": "https://x.org/art/a.pdf", "texto_completo_url": None}),
    ('<meta name="dc.identifier" content="doi:10.1016/j.x.2020.1">', {"doi": "10.1016/j.x.2020.1", "pdf_url": None, "texto_completo_url": None}),
    ('<meta name="citation_doi" content="não é doi">', {"doi": None, "pdf_url": None, "texto_completo_url": None}),
    ('<meta name="citation_pdf_url" content="javascript:alert(1)">', {"doi": None, "pdf_url": None, "texto_completo_url": None}),
    ('<meta name="citation_pdf_url" content="">', {"doi": None, "pdf_url": None, "texto_completo_url": None}),
    ('<meta name="citation_pdf_url" content="https://a/1.pdf"><meta name="citation_pdf_url" content="https://a/2.pdf">',
     {"doi": None, "pdf_url": "https://a/1.pdf", "texto_completo_url": None}),
    ('<meta name="citation_pdf_url" content="https://a/x.pdf?a=1&amp;b=2">', {"doi": None, "pdf_url": "https://a/x.pdf?a=1&b=2", "texto_completo_url": None}),
    ("", {"doi": None, "pdf_url": None, "texto_completo_url": None}),
    (None, {"doi": None, "pdf_url": None, "texto_completo_url": None}),
])
def test_metadados_casos(html, esperado):
    assert H.metadados_html(html, "https://x.org/art/view/1") == esperado


@pytest.mark.parametrize("url, esperado", [
    ("https://doi.org/10.1590/abc.2024", "10.1590/abc.2024"),
    ("https://www.scielo.br/j/x/a/AbC/?lang=pt", None),
    ("https://link.springer.com/article/10.1007/s11-020-1", "10.1007/s11-020-1"),
    ("https://x.org/download.pdf", None),
    (None, None),
])
def test_doi_no_link(url, esperado):
    assert D.extrair_doi(url) == esperado
