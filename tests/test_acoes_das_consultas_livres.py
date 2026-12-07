"""Célula de ações das consultas livres da página Termos numa linha: a lista de conjuntos na largura do conteúdo, o botão
"Pôr no conjunto" ao lado dela e "Dispensar" em seguida (UX-61d)."""
from pathlib import Path

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from test_criar_conjunto import AGORA, INICIAIS
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
REGRAS = [
    "#termos-livres td > form { display: inline-flex; align-items: center; gap: var(--esp-2); margin: 0 var(--esp-3) 0 0; vertical-align: middle; }",
    "#termos-livres .por-no-conjunto select { width: auto; }",
    "#termos-livres td:last-child { white-space: nowrap; }",
]


def test_regras_na_fonte():
    fonte = (RAIZ / "design" / "src" / "painel" / "30_componentes.css").read_text(encoding="utf-8")
    gerada = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    i = fonte.index(".editar-descricao input[type=\"text\"] { flex: 1 1 16rem; min-width: 0; }")
    for regra in REGRAS:
        assert regra in fonte, regra
        assert fonte.index(regra) > i                                             # logo depois das regras dos conjuntos
        assert regra.split(" {")[0] in gerada


@pytest.mark.parametrize("largura", [1366, 390])
def test_acoes_numa_linha(demo, tmp_path, largura):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
        r.registrar_termo_temporario("policiamento preditivo Brasil", "run-1", AGORA)
    finally:
        r.fechar()
    _entrar(cli, "chefe")

    def rota(route):
        res = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=res.status_code, body=res.content, headers=dict(res.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/termos")
            m = pg.evaluate("""() => {
                const td = document.querySelector('#termos-livres tbody tr td:last-child');
                const r = e => e.getBoundingClientRect();
                const sel = td.querySelector('.por-no-conjunto select'), por = td.querySelector('.por-no-conjunto button');
                const dis = td.querySelector('form[action$="/dispensar"] button');
                const c = e => r(e).top + r(e).height / 2;
                return {sel: c(sel), por: c(por), dis: c(dis), selW: r(sel).width, porL: r(por).left, selR: r(sel).right,
                        disL: r(dis).left, porR: r(por).right, rolagem: document.documentElement.scrollWidth};
            }""")
        finally:
            b.close()
    assert abs(m["sel"] - m["por"]) <= 3 and abs(m["por"] - m["dis"]) <= 3, m      # os três na mesma linha
    assert m["porL"] >= m["selR"] and m["disL"] >= m["porR"], m                       # nesta ordem, da esquerda para a direita
    assert m["selW"] <= 120, m                                                        # a lista na largura do conteúdo
    assert m["rolagem"] <= largura, m
