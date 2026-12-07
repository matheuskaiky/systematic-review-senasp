"""Toda caixa recolhível do painel mostra a seta de ícone (a mesma das gavetas da UX-45), nunca o triângulo do navegador; a
caixa cujo título é um botão (`summary.botao`) não ganha seta."""
import json
import sqlite3

import pytest

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

MEDIR = """() => [...document.querySelectorAll('details > summary')].map(s => {
    const cs = getComputedStyle(s), antes = getComputedStyle(s, '::before');
    const cru = cs.display === 'list-item' && cs.listStyleType !== 'none';
    return {texto: s.textContent.trim().slice(0, 40), botao: s.classList.contains('botao'), cru,
            antes: antes.content, fonte: antes.fontFamily};
})"""


def _paginas(copia, ids):
    con = sqlite3.connect(copia)
    run = con.execute("SELECT run_id FROM execucoes WHERE comando LIKE 'classificar%' AND config_json IS NOT NULL LIMIT 1").fetchone()[0]
    grupo = next(iter(ids.values())) if isinstance(ids, dict) and ids else None
    return ["/termos", f"/execucoes/{run}?configuracao=1", "/literatura/referencias", "/literatura/matriz", "/metodologia",
            "/analises", f"/acompanhar/{run}", "/", "/admin/grupos"] + ([f"/admin/grupos/{grupo}"] if grupo else [])


def _medir(cli, caminhos, largura=1366):
    from playwright.sync_api import sync_playwright

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    saida = {}
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            for caminho in caminhos:
                pg = b.new_page(viewport={"width": largura, "height": 900})
                pg.route("**/*", rota)
                pg.goto(f"http://testserver{caminho}")
                pg.evaluate("document.fonts.ready")
                saida[caminho] = pg.evaluate(MEDIR)
                pg.close()
        finally:
            b.close()
    return saida


def test_toda_gaveta_com_a_seta_de_icone(demo, tmp_path):  # noqa: F811
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    from test_criar_conjunto import AGORA, INICIAIS
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)                                      # a página Termos com conjuntos e ações
    finally:
        r.fechar()
    sem_login = _medir(cli, ["/entrar"])
    _entrar(cli, "chefe")
    grupos = {g["nome"]: g["grupo_id"] for g in contas.grupos()}
    medidas = {**sem_login, **_medir(cli, _paginas(copia, grupos))}
    textos = [m["texto"] for itens in medidas.values() for m in itens]
    for esperado in ("Editar descrição", "Configuração desta execução", "Prompt de sistema", "Baixar", "+ Nova coluna"):
        assert any(x.startswith(esperado) for x in textos), esperado             # a página do teste tem cada caso
    vistas = 0
    for caminho, itens in medidas.items():
        for m in itens:
            vistas += 1
            assert not m["cru"], (caminho, m)                                   # nunca o triângulo do navegador
            if m["botao"]:
                assert m["antes"] in ("none", "normal"), (caminho, m)          # título-botão: sem seta
            else:
                assert m["antes"] not in ("none", "normal"), (caminho, m)      # toda outra gaveta tem uma seta
    assert vistas >= 15, medidas
