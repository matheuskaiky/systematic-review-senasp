"""Ficha da triagem do modelo na lateral da página do artigo: o rótulo em cima e o texto embaixo, na largura toda da lateral,
em vez de duas colunas espremidas; a ficha do conteúdo principal continua em duas colunas (UX-52)."""
import sqlite3
from pathlib import Path

import pytest

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
REGRAS = [
    ".decisao .ficha { grid-template-columns: minmax(0, 1fr); }",
    ".decisao .ficha dt { padding-bottom: 0; font-size: var(--fs-sm); }",
    ".decisao .ficha dd { padding-top: .15rem; border-top: 0; }",
]


def test_regras_na_fonte():
    fonte = (RAIZ / "design" / "src" / "painel" / "60_cockpit.css").read_text(encoding="utf-8")
    gerada = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    i = fonte.index(".decisao textarea {")
    for regra in REGRAS:
        assert regra in fonte, regra
        assert fonte.index(regra) > i
        assert regra.split(" {")[0] in gerada


def _artigo_com_triagem(copia):
    con = sqlite3.connect(copia)
    run = con.execute("SELECT run_id FROM execucoes LIMIT 1").fetchone()[0]
    art = con.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 1").fetchone()[0]
    con.execute("INSERT INTO triagem_escopo (run_id, fonte, item_id, uf, status, status_bruto, confianca, justificativa, valido, "
                "prompt_versao, criado_em) VALUES (?, 'artigo', ?, '', 'elegivel', 'alta', 'alta', ?, 1, 'v2', "
                "'2026-12-07T01:00:00+00:00')",
                (run, art, "Trata de reconhecimento facial usado pela polícia e discute viés racial nas taxas de erro do sistema."))
    con.commit()
    return art


@pytest.mark.parametrize("largura", [1366, 1024])
def test_ficha_da_lateral_empilhada(demo, tmp_path, largura):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, contas, ids, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    art = _artigo_com_triagem(copia)

    def rota(route):
        res = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=res.status_code, body=res.content, headers=dict(res.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("**/*", rota)
            pg.goto(f"http://testserver/literatura/artigos/{art}")
            m = pg.evaluate("""() => {
                const r = e => e.getBoundingClientRect();
                const lado = document.querySelector('.decisao .ficha');
                const pares = [...lado.querySelectorAll('dd')].map(dd => {
                    const dt = dd.previousElementSibling;
                    return {dt: dt.textContent.trim(), ddW: r(dd).width, fichaW: r(lado).width, ddTop: r(dd).top, dtBottom: r(dt).bottom};
                });
                const fora = [...document.querySelectorAll('.ficha')].find(f => !f.closest('.decisao'));
                const dd2 = fora ? fora.querySelector('dd') : null, dt2 = dd2 ? dd2.previousElementSibling : null;
                return {pares, fora: dd2 ? {ladoALado: Math.abs(r(dd2).top - r(dt2).top) <= 2, ddLeft: r(dd2).left, dtRight: r(dt2).right} : null};
            }""")
        finally:
            b.close()
    assert [p["dt"] for p in m["pares"]][:2] == ["Justificativa", "Motivo"]
    for par in m["pares"]:
        assert par["ddW"] >= par["fichaW"] - 1, par                                  # o texto na largura toda da ficha
        assert par["ddTop"] >= par["dtBottom"] - 1, par                               # o rótulo em cima
    assert m["fora"] and m["fora"]["ladoALado"] and m["fora"]["ddLeft"] >= m["fora"]["dtRight"], m["fora"]   # a principal não muda
