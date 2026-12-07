"""Análises: a caixa "Memória de cálculo" usa a mesma seta de ícone das outras caixas recolhíveis, não o triângulo de texto
(UX-63b)."""
from pathlib import Path

import pytest

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
REGRAS = [
    "html.icones-ok .an-memoria > summary::before { content: %ic(caret-right)%; font-family: var(--fonte-icones); }",
    "html.icones-ok .an-memoria[open] > summary::before { content: %ic(caret-down)%; }",
]


def test_regras_na_fonte():
    fonte = (RAIZ / "design" / "src" / "analises.css").read_text(encoding="utf-8")
    i = fonte.index('.an-memoria[open] > summary::before { content: "\\25BE"; }')
    for regra in REGRAS:
        assert regra in fonte, regra
        assert fonte.index(regra) > i


@pytest.mark.parametrize("secao", ["adocao", "operacao"])
def test_memoria_com_a_seta_de_icone(demo, tmp_path, secao):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, _c, _i, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1366, "height": 900})
            pg.route("**/*", rota)
            pg.goto(f"http://testserver/analises?secao={secao}")
            pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=10000)
            fontes = pg.evaluate("""() => [...document.querySelectorAll('details.an-memoria > summary')].map(s => {
                const a = getComputedStyle(s, '::before'); return [a.fontFamily, a.content]; })""")
        finally:
            b.close()
    assert fontes, "sem caixa de memória"
    for familia, conteudo in fontes:
        assert "Observatorio Icones" in familia and conteudo != '"▸"', (familia, conteudo)
