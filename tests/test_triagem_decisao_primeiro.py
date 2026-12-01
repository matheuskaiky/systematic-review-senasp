"""Triagem de artigo, a decisao vem primeiro: o guia de criterios de escopo vem depois do cartao de decisao (nao empurra o botao Incluir
para baixo), e o titulo do artigo ocupa no maximo tres linhas, com o titulo inteiro no atributo title. A 1440 x 900 o botao Incluir
comeca acima de y = 500, na fila de triagem e na pagina do artigo."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
MODELO = (RAIZ / "painel" / "templates" / "_triagem_artigo.html")


def test_guia_de_escopo_depois_da_decisao():
    t = MODELO.read_text(encoding="utf-8")
    assert t.index('id="form-decisao"') < t.index('<details class="cartao escopo-guia" open>')
    assert t.index('{% include "_sugestoes.html" %}') < t.index('<details class="cartao escopo-guia" open>') < t.index(
        '<details class="cartao apoio-pos-decisao"')


def test_titulo_com_o_texto_inteiro_no_title():
    assert '<h1 class="titulo-leitura titulo-artigo" title="{{ a.titulo }}">{{ fmt.titulo_artigo_html(a.titulo) }}</h1>' in MODELO.read_text(
        encoding="utf-8")


def test_titulo_em_ate_tres_linhas():
    css = " ".join((RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8").split())
    m = re.search(r"\.cartao-leitura h1\.titulo-artigo \{([^}]*)\}", css)
    assert m and "-webkit-line-clamp: 3" in m.group(1) and "-webkit-box-orient: vertical" in m.group(1) and "overflow: hidden" in m.group(1)


MEDIR = """() => { const b = [...document.querySelectorAll('button')].find(e => /Incluir/.test(e.textContent) && e.offsetParent);
  const h = document.querySelector('h1.titulo-artigo'); const lh = parseFloat(getComputedStyle(h).lineHeight);
  return { incluir: b ? b.getBoundingClientRect().top : null, linhas: Math.round(h.getBoundingClientRect().height / lh),
           guia_depois: document.querySelector('#form-decisao').compareDocumentPosition(document.querySelector('details.escopo-guia')) & 4 }; }"""


@pytest.mark.parametrize("caminho", ["/literatura/triagem", "/literatura/artigos/1"])
def test_incluir_acima_de_500_px(navegador, caminho):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + caminho, wait_until="networkidle").status == 200
    m = pg.evaluate(MEDIR)
    ctx.close()
    assert m["incluir"] is not None and m["incluir"] <= 500 and m["linhas"] <= 3 and m["guia_depois"] == 4
