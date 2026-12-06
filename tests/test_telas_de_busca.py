"""Telas de busca (UX-50): "Como ler" vira "Como pesquisar", a caixa "Só palavra inteira" fica no meio da altura do campo e o
texto de apoio sob o título vai até a largura das caixas (em todas as páginas)."""
from pathlib import Path

import pytest

from test_triagem_vies_painel import _cli, banco  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
T = RAIZ / "painel" / "templates"
ESTATICO = RAIZ / "painel" / "static"


@pytest.mark.parametrize("arquivo", ["busca_literatura.html", "buscar_texto.html"])
def test_titulo_como_pesquisar(arquivo):
    s = (T / arquivo).read_text(encoding="utf-8")
    assert '<h2 id="h-como">Como pesquisar</h2>' in s and '<h2 id="h-como">Como ler</h2>' not in s


def test_estilos_publicados():
    sol = (ESTATICO / "solucoes.css").read_text(encoding="utf-8")
    assert (".form-busca label.marcar { flex-direction: row; align-items: center; gap: .45rem; min-height: var(--altura-controle);"
            in sol)
    painel = (ESTATICO / "painel.css").read_text(encoding="utf-8")
    assert ".sub { color: var(--texto-suave); font-size: var(--fs-base); line-height: 1.55; margin: 0 0 var(--esp-6); max-width: none; }" in painel
    assert "max-width: 64ch" not in painel


def test_no_navegador_caixa_no_meio_e_apoio_na_largura(banco, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli = _cli(banco, tmp_path)

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/literatura/buscar")
            campo = pg.locator("#q").bounding_box()
            caixa = pg.locator("#inteira").bounding_box()
            assert abs((campo["y"] + campo["height"] / 2) - (caixa["y"] + caixa["height"] / 2)) <= 1.5
            sub = pg.locator("main p.sub").first.bounding_box()
            form = pg.locator("form.form-busca").bounding_box()
            assert sub["width"] >= form["width"] * 0.95
        finally:
            b.close()
