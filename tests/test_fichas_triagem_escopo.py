"""Filtros compactos com fichas (triagem de escopo): na barra, Status, Motivo e Termo; Area tematica, Escopo geografico, Confianca e
Conferencia automatica em "Mais filtros" (fechado; aberto sozinho com um deles aplicado). Cada filtro aplicado vira ficha; o link da ficha
e o "Limpar filtros" guardam a fonte, a execucao e o tamanho da pagina e levam a ancora #lista, como o link "Limpar" de hoje."""
import re
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_painel_triagem_escopo import semear  # noqa: E402
from test_fichas_de_filtro import _fichas  # noqa: E402


@pytest.fixture(scope="module")
def cli(demo, tmp_path_factory):  # noqa: F811
    banco, raw = demo
    pasta = tmp_path_factory.mktemp("fichas_triagem")
    copia = pasta / "demo.db"
    shutil.copy(banco, copia)
    semear(copia)
    return TestClient(_app(copia, raw, pasta)[0])


def _form(h):
    return h[h.index('<form class="filtros" method="get" action="/triagem-escopo">'):h.index("</form>", h.index('action="/triagem-escopo"'))]


BASE = "/triagem-escopo?fonte=artigo&status=todos"


def test_mesmos_parametros_de_hoje(cli):
    assert re.findall(r'name="([a-z_]+)"', _form(cli.get(BASE).text)) == [
        "fonte", "status", "categoria_motivo", "termo", "dominio_tematico", "escopo_geografico", "confianca", "valido"]


def test_barra_compacta_e_mais_filtros(cli):
    barra, mais = _form(cli.get(BASE).text).split('<details class="mais-filtros"', 1)
    assert re.findall(r'<select name="([a-z_]+)"', barra) == ["status", "categoria_motivo", "termo"]
    assert re.findall(r'<select name="([a-z_]+)"', mais) == ["dominio_tematico", "escopo_geografico", "confianca", "valido"]
    assert mais.startswith("><summary>Mais filtros</summary>")


@pytest.mark.parametrize("consulta, aberto", [("", False), ("&termo=T+beta", False), ("&confianca=media", True), ("&valido=0", True),
                                              ("&dominio_tematico=saude", True)])
def test_mais_filtros_abre_so_com_filtro_avancado(cli, consulta, aberto):
    assert ('<details class="mais-filtros" open>' in _form(cli.get(BASE + consulta).text)) is aberto


def test_fichas_guardam_fonte_e_ancora(cli):
    h = cli.get(BASE + "&confianca=media&valido=0").text
    assert _fichas(h) == [
        ("Status: todos, inclusive excluídos", "/triagem-escopo?fonte=artigo&amp;confianca=media&amp;valido=0#lista", "Remover filtro Status"),
        ("Confiança: Média", "/triagem-escopo?fonte=artigo&amp;status=todos&amp;valido=0#lista", "Remover filtro Confiança"),
        ("Conferência automática: falhou", "/triagem-escopo?fonte=artigo&amp;status=todos&amp;confianca=media#lista",
         "Remover filtro Conferência automática"),
    ]
    assert '<a class="limpar-filtros" href="/triagem-escopo?fonte=artigo#lista">Limpar filtros</a>' in h


def test_sem_filtro_sem_fichas(cli):
    assert "fichas-filtros" not in cli.get("/triagem-escopo?fonte=artigo").text


def test_outras_listas_continuam_com_o_link_simples(cli):
    """O macro sem `sem` e `limpar` continua gerando o endereco da propria lista (a lista de chamadas)."""
    assert _fichas(cli.get("/chamadas?uf=SP").text) == [("UF: SP", "/chamadas", "Remover filtro UF")]
