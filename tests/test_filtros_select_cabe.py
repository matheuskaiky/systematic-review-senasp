"""Barras de filtro: o select fechado mostra a opcao escolhida inteira. Em toda pagina do painel com uma barra .filtros, a 1440 px,
com os blocos recolhidos da barra abertos, para cada select escolhe-se a opcao de texto mais largo e o texto cabe na caixa (descontados o preenchimento e a seta)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

SETA = 18   # px reservados para a seta nativa do select

MEDIR = """(seta) => {
  document.querySelectorAll('form.filtros details').forEach(d => { d.open = true; });
  const cv = document.createElement('canvas').getContext('2d'), saida = [];
  for (const s of document.querySelectorAll('form.filtros select')) {
    if (!s.offsetParent) continue;
    const st = getComputedStyle(s); cv.font = st.font;
    let maior = null, w = -1;
    for (const o of s.options) { const m = cv.measureText(o.text).width; if (m > w) { w = m; maior = o; } }
    s.value = maior.value;
    const util = s.clientWidth - parseFloat(st.paddingLeft) - parseFloat(st.paddingRight) - seta;
    saida.push({ nome: s.name, texto: maior.text, texto_px: Math.ceil(w), util: Math.floor(util) });
  }
  return saida; }"""


def test_opcao_mais_longa_cabe_no_select_fechado(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    cortados, medidos = [], 0
    for caminho in PAGINAS:
        if pg.goto(base + caminho, wait_until="networkidle").status != 200:
            continue
        for m in pg.evaluate(MEDIR, SETA):
            medidos += 1
            if m["texto_px"] > m["util"]:
                cortados.append((caminho, m["nome"], m["texto"], m["texto_px"], m["util"]))
    ctx.close()
    assert medidos >= 10
    assert cortados == []
