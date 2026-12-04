"""Cartões de opção (label.ep-opcao) da página de execução paga: no celular, a caixa de marcar e o botão de opção mantêm o
tamanho quando o texto do rótulo quebra em várias linhas."""
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
PUBLICADA = RAIZ / "painel" / "static" / "painel.css"
LONGO = "Atendimento virtual (BO online, chatbot, WhatsApp) e outros canais de registro de ocorrência pela internet"
CORPO = f"""<main><div class="ep-cartao">
<label class="ep-opcao"><input id="c-curto" type="checkbox"><span>Curto</span></label>
<label class="ep-opcao"><input id="c-longo" type="checkbox"><span class="ep-termo">T07</span><span>{LONGO}</span></label>
<label class="ep-opcao"><input id="c-corpo" type="checkbox"><span class="ep-opcao-corpo"><span>Conjunto C1 (3 consultas)</span>
  <span class="ep-legenda"><span class="ep-legenda-item"><span class="ep-termo">T01</span> {LONGO}</span></span></span></label>
<label class="ep-opcao"><input id="r-curto" type="radio" name="f"><span>Artigos</span></label>
<label class="ep-opcao"><input id="r-longo" type="radio" name="f"><span>{LONGO}</span></label>
</div></main>"""
MEDIR = """ids => Object.fromEntries(ids.map(i => { const r = document.getElementById(i).getBoundingClientRect();
  const l = document.getElementById(i).closest('label').getBoundingClientRect();
  return [i, {w: r.width, h: r.height, rotulo: l.height}]; }))"""


@pytest.fixture(scope="module")
def navegador():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        nav = p.chromium.launch()
        yield nav
        nav.close()


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_caixa_mantem_o_tamanho_quando_o_rotulo_quebra(navegador, tema):
    ctx = navegador.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, color_scheme=tema)
    pg = ctx.new_page()
    pg.set_content(f'<!doctype html><html data-theme="{tema}"><head><style>{PUBLICADA.read_text(encoding="utf-8")}</style>'
                   f'</head><body>{CORPO}</body></html>')
    m = pg.evaluate(MEDIR, ["c-curto", "c-longo", "c-corpo", "r-curto", "r-longo"])
    ctx.close()
    assert m["c-longo"]["rotulo"] > m["c-curto"]["rotulo"] + 15, m          # o rótulo longo quebra mesmo
    for i in ("c-longo", "c-corpo"):
        assert (m[i]["w"], m[i]["h"]) == (m["c-curto"]["w"], m["c-curto"]["h"]), (i, m)
    assert (m["r-longo"]["w"], m["r-longo"]["h"]) == (m["r-curto"]["w"], m["r-curto"]["h"]), m
