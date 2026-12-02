"""Faixa do topo numa linha só em telas de computador: com o botão do menu lateral, o nome longo da pesquisa, o detalhe do
banco e os links da conta, o botão de tema não pode cair para uma segunda linha (o nome pode ser encurtado com reticências)."""
import socket
import threading
import time

import pytest

from test_painel import demo  # noqa: F401
from test_matriz_painel import _montar
from test_autenticacao import _entrar  # noqa: F401

TITULO_LONGO = "Viés Algorítmico e Inteligência Artificial na Segurança Pública"
DETALHE_LONGO = "busca.db · comandos: acrescente --banco vies"


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def navegador(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente: a faixa do topo não foi conferida no navegador.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("faixa_topo")
    clis, _ = _montar(demo, pasta, hosts_permitidos=("testserver", "127.0.0.1"))
    admin = clis["Administrador"]
    app = admin.app
    cookies = [{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in admin.cookies.items()]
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
    yield chromium, f"http://127.0.0.1:{porta}", cookies
    chromium.close()
    playwright.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


@pytest.mark.parametrize("largura", [1024, 1280, 1366, 1440, 1920])
@pytest.mark.parametrize("recolhido", [False, True])
def test_faixa_numa_linha_so(navegador, largura, recolhido):
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": 800})
    extra = [{"name": "menu", "value": "recolhido", "domain": "127.0.0.1", "path": "/"}] if recolhido else []
    ctx.add_cookies(cookies + extra)
    pg = ctx.new_page()
    pg.goto(base + "/literatura/matriz")
    assert pg.locator("a.conta-admin").count() == 1                             # logado como Administrador: faixa completa
    # o pior caso real: o nome e o detalhe do banco do viés
    pg.evaluate("""([t, d]) => {
        const s = document.querySelector('.banner > strong'); s.textContent = t;
        let e = document.querySelector('.banner-detalhe'); e.textContent = d; }""", [TITULO_LONGO, DETALHE_LONGO])
    pg.wait_for_timeout(50)
    topo = lambda sel: pg.locator(sel).bounding_box()["y"]                       # noqa: E731
    referencia = topo("button[data-menu-alternar]")
    for sel in (".banner > strong", "a.conta-admin", ".form-sair button", "button[data-tema-alternar]"):
        caixa = pg.locator(sel).bounding_box()
        assert caixa is not None and abs((caixa["y"] + caixa["height"] / 2) - (referencia + 16)) <= 6, (sel, largura)
    assert pg.locator(".banner").bounding_box()["height"] <= 56
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    ctx.close()


def test_no_celular_a_faixa_pode_quebrar(navegador):
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 390, "height": 844})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    pg.goto(base + "/literatura/matriz")
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert pg.locator("button[data-tema-alternar]").is_visible()
    ctx.close()


# ---------------------------------------------------------------- revisão de 26/11: nome de conta longo, entrada, sem ícones
NOME_LONGO = "Administradora " + "Fulana de Tal da Silva Sauro " * 3                 # 80 caracteres (o limite do formulário)


@pytest.fixture(scope="module")
def navegador_nome_longo(navegador, demo, tmp_path_factory):  # noqa: F811
    """O mesmo Chromium, com outro painel cujo Administrador tem nome de 80 caracteres."""
    import sqlite3
    import uvicorn
    chromium = navegador[0]
    pasta = tmp_path_factory.mktemp("faixa_nome_longo")
    clis, _ = _montar(demo, pasta, hosts_permitidos=("testserver", "127.0.0.1"))
    with sqlite3.connect(pasta / "contas.db") as c:
        c.execute("UPDATE usuarios SET nome = ? WHERE login = 'administrador'", (NOME_LONGO[:80],))
    admin = clis["Administrador"]
    cookies = [{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in admin.cookies.items()]
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(admin.app, host="127.0.0.1", port=porta, log_level="error"))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    for _ in range(100):
        if servidor.started:
            break
        time.sleep(.05)
    yield chromium, f"http://127.0.0.1:{porta}", cookies
    servidor.should_exit = True
    fio.join(timeout=5)


@pytest.mark.parametrize("largura", [901, 1024, 1100, 1366])
def test_nome_de_conta_longo_nao_empurra_a_pagina(navegador_nome_longo, largura):
    chromium, base, cookies = navegador_nome_longo
    ctx = chromium.new_context(viewport={"width": largura, "height": 800})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    pg.goto(base + "/literatura/matriz")
    assert NOME_LONGO[:20] in pg.locator(".conta-nome").inner_text() or pg.locator(".conta-nome").get_attribute("title")
    assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), largura
    tema = pg.locator("button[data-tema-alternar]").bounding_box()
    assert tema["x"] + tema["width"] <= largura, largura                       # o botão de tema fica na tela
    ctx.close()


def test_tela_de_entrada_igual_com_o_menu_recolhido(navegador):
    chromium, base, _ = navegador
    larguras = []
    for extra in ([], [{"name": "menu", "value": "recolhido", "domain": "127.0.0.1", "path": "/"}]):
        ctx = chromium.new_context(viewport={"width": 1366, "height": 800})
        ctx.add_cookies(extra)
        pg = ctx.new_page()
        pg.goto(base + "/entrar")
        larguras.append(pg.locator(".entrada-cartao").bounding_box()["width"])
        ctx.close()
    assert larguras[0] > 300 and abs(larguras[0] - larguras[1]) < 2


def test_sem_icones_o_menu_nao_recolhe(navegador):
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 1366, "height": 800}, java_script_enabled=False)
    ctx.add_cookies(cookies + [{"name": "menu", "value": "recolhido", "domain": "127.0.0.1", "path": "/"}])
    pg = ctx.new_page()
    pg.goto(base + "/literatura/matriz")
    assert pg.locator("html").get_attribute("data-menu") == "recolhido"           # o servidor entregou recolhido
    assert pg.locator("nav.menu").bounding_box()["width"] > 200                  # mas sem a fonte de ícones o menu fica aberto
    assert pg.locator('nav.menu a[href="/literatura/artigos"]').bounding_box()["width"] > 120
    ctx.close()
