"""Barra lateral recolhível: um botão na faixa do topo recolhe o menu para só os ícones (mais espaço para tabelas largas, como a
matriz) e o expande de novo. O estado vai no cookie `menu`, lido pelo servidor como o do tema, para a página seguinte já vir
recolhida sem piscar; sem JavaScript o menu continua aberto e completo."""
import re
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from painel import app as APP
from test_painel import _app, demo  # noqa: F401
from test_painel_acessibilidade import _regras, _sem_comentarios
from test_painel_navegacao import _ids, _rotas_com_grupo

RAIZ = Path(__file__).resolve().parent.parent
CSS = _sem_comentarios((RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8"))
JS = (RAIZ / "painel" / "static" / "painel.js").read_text(encoding="utf-8")
BOTAO_ABERTO = ('<button type="button" class="menu-alternar" data-menu-alternar aria-expanded="true" '
                'aria-label="Recolher a barra lateral"><span class="menu-alternar-icone" aria-hidden="true"></span></button>')
BOTAO_RECOLHIDO = ('<button type="button" class="menu-alternar" data-menu-alternar aria-expanded="false" '
                   'aria-label="Expandir a barra lateral"><span class="menu-alternar-icone" aria-hidden="true"></span></button>')


@pytest.fixture(scope="module")
def cli(demo, tmp_path_factory):  # noqa: F811
    pasta = tmp_path_factory.mktemp("menu_recolhivel")
    copia = pasta / "demo.db"
    shutil.copy(demo[0], copia)
    app, _ = _app(copia, demo[1], pasta)
    return TestClient(app), _ids(copia)


def _get(cli, rota, cookie=None):
    return cli.get(rota, headers={"Cookie": cookie} if cookie is not None else {}, follow_redirects=True).text


# Hipóteses de operação: o cookie `menu` só é escrito pelo painel.js com "recolhido" ou "aberto"; como no tema, qualquer outro
# valor vale "aberto" (sem atributo), nunca erro; repetido, vale o último (Starlette).
@pytest.mark.parametrize("cookie, recolhido", [
    (None, False), ("menu=recolhido", True), ("menu=aberto", False), ("menu=RECOLHIDO", False), ('menu="recolhido"', True),
    ("menu=<script>", False), ("menu=" + "x" * 8000, False), ("menu=aberto; menu=recolhido", True),
    ("menu=recolhido; menu=aberto", False), ("menu", False), ("tema=dark; menu=recolhido", True)])
def test_cookie_do_menu(cli, cookie, recolhido):
    h = _get(cli[0], "/", cookie)
    tag = re.search(r"<html[^>]*>", h).group(0)
    assert ('data-menu="recolhido"' in tag) is recolhido
    assert (BOTAO_RECOLHIDO if recolhido else BOTAO_ABERTO) in h


def test_menu_do_cookie_lista_fechada():
    assert APP.MENUS_VALIDOS == {"recolhido", "aberto"}


def test_botao_no_topo_antes_do_nome_da_pesquisa_em_todas_as_paginas_com_menu(cli):
    c, ids = cli
    for rota, _, _ in _rotas_com_grupo(ids):
        h = _get(c, rota)
        banner = re.search(r'<header class="banner[^"]*" role="banner">(.*?)</header>', h, re.S).group(1)
        assert banner.lstrip().startswith(BOTAO_ABERTO), rota
        assert h.count("data-menu-alternar") == 1, rota


def test_tela_de_entrada_sem_botao(demo, tmp_path):  # noqa: F811
    from test_matriz_painel import _montar
    clis, _ = _montar(demo, tmp_path, logins=False)               # painel com login: /entrar é a tela de entrada
    r = clis["Visitante"].get("/entrar")
    assert r.status_code == 200 and 'class="menu menu-entrada"' in r.text and "data-menu-alternar" not in r.text


def test_o_menu_e_o_nav_continuam_como_antes(cli):
    h = _get(cli[0], "/sobre", "menu=recolhido")
    nav = re.search(r'<nav class="menu"[^>]*>(.*?)</nav>', h, re.S).group(1)
    assert '<nav class="menu" aria-label="Principal">' in h and "aria-expanded" not in nav and nav.count("<li><a href=") == 20


def test_css_do_menu_recolhido():
    regras = _regras(CSS)
    recolhido = {s: d for s, d in regras.items() if 'data-menu="recolhido"' in s or "data-menu=recolhido" in s}
    assert recolhido, "faltam as regras do menu recolhido"
    assert any(".layout" in s and "grid-template-columns" in d for s, d in recolhido.items())
    assert any(".menu-alternar" in s for s in regras)
    movimento = re.findall(r"@media \(prefers-reduced-motion: no-preference\) \{(.*?)\n\}", CSS, re.S)
    assert any("menu-alternar" in b and "transition" in b for b in movimento)   # animação só sem "reduzir movimento"
    estreita = [b for b in re.findall(r"@media \(max-width: 900px\) \{(.*?)\n\}", CSS, re.S)]
    assert any(".menu-alternar" in b and "display: none" in b for b in estreita)   # no celular o menu já fica no topo


def test_script_do_menu():
    assert "data-menu-alternar" in JS
    trecho = JS[JS.index("data-menu-alternar"):]
    assert "menu=" in trecho and "SameSite=Strict" in trecho and "data-menu" in trecho
    assert "Expandir a barra lateral" in JS and "Recolher a barra lateral" in JS


# ---------------------------------------------------------------- no navegador
def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def navegador(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente: o comportamento do painel.js não foi conferido no navegador.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("menu_navegador")
    copia = pasta / "demo.db"
    shutil.copy(demo[0], copia)
    app, _ = _app(copia, demo[1], pasta)
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error"))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    for _ in range(100):
        if servidor.started:
            break
        time.sleep(.05)
    playwright = sync_playwright().start()
    try:
        chromium = playwright.chromium.launch()
    except Exception as erro:  # noqa: BLE001
        playwright.stop()
        servidor.should_exit = True
        pytest.skip(f"Chromium não pôde ser aberto ({str(erro).splitlines()[0][:120]}).")
    yield chromium, f"http://127.0.0.1:{porta}"
    chromium.close()
    playwright.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


def test_recolher_expandir_e_lembrar(navegador):
    from playwright.sync_api import expect
    chromium, base = navegador
    ctx = chromium.new_context(viewport={"width": 1366, "height": 900})
    pg = ctx.new_page()
    pg.goto(base + "/estados")
    menu, botao = pg.locator("nav.menu"), pg.locator("button[data-menu-alternar]")
    largura = menu.bounding_box()["width"]
    main_antes = pg.locator("main").bounding_box()["width"]
    botao.click()
    expect(pg.locator("html")).to_have_attribute("data-menu", "recolhido")
    expect(botao).to_have_attribute("aria-expanded", "false")
    expect(botao).to_have_attribute("aria-label", "Expandir a barra lateral")
    pg.wait_for_timeout(600)                                                     # deixa a transição terminar
    assert menu.bounding_box()["width"] <= 96 < largura
    assert pg.locator("main").bounding_box()["width"] > main_antes + 100        # a tabela ganha o espaço
    link = pg.locator('nav.menu a[aria-current="page"]')
    expect(link).to_be_visible()
    assert link.bounding_box()["width"] <= 64                                   # só o ícone
    assert link.get_attribute("title")                                          # o nome aparece ao passar o mouse
    pg.goto(base + "/literatura")                                               # o cookie mantém recolhido na página seguinte
    assert pg.locator("html").get_attribute("data-menu") == "recolhido"
    pg.locator("button[data-menu-alternar]").click()
    expect(pg.locator("html")).not_to_have_attribute("data-menu", "recolhido")
    pg.wait_for_timeout(600)
    assert abs(pg.locator("nav.menu").bounding_box()["width"] - largura) < 2
    assert not pg.locator('nav.menu a[aria-current="page"]').get_attribute("title")
    ctx.close()


def test_no_celular_o_botao_some(navegador):
    chromium, base = navegador
    ctx = chromium.new_context(viewport={"width": 390, "height": 844})
    pg = ctx.new_page()
    pg.goto(base + "/estados")
    assert not pg.locator("button[data-menu-alternar]").is_visible()
    ctx.close()
