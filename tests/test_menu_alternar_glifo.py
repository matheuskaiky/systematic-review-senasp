"""Botão de recolher a barra lateral: com a fonte de ícones carregada, mostra o glifo da barra lateral (sidebar-simple), como o
botão de tema mostra o sol e a lua; o desenho em CSS continua como reserva quando a fonte não carrega."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_pagina_execucao_paga_nova import _montar, _entrar, demo  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
FONTE = [
    'html.icones-ok .menu-alternar-icone { width: auto; height: auto; border: 0; border-radius: 0; transform: none; }',
    'html.icones-ok .menu-alternar-icone::before { content: %ic(sidebar-simple)%; position: static; width: auto; background: none; '
    'font-family: var(--fonte-icones); font-size: 1.15rem; line-height: 1; }',
    'html.icones-ok .menu-alternar-icone::after { display: none; }',
]
RECOLHIDO = 'html[data-menu="recolhido"] .menu-alternar-icone { transform: rotate(180deg); }'


def _plano(arquivo):
    return " ".join((RAIZ / arquivo).read_text(encoding="utf-8").split())


def test_regras_na_fonte_depois_da_regra_do_menu_recolhido():
    texto = _plano("design/src/painel/20_layout.css")
    posicoes = [texto.find(r) for r in [RECOLHIDO] + FONTE]
    assert -1 not in posicoes, posicoes
    assert posicoes == sorted(posicoes)


def test_regras_geradas_com_o_glifo_da_fonte():
    cod = json.loads((RAIZ / "design/build/icones.json").read_text(encoding="utf-8"))["sidebar-simple"]["r"]
    texto = _plano("painel/static/painel.css")
    for r in FONTE:
        g = '"\\' + cod + '"'
        assert r.replace("content: %ic(sidebar-simple)%", f'content: {g}; content: {g} / ""') in texto


MEDIR = """() => {
  const e = document.querySelector('.menu-alternar-icone');
  const s = getComputedStyle(e), a = getComputedStyle(e, '::before'), d = getComputedStyle(e, '::after');
  return {borda: s.borderTopWidth, transforma: s.transform, conteudo: a.content, fonte: a.fontFamily, depois: d.display,
          rotulo: document.querySelector('.menu-alternar').getAttribute('aria-label')};
}"""


@pytest.mark.parametrize("icones, recolhido", [(True, False), (True, True), (False, False), (False, True)])
def test_no_navegador(demo, tmp_path, icones, recolhido):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cod = json.loads((RAIZ / "design/build/icones.json").read_text(encoding="utf-8"))["sidebar-simple"]["r"]
    cli, _contas, _ids, _copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    if recolhido:
        cli.cookies.set("menu", "recolhido")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "text/html")})

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 600}, reduced_motion="reduce")
            pg.route("**/*", rota)
            pg.goto("http://testserver/")
            pg.evaluate("(ok) => document.documentElement.classList.toggle('icones-ok', ok)", icones)
            pg.wait_for_timeout(600)
            m = pg.evaluate(MEDIR)
        finally:
            b.close()
    assert m["rotulo"] == ("Expandir a barra lateral" if recolhido else "Recolher a barra lateral")
    if icones:
        assert m["borda"] == "0px" and m["transforma"] == "none" and m["depois"] == "none"
        assert m["conteudo"] == '"' + chr(int(cod, 16)) + '" / ""'
    else:
        assert m["borda"] != "0px" and m["conteudo"] == '""' and m["depois"] != "none"
        assert (m["transforma"] != "none") is recolhido
