"""Icones sem ladrilho: nenhum titulo (h1 a h4) nem indicador (.kpi) tem icone, e nenhum icone da fonte do painel tem fundo
proprio (cor, gradiente, borda ou sombra), no menu, na marca ou na pagina. O icone fica no menu, nas acoes e nos estados."""
import re
from pathlib import Path

import pytest

from test_painel import demo  # noqa: F401
from test_alvos_minimos import navegador, PAGINAS, ENTRADA  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"
STATIC = RAIZ / "painel" / "static"

# abertura de titulo ou de indicador num template (o atributo pode vir antes ou depois da classe)
ABERTURA = re.compile(r'<(?:h[1-4]\b|div\b(?=[^>]*class="kpi[ "])|span\b(?=[^>]*class="kpi[ "]))[^>]*>')

MEDIR = """() => {
  const fonte = 'Observatorio Icones';
  const vis = e => e.offsetParent !== null || getComputedStyle(e).position === 'fixed';
  const conteudo = c => c.content && c.content !== 'none' && c.content !== 'normal' && c.display !== 'none' && c.visibility !== 'hidden';
  const icone = (e, p) => { const c = getComputedStyle(e, p); return conteudo(c) && c.fontFamily.includes(fonte); };
  const fundo = c => c.backgroundColor !== 'rgba(0, 0, 0, 0)' || c.backgroundImage !== 'none' || c.boxShadow !== 'none' ||
    ['Top', 'Right', 'Bottom', 'Left'].some(l => c['border' + l + 'Style'] !== 'none' && parseFloat(c['border' + l + 'Width']) > 0);
  const nome = e => e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\\s+/).join('.') : '');
  const titulos = [...document.querySelectorAll('h1, h2, h3, h4, .kpi')].filter(vis)
    .filter(e => icone(e, '::before') || icone(e, '::after')).map(e => nome(e) + ' "' + e.textContent.trim().slice(0, 30) + '"');
  const ladrilhos = [];
  for (const e of document.querySelectorAll('body *')) {
    if (!vis(e)) continue;
    for (const p of ['::before', '::after']) {
      if (icone(e, p) && fundo(getComputedStyle(e, p))) ladrilhos.push(nome(e) + p);
    }
    // o elemento que so hospeda o icone (sem texto visivel: vazio ou com o glifo de reserva em tamanho 0) tambem nao e ladrilho;
    // controles (link, botao, campo) tem a sua moldura
    const hospeda = (icone(e, '::before') || icone(e, '::after')) && (!e.textContent.trim() || getComputedStyle(e).fontSize === '0px') &&
      !e.matches('a, button, summary, label, input, select, textarea, [role=button]');
    if (hospeda && fundo(getComputedStyle(e))) ladrilhos.push(nome(e));
  }
  return { titulos, ladrilhos, icones_ok: document.documentElement.classList.contains('icones-ok') };
}"""


# ---------------- templates ----------------
def test_abertura_reconhece_titulos_e_indicadores():
    texto = ('<h2 data-ic="x">a</h2><h3 id="t" data-ic="{{ ic[0] }}" data-tom="{{ ic[1] }}">b</h3><div class="kpi" data-ic="y">'
             '<div class="kpi-valor" data-ic="z"><p data-ic="w"><header>')
    assert ABERTURA.findall(texto) == ['<h2 data-ic="x">', '<h3 id="t" data-ic="{{ ic[0] }}" data-tom="{{ ic[1] }}">',
                                       '<div class="kpi" data-ic="y">']


def test_titulos_e_indicadores_sem_icone_nos_templates():
    erros = [(f.name, a) for f in sorted(TEMPLATES.glob("*.html")) for a in ABERTURA.findall(f.read_text(encoding="utf-8"))
             if "data-ic" in a or "data-tom" in a]
    assert erros == []


def test_visao_geral_sem_mapa_de_icones_dos_blocos():
    geral = (TEMPLATES / "geral.html").read_text(encoding="utf-8")
    assert "{% set icones" not in geral and "icones[b.id]" not in geral
    assert '<h3 id="t-vg-bloco-{{ b.id }}">{{ b.titulo }}</h3>' in geral


def test_sem_icone_de_pagina_no_titulo():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    assert "--pg-ic" not in css and "main > h1::before" not in css


# ---------------- navegador ----------------
@pytest.fixture(scope="module")
def medidas(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    saida = {}
    for tema in ("light", "dark"):
        for com_sessao, caminhos in ((True, PAGINAS), (False, (ENTRADA,))):
            ctx = chromium.new_context(viewport={"width": 1440, "height": 900}, color_scheme=tema)
            if com_sessao:
                ctx.add_cookies(cookies)
            pg = ctx.new_page()
            for caminho in caminhos:
                assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
                pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=5000)
                saida[(tema, caminho)] = pg.evaluate(MEDIR)
            ctx.close()
    return saida


def test_a_fonte_de_icones_carregou(medidas):
    assert all(m["icones_ok"] for m in medidas.values())


def test_nenhum_titulo_nem_indicador_com_icone(medidas):
    assert {k: m["titulos"] for k, m in medidas.items() if m["titulos"]} == {}


def test_nenhum_icone_com_fundo_proprio(medidas):
    assert {k: sorted(set(m["ladrilhos"])) for k, m in medidas.items() if m["ladrilhos"]} == {}
