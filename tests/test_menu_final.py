"""Menu final do painel (decisão 65, D179): Início como link solto no topo e quatro grupos — Secretarias estaduais,
Literatura, Análises e Auditoria —, iguais nos dois bancos e filtrados como antes pelo banco e pela permissão; um grupo
sem nenhum item visível não aparece."""
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from painel import navegacao as N
from test_painel import _app, demo  # noqa: F401

RAIZ = pathlib.Path(__file__).resolve().parent.parent

REAL = [
    ("inicio", "Início", [("/", "Início")]),
    ("secretarias", "Secretarias estaduais", [("/estados", "Estados"), ("/achados", "Achados"),
                                              ("/solucoes", "Soluções conhecidas"), ("/buscar-texto", "Buscar no texto")]),
    ("literatura", "Literatura", [("/literatura/artigos", "Obras"), ("/literatura/buscar", "Buscar"),
                                  ("/literatura/prisma", "PRISMA"), ("/literatura", "Visão da literatura")]),
    ("analises", "Análises", [("/analises", "Análises"), ("/triagem-escopo", "Qualidade do modelo"),
                              ("/acompanhar", "Acompanhar execuções")]),
    ("auditoria", "Auditoria", [("/execucoes", "Execuções"), ("/metodologia", "Metodologia"), ("/sobre", "Glossário")]),
]
VIES = [
    ("inicio", "Início", [("/", "Início")]),
    ("literatura", "Literatura", [("/literatura/artigos", "Obras"), ("/literatura/buscar", "Buscar"),
                                  ("/literatura/prisma", "PRISMA"), ("/termos", "Termos"), ("/literatura", "Visão da literatura")]),
    ("analises", "Análises", [("/observatorio", "Observatório"), ("/analises", "Análises"), ("/triagem-escopo", "Qualidade do modelo"),
                              ("/acompanhar", "Acompanhar execuções")]),
    ("auditoria", "Auditoria", [("/execucoes", "Execuções"), ("/metodologia", "Metodologia"), ("/sobre", "Glossário")]),
]


def _resumo(gs):
    return [(g["id"], g["nome"], [(i["href"], i["texto"]) for i in g["itens"]]) for g in gs]


@pytest.mark.parametrize("banco, esperado", [("real", REAL), ("demo", REAL), ("vies", VIES)])
def test_grupos_por_banco(banco, esperado):
    assert _resumo(N.grupos("/x", banco=banco)) == esperado


def test_grupo_sem_item_visivel_nao_aparece():
    assert "secretarias" not in [g["id"] for g in N.grupos("/", banco="vies")]
    sem_secretarias = N.grupos("/", banco="real", pode=lambda metodo, caminho: caminho not in
                               ("/estados", "/achados", "/solucoes", "/buscar-texto"))
    assert [g["id"] for g in sem_secretarias] == ["inicio", "literatura", "analises", "auditoria"]


def test_nada_visivel_nenhum_grupo():
    assert N.grupos("/", banco="real", pode=lambda metodo, caminho: False) == []


@pytest.mark.parametrize("caminho, grupo_aberto, atual", [
    ("/", None, "/"),
    ("/estados/SP", "secretarias", "/estados"),
    ("/revisao/achados", "secretarias", "/achados"),
    ("/solucoes", "secretarias", "/solucoes"),
    ("/buscar-texto", "secretarias", "/buscar-texto"),
    ("/literatura/artigos/3", "literatura", "/literatura/artigos"),
    ("/literatura/matriz", "literatura", "/literatura/artigos"),
    ("/literatura/buscar", "literatura", "/literatura/buscar"),
    ("/literatura", "literatura", "/literatura"),
    ("/literatura/prisma", "literatura", "/literatura/prisma"),
    ("/classificadores", "analises", "/triagem-escopo"),
    ("/chamadas", "auditoria", "/execucoes"),
    ("/execucoes/comparar", "auditoria", "/execucoes"),
    ("/sobre", "auditoria", "/sobre"),
])
def test_grupo_aberto_e_item_atual(caminho, grupo_aberto, atual):
    gs = N.grupos(caminho, banco="real")
    abertos = [g["id"] for g in gs if g["aberto"] and g["id"] != "inicio"]
    assert abertos == ([grupo_aberto] if grupo_aberto else [])
    assert [i["href"] for g in gs for i in g["itens"] if i["atual"]] == [atual]


def test_nova_execucao_fora_da_lista_fixa_do_menu():
    assert "/nova-execucao" not in N.enderecos()                       # o item é condicional (execucao_paga=True)
    assert N.enderecos() == ["/", "/estados", "/achados", "/solucoes", "/buscar-texto", "/literatura/artigos", "/literatura/buscar",
                             "/literatura/prisma", "/termos", "/literatura", "/observatorio", "/analises", "/triagem-escopo", "/acompanhar", "/execucoes",
                             "/metodologia", "/sobre"]


# ---------------------------------------------------------------- a marcação do menu
@pytest.fixture(scope="module")
def cliente_demo(demo, tmp_path_factory):  # noqa: F811
    banco, raw = demo
    return TestClient(_app(banco, raw, tmp_path_factory.mktemp("menu"))[0])


def test_inicio_e_link_solto_antes_dos_grupos(cliente_demo):
    h = cliente_demo.get("/sobre").text
    menu = h.split('<nav class="menu"', 1)[1].split("</nav>", 1)[0]
    assert re.search(r'<ul class="menu-lista menu-inicio" aria-label="Início">\s*<li><a href="/">Início</a></li>\s*</ul>', menu)
    assert 'data-grupo="inicio"' not in menu
    ordem = [menu.index(x) for x in ('class="menu-lista menu-inicio"', '<summary>Secretarias estaduais</summary>',
                                     '<summary>Literatura</summary>', '<summary>Análises</summary>', '<summary>Auditoria</summary>')]
    assert ordem == sorted(ordem)
    assert re.search(r'<details class="menu-grupo" data-grupo="auditoria" open>\s*<summary>Auditoria</summary>', menu)


def test_inicio_atual_na_pagina_inicial(cliente_demo):
    menu = cliente_demo.get("/").text.split('<nav class="menu"', 1)[1].split("</nav>", 1)[0]
    assert '<li><a href="/" aria-current="page">Início</a></li>' in menu
    assert " open>" not in menu


# ---------------------------------------------------------------- ícones dos grupos e do item novo
def test_icones_no_css_publicado():
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    for g in ("secretarias", "literatura", "analises", "auditoria"):
        assert f'.menu-grupo[data-grupo="{g}"] > summary' in css
    assert '.menu-grupo[data-grupo="revisao"]' not in css
    assert ".menu-lista a[href='/literatura/buscar']" in css
    assert ".menu-lista a[href='/termos']" in css
