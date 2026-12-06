"""Legenda flutuante (UX-44): o código (por exemplo, o conjunto A) ganha um balão com o significado ao passar o mouse, focar
ou tocar. Primeira parte: o componente e os conjuntos da tela Referências e da página de cada referência da web."""
import re
from pathlib import Path

import jinja2
import pytest

from painel import dicas
from test_triagem_vies_painel import _cli, _ids, _linha, _triar, banco  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
CONJ = {"LA1": "A", "LA2": "A", "LB1": "B", "LC1": "C"}
CONS = {"LA1": "consulta um", "LA2": "consulta dois", "LB1": "consulta b", "LC1": ""}


# ---------------------------------------------------------------- o domínio da legenda
@pytest.mark.parametrize("valor, esperado", [
    ("A", ["A"]), ("A, C", ["A", "C"]), (" A ,  C ", ["A", "C"]), ("A, , C", ["A", "C"]), ("", []), ("  ", []),
    (None, []), (["A", " B "], ["A", "B"]), (("C",), ["C"]), (5, []), ({"A": 1}, []),
])
def test_codigos(valor, esperado):
    assert dicas.codigos(valor) == esperado


@pytest.mark.parametrize("codigo, esperado", [
    ("A", ["LA1 · consulta um", "LA2 · consulta dois"]),
    ("B", ["LB1 · consulta b"]),
    ("C", ["LC1"]),
    ("Z", []), ("", []), (None, []),
])
def test_linhas_conjunto(codigo, esperado):
    assert dicas.linhas_conjunto(codigo, CONJ, CONS) == esperado


# ---------------------------------------------------------------- o macro
def _render(chamada, **v):
    amb = jinja2.Environment(loader=jinja2.FileSystemLoader(str(RAIZ / "painel" / "templates")), autoescape=True)
    amb.globals.update(dicas=dicas)
    return amb.from_string('{% import "_dica.html" as dc with context %}' + chamada).render(**v)


def test_macro_com_titulo_e_linhas():
    assert _render('{{ dc.dica("A", ["l1", "<l2>"], "Conjunto A") }}') == (
        '<span class="dica" tabindex="0"><span class="dica-rotulo">A</span><span class="dica-balao" role="tooltip">'
        '<strong class="dica-titulo">Conjunto A</strong><span class="dica-linha">l1</span><span class="dica-linha">&lt;l2&gt;</span>'
        '</span></span>')


def test_macro_sem_linhas_e_so_o_rotulo():
    assert _render('{{ dc.dica("Z", [], "Conjunto Z") }}') == "Z"


def test_macro_dos_conjuntos():
    ctx = type("C", (), {"conjunto_da_consulta": CONJ, "consultas_literatura": CONS})()
    t = _render('{{ dc.conjuntos("A, Z") }}', ctx=ctx)
    assert t.startswith('<span class="dica" tabindex="0"><span class="dica-rotulo">A</span>')
    assert '<strong class="dica-titulo">Conjunto A</strong><span class="dica-linha">LA1 · consulta um</span>' in t
    assert t.endswith("</span></span>, Z")


# ---------------------------------------------------------------- estilo e comportamento
@pytest.mark.parametrize("trecho", [
    ".dica { position: relative;", ".dica-balao { position: absolute;", ".dica.dica-abaixo .dica-balao",
    "@media (hover: none) and (max-width: 640px)", ".dica-titulo {", ".dica-linha {", ".dica.dica-fechada:hover .dica-balao",
])
def test_estilo_publicado(trecho):
    assert trecho in (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")


def test_script_publicado():
    js = (RAIZ / "painel" / "static" / "painel.js").read_text(encoding="utf-8")
    for trecho in ('closest(".dica")', '"dica-aberta"', '"dica-abaixo"', '"--dica-dx"', '"Escape"', '"dica-fechada"'):
        assert trecho in js, trecho


# ---------------------------------------------------------------- nas páginas
def test_referencias_mostra_a_legenda_do_conjunto(banco, tmp_path):  # noqa: F811
    ref, _art = _ids(banco)
    _triar(banco, [_linha("referencia", ref)])
    html = _cli(banco, tmp_path).get("/literatura/referencias?colunas=Conjunto&colunas=ID").text
    assert 'class="dica" tabindex="0"' in html and '<strong class="dica-titulo">Conjunto ' in html


def test_referencia_web_mostra_a_legenda_do_conjunto(banco, tmp_path):  # noqa: F811
    ref, _art = _ids(banco)
    html = _cli(banco, tmp_path).get(f"/literatura/referencias/web/{ref}").text
    linhas = re.findall(r"<td>(.*?)</td>", html.split("Consultas que acharam esta referência", 1)[1], re.S)
    assert linhas and linhas[0].startswith('<span class="dica" tabindex="0">')


# ---------------------------------------------------------------- no navegador
def test_no_navegador_mouse_toque_e_esc(banco, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    ref, _art = _ids(banco)
    cli = _cli(banco, tmp_path)

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "text/html")})

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            pg.route("**/*", rota)
            pg.goto(f"http://testserver/literatura/referencias/web/{ref}")
            assert pg.locator(".dica").count() >= 1
            d = pg.locator(".dica").first
            balao = d.locator(".dica-balao")
            assert balao.evaluate("e => getComputedStyle(e).opacity") == "0"
            d.hover(); pg.wait_for_timeout(250)
            assert balao.evaluate("e => getComputedStyle(e).opacity") == "1"
            pg.keyboard.press("Escape"); pg.wait_for_timeout(150)          # Esc dispensa mesmo com o mouse em cima
            assert balao.evaluate("e => getComputedStyle(e).opacity") == "0"
            pg.mouse.move(5, 5); pg.wait_for_timeout(100); d.hover(); pg.wait_for_timeout(250)
            assert balao.evaluate("e => getComputedStyle(e).opacity") == "1"      # sair e voltar abre de novo
            d.focus(); pg.keyboard.press("Escape"); pg.wait_for_timeout(150)
            pg.mouse.move(5, 5); pg.wait_for_timeout(150)
            assert balao.evaluate("e => getComputedStyle(e).opacity") == "0"      # e com o foco do teclado
            r = None
            d.hover(); pg.wait_for_timeout(250)
            r = balao.bounding_box()
            assert r["x"] >= 0 and r["x"] + r["width"] <= 1280
            ctx = b.new_context(viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True, reduced_motion="reduce")
            pm = ctx.new_page(); pm.route("**/*", rota)
            pm.goto(f"http://testserver/literatura/referencias/web/{ref}")
            dm = pm.locator(".dica").first
            dm.tap(); pm.wait_for_timeout(250)
            assert dm.evaluate("e => e.classList.contains('dica-aberta')") is True
            assert dm.locator(".dica-balao").evaluate("e => getComputedStyle(e).position") == "fixed"
            pm.keyboard.press("Escape")
            assert dm.evaluate("e => e.classList.contains('dica-aberta')") is False
            dm.tap(); pm.locator("h1").first.tap()
            assert dm.evaluate("e => e.classList.contains('dica-aberta')") is False
        finally:
            b.close()
