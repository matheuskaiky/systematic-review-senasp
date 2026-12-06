"""Casca das telas estreitas (ate 900 px): uma barra so com o nome (reticencias se for longo) e o tema; a conta numa fileira que rola logo
abaixo; o menu vira uma fileira de pilulas que rola na horizontal, com o grupo da pagina atual primeiro e os outros grupos como pilulas que
abrem; a marca some. A 390 x 844 a casca inteira fica em ate 160 px, nenhuma pagina rola de lado e a pilula da pagina atual aparece ao
carregar."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent


def css():
    return (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")


def blocos_estreitos():
    """Corpos dos blocos @media (max-width: 900px) do painel.css, na ordem do arquivo."""
    c = css()
    saida = []
    for m in re.finditer(r"@media \(max-width: 900px\) \{", c):
        i, prof = m.end(), 1
        while prof:
            prof += {"{": 1, "}": -1}.get(c[i], 0)
            i += 1
        saida.append(c[m.end():i - 1])
    return saida


def regra(texto, seletor):
    m = re.search(r"(?:^|\n|\})\s*" + re.escape(seletor) + r" \{([^}]*)\}", texto)
    assert m, seletor
    return " ".join(m.group(1).split())


# ---------------- CSS ----------------
def test_menu_estreito_em_fileira_que_rola():
    b = next(x for x in blocos_estreitos() if ".layout {" in x)
    menu = regra(b, ".menu")
    for decl in ("flex-direction: row", "overflow-x: auto", "scrollbar-width: none"):
        assert decl in menu, decl
    assert regra(b, ".menu .marca") == "display: none;"
    assert regra(b, ".menu-grupo[open]") == "order: -1;"
    assert regra(b, ".menu-grupo[open] > summary") == "display: none;"
    assert "flex-wrap: nowrap" in regra(b, ".menu-lista")
    pilula = regra(b, ".menu-lista a")
    for decl in ("flex: none", "min-height: 2.25rem", "white-space: nowrap", "border-radius: var(--raio-pilula)"):
        assert decl in pilula, decl
    grupo = regra(b, ".menu-grupo > summary")
    for decl in ("min-height: 2.25rem", "white-space: nowrap", "border-radius: var(--raio-pilula)"):
        assert decl in grupo, decl


def test_barra_estreita_depois_das_regras_da_conta():
    c = css()
    ultimo = next(x for x in blocos_estreitos() if ".banner .conta {" in x)     # o bloco proprio da barra, depois das regras da conta
    assert regra(ultimo, ".banner > .marca") == "flex: 1 1 0;"
    conta = regra(ultimo, ".banner .conta")
    for decl in ("order: 3", "flex: 1 0 100%", "flex-wrap: nowrap", "overflow-x: auto"):
        assert decl in conta, decl
    assert regra(ultimo, ".banner .conta > *") == "flex: none;"
    assert c.index(ultimo) > c.index(".banner .conta { margin-left: auto;")


def test_script_mostra_a_pilula_atual():
    js = (RAIZ / "painel" / "static" / "painel.js").read_text(encoding="utf-8")
    assert 'window.matchMedia("(max-width: 900px)")' in js and "document.fonts.ready" in js


# ---------------- navegador ----------------
MEDIR = """() => {
  const b = document.querySelector('header.banner'); const m = document.querySelector('nav.menu');
  const fim = (m || b).getBoundingClientRect().bottom;
  const at = m ? m.querySelector('a[aria-current="page"]') : null; const r = at ? at.getBoundingClientRect() : null;
  return { casca: Math.round(fim), rolagem: document.documentElement.scrollWidth > window.innerWidth,
           atual: r ? (r.left >= 0 && r.right <= window.innerWidth) : null,
           h1: (document.querySelector('main h1') || {getBoundingClientRect: () => ({top: null})}).getBoundingClientRect().top };
}"""


@pytest.fixture(scope="module", params=["aberto", "recolhido"])
def celular(navegador, request):  # noqa: F811
    """O menu recolhido no computador grava o cookie `menu`; no celular a casca e a mesma nos dois estados."""
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    ctx.add_cookies(cookies + ([{**cookies[0], "name": "menu", "value": "recolhido"}] if request.param == "recolhido" else []))
    pg = ctx.new_page()
    saida = {}
    for caminho in PAGINAS:
        assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
        pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=5000)
        saida[caminho] = pg.evaluate(MEDIR)
    demo_inteira = pg.evaluate("""() => { const s = document.querySelector('.banner .marca');
      return s.scrollWidth <= s.clientWidth; }""")                         # a marca cabe inteira no celular
    ctx.close()
    return saida, demo_inteira


def test_casca_em_ate_160_px(celular):
    assert {k: m["casca"] for k, m in celular[0].items() if m["casca"] > 160} == {}


def test_titulo_comeca_ate_220_px(celular):
    assert all(celular[0][p]["h1"] <= 220 for p in ("/", "/achados", "/estados", "/chamadas"))


def test_nenhuma_pagina_rola_de_lado_no_celular(celular):
    assert [k for k, m in celular[0].items() if m["rolagem"]] == []


def test_pilula_atual_visivel_ao_carregar(celular):
    assert [k for k, m in celular[0].items() if m["atual"] is False] == []


def test_rotulo_da_demonstracao_inteiro_no_celular(celular):
    assert celular[1] is True
