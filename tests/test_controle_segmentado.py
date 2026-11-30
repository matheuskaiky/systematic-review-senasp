"""Controle segmentado: o "Mostrar" da matriz, as abas das analises e do observatorio, as abas de fonte da triagem de escopo e o indice
"Nesta pagina" tem um desenho so, definido uma vez no painel.css: trilho de pilula em --fill que rola na horizontal, segmentos de 30 px, o
ativo sobre --superficie com o texto comum (nunca cor cheia de acento com texto branco). Os segmentos continuam links com o aria-current
de hoje. O indice "Nesta pagina" so ganha o trilho com quatro secoes ou mais."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401
from test_painel_acessibilidade import _hex, _temas, contraste  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
STATIC = RAIZ / "painel" / "static"
TRILHO = ".matriz-mostrar, .an-abas, .abas, .nesta-pagina ul:has(> li:nth-child(4))"
SEGMENTO = ".matriz-mostrar a, .an-abas a, .abas a, .nesta-pagina a"
ATIVO = ('.matriz-mostrar a[aria-current="page"], .an-abas a[aria-current="page"], .abas a[aria-current="page"], '
         '.abas a[aria-current="true"], .nesta-pagina a[aria-current="page"]')


def regra(texto, seletor):
    m = re.search(r"(?:^|\n|\}|\*/)\s*" + re.escape(seletor) + r" \{([^}]*)\}", texto)
    assert m, seletor
    return " ".join(m.group(1).split())


def painel():
    return " ".join((STATIC / "painel.css").read_text(encoding="utf-8").split())


def test_trilho():
    r = regra(painel(), TRILHO)
    for d in ("display: inline-flex", "flex-wrap: nowrap", "max-width: 100%", "overflow-x: auto", "gap: 2px", "padding: 3px",
              "background: var(--fill)", "border: 0", "border-radius: var(--raio-pilula)"):
        assert d in r, d


def test_segmento():
    r = regra(painel(), SEGMENTO)
    for d in ("min-height: 1.875rem", "border-radius: var(--raio-pilula)", "color: var(--texto-suave)", "font-weight: 500",
              "white-space: nowrap", "flex: none"):
        assert d in r, d


def test_ativo_sobre_a_superficie():
    assert regra(painel(), ATIVO) == "background: var(--superficie); color: var(--texto); font-weight: 600;"
    c = painel()
    assert "var(--tinta-0)" not in regra(c, ATIVO) and '.matriz-mostrar a[aria-current="page"] { background: var(--acento-solido)' not in c


@pytest.mark.parametrize("arquivo, seletor, margem", [("analises.css", ".an-abas", "var(--esp-4) 0 var(--esp-5)"),
                                                      ("triagem_escopo.css", ".abas", "0 0 var(--esp-4)")])
def test_folhas_proprias_so_guardam_a_margem(arquivo, seletor, margem):
    texto = " ".join((STATIC / arquivo).read_text(encoding="utf-8").split())
    assert f"{seletor} {{ margin: {margem}; }}" in texto
    assert not re.search(re.escape(seletor) + r" \{ display: (?:flex|inline-flex)", texto)


@pytest.mark.parametrize("indice", [0, 1])
@pytest.mark.parametrize("frente, fundo", [("--texto", "--superficie"), ("--texto-suave", "--fill")])
def test_contraste_do_segmento(indice, frente, fundo):
    tema = _temas()[indice]
    assert contraste(_hex(f"var({frente})", tema["tokens"]), _hex(f"var({fundo})", tema["tokens"])) >= 4.5


MEDIR = """() => {
  const sonda = v => { const e = document.createElement('span'); e.style.background = 'var(' + v + ')'; document.body.appendChild(e);
    const c = getComputedStyle(e).backgroundColor; e.remove(); return c; };
  const ativo = document.querySelector('.matriz-mostrar a[aria-current="page"]');
  const segs = [...document.querySelectorAll('.matriz-mostrar a')];
  return { superficie: sonda('--superficie'), fundo_ativo: ativo ? getComputedStyle(ativo).backgroundColor : null,
           alturas: [...new Set(segs.map(a => Math.round(a.getBoundingClientRect().height)))],
           rolagem: document.documentElement.scrollWidth > window.innerWidth };
}"""


@pytest.mark.parametrize("tema", ["light", "dark"])
@pytest.mark.parametrize("largura", [1440, 390])
def test_mostrar_da_matriz_no_navegador(navegador, tema, largura):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": 900}, color_scheme=tema)
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + "/literatura/matriz", wait_until="networkidle").status == 200
    m = pg.evaluate(MEDIR)
    ctx.close()
    assert m["fundo_ativo"] == m["superficie"]
    assert m["alturas"] and all(28 <= h <= 32 for h in m["alturas"])
    assert m["rolagem"] is False
