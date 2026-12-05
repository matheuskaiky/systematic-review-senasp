"""Barra lateral da triagem (página do artigo e do achado) larga o bastante para ler: de 400 a 460 px no computador; no celular
continua uma coluna só, da largura da página."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_pagina_execucao_paga_nova import _montar, _entrar, demo  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
TOKEN = "--larg-decisao: clamp(400px, 30vw, 460px);"


@pytest.mark.parametrize("arquivo", ["design/src/painel/01_tokens_estaticos.css", "painel/static/painel.css"])
def test_token_da_largura(arquivo):
    texto = (RAIZ / arquivo).read_text(encoding="utf-8")
    assert TOKEN in texto
    assert len(re.findall(r"--larg-decisao:", texto)) == 1


@pytest.mark.parametrize("largura, esperado", [(1280, 400), (1440, 432), (1700, 460), (390, None)])
def test_no_navegador_largura_da_lateral(demo, tmp_path, largura, esperado):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, _contas, _ids, _copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "text/html")})

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/literatura/artigos/1")
            m = pg.evaluate("""() => ({
              lateral: document.querySelector('.triagem > .decisao').getBoundingClientRect().width,
              leitura: document.querySelector('.triagem > .coluna-leitura').getBoundingClientRect().width,
              rola: document.documentElement.scrollWidth > window.innerWidth,
            })""")
        finally:
            b.close()
    assert m["rola"] is False
    if esperado is None:
        assert abs(m["lateral"] - m["leitura"]) <= 1
    else:
        assert abs(m["lateral"] - esperado) <= 1, m
        assert m["leitura"] >= 480, m
