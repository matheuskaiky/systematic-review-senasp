"""Legenda flutuante dentro de uma tabela que rola de lado: o balão aparece inteiro, sem ser cortado pela borda da tabela nem
coberto pela barra do topo; abre para cima quando cabe na janela e para baixo quando não cabe; acompanha o código quando a
página ou a tabela rolam com ele aberto."""
import pytest

from test_triagem_vies_painel import _cli, _ids, banco  # noqa: F401

# Visível de fato: em cada canto (3 px para dentro) e no centro do balão, o elemento do topo é o próprio balão (ou algo dentro
# dele). Um balão cortado pela tabela ou coberto pela barra do topo falha. `pointer-events` é ligado só durante a medida.
VISIVEL = """e => {
  const antes = e.style.pointerEvents; e.style.pointerEvents = 'auto';
  const b = e.getBoundingClientRect();
  const pontos = [[b.left + 3, b.top + 3], [b.right - 3, b.top + 3], [b.left + 3, b.bottom - 3], [b.right - 3, b.bottom - 3],
                  [(b.left + b.right) / 2, (b.top + b.bottom) / 2]];
  const ruins = pontos.filter(([x, y]) => { const t = document.elementFromPoint(x, y); return !t || !e.contains(t); });
  e.style.pointerEvents = antes;
  return {ruins: ruins, balao: [b.left, b.top, b.right, b.bottom], janela: [innerWidth, innerHeight]};
}"""
JUNTO = """e => { const c = e.closest('.dica').querySelector('.dica-rotulo').getBoundingClientRect(), b = e.getBoundingClientRect();
  return {acima: c.top - b.bottom, abaixo: b.top - c.bottom}; }"""


@pytest.fixture
def pagina(banco, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli = _cli(banco, tmp_path)

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "text/html")})

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            def abrir(largura, altura):
                pg = b.new_page(viewport={"width": largura, "height": altura}, reduced_motion="reduce")
                pg.route("**/*", rota)
                pg.goto("http://testserver/literatura/referencias")
                return pg
            yield abrir
        finally:
            b.close()


def _linhas_com_dica(pg):
    linhas = pg.locator(".tabela-rolavel tbody tr:has(.dica)")
    assert linhas.count() >= 3                                           # o banco do teste tem linhas com conjuntos
    return linhas


def _junto(balao):
    j = balao.evaluate(JUNTO)
    return 0 <= j["acima"] <= 16 or 0 <= j["abaixo"] <= 16                 # colado ao código, em cima ou embaixo


@pytest.mark.parametrize("largura, altura", [(1366, 768), (1280, 900), (1000, 700)])
@pytest.mark.parametrize("rolar", ["inicio", "fim"])
def test_balao_da_primeira_linha_aparece_inteiro(pagina, largura, altura, rolar):
    pg = pagina(largura, altura)
    if rolar == "fim":
        pg.evaluate("() => document.querySelectorAll('.tabela-rolavel').forEach(t => t.scrollLeft = t.scrollWidth)")
    dicas = _linhas_com_dica(pg).first.locator(".dica")
    for i in range(dicas.count()):
        d = dicas.nth(i)
        d.hover(); pg.wait_for_timeout(200)
        balao = d.locator(".dica-balao")
        assert balao.evaluate("e => getComputedStyle(e).opacity") == "1"
        m = balao.evaluate(VISIVEL)
        assert m["ruins"] == [], (i, m)
        assert _junto(balao), (i, balao.evaluate(JUNTO))
        pg.mouse.move(2, 2); pg.wait_for_timeout(100)


def test_abre_em_cima_quando_cabe_e_embaixo_quando_nao_cabe(pagina):
    pg = pagina(1280, 900)
    d = _linhas_com_dica(pg).first.locator(".dica").first
    d.scroll_into_view_if_needed()
    pg.evaluate("() => { const r = document.querySelector('.tabela-rolavel tbody tr:has(.dica) .dica').getBoundingClientRect();"
                " window.scrollBy(0, r.top - 60); }")                    # o código a 60 px do topo: não cabe em cima
    d.focus(); pg.wait_for_timeout(200)
    j = d.locator(".dica-balao").evaluate(JUNTO)
    assert 0 <= j["abaixo"] <= 16, j
    assert d.locator(".dica-balao").evaluate(VISIVEL)["ruins"] == []
    pg.evaluate("() => { const r = document.querySelector('.tabela-rolavel tbody tr:has(.dica) .dica').getBoundingClientRect();"
                " window.scrollBy(0, r.top - 600); }")                   # agora a 600 px do topo: cabe em cima
    d.blur(); pg.wait_for_timeout(100); d.focus(); pg.wait_for_timeout(200)
    j = d.locator(".dica-balao").evaluate(JUNTO)
    assert 0 <= j["acima"] <= 16, j
    assert d.locator(".dica-balao").evaluate(VISIVEL)["ruins"] == []


def test_balao_acompanha_o_codigo_quando_a_pagina_rola(pagina):
    pg = pagina(1280, 900)
    linhas = _linhas_com_dica(pg)
    d = linhas.nth(1).locator(".dica").first
    d.click(); pg.wait_for_timeout(200)                                  # aberto pelo toque/clique: fica aberto ao rolar
    assert d.evaluate("e => e.classList.contains('dica-aberta')") is True
    pg.mouse.wheel(0, 120); pg.wait_for_timeout(300)
    balao = d.locator(".dica-balao")
    assert _junto(balao), balao.evaluate(JUNTO)
    pg.evaluate("() => document.querySelectorAll('.tabela-rolavel').forEach(t => t.scrollLeft = 80)")
    pg.wait_for_timeout(300)
    assert _junto(balao), balao.evaluate(JUNTO)


def test_balao_fora_de_tabela_continua_igual(pagina, banco):  # noqa: F811
    """Fora de tabela, nada muda: o balão abre em cima do código, inteiro na janela (página de uma referência da web)."""
    pg = pagina(1280, 900)
    ref, _ = _ids(banco)
    pg.goto(f"http://testserver/literatura/referencias/web/{ref}")
    d = pg.locator("main .dica").first
    d.scroll_into_view_if_needed()
    pg.evaluate("() => window.scrollBy(0, -300)")
    d.hover(); pg.wait_for_timeout(200)
    assert d.locator(".dica-balao").evaluate(VISIVEL)["ruins"] == []


@pytest.mark.parametrize("y", [300, 120, 700])
def test_balao_alto_sem_espaco_em_cima_nem_embaixo_fica_inteiro_na_janela(pagina, y):
    """Um balão de 25 linhas com o código perto do meio (ou das bordas) de uma janela de 768 px: não cabe nem em cima nem
    embaixo; ele fica inteiro dentro da janela, abaixo da barra do topo, mesmo que cubra o código."""
    pg = pagina(1366, 768)
    d = _linhas_com_dica(pg).first.locator(".dica").first
    d.evaluate("""e => { const b = e.querySelector('.dica-balao');
        for (let i = 0; i < 25; i++) { const s = document.createElement('span'); s.className = 'dica-linha';
            s.textContent = 'linha ' + i + ' da consulta longa'; b.appendChild(s); } }""")
    pg.evaluate(f"""() => {{ const r = document.querySelector('.tabela-rolavel tbody tr:has(.dica) .dica').getBoundingClientRect();
        window.scrollBy(0, r.top - {y}); }}""")
    d.focus(); pg.wait_for_timeout(200)
    balao = d.locator(".dica-balao")
    m = balao.evaluate(VISIVEL)
    assert m["ruins"] == [], m
    topo = pg.evaluate("() => document.querySelector('header.banner').getBoundingClientRect().bottom")
    assert m["balao"][1] >= topo and m["balao"][3] <= 768, (m, topo)
