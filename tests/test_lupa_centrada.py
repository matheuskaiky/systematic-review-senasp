"""Lupa centrada: o ícone de lupa dos campos de busca dos filtros fica com o centro da tinta (não da caixa do glifo) a no máximo
1 px do centro vertical do campo, nos dois temas, no computador e no celular (onde o campo é mais alto)."""
import base64

import pytest

from test_painel import demo  # noqa: F401
from test_alvos_minimos import navegador  # noqa: F401

PAGINAS = ("/achados", "/literatura/artigos", "/chamadas", "/literatura/referencias")
CAMPO = ".filtros label:has(input[data-atalho-busca]) input"
# só a lupa fica visível, em magenta; todo o resto fica transparente
REALCE = """*, *::placeholder, *::before, *::after { color: transparent !important; text-shadow: none !important;
  caret-color: transparent !important; }
.filtros label:has(input[data-atalho-busca])::after { color: #ff00ff !important; }"""
# linhas (em px de tela) que têm pixel magenta numa imagem PNG em base64
LINHAS = """async b64 => { const img = new Image(); img.src = 'data:image/png;base64,' + b64; await img.decode();
  const c = document.createElement('canvas'); c.width = img.width; c.height = img.height; const x = c.getContext('2d');
  x.drawImage(img, 0, 0); const d = x.getImageData(0, 0, c.width, c.height).data; const ys = [];
  for (let y = 0; y < c.height; y++) for (let i = 0; i < c.width; i++) { const k = (y * c.width + i) * 4;
    if (d[k] > 200 && d[k + 1] < 80 && d[k + 2] > 200) { ys.push(y); break; } }
  return ys; }"""
ESCALA = 2


def _desvios(navegador, tema, toque):  # noqa: F811
    chromium, base, cookies = navegador
    opcoes = ({"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True} if toque
              else {"viewport": {"width": 1440, "height": 900}})
    ctx = chromium.new_context(color_scheme=tema, device_scale_factor=ESCALA, bypass_csp=True, **opcoes)
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    saida = {}
    for caminho in PAGINAS:
        pg.goto(base + caminho, wait_until="networkidle")
        assert pg.evaluate("document.documentElement.classList.contains('icones-ok')"), caminho
        pg.add_style_tag(content=REALCE)
        campo = pg.locator(CAMPO).first
        campo.scroll_into_view_if_needed()
        caixa = campo.bounding_box()
        png = pg.screenshot(clip=caixa)
        ys = pg.evaluate(LINHAS, base64.b64encode(png).decode())
        assert ys, (caminho, "lupa não encontrada dentro do campo")
        centro_tinta = (ys[0] + ys[-1] + 1) / 2 / ESCALA
        saida[caminho] = round(centro_tinta - caixa["height"] / 2, 2)
    ctx.close()
    return saida


@pytest.mark.parametrize("toque", [False, True], ids=["computador", "celular"])
@pytest.mark.parametrize("tema", ["light", "dark"])
def test_lupa_no_centro_do_campo(navegador, tema, toque):  # noqa: F811
    desvios = _desvios(navegador, tema, toque)
    assert all(abs(d) <= 1 for d in desvios.values()), desvios
