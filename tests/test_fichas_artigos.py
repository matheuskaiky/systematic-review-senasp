"""Filtros compactos com fichas (lista de artigos): na barra, a busca, Decisao, Termo, Relevancia e Ordenar por; os demais em "Mais
filtros" (fechado; aberto sozinho com um avancado aplicado), com a ajuda do filtro Brasil. Cada filtro aplicado vira ficha, menos a
ordenacao, que fica nos links das fichas. Os nomes dos parametros e as URLs sao os de hoje."""
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_fichas_de_filtro import _fichas  # noqa: E402


@pytest.fixture(scope="module")
def cli(demo, tmp_path_factory):  # noqa: F811
    banco, raw = demo
    return TestClient(_app(banco, raw, tmp_path_factory.mktemp("fichas_artigos"))[0])


def _form(h):
    return h[h.index('<form class="filtros" method="get" action="/literatura/artigos">'):h.index("</form>")]


def test_mesmos_parametros_de_hoje(cli):
    assert sorted(re.findall(r'name="([a-z_]+)"', _form(cli.get("/literatura/artigos").text))) == sorted(
        ["q", "decisao", "multi", "termo", "base", "ano_de", "ano_ate", "rel", "brasil", "ordem", "llm"])


def test_barra_compacta_e_mais_filtros(cli):
    barra, mais = _form(cli.get("/literatura/artigos").text).split('<details class="mais-filtros"', 1)
    assert re.findall(r'name="([a-z_]+)"', barra) == ["q", "decisao", "termo", "rel", "ordem"]
    assert re.findall(r'name="([a-z_]+)"', mais) == ["base", "ano_de", "ano_ate", "multi", "brasil", "llm"]
    assert mais.startswith("><summary>Mais filtros</summary>") and "<details" not in mais.split("<summary>Mais filtros</summary>", 1)[1]
    assert barra.index('name="ordem"') < barra.index('<button class="botao" type="submit">Filtrar</button>')


@pytest.mark.parametrize("consulta, aberto", [("", False), ("?decisao=pendente&rel=alta", False), ("?ordem=relevancia", False),
                                              ("?brasil=certo", True), ("?llm=todos", True), ("?ano_de=2020", True), ("?multi=1", True)])
def test_mais_filtros_abre_so_com_filtro_avancado(cli, consulta, aberto):
    assert ('<details class="mais-filtros" open>' in _form(cli.get("/literatura/artigos" + consulta).text)) is aberto


def test_so_a_ordenacao_nao_vira_ficha(cli):
    h = cli.get("/literatura/artigos?ordem=relevancia").text
    assert "fichas-filtros" not in h and "Limpar filtros</a></div>" not in h


def test_fichas_com_rotulos_e_links_que_guardam_a_ordenacao(cli):
    h = cli.get("/literatura/artigos?decisao=pendente&rel=alta&brasil=certo&ordem=relevancia&llm=todos&p=2").text
    assert _fichas(h) == [
        ("Decisão: Pendente", "/literatura/artigos?rel=alta&amp;brasil=certo&amp;ordem=relevancia&amp;llm=todos", "Remover filtro Decisão"),
        ("Relevância: Alta", "/literatura/artigos?decisao=pendente&amp;brasil=certo&amp;ordem=relevancia&amp;llm=todos", "Remover filtro Relevância"),
        ("Brasil: Brasil com certeza", "/literatura/artigos?decisao=pendente&amp;rel=alta&amp;ordem=relevancia&amp;llm=todos", "Remover filtro Brasil"),
        ("Triagem LLM: Todos (inclui excluídos)", "/literatura/artigos?decisao=pendente&amp;rel=alta&amp;brasil=certo&amp;ordem=relevancia",
         "Remover filtro Triagem LLM"),
    ]
    assert '<a class="limpar-filtros" href="/literatura/artigos">Limpar filtros</a>' in h


def test_anos_e_termo_mostram_o_valor_como_veio(cli):
    h = cli.get("/literatura/artigos?ano_de=2020&ano_ate=2024&termo=T99").text
    assert [f[0] for f in _fichas(h)] == ["Termo: T99", "Ano de: 2020", "Ano até: 2024"]


def test_o_link_limpar_antigo_saiu_do_formulario(cli):
    assert '<a href="/literatura/artigos">Limpar</a>' not in cli.get("/literatura/artigos?decisao=pendente").text
