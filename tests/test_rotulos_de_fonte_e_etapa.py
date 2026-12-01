"""Textos que saiam sem acento ou como codigo cru: o selo de triagem diz "título e resumo" (com acento) e a coluna Fonte da tabela
de execucoes da triagem de escopo mostra rotulos, nunca "artigo" ou "referencia" crus."""
import re
import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient

from painel import rotulos
from painel.rotas_extras import triagem_escopo as TE
from test_painel import _app, demo  # noqa: F401
from test_painel_triagem_escopo import semear


@pytest.mark.parametrize("bruto, esperado", [
    ("artigo", "Artigos (Google Scholar)"),
    ("web", "Resultados da busca web"),
    ("referencia", "Referências da web"),
    ("artigo,referencia", "Artigos (Google Scholar), Referências da web"),
    ("referencia,web", "Referências da web, Resultados da busca web"),
    ("artigo,artigo", "Artigos (Google Scholar)"),                       # sem repetir
    (" artigo , web ", "Artigos (Google Scholar), Resultados da busca web"),
    ("desconhecida", "desconhecida"),                                     # codigo desconhecido: como veio
    ("artigo,desconhecida", "Artigos (Google Scholar), desconhecida"),
    ("", "—"), (None, "—"), ("  ", "—"), (",", "—"),
])
def test_rotulo_das_fontes(bruto, esperado):
    assert rotulos.rotulo_fontes(bruto) == esperado


def test_um_so_mapa_de_fontes():
    assert rotulos.FONTE_TRIAGEM == {"artigo": "Artigos (Google Scholar)", "web": "Resultados da busca web",
                                     "referencia": "Referências da web"}
    assert TE.FONTES == {"artigo": rotulos.FONTE_TRIAGEM["artigo"], "web": rotulos.FONTE_TRIAGEM["web"]}


def test_a_tabela_usa_a_funcao(monkeypatch, demo, tmp_path):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    semear(copia)
    monkeypatch.setattr(rotulos, "rotulo_fontes", lambda t: f"«{t}»")
    h = TestClient(_app(copia, raw, tmp_path)[0]).get("/triagem-escopo").text
    tabela = h[h.index('id="h-execs"'):]
    assert re.search(r"<td>«[^»]*»</td>", tabela)


def test_tabela_de_execucoes_sem_codigo_cru(demo, tmp_path):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    semear(copia)
    h = TestClient(_app(copia, raw, tmp_path)[0]).get("/triagem-escopo").text
    tabela = h[h.index('id="h-execs"'):h.index("</table>", h.index('id="h-execs"'))]
    celulas = re.findall(r"</th><td>([^<]*)</td>", tabela)
    pedacos = {x.strip() for c in celulas for x in c.split(",")}                 # group_concat junta os codigos com virgula
    assert celulas and not {"artigo", "referencia", "web"} & pedacos, celulas


# ====================== selo de triagem ======================
@pytest.fixture
def cli(demo, tmp_path):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    return TestClient(_app(copia, raw, tmp_path)[0]), copia


def test_selo_com_acento_na_lista_e_no_detalhe(cli):
    c, copia = cli
    lista = c.get("/literatura/artigos").text
    aid = sqlite3.connect(copia).execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    detalhe = c.get(f"/literatura/artigos/{aid}").text
    for h in (lista, detalhe):
        assert "titulo e resumo" not in h
    assert '<th>Triagem (título e resumo)</th>' in lista and "(título e resumo)</span>" not in lista   # a etapa vai no cabeçalho da coluna
