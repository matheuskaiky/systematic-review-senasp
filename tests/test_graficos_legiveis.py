"""Graficos legiveis: em toda pagina do painel, todo texto de grafico SVG aparece com pelo menos 12 px (o tamanho na tela, ja
contada a escala do viewBox), a 1440 e a 390 px; o grafico que nao cabe rola na horizontal dentro de um conteiner com foco (tabindex,
role="region", aria-label), e a pagina nao rola de lado; no computador (1440) nenhum grafico rola dentro da caixa; todo grafico fica
dentro de uma figure com figcaption, e a legenda repete o <title> do SVG."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

MEDIR = """() => {
  const graficos = [...document.querySelectorAll('main svg')].filter(s => s.querySelector('text') && s.getBoundingClientRect().width > 0);
  const pequenos = [], sem_figura = [], sem_rolador = [], rola_no_computador = [], legenda_errada = [];
  for (const s of graficos) {
    const ctm = s.getScreenCTM(); const esc = ctm ? Math.hypot(ctm.a, ctm.b) : 1;
    for (const t of s.querySelectorAll('text')) {
      if (!t.getClientRects().length || !t.textContent.trim()) continue;
      const px = parseFloat(getComputedStyle(t).fontSize) * esc;
      if (px < 11.95) pequenos.push(Math.round(px * 10) / 10 + ':' + t.textContent.trim().slice(0, 20));
    }
    const f = s.closest('figure');
    if (!f || !f.querySelector(':scope > figcaption') || !f.querySelector(':scope > figcaption').textContent.trim()) sem_figura.push(s.getAttribute('aria-labelledby') || s.className.baseVal);
    let p = s.parentElement, cabe = true;
    while (p && p !== document.body) { if (p.clientWidth && s.getBoundingClientRect().width > p.clientWidth + 1 && getComputedStyle(p).overflowX === 'visible') cabe = false;
      if (['auto', 'scroll'].includes(getComputedStyle(p).overflowX)) break; p = p.parentElement; }
    const rol = s.closest('[tabindex="0"][role="region"][aria-label]');
    if (window.innerWidth >= 1200 && rol && rol.scrollWidth > rol.clientWidth + 1) rola_no_computador.push(s.getAttribute('aria-labelledby') || 'svg');
    const tit = s.querySelector(':scope > title'), cap = f && f.querySelector(':scope > figcaption');
    if (tit && cap && cap.textContent.trim() !== tit.textContent.trim()) legenda_errada.push(cap.textContent.trim() + ' != ' + tit.textContent.trim());
    if (!cabe || (s.getBoundingClientRect().right > window.innerWidth + 1 && !rol)) sem_rolador.push(s.getAttribute('aria-labelledby') || 'svg');
  }
  return { n: graficos.length, pequenos: pequenos.slice(0, 5), n_pequenos: pequenos.length, sem_figura, sem_rolador, rola_no_computador, legenda_errada,
           lateral: document.documentElement.scrollWidth > window.innerWidth }; }"""


@pytest.mark.parametrize("largura, altura", [(1440, 900), (390, 844)])
def test_texto_de_grafico_legivel_em_toda_pagina(navegador, largura, altura):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": altura})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    problemas, medidos = {}, 0
    for caminho in PAGINAS:
        if pg.goto(base + caminho, wait_until="networkidle").status != 200:
            continue
        m = pg.evaluate(MEDIR)
        medidos += m["n"]
        if m["n_pequenos"] or m["sem_figura"] or m["sem_rolador"] or m["lateral"] or m["rola_no_computador"] or m["legenda_errada"]:
            problemas[caminho] = m
    ctx.close()
    assert problemas == {}
    assert medidos >= 3
