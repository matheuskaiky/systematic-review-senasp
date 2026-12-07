"""Rótulos das barras do banco vies e da página resumida da leitura: o rótulo mais longo que o gráfico mostra (cortado em
`MAX_ROTULO` caracteres) cabe inteiro à esquerda da barra, sem sair do desenho."""
import sqlite3

import pytest

from painel import analises_blocos_vies as bv
from painel import graficos
from painel import graficos_analises
from painel import rotulos
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

LONGOS = [
    "Análise preditiva / policiamento preditivo e manchas criminais",
    "Policiamento orientado por dados e gestão de ocorrências públicas",
    "Monitoramento de redes sociais e de mensagens em grupos abertos",
    "Avaliação de risco de reincidência em audiências de custódia",
]


def test_margem_do_vies():
    assert bv.MARGEM_ROTULOS == 325 and bv.MAX_ROTULO == 44


def _run(copia):
    return sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE 'classificar%' "
                                          "AND status = 'concluida' LIMIT 1").fetchone()[0]


def _medir(cli, caminho, largura, extra=""):
    """Abre `caminho` no navegador com as folhas e fontes do painel; `extra` entra no fim do conteúdo da página."""
    from playwright.sync_api import sync_playwright

    def rota(route):
        url = route.request.url.replace("http://testserver", "")
        r = cli.get(url)
        corpo = r.content
        if url == caminho and extra:
            corpo = r.text.replace("</main>", extra + "</main>", 1).encode()
        route.fulfill(status=r.status_code, body=corpo, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("**/*", rota)
            pg.goto(f"http://testserver{caminho}")
            pg.evaluate("document.fonts.ready")
            return pg.evaluate("[...document.querySelectorAll('svg.grafico text.gr-rotulo')].map(t => [t.textContent, t.getBBox().x])")
        finally:
            b.close()


@pytest.mark.parametrize("largura", [1366, 390])
def test_rotulos_longos_cabem(demo, tmp_path, largura):  # noqa: F811
    """Os rótulos das tecnologias e frases de 44 caracteres ou mais, na página do painel (folha de estilo e fontes)."""
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    itens = [(r, 10 + i) for i, r in enumerate(list(rotulos.TECNOLOGIAS.values()) + LONGOS)]
    svg = graficos.barras_horizontais(itens, "t", "d", str, bv.MARGEM_ROTULOS, bv.MAX_ROTULO)
    medidas = _medir(cli, f"/acompanhar/{_run(copia)}", largura, f'<section class="cartao" id="teste">{svg}</section>')
    assert len([m for m in medidas if m[0] in {graficos_analises._cortar(r, bv.MAX_ROTULO) for r, _ in itens}]) >= len(itens)
    for texto, x in medidas:
        assert x >= 0, (texto, x)


@pytest.mark.parametrize("largura", [1366, 390])
def test_pagina_resumida_da_leitura(demo, tmp_path, largura):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    medidas = _medir(cli, f"/acompanhar/{_run(copia)}", largura)
    assert medidas, "sem gráfico de barras"
    for texto, x in medidas:
        assert x >= 0, (texto, x)
