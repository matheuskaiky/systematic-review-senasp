"""Controle de faixa de semelhança da busca por sentido, no navegador: duas alças num trilho só, com o trecho escolhido
preenchido, que não se cruzam, funcionam pelo teclado e mostram os valores enquanto se move; o filtro vale ao aplicar."""
import re

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from test_busca_sentido_pagina import _montar, _postar
from test_painel import demo  # noqa: F401


def _bruto(aid, s):
    return {"artigo_id": aid, "titulo": f"Obra {aid}", "similaridade": s, "campo": "titulo", "notas": {"titulo": s}}


def _abrir(p, cli, url, largura=1280, tema="light", js=True):
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": largura, "height": 900}, color_scheme=tema, java_script_enabled=js)
    pg = ctx.new_page()

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={k: v for k, v in r.headers.items()
                                                                     if k.lower() not in ("content-length", "content-encoding")})
    pg.route("http://testserver/**", rota)
    pg.goto("http://testserver" + url)
    pg.wait_for_load_state("load")
    return b, pg


def _texto(pg, sel):
    return pg.evaluate("s => document.querySelector(s).textContent", sel)


def _valor(pg, sel):
    return pg.evaluate("s => document.querySelector(s).value", sel)


def _definir(pg, sel, valor):
    pg.evaluate("([s, v]) => { const e = document.querySelector(s); e.value = String(v); "
                "e.dispatchEvent(new Event('input', {bubbles: true})); }", [sel, valor])


@pytest.fixture
def cli_url(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    sims = [0.9, 0.55, 0.5, 0.125, 0.0]
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, *a: [_bruto(i + 1, s) for i, s in enumerate(sims)])
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: {})
    return cli, r.headers["location"]


@pytest.fixture
def nav(cli_url):
    from playwright.sync_api import sync_playwright
    cli, url = cli_url
    with sync_playwright() as p:
        b, pg = _abrir(p, cli, url)
        try:
            yield pg
        finally:
            b.close()


def test_valores_acompanham_as_alcas(nav):
    pg = nav
    assert (_texto(pg, "#faixa-de"), _texto(pg, "#faixa-ate")) == ("0%", "90%")
    _definir(pg, "#faixa-min", 50)
    _definir(pg, "#faixa-max", 60)
    assert (_texto(pg, "#faixa-de"), _texto(pg, "#faixa-ate")) == ("50%", "60%")


def test_as_alcas_nao_se_cruzam(nav):
    pg = nav
    _definir(pg, "#faixa-max", 40)
    _definir(pg, "#faixa-min", 70)
    assert (_valor(pg, "#faixa-min"), _valor(pg, "#faixa-max"), _texto(pg, "#faixa-de")) == ("40", "40", "40%")
    _definir(pg, "#faixa-max", 10)
    assert _valor(pg, "#faixa-max") == "40"


def test_pelo_teclado(nav):
    pg = nav
    pg.focus("#faixa-min")
    for _ in range(13):
        pg.keyboard.press("ArrowRight")
    assert _texto(pg, "#faixa-de") == "13%"
    pg.focus("#faixa-max")
    pg.keyboard.press("Home")
    assert _valor(pg, "#faixa-max") == "13"


def test_aplicar_leva_a_faixa_e_volta_a_pagina_um(nav):
    pg = nav
    _definir(pg, "#faixa-min", 50)
    with pg.expect_navigation():
        pg.click("form.lista-controles button[type=submit]")
    assert re.search(r"[?&]de=50(&|$)", pg.url) and re.search(r"[?&]ate=90(&|$)", pg.url) and not re.search(r"[?&]pagina=", pg.url)
    assert pg.locator("table.tabela-busca-texto tbody tr").count() == 3


def test_controle_estilizado(nav):
    """Nada do controle nativo: aparência própria, trilho com o trecho escolhido preenchido."""
    pg = nav
    r = pg.evaluate("""() => { const i = document.getElementById('faixa-min'); const t = document.querySelector('.faixa-trilho');
        const cs = getComputedStyle(i); const ct = getComputedStyle(t);
        return {aparencia: cs.appearance || cs.webkitAppearance, fundo_input: cs.backgroundColor,
                trilho_imagem: ct.backgroundImage, altura_trilho: t.getBoundingClientRect().height}; }""")
    assert r["aparencia"] == "none" and r["fundo_input"] in ("rgba(0, 0, 0, 0)", "transparent")
    assert "linear-gradient" in r["trilho_imagem"] and 4 <= r["altura_trilho"] <= 40
    antes = r["trilho_imagem"]
    _definir(pg, "#faixa-min", 50)
    assert pg.evaluate("getComputedStyle(document.querySelector('.faixa-trilho')).backgroundImage") != antes


@pytest.mark.parametrize("largura, tema", [(390, "light"), (390, "dark"), (1366, "dark")])
def test_cabe_na_tela(cli_url, largura, tema):
    from playwright.sync_api import sync_playwright
    cli, url = cli_url
    with sync_playwright() as p:
        b, pg = _abrir(p, cli, url, largura, tema)
        try:
            caixa = pg.evaluate("(() => { const r = document.querySelector('.faixa-trilho').getBoundingClientRect(); "
                                "return [r.left, r.right, document.documentElement.clientWidth]; })()")
            assert 0 <= caixa[0] < caixa[1] <= caixa[2]
            assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        finally:
            b.close()


def test_sem_javascript_o_formulario_funciona(cli_url):
    from playwright.sync_api import sync_playwright
    cli, url = cli_url
    with sync_playwright() as p:
        b, pg = _abrir(p, cli, url, js=False)
        try:
            assert pg.is_visible("#faixa-min") and pg.is_visible("form.lista-controles button[type=submit]")
        finally:
            b.close()


def test_estilo_publicado():
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent
    fonte = (raiz / "design" / "src" / "solucoes.css").read_text(encoding="utf-8")
    pub = (raiz / "painel" / "static" / "solucoes.css").read_text(encoding="utf-8")
    for regra in (".faixa-semelhanca", ".faixa-trilho", "::-webkit-slider-thumb", "::-moz-range-thumb", ".lista-controles"):
        assert regra in fonte and regra in pub, regra


def test_marcas_das_buscas_em_azul():
    """As marcas das telas de busca (por palavras e por sentido) usam o azul da plataforma, não o amarelo das evidências."""
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent
    for arq in (raiz / "design" / "src" / "solucoes.css", raiz / "painel" / "static" / "solucoes.css"):
        css = arq.read_text(encoding="utf-8")
        assert (".trecho mark, .tabela-busca-texto mark { background: var(--acento-fundo); color: inherit; "
                "box-shadow: 0 0 0 2px var(--acento-borda);") in css, arq
        assert "var(--marca)" not in css and "var(--marca-borda)" not in css, arq


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_marca_azul_no_navegador(cli_url, tema):
    from playwright.sync_api import sync_playwright
    cli, url = cli_url
    with sync_playwright() as p:
        b, pg = _abrir(p, cli, url, 1280, tema)
        try:
            r = pg.evaluate("""() => { const m = document.querySelector('table.tabela-busca-texto mark');
                const s = document.createElement('div'); s.style.background = 'var(--acento-fundo)'; document.body.appendChild(s);
                return [getComputedStyle(m).backgroundColor, getComputedStyle(s).backgroundColor]; }""")
            assert r[0] == r[1] and r[0] not in ("rgba(0, 0, 0, 0)", "transparent")
        finally:
            b.close()


def test_controles_numa_linha_no_computador(nav):
    """No computador, Ordenar, Por página, a faixa e Aplicar ficam numa linha só, e os seletores têm a largura do conteúdo."""
    pg = nav
    r = pg.evaluate("""() => { const c = s => document.querySelector(s).getBoundingClientRect();
        return {ordem: c('#ordem'), pp: c('#por_pagina'), trilho: c('.faixa-trilho'), botao: c('form.lista-controles button'),
                form: c('form.lista-controles')}; }""")
    meios = [r[k]["top"] + r[k]["height"] / 2 for k in ("ordem", "pp", "trilho", "botao")]
    assert max(meios) - min(meios) <= 24, r
    assert r["ordem"]["width"] <= 320 and r["pp"]["width"] <= 160
    assert r["ordem"]["right"] <= r["pp"]["left"] <= r["trilho"]["left"] < r["trilho"]["right"] <= r["botao"]["left"]
    assert r["form"]["height"] <= 110


def test_controle_deslizante_sem_moldura(nav):
    """As duas alças ficam sobre o trilho, sem a borda, o fundo ou a sombra dos campos do formulário."""
    pg = nav
    for sel in ("#faixa-min", "#faixa-max"):
        r = pg.evaluate("""s => { const cs = getComputedStyle(document.querySelector(s));
            return [cs.borderTopWidth, cs.borderBottomWidth, cs.boxShadow, cs.backgroundColor, cs.outlineStyle]; }""", sel)
        assert r[0] == "0px" and r[1] == "0px" and r[2] == "none" and r[3] in ("rgba(0, 0, 0, 0)", "transparent"), (sel, r)
    t = pg.evaluate("""() => { const cs = getComputedStyle(document.querySelector('.faixa-trilho'));
        return [cs.borderTopWidth, document.querySelector('.faixa-trilho').getBoundingClientRect().height]; }""")
    assert t[0] == "0px" and t[1] <= 24


@pytest.mark.parametrize("largura", [390, 1366])
def test_controles_densos_e_faixa_curta(cli_url, largura):
    """Bloco de controles denso: no celular, Ordenar e Por página dividem a primeira linha e a faixa divide a segunda com
    Aplicar; em qualquer largura, o trilho da faixa tem no máximo 18rem (288 px)."""
    from playwright.sync_api import sync_playwright
    cli, url = cli_url
    with sync_playwright() as p:
        b, pg = _abrir(p, cli, url, largura)
        try:
            r = pg.evaluate("""() => { const c = s => document.querySelector(s).getBoundingClientRect();
                return {ordem: c('#ordem'), pp: c('#por_pagina'), trilho: c('.faixa-trilho'), botao: c('form.lista-controles button'),
                        form: c('form.lista-controles')}; }""")
            meio = lambda k: r[k]["top"] + r[k]["height"] / 2  # noqa: E731
            assert r["trilho"]["width"] <= 288
            assert abs(meio("ordem") - meio("pp")) <= 24 and abs(meio("trilho") - meio("botao")) <= 24
            assert r["form"]["height"] <= (150 if largura == 390 else 110)
        finally:
            b.close()
