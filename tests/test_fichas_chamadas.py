"""Filtros compactos com fichas (lista de chamadas): na barra, a busca, Execucao, Etapa e Resultado; Provedor e UF em "Mais filtros"
(fechado; aberto sozinho com um deles aplicado). Cada filtro aplicado vira ficha. Os nomes dos parametros e as URLs sao os de hoje."""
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
    return TestClient(_app(banco, raw, tmp_path_factory.mktemp("fichas_chamadas"))[0])


def _form(h):
    return h[h.index('<form class="filtros" method="get" action="/chamadas">'):h.index("</form>")]


def test_mesmos_parametros_de_hoje(cli):
    assert sorted(re.findall(r'name="([a-z_]+)"', _form(cli.get("/chamadas").text))) == sorted(["run", "etapa", "provedor", "uf", "resultado", "q"])


def test_barra_compacta_e_mais_filtros(cli):
    barra, mais = _form(cli.get("/chamadas").text).split('<details class="mais-filtros"', 1)
    assert re.findall(r'name="([a-z_]+)"', barra) == ["q", "run", "etapa", "resultado"]
    assert re.findall(r'name="([a-z_]+)"', mais) == ["provedor", "uf"]
    assert mais.startswith("><summary>Mais filtros</summary>") and '<optgroup label="Bloqueios pelo robots.txt">' in barra


@pytest.mark.parametrize("consulta, aberto", [("", False), ("?etapa=download&resultado=falha", False), ("?uf=SP", True), ("?provedor=demo_scholar", True)])
def test_mais_filtros_abre_so_com_filtro_avancado(cli, consulta, aberto):
    assert ('<details class="mais-filtros" open>' in _form(cli.get("/chamadas" + consulta).text)) is aberto


def test_fichas_com_rotulos_e_links(cli):
    h = cli.get("/chamadas?etapa=download&resultado=robots_inacessivel&uf=SP&p=3").text
    assert _fichas(h) == [
        ("Etapa: download", "/chamadas?uf=SP&amp;resultado=robots_inacessivel", "Remover filtro Etapa"),
        ("Resultado: Bloqueio preventivo (robots.txt indisponível)", "/chamadas?etapa=download&amp;uf=SP", "Remover filtro Resultado"),
        ("UF: SP", "/chamadas?etapa=download&amp;resultado=robots_inacessivel", "Remover filtro UF"),
    ]
    assert '<a class="limpar-filtros" href="/chamadas">Limpar filtros</a>' in h and '<a href="/chamadas">Limpar</a>' not in h


def test_sem_filtro_sem_fichas(cli):
    assert "fichas-filtros" not in cli.get("/chamadas").text
