"""Cantos em squircle nas caixas arredondadas (raios --raio, --raio-md, --raio-sm, --raio-xs, --raio-lg), onde o navegador
suporta; pílulas e círculos continuam redondos. O gerador acrescenta um bloco próprio no fim de cada folha publicada, sem
mexer nos blocos existentes."""
import importlib.util
import re
from pathlib import Path

import pytest

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
ESTATICO = RAIZ / "painel" / "static"
COMENTARIO = ("/* Cantos em squircle nas caixas (raios --raio, --raio-md, --raio-sm, --raio-xs e --raio-lg), onde o navegador "
              "suporta; pílulas e círculos ficam redondos. Gerado por gerar_painel_css.py. */")


def _gerador():
    """Importa o gerador como o ciclo de design/tools o roda (a raiz `design` no primeiro argumento)."""
    import sys
    antes = sys.argv
    sys.argv = ["gerar_painel_css.py", str(RAIZ / "design")]
    try:
        spec = importlib.util.spec_from_file_location("gerar_painel_css", RAIZ / "design" / "tools" / "gerar_painel_css.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    finally:
        sys.argv = antes
    return m


# ---------------------------------------------------------------- a função
@pytest.mark.parametrize("css, esperado", [
    (".a { border-radius: var(--raio); }", ".a"),
    (".a { border-radius: var(--raio-md); color: red; }", ".a"),
    (".a, .b > c { padding: 0; border-radius: var(--raio-sm); }", ".a, .b > c"),
    (".a { border-radius: var(--raio-xs); }\n.b { border-radius: var(--raio-lg); }", ".a, .b"),
    (".a { border-radius: var(--raio) var(--raio) 0 0; }", ".a"),
    (".a { border-radius: var(--raio-pilula); }", None),
    (".a { border-radius: 50%; }", None),
    (".a { border-radius: 0; }", None),
    (".a { border-radius: var(--raio-md); }\n.a { border-radius: var(--raio); }", ".a"),
    ("@media (max-width: 640px) {\n  .a { border-radius: var(--raio-md); }\n}", ".a"),
    ("/* .x { border-radius: var(--raio); } */ .a { color: red; }", None),
    (".a { color: red; }", None),
    ("", None),
])
def test_bloco_squircle(css, esperado):
    saida = _gerador().bloco_squircle(css)
    if esperado is None:
        assert saida == ""
    else:
        assert saida == ("\n" + COMENTARIO + "\n@supports (corner-shape: squircle) {\n  " + esperado
                         + " { corner-shape: squircle; }\n}\n")


# ---------------------------------------------------------------- as folhas publicadas
@pytest.mark.parametrize("folha", ["painel.css", "triagem_escopo.css", "analises.css"])
def test_folha_publicada_termina_com_o_bloco(folha):
    texto = (ESTATICO / folha).read_text(encoding="utf-8")
    assert texto.count("@supports (corner-shape: squircle)") == 1
    assert texto.rstrip().endswith("{ corner-shape: squircle; }\n}")
    antes = texto[:texto.index("\n" + COMENTARIO)]
    assert "corner-shape" not in antes


def test_publicado_igual_ao_gerado():
    g = _gerador()
    assert (ESTATICO / "painel.css").read_text(encoding="utf-8") == g.montar_painel()


# ---------------------------------------------------------------- no navegador
MEDIR = """() => {
  const forma = sel => { const e = document.querySelector(sel); return e ? getComputedStyle(e).getPropertyValue('corner-top-left-shape') : null; };
  return {cartao: forma('.cartao'), kpi: forma('.kpi'), botao: forma('.botao:not(td .botao)'), selo: forma('.selo:not(td .selo):not(.llm)'),
          menu: forma('.menu-alternar'), tema: forma('.tema-alternar')};
}"""


def test_no_navegador_caixas_em_squircle_e_pilulas_redondas(demo, tmp_path):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, _contas, _ids, _copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={"content-type": r.headers.get("content-type", "text/html")})

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/")
            m = pg.evaluate(MEDIR)
            pg.goto("http://testserver/literatura/artigos/1")
            m2 = pg.evaluate(MEDIR)
        finally:
            b.close()
    assert m["cartao"] == "superellipse(2)" and m["kpi"] == "superellipse(2)"
    assert m["menu"] == "superellipse(1)" and m["tema"] == "superellipse(1)"
    for nome in ("botao", "selo"):
        valor = m[nome] or m2[nome]
        assert valor == "superellipse(1)", (nome, valor)   # o redondo comum
