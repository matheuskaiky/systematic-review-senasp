"""Caixas recolhíveis (UX-64): a seta é a mesma aberta e fechada e gira 90° com transição; a caixa abre e fecha com a altura
e a opacidade animadas (também ao fechar); com movimento reduzido tudo é imediato; as setas que são ícones de assunto (mira,
boia, ícone do menu) não giram. A gaveta dos números exatos das Análises passa a chamar "De onde vêm estes números"."""
import re
from pathlib import Path

import pytest

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
T = RAIZ / "painel" / "templates"
NOVO = "De onde vêm estes números"
GIRO = "matrix(0, 1, -1, 0, 0, 0)"

# (página, seletor da caixa, a seta gira?)
CAIXAS = [
    ("/", "details.vg-definicoes", True),
    ("/analises?secao=adocao", "details.an-memoria", True),
    ("/analises?secao=adocao", "details.como-ler-pagina", True),
    ("/literatura/prisma", "details.como-ler-prisma", True),
    ("/literatura/artigos/1", "details.opcional", True),
]

MEDIR = """d => { const a = getComputedStyle(d.querySelector(':scope > summary'), '::before');
  return {transform: a.transform, content: a.content, trans: a.transitionProperty, dur: a.transitionDuration,
          altura: d.getBoundingClientRect().height,
          conteudo: getComputedStyle(d, '::details-content').transitionProperty}; }"""

FECHAR_E_MEDIR = """d => new Promise(fim => { const hs = []; d.querySelector(':scope > summary').click(); const t0 = performance.now();
  (function quadro() { hs.push(d.getBoundingClientRect().height);
    if (performance.now() - t0 < 700) requestAnimationFrame(quadro); else fim(hs); })(); })"""


@pytest.fixture
def navegador(demo, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, _c, _i, _copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            def abrir(caminho, reduzido=False):
                pg = b.new_page(viewport={"width": 1366, "height": 900}, reduced_motion="reduce" if reduzido else "no-preference")
                pg.route("**/*", rota)
                pg.goto("http://testserver" + caminho)
                pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=10000)
                return pg
            yield abrir
        finally:
            b.close()


def _fechada(pg, sel):
    """A primeira caixa fechada, por posição fixa (um seletor com :not([open]) mudaria de alvo depois do clique)."""
    i = pg.evaluate(f"() => [...document.querySelectorAll({sel!r})].findIndex(d => !d.open)")
    assert i >= 0, sel
    d = pg.locator(sel).nth(i)
    d.scroll_into_view_if_needed()
    return d


@pytest.mark.parametrize("caminho, sel, gira", CAIXAS)
def test_seta_e_abertura_suaves(navegador, caminho, sel, gira):
    pg = navegador(caminho)
    d = _fechada(pg, sel)
    antes = d.evaluate(MEDIR)
    assert "block-size" in antes["conteudo"] and "opacity" in antes["conteudo"], antes
    d.locator(":scope > summary").click()
    pg.wait_for_timeout(500)
    aberta = d.evaluate(MEDIR)
    assert aberta["content"] == antes["content"], (antes, aberta)               # mesmo glifo aberto e fechado
    assert antes["transform"] == "none" and aberta["transform"] == GIRO, (antes, aberta)
    assert "transform" in antes["trans"] and antes["dur"] != "0s", antes
    # fechar também anima: medida quadro a quadro depois do clique, alguma altura fica entre a aberta e a fechada
    alturas = d.evaluate(FECHAR_E_MEDIR)
    fim = alturas[-1]
    assert any(fim + 1 < h < aberta["altura"] - 1 for h in alturas), (fim, alturas[:8], aberta["altura"])
    assert abs(fim - antes["altura"]) <= 1


@pytest.mark.parametrize("caminho, sel, gira", [c for c in CAIXAS if c[2]][:3])
def test_movimento_reduzido_e_imediato(navegador, caminho, sel, gira):
    pg = navegador(caminho, reduzido=True)
    d = _fechada(pg, sel)
    antes = d.evaluate(MEDIR)
    d.locator(":scope > summary").click()
    pg.wait_for_timeout(30)
    aberta = d.evaluate(MEDIR)
    assert aberta["transform"] == GIRO and aberta["dur"] == "0s", aberta
    assert d.evaluate("d => getComputedStyle(d, '::details-content').transitionDuration") in ("0s", "0s, 0s, 0s"), sel
    d.locator(":scope > summary").click()
    pg.wait_for_timeout(30)
    assert abs(d.evaluate(MEDIR)["altura"] - antes["altura"]) <= 1


def test_icone_de_assunto_nao_gira(navegador):
    """A mira da caixa de escopo da triagem é um ícone de assunto: fica parada aberta e fechada."""
    pg = navegador("/literatura/artigos/1")
    d = pg.locator("details.escopo-guia").first
    assert d.count() == 1
    for _ in range(2):
        assert d.evaluate("d => getComputedStyle(d.querySelector(':scope > summary'), '::before').transform") == "none"
        d.evaluate("d => { d.open = !d.open; }")
        pg.wait_for_timeout(400)


def test_icone_do_menu_nao_gira_e_a_seta_do_menu_gira_suave(navegador):
    pg = navegador("/")
    g = pg.locator("details.menu-grupo").first
    antes = g.evaluate("""d => [getComputedStyle(d.querySelector('summary'), '::before').transform,
                                getComputedStyle(d.querySelector('summary'), '::after').transitionProperty]""")
    assert antes[1] != "none" and "transform" in antes[1], antes
    g.evaluate("d => { d.open = !d.open; }")
    pg.wait_for_timeout(400)
    depois = g.evaluate("d => getComputedStyle(d.querySelector('summary'), '::before').transform")
    assert antes[0] == "none" and depois == "none"


# ---------------------------------------------------------------- o nome novo da gaveta
def test_nome_novo_da_gaveta_dos_numeros():
    blocos = (T / "_blocos_analise.html").read_text(encoding="utf-8")
    assert f"<summary>{NOVO}</summary>" in blocos
    achados = [str(a.relative_to(RAIZ)) for pasta in ("painel", "dominio", "aplicacao")
               for a in (RAIZ / pasta).rglob("*") if a.suffix in (".py", ".html")
               and "Memória de cálculo" in a.read_text(encoding="utf-8")]
    assert achados == []


def test_nome_novo_na_pagina(demo, tmp_path):  # noqa: F811
    cli, _c, _i, _copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    h = cli.get("/analises?secao=adocao").text
    assert h.count(f'<details class="an-memoria">\n    <summary>{NOVO}</summary>') >= 1
    assert "Memória de cálculo" not in h
    assert f"a gaveta <em>{NOVO}</em> traz os números exatos" in cli.get("/analises").text
