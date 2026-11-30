"""Barra lateral clara e enxuta: no layout comum o menu usa a paleta neutra (fundo da pagina, texto comum, preenchimento no item atual)
em vez do azul-marinho; os icones dos itens sao de uma cor so, e o do item atual fica no acento. A marca e um simbolo simples, sem a
camada de fundo colorida. A tela de entrada mantem o seu painel escuro."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, ENTRADA  # noqa: E402,F401
from test_painel_acessibilidade import _hex, _temas, contraste  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent


def css():
    return (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")


def regra(texto, seletor):
    m = re.search(r"(?:^|\n|\})\s*" + re.escape(seletor) + r" \{([^}]*)\}", texto)
    assert m, seletor
    return " ".join(m.group(1).split())


# ---------------- CSS ----------------
def test_tokens_do_menu_apontam_para_a_paleta_neutra_no_layout_comum():
    r = regra(css(), ".layout:not(.layout-entrada)")
    assert r == ("--menu-fundo: var(--fundo); --menu-fundo-2: var(--fundo); --menu-texto: var(--texto); --menu-suave: var(--texto-suave); "
                 "--menu-rotulo: var(--texto-mutado); --menu-borda: var(--borda); --menu-hover: var(--fill); --menu-ativo: var(--fill-2);")


def test_marca_simples():
    c = css()
    assert "color: var(--acento-solido)" in regra(c, "html.icones-ok .menu .marca::before")
    assert "html.icones-ok .menu .marca::after" not in c


def test_rotulo_do_grupo():
    c = css()
    corpo = regra(c, ".menu-grupo > summary")
    assert "font-size: var(--fs-xs)" in corpo and "font-weight: 600" in corpo and "color: var(--menu-rotulo)" in corpo
    assert "color: var(--texto-mutado)" in regra(c, "html.icones-ok .menu-grupo > summary::before")


def test_item_de_36_px_com_icone_de_20_px_de_uma_cor():
    c = css()
    assert "min-height: 2.25rem" in regra(c, ".menu-lista a")
    icone = regra(c, ".menu-lista a::before")
    assert "color: var(--texto-suave)" in icone and "font-size: 1.25rem" in icone and "--mt-tx" not in icone


def test_item_atual_com_preenchimento_e_icone_no_acento():
    c = css()
    assert regra(c, '.menu a[aria-current="page"]') == "background: var(--menu-ativo); color: var(--menu-texto); font-weight: 600;"
    assert regra(c, '.menu a[aria-current="page"]::before') == "color: var(--acento);"
    assert "var(--menu-anel)" not in c


@pytest.mark.parametrize("indice", [0, 1])
@pytest.mark.parametrize("frente, fundo, minimo", [
    ("--texto", "--fill-2", 4.5), ("--texto", "--fill", 4.5), ("--texto-suave", "--fundo", 4.5), ("--texto-mutado", "--fundo", 4.5),
    ("--acento", "--fill-2", 3), ("--texto-suave", "--fill", 4.5),
])
def test_contraste_do_menu_claro(indice, frente, fundo, minimo):
    tema = _temas()[indice]
    assert contraste(_hex(f"var({frente})", tema["tokens"]), _hex(f"var({fundo})", tema["tokens"])) >= minimo


# ---------------- navegador ----------------
MEDIR = """() => {
  const sonda = v => { const e = document.createElement('span'); e.style.color = 'var(' + v + ')'; document.body.appendChild(e);
    const c = getComputedStyle(e).color; e.remove(); return c; };
  const linhas = a => { const r = document.createRange(); r.selectNodeContents(a);
    return new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top))).size; };
  const menu = document.querySelector('nav.menu');
  const itens = [...document.querySelectorAll('.menu-lista a')].filter(a => a.offsetParent !== null);
  const atual = document.querySelector('.menu a[aria-current="page"]');
  const coluna = getComputedStyle(document.querySelector('.layout')).backgroundImage;
  return {
    fundo: sonda('--fundo'), fill2: sonda('--fill-2'), acento: sonda('--acento'), texto: sonda('--texto'),
    menu_cor: getComputedStyle(menu).color, coluna,
    alturas: [...new Set(itens.filter(a => linhas(a) === 1).map(a => Math.round(a.getBoundingClientRect().height)))],
    varias_linhas: itens.filter(a => linhas(a) > 1).map(a => a.textContent.trim()),
    atual_fundo: atual ? getComputedStyle(atual).backgroundColor : null,
    atual_icone: atual ? getComputedStyle(atual, '::before').color : null,
    icone_px: itens.length ? getComputedStyle(itens[0], '::before').fontSize : null,
  };
}"""


@pytest.fixture(scope="module")
def medidas(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    saida = {}
    for tema in ("light", "dark"):
        ctx = chromium.new_context(viewport={"width": 1440, "height": 900}, color_scheme=tema)
        ctx.add_cookies(cookies)
        pg = ctx.new_page()
        assert pg.goto(base + "/achados", wait_until="networkidle").status == 200
        pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=5000)
        saida[tema] = pg.evaluate(MEDIR)
        ctx.close()
    return saida


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_menu_claro_no_navegador(medidas, tema):
    m = medidas[tema]
    assert m["menu_cor"] == m["texto"]
    assert m["alturas"] == [36]                     # um item de uma linha tem 36 px; um rotulo longo quebra e o item cresce
    assert m["atual_fundo"] == m["fill2"] and m["atual_icone"] == m["acento"]
    assert m["icone_px"] == "20px"


def test_tela_de_entrada_mantem_o_painel_escuro(navegador):  # noqa: F811
    chromium, base, _ = navegador
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    assert pg.goto(base + ENTRADA, wait_until="networkidle").status == 200
    cores = pg.evaluate("""() => { const s = v => getComputedStyle(document.querySelector('.layout')).getPropertyValue(v).trim();
      return [s('--menu-fundo'), s('--fundo')]; }""")
    ctx.close()
    assert cores[0] and cores[0] != cores[1]
