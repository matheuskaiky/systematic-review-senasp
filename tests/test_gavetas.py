"""Gavetas da página (UX-45 e UX-55): "Definições e origem dos números" com o texto em partes (a definição, a origem e o
universo), seta de ícone e abertura suave; "Como ler esta página" passa a "Entenda esta página", com o mesmo jeito."""
import re
from pathlib import Path

import pytest

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
T = RAIZ / "painel" / "templates"
CSS = (RAIZ / "painel" / "static" / "painel.css")
COM_GAVETA = ["analises.html", "buscar_texto.html", "classificadores.html", "referencias.html", "solucoes.html", "triagem_escopo.html"]


# ---------------------------------------------------------------- textos
@pytest.mark.parametrize("arquivo", COM_GAVETA)
def test_nome_novo_da_gaveta(arquivo):
    s = (T / arquivo).read_text(encoding="utf-8")
    assert '<details class="como-ler-pagina"><summary>Entenda esta página</summary>' in s
    assert '<details class="como-ler-pagina"><summary>Como ler esta página</summary>' not in s


def test_nenhuma_gaveta_com_o_nome_antigo():
    achados = [a.name for a in T.glob("*.html") if "<summary>Como ler esta página</summary>" in a.read_text(encoding="utf-8")]
    assert achados == []


def test_definicoes_em_partes(demo, tmp_path):  # noqa: F811
    cli, _c, _i, _copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    h = cli.get("/").text
    blocos = re.findall(r'<details class="vg-definicoes"><summary>Definições e origem dos números</summary><dl>(.*?)</dl></details>',
                        h, re.S)
    assert blocos
    for b in blocos:
        pares = re.findall(r"<dt>([^<]+)</dt>\s*<dd>(.*?)</dd>", b, re.S)
        assert pares
        for _dt, dd in pares:
            assert re.fullmatch(r'<p class="vg-def-texto">[^<]+</p><p class="vg-def-meta"><span class="vg-def-origem">'
                                r'<strong>[^<]+</strong>: [^<]+</span><span class="vg-def-universo"><strong>Universo</strong>: '
                                r'[^<]+</span></p>', dd.strip()), dd[:120]


# ---------------------------------------------------------------- estilo publicado
@pytest.mark.parametrize("trecho", [
    "details.vg-definicoes[open] > dl, details.como-ler-pagina[open] > p { animation: gaveta-abre var(--dur-media) var(--ease); }",
    "@keyframes gaveta-abre { from { opacity: 0; transform: translateY(-.25rem); } to { opacity: 1; transform: none; } }",
    ".vg-def-texto { margin: 0 0 var(--esp-1); }",
    ".vg-def-meta { display: flex; flex-wrap: wrap; gap: var(--esp-1) var(--esp-4); margin: 0; font-size: var(--fs-sm); "
    "color: var(--texto-suave); }",
    "details.vg-definicoes > dl > dt { margin-top: var(--esp-3); font-weight: 600; }",
    "details.vg-definicoes > dl > dt:first-child { margin-top: 0; }",
    "details.como-ler-pagina > summary { display: inline-flex; align-items: center; gap: .4rem;",
])
def test_estilo_publicado(trecho):
    assert trecho in CSS.read_text(encoding="utf-8"), trecho


def test_seta_aberta_e_fechada():
    css = CSS.read_text(encoding="utf-8")
    fechada = re.search(r"html\.icones-ok details\.vg-definicoes > summary::before, html\.icones-ok details\.como-ler-pagina > "
                        r"summary::before \{ content: (\"[^\"]+\");[^}]*font-family: var\(--fonte-icones\); \}", css)
    aberta = re.search(r"html\.icones-ok details\.vg-definicoes\[open\] > summary::before, html\.icones-ok "
                       r"details\.como-ler-pagina\[open\] > summary::before \{ content: (\"[^\"]+\");[^}]*\}", css)
    assert fechada and aberta and fechada.group(1) != aberta.group(1)


# ---------------------------------------------------------------- no navegador
def test_no_navegador(demo, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, _c, _i, _copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/")
            pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=5000)
            d = pg.locator("details.vg-definicoes").first
            fam = d.locator("summary").evaluate("e => getComputedStyle(e, '::before').fontFamily")
            assert "Observatorio Icones" in fam, fam
            d.locator("summary").click()
            assert d.locator("dl").evaluate("e => getComputedStyle(e).animationName") == "gaveta-abre"
            pr = b.new_page(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            pr.route("**/*", rota)
            pr.goto("http://testserver/")
            dr = pr.locator("details.vg-definicoes").first
            dr.locator("summary").click()
            assert dr.locator("dl").evaluate("e => getComputedStyle(e).animationName") == "none"
        finally:
            b.close()
