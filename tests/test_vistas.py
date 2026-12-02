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
        ("Execuções", (("/execucoes", "Execuções"), ("/chamadas", "Chamadas"), ("/execucoes/comparar", "Comparar"))),
        ("Qualidade do modelo", (("/triagem-escopo", "Triagem de escopo pelo modelo"),
                                 ("/validacao", "Validação humana da triagem"),
                                 ("/classificadores", "Comparação de classificadores"))),
        ("Achados", (("/achados", "Achados"), ("/revisao/achados", "Revisar achados"))),
        ("Obras", (("/literatura/artigos", "Artigos"), ("/literatura/triagem", "Triar artigos"),
                   ("/literatura/matriz", "Matriz de revisão"), ("/literatura/referencias", "Referências"))))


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


# ---------------------------------------------------------------- Qualidade do modelo
Q = [("/triagem-escopo", "Triagem de escopo pelo modelo"), ("/validacao", "Validação humana da triagem"),
     ("/classificadores", "Comparação de classificadores")]


@pytest.mark.parametrize("banco, caminho, visiveis", [
    ("real", "/triagem-escopo", ["/triagem-escopo", "/classificadores"]),       # validacao so existe no vies
    ("real", "/classificadores", ["/triagem-escopo", "/classificadores"]),
    ("real", "/validacao", None),
    ("vies", "/triagem-escopo", ["/triagem-escopo", "/validacao"]),             # classificadores so existe no real
    ("vies", "/validacao", ["/triagem-escopo", "/validacao"]),
    ("vies", "/classificadores", None),
])
def test_qualidade_do_modelo_por_banco(banco, caminho, visiveis):
    v = navegacao.vistas(caminho, banco=banco)
    if visiveis is None:
        assert v is None
        return
    assert v == {"nome": "Qualidade do modelo", "itens": [
        {"href": h, "texto": t, "atual": h == caminho} for h, t in Q if h in visiveis]}


def test_menu_qualidade_do_modelo():
    itens = {i["href"]: i["texto"] for g in navegacao.grupos("/") for i in g["itens"]}
    assert itens["/triagem-escopo"] == "Qualidade do modelo"
    assert "/validacao" not in navegacao.enderecos() and "/classificadores" not in navegacao.enderecos()
    for banco, c in (("real", "/classificadores"), ("vies", "/validacao"), ("real", "/triagem-escopo")):
        marcados = [i["href"] for g in navegacao.grupos(c, banco=banco) for i in g["itens"] if i["atual"]]
        assert marcados == ["/triagem-escopo"], (banco, c)
    assert [i["href"] for g in navegacao.grupos("/classificadores", banco="vies") for i in g["itens"] if i["atual"]] == []


# ---------------------------------------------------------------- Achados e Obras
OBRAS = [("/literatura/artigos", "Artigos"), ("/literatura/triagem", "Triar artigos"),
         ("/literatura/matriz", "Matriz de revisão"), ("/literatura/referencias", "Referências")]


@pytest.mark.parametrize("banco", ["real", "vies"])
@pytest.mark.parametrize("caminho", ["/literatura/artigos", "/literatura/matriz", "/literatura/referencias"])
def test_obras_nos_dois_bancos(banco, caminho):
    assert navegacao.vistas(caminho, banco=banco) == {"nome": "Obras", "itens": [
        {"href": h, "texto": t, "atual": h == caminho} for h, t in OBRAS]}


def test_achados_so_no_real():
    assert navegacao.vistas("/achados") == {"nome": "Achados", "itens": [
        {"href": "/achados", "texto": "Achados", "atual": True},
        {"href": "/revisao/achados", "texto": "Revisar achados", "atual": False}]}
    assert navegacao.vistas("/achados", banco="vies") is None


def test_fila_so_na_barra_de_quem_decide():
    so_ler = lambda m, c: m == "GET"
    assert [i["href"] for i in navegacao.vistas("/literatura/artigos", pode=so_ler)["itens"]] == [
        "/literatura/artigos", "/literatura/matriz", "/literatura/referencias"]
    assert navegacao.vistas("/achados", pode=so_ler) is None                       # sobra uma vista: sem barra


def test_menu_obras_e_achados():
    itens = {i["href"]: i["texto"] for g in navegacao.grupos("/") for i in g["itens"]}
    assert itens["/literatura/artigos"] == "Obras" and itens["/achados"] == "Achados"
    for h in ("/revisao/achados", "/literatura/triagem", "/literatura/matriz", "/literatura/referencias"):
        assert h not in navegacao.enderecos(), h
    for c, item in (("/literatura/matriz", "/literatura/artigos"), ("/literatura/referencias", "/literatura/artigos"),
                    ("/literatura/referencias/web/3", "/literatura/artigos"), ("/revisao/achados", "/achados")):
        assert [i["href"] for g in navegacao.grupos(c) for i in g["itens"] if i["atual"]] == [item], c


def test_barra_de_obras_na_pagina(cliente):
    cli, _ = cliente
    h = cli.get("/literatura/matriz").text
    barra = h[h.index('<nav class="abas vistas"'):].split("</nav>")[0]
    assert barra == ('<nav class="abas vistas" aria-label="Vistas de Obras"><a href="/literatura/artigos">Artigos</a>'
                     '<a href="/literatura/triagem">Triar artigos</a>'
                     '<a href="/literatura/matriz" aria-current="page">Matriz de revisão</a>'
                     '<a href="/literatura/referencias">Referências</a>')
