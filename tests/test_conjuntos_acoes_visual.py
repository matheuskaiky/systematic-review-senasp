"""Ações de cada conjunto da página Termos numa linha discreta, e o conjunto sem termos com uma frase no lugar da tabela
vazia (UX-61c)."""
import re
from pathlib import Path

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from test_criar_conjunto import AGORA, _dar, p  # noqa: F401
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _nunca_abre_o_data_real  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
T_VAZIO = '<p class="vazio">Nenhum termo neste conjunto.</p>'
REGRAS = [
    ".conjunto-acoes { display: flex; flex-wrap: wrap; align-items: center; gap: var(--esp-1) var(--esp-3); margin: var(--esp-2) 0 0; }",
    ".conjunto-acoes form { margin: 0; }",
    ".editar-descricao > summary { font-size: var(--fs-sm); color: var(--texto-suave); cursor: pointer; }",
    ".editar-descricao[open] { flex-basis: 100%; }",
    ".editar-descricao form { display: flex; flex-wrap: wrap; align-items: center; gap: var(--esp-2); margin: var(--esp-2) 0 0; }",
    ".editar-descricao input[type=\"text\"] { flex: 1 1 16rem; min-width: 0; }",
]


def _com_vazio(copia):
    r = RepositorioSQLite(copia)
    try:
        return r.criar_conjunto("Conjunto ainda sem termos", "ana", AGORA)
    finally:
        r.fechar()


def _secao(t, nome):
    m = re.search(rf'<section class="conjunto-termos" id="conjunto-{nome}">(.*?)</section>', t, re.S)
    assert m, nome
    return m.group(1)


# ---------------------------------------------------------------- marcação
@pytest.mark.parametrize("editor", [True, False])
def test_conjunto_sem_termos_sem_tabela(p, editor):  # noqa: F811
    cli, contas, ids, copia = p
    vazio = _com_vazio(copia)
    _dar(contas, sim=editor)
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    s = _secao(t, vazio)
    assert f'id="termos-{vazio}"' not in s and T_VAZIO in s
    assert s.index("</header>") < s.index(T_VAZIO)
    a = _secao(t, "A")
    assert '<table id="termos-A">' in a and T_VAZIO not in a


# ---------------------------------------------------------------- folha de estilo
def test_regras_na_fonte_e_na_folha_gerada():
    fonte = (RAIZ / "design" / "src" / "painel" / "30_componentes.css").read_text(encoding="utf-8")
    gerada = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    for regra in REGRAS:
        assert regra in fonte, regra
        seletor = regra.split(" {")[0]
        assert seletor in gerada, seletor
    i = fonte.index(".acao-linha:hover, .acao-linha:focus-visible")
    assert fonte.index(REGRAS[0]) > i                                     # bloco próprio, depois das ações de linha


# ---------------------------------------------------------------- no navegador
def _abrir(cli, largura, js=None):
    from playwright.sync_api import sync_playwright

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/termos")
            if js:
                pg.evaluate(js)
            return pg.evaluate("""() => {
                const cab = document.querySelector('#conjunto-A .conjunto-cabecalho');
                const sum = cab.querySelector('.editar-descricao > summary');
                const bot = cab.querySelector('.conjunto-acoes form .acao-linha');
                const det = cab.querySelector('.editar-descricao');
                const inp = det.querySelector('input[type="text"]');
                const sal = det.querySelector('button');
                const r = e => e.getBoundingClientRect();
                return {sumTop: r(sum).top, sumH: r(sum).height, botTop: r(bot).top, botH: r(bot).height,
                        sumFs: getComputedStyle(sum).fontSize, botFs: getComputedStyle(bot).fontSize,
                        detW: r(det).width, acoesW: r(cab.querySelector('.conjunto-acoes')).width,
                        inpTop: r(inp).top, inpH: r(inp).height, salTop: r(sal).top, salH: r(sal).height,
                        aberto: det.open, rolagem: document.documentElement.scrollWidth};
            }""")
        finally:
            b.close()


@pytest.mark.parametrize("largura", [1366, 390])
def test_acoes_numa_linha(p, largura):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    m = _abrir(cli, largura)
    assert abs((m["sumTop"] + m["sumH"] / 2) - (m["botTop"] + m["botH"] / 2)) <= 3, m      # lado a lado, centros alinhados
    assert m["sumFs"] == m["botFs"], m                                                       # o mesmo tamanho de letra
    assert m["rolagem"] <= largura, m


@pytest.mark.parametrize("largura", [1366, 390])
def test_editar_aberto_ocupa_a_linha(p, largura):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    m = _abrir(cli, largura, "document.querySelector('#conjunto-A .editar-descricao').open = true")
    assert m["aberto"]
    assert abs(m["detW"] - m["acoesW"]) <= 1, m                                              # a gaveta aberta toma a linha toda
    assert abs((m["inpTop"] + m["inpH"] / 2) - (m["salTop"] + m["salH"] / 2)) <= 3, m        # campo e Salvar lado a lado
    assert m["rolagem"] <= largura, m
