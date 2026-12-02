"""Paginas que viram vistas de um so item do menu (consolidacao do menu): Execucoes, Chamadas e Comparar continuam nos seus
enderecos, o menu mostra so "Execucoes" (marcado em qualquer uma delas) e cada uma das tres paginas abre com uma barra de
abas para as outras, com a permissao e o banco de cada uma. Paginas de detalhe nao levam a barra."""
import re

import pytest
from fastapi.testclient import TestClient

from painel import navegacao
from test_painel import _app, demo  # noqa: F401
from test_painel_navegacao import _ids, _menu

BARRA_EXECUCOES = ('<nav class="abas vistas" aria-label="Vistas de Execuções"><a href="/execucoes"{a}>Execuções</a>'
                   '<a href="/chamadas"{b}>Chamadas</a><a href="/execucoes/comparar"{c}>Comparar</a></nav>')
ATUAL = ' aria-current="page"'


def test_vistas_declaradas():
    assert navegacao.VISTAS == (
        ("Execuções", (("/execucoes", "Execuções"), ("/chamadas", "Chamadas"), ("/execucoes/comparar", "Comparar"))),)


@pytest.mark.parametrize("caminho, atual", [("/execucoes", "/execucoes"), ("/chamadas", "/chamadas"),
                                            ("/execucoes/comparar", "/execucoes/comparar"), ("/chamadas/", "/chamadas")])
def test_vistas_de_uma_pagina(caminho, atual):
    v = navegacao.vistas(caminho)
    assert v == {"nome": "Execuções", "itens": [
        {"href": "/execucoes", "texto": "Execuções", "atual": atual == "/execucoes"},
        {"href": "/chamadas", "texto": "Chamadas", "atual": atual == "/chamadas"},
        {"href": "/execucoes/comparar", "texto": "Comparar", "atual": atual == "/execucoes/comparar"}]}


@pytest.mark.parametrize("caminho", ["/", "/chamadas/7", "/execucoes/abc", "/execucoes/comparar/x", "/estados", "",
                                     None, "/chamadasX", "/sobre"])
def test_sem_vistas(caminho):
    assert navegacao.vistas(caminho) is None


def test_no_vies_comparar_nao_existe():
    assert navegacao.vistas("/execucoes", banco="vies") == {"nome": "Execuções", "itens": [
        {"href": "/execucoes", "texto": "Execuções", "atual": True},
        {"href": "/chamadas", "texto": "Chamadas", "atual": False}]}
    assert navegacao.vistas("/execucoes/comparar", banco="vies") is None


def test_permissao_de_cada_vista():
    so_execucoes = lambda m, c: c == "/execucoes"
    assert navegacao.vistas("/execucoes", pode=so_execucoes) is None                 # uma vista so: sem barra
    sem_comparar = lambda m, c: c != "/execucoes/comparar"
    assert [i["href"] for i in navegacao.vistas("/chamadas", pode=sem_comparar)["itens"]] == ["/execucoes", "/chamadas"]
    assert navegacao.vistas("/execucoes/comparar", pode=sem_comparar) is None       # a propria pagina proibida: sem barra


def test_vistas_usa_pode_seguir(monkeypatch):
    vistos = []
    monkeypatch.setattr(navegacao, "pode_seguir", lambda h, pode: vistos.append(h) or True)
    navegacao.vistas("/chamadas", pode=lambda m, c: True)
    assert vistos and set(vistos) <= {"/execucoes", "/chamadas", "/execucoes/comparar"}


def test_menu_marca_execucoes_nas_tres():
    for c in ("/execucoes", "/chamadas", "/chamadas/5", "/execucoes/comparar", "/execucoes/abc"):
        marcados = [i["href"] for g in navegacao.grupos(c) for i in g["itens"] if i["atual"]]
        assert marcados == ["/execucoes"], c
    assert [i["href"] for g in navegacao.grupos("/execucoes/comparar", banco="vies") for i in g["itens"] if i["atual"]] == []
    assert "/chamadas" not in navegacao.enderecos() and "/execucoes/comparar" not in navegacao.enderecos()


@pytest.fixture(scope="module")
def cliente(demo, tmp_path_factory):  # noqa: F811
    banco, raw = demo
    app, _ = _app(banco, raw, tmp_path_factory.mktemp("vistas"))
    return TestClient(app), _ids(banco)


@pytest.mark.parametrize("rota, atual", [("/execucoes", "a"), ("/chamadas", "b"), ("/execucoes/comparar", "c"),
                                          ("/chamadas?resultado=falha", "b")])
def test_barra_no_topo_do_conteudo(cliente, rota, atual):
    cli, _ = cliente
    h = cli.get(rota).text
    barra = BARRA_EXECUCOES.format(**{k: (ATUAL if k == atual else "") for k in "abc"})
    assert h.count('class="abas vistas"') == 1
    assert f'<main id="conteudo" tabindex="-1">{barra}' in h
    assert h.index(barra) < h.index("<h1")


def test_paginas_de_detalhe_e_outras_sem_barra(cliente):
    cli, ids = cliente
    for rota in (f"/chamadas/{ids['chamada']}", f"/execucoes/{ids['run']}", "/", "/estados", "/sobre"):
        assert 'class="abas vistas"' not in cli.get(rota).text, rota


def test_menu_renderizado_mostra_so_execucoes(cliente):
    cli, _ = cliente
    for rota in ("/chamadas", "/execucoes/comparar"):
        menu = _menu(cli.get(rota).text)
        hrefs = [h for _, _, links in menu for h, _, _ in links]
        assert "/chamadas" not in hrefs and "/execucoes/comparar" not in hrefs
        assert [h for _, _, links in menu for h, a, _ in links if a] == ["/execucoes"], rota


def test_sem_vistas_na_pagina_404(cliente):
    cli, _ = cliente
    assert 'class="abas vistas"' not in cli.get("/pagina-que-nao-existe").text
