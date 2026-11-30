"""Cabecalho fixo das tabelas: a partir de 1100 px, a tabela que cabe na coluna (o painel.js marca o conteiner com data-cabe) perde a
rolagem propria e o cabecalho fica preso no topo da janela, logo abaixo da barra (44 px); a tabela que nao cabe continua rolando de lado
dentro do conteiner. A marca e refeita quando a janela muda de tamanho. Nenhuma pagina rola de lado."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent


def test_regra_do_cabecalho_fixo():
    css = " ".join((RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8").split())
    m = re.search(r"@media \(min-width: 1100px\) \{ \.tabela-rolavel\[data-cabe\] \{ overflow: visible; \} "
                  r"\.tabela-rolavel\[data-cabe\] > table > thead th \{ position: sticky; top: 2\.75rem; z-index: 1; \} \}", css)
    assert m


def test_script_marca_e_remede():
    js = (RAIZ / "painel" / "static" / "painel.js").read_text(encoding="utf-8")
    assert 'setAttribute("data-cabe", "")' in js and 'removeAttribute("data-cabe")' in js
    assert 'addEventListener("resize"' in js and "requestAnimationFrame" in js


ROLAR = """async (seletor) => {
  const c = document.querySelector(seletor); const th = c.querySelector('thead th');
  const topo = c.getBoundingClientRect().top + window.scrollY;
  window.scrollTo(0, topo + 300);
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  return { cabe: c.hasAttribute('data-cabe'), th_topo: Math.round(th.getBoundingClientRect().top),
           overflow: getComputedStyle(c).overflowX, posicao: getComputedStyle(th).position };
}"""


def _abrir(navegador, largura, caminho):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + caminho, wait_until="networkidle").status == 200
    return ctx, pg


def test_tabela_que_cabe_prende_o_cabecalho_abaixo_da_barra(navegador):  # noqa: F811
    ctx, pg = _abrir(navegador, 1440, "/chamadas")
    m = pg.evaluate(ROLAR, ".tabela-rolavel")
    ctx.close()
    assert m == {"cabe": True, "th_topo": 44, "overflow": "visible", "posicao": "sticky"}


def test_tabela_larga_continua_rolando_no_conteiner(navegador):  # noqa: F811
    ctx, pg = _abrir(navegador, 1440, "/achados")
    m = pg.evaluate("() => { const c = document.querySelector('.tabela-rolavel'); const th = c.querySelector('thead th');"
                    " return [c.hasAttribute('data-cabe'), getComputedStyle(c).overflowX, getComputedStyle(th).position]; }")
    ctx.close()
    assert m == [False, "auto", "static"]


def test_abaixo_de_1100_o_cabecalho_nao_fica_preso(navegador):  # noqa: F811
    ctx, pg = _abrir(navegador, 1000, "/solucoes")
    m = pg.evaluate("() => { const c = document.querySelector('.tabela-rolavel'); return getComputedStyle(c.querySelector('thead th')).position; }")
    ctx.close()
    assert m == "static"


def test_a_marca_e_refeita_ao_mudar_a_janela(navegador):  # noqa: F811
    ctx, pg = _abrir(navegador, 1440, "/chamadas")
    antes = pg.evaluate("() => document.querySelector('.tabela-rolavel').hasAttribute('data-cabe')")
    pg.set_viewport_size({"width": 1000, "height": 900})
    pg.wait_for_timeout(300)
    depois = pg.evaluate("() => document.querySelector('.tabela-rolavel').hasAttribute('data-cabe')")
    ctx.close()
    assert (antes, depois) == (True, False)


@pytest.mark.parametrize("largura", [1440, 1100])
def test_nenhuma_pagina_rola_de_lado(navegador, largura):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    ruins = []
    for caminho in PAGINAS:
        assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
        if pg.evaluate("() => document.documentElement.scrollWidth > window.innerWidth"):
            ruins.append(caminho)
    ctx.close()
    assert ruins == []
