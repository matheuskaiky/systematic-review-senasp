"""Escopo de cada execução (busca geral, busca estadual, triagem de escopo ou outro comando), deduzido do comando gravado, e o
filtro por escopo na lista de execuções."""
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import escopo_execucao as E
from test_autenticacao import painel  # noqa: F401
from test_custos_nas_paginas import clis  # noqa: F401
from test_links_por_permissao import _corpo
from test_painel import cliente_demo, demo  # noqa: F401

ESCOPOS = {"geral": "Busca geral", "estadual": "Busca estadual", "triagem": "Triagem de escopo", "outro": "Outros comandos"}
VAZIO_FILTRO = '<p class="vazio">Nenhuma execução neste escopo. <a href="/execucoes">Ver todas</a>.</p>'


# ---------------------------------------------------------------- domínio

def test_escopos_e_rotulos_na_ordem():
    assert E.ESCOPOS_EXECUCAO == ESCOPOS and list(E.ESCOPOS_EXECUCAO) == ["geral", "estadual", "triagem", "outro"]


TABELA = [
    ("academico", "geral"), ("buscar-literatura", "geral"),
    ("busca-web", "estadual"), ("baixar", "estadual"), ("classificar", "estadual"), ("pipeline-uf", "estadual"),
    ("triar-escopo", "triagem"),
    ("academico [simulado]", "geral"), ("buscar-literatura [simulado]", "geral"), ("busca-web [simulado]", "estadual"),
    ("baixar [simulado]", "estadual"), ("classificar [simulado]", "estadual"), ("pipeline-uf [simulado]", "estadual"),
    ("triar-escopo [simulado]", "triagem"),
    ("executar-pedido", "outro"), ("matriz-preencher", "outro"), ("exportar", "outro"), ("estimar", "outro"),
    ("", "outro"), ("   ", "outro"), (" academico", "outro"), ("academico ", "outro"), ("ACADEMICO", "outro"),
    ("Academico", "outro"), ("academico[simulado]", "outro"), ("academico [simulado] [simulado]", "outro"),
    ("academico [SIMULADO]", "outro"), (" [simulado]", "outro"), ("[simulado]", "outro"), ("acadêmico", "outro"),
    ("academico\n", "outro"), ("busca_web", "outro"),
    (None, "outro"), (5, "outro"), (1.5, "outro"), (True, "outro"), (["academico"], "outro"), ({"academico": 1}, "outro"),
    (b"academico", "outro"),
]


@pytest.mark.parametrize("comando,esperado", TABELA, ids=[repr(c)[:40] for c, _ in TABELA])
def test_escopo_do_comando(comando, esperado):
    assert E.escopo_do_comando(comando) == esperado


# ---------------------------------------------------------------- página

def _run(copia, comando):
    repo = RepositorioSQLite(copia)
    try:
        return repo.iniciar_execucao(comando, "h" * 12, "{}", None)
    finally:
        repo.fechar()


def _comandos(copia):
    con = sqlite3.connect(copia)
    try:
        return dict(con.execute("SELECT run_id, comando FROM execucoes").fetchall())
    finally:
        con.close()


def _linhas(t):
    """run_id de cada linha da tabela, na ordem."""
    m = re.search(r"<tbody>(.*?)</tbody>", t, re.S)
    return re.findall(r'<tr><td><a href="/execucoes/([^"]+)">', m.group(1)) if m else []


@pytest.fixture
def p(cliente_demo):
    cli, ctx, copia = cliente_demo
    extras = {c: _run(copia, c) for c in ("buscar-literatura [simulado]", "triar-escopo", "matriz-preencher", "pipeline-uf")}
    return cli, copia, extras


FORM = ('<form class="filtros" method="get" action="/execucoes">\n'
        '  <label>Escopo <select name="escopo"><option value="">Todos</option>{opcoes}</select></label>\n'
        '  <button class="botao" type="submit">Filtrar</button>\n'
        '</form>')


def _form(selecionado=None):
    ops = "".join(f'<option value="{k}"{" selected" if k == selecionado else ""}>{r}</option>' for k, r in ESCOPOS.items())
    return FORM.format(opcoes=ops)


def test_sem_filtro_mostra_todas_e_o_formulario(p):
    cli, copia, extras = p
    t = cli.get("/execucoes").text
    ordem = [e["run_id"] for e in LeituraPainelSQLite(copia).execucoes()]
    assert _linhas(t) == ordem and set(ordem) == set(_comandos(copia))      # a ordem da leitura, sem reordenar
    assert _form() in t and 'aria-label="Filtros aplicados"' not in t and VAZIO_FILTRO not in t
    assert t.index(_form()) < t.index("<table>")


@pytest.mark.parametrize("escopo", list(ESCOPOS))
def test_filtro_por_escopo(p, escopo):
    cli, copia, extras = p
    t = cli.get("/execucoes", params={"escopo": escopo}).text
    esperados = [r for r, c in _comandos(copia).items() if E.escopo_do_comando(c) == escopo]
    assert esperados, escopo                                              # o banco do teste tem execuções de todos os escopos
    ordem = [e["run_id"] for e in LeituraPainelSQLite(copia).execucoes()]
    assert _linhas(t) == [r for r in ordem if r in set(esperados)]
    assert _form(escopo) in t
    assert f'<li class="filtro-ficha">Escopo: {ESCOPOS[escopo]} <a class="ficha-remover" href="/execucoes"' in t


def test_ordem_da_lista_nao_muda_com_o_filtro(p):
    cli, copia, extras = p
    todas = _linhas(cli.get("/execucoes").text)
    est = _linhas(cli.get("/execucoes", params={"escopo": "estadual"}).text)
    assert est == [r for r in todas if r in set(est)]


def test_simulado_conta_no_escopo_do_comando(p):
    cli, copia, extras = p
    assert extras["buscar-literatura [simulado]"] in _linhas(cli.get("/execucoes", params={"escopo": "geral"}).text)


@pytest.mark.parametrize("valor", ["xyz", "ESTADUAL", " estadual", "estadual ", "Busca geral", "<b>x</b>", "0", "x" * 500])
def test_escopo_desconhecido_nao_mostra_nenhuma(p, valor):
    cli, copia, extras = p
    r = cli.get("/execucoes", params={"escopo": valor})
    assert r.status_code == 200
    assert _linhas(r.text) == [] and VAZIO_FILTRO in r.text and _form() in r.text
    assert "<b>x</b>" not in r.text


def test_escopo_vazio_e_sem_filtro(p):
    cli, copia, extras = p
    assert _linhas(cli.get("/execucoes", params={"escopo": ""}).text) == _linhas(cli.get("/execucoes").text)


def test_escopo_repetido_vale_o_ultimo(p):
    cli, copia, extras = p
    t = cli.get("/execucoes?escopo=geral&escopo=triagem").text
    assert _linhas(t) == [extras["triar-escopo"]] and _form("triagem") in t


def test_escopo_sem_execucoes_mostra_o_aviso(cliente_demo):
    cli, ctx, copia = cliente_demo                                        # a demonstração não tem triagem de escopo
    t = cli.get("/execucoes", params={"escopo": "triagem"}).text
    assert _linhas(t) == [] and VAZIO_FILTRO in t and _form("triagem") in t
    assert '<a class="botao" href="/execucoes/resultado.xlsx">' in t     # a planilha completa não depende do filtro


def test_banco_sem_execucoes_continua_como_era(cliente_demo, monkeypatch):
    cli, ctx, copia = cliente_demo
    monkeypatch.setattr(LeituraPainelSQLite, "execucoes", lambda self: [])
    for url in ("/execucoes", "/execucoes?escopo=geral"):
        t = cli.get(url).text
        assert "Nenhuma execução registrada." in t and 'name="escopo"' not in t and VAZIO_FILTRO not in t


def test_uma_leitura_da_lista_e_o_escopo_vem_do_dominio(p, monkeypatch):
    cli, copia, extras = p
    chamadas = {"lista": 0}
    orig = LeituraPainelSQLite.execucoes

    def lista(self, *a, **k):
        chamadas["lista"] += 1
        return orig(self, *a, **k)
    monkeypatch.setattr(LeituraPainelSQLite, "execucoes", lista)
    monkeypatch.setattr(E, "escopo_do_comando", lambda c: "triagem" if c == "matriz-preencher" else "outro")
    t = cli.get("/execucoes", params={"escopo": "triagem"}).text
    assert _linhas(t) == [extras["matriz-preencher"]] and chamadas["lista"] == 1


def test_valor_longo_cortado_em_200_caracteres(p):
    cli, copia, extras = p
    t = cli.get("/execucoes", params={"escopo": "x" * 500}).text
    assert '<li class="filtro-ficha">Escopo: ' + "x" * 200 + ' <a class="ficha-remover"' in t and "x" * 201 not in t


def test_repetido_com_o_ultimo_vazio_e_sem_filtro(p):
    cli, copia, extras = p
    t = cli.get("/execucoes?escopo=geral&escopo=").text
    assert _linhas(t) == _linhas(cli.get("/execucoes").text) and _form() in t and 'aria-label="Filtros aplicados"' not in t


def test_modelo_usa_o_macro_das_fichas():
    from pathlib import Path
    s = Path("painel/templates/execucoes.html").read_text(encoding="utf-8")
    assert s.count('{% import "_fichas.html" as f with context %}') == 1
    assert s.splitlines()[1] == '{% import "_fichas.html" as f with context %}'
    assert s.count('{{ f.fichas("/execucoes", filtros, [("escopo", "Escopo", escopos)]) }}') == 1
    assert "filtro-ficha" not in s and "ficha-remover" not in s


@pytest.mark.parametrize("escopo", ["estadual", "geral"])
def test_custo_continua_so_para_ver_custos_com_o_filtro(clis, escopo):  # noqa: F811
    com, sem = (_corpo(clis[g].get("/execucoes", params={"escopo": escopo}).text) for g in ("TecnicoComCustos", "TecnicoSemCustos"))
    assert "<tbody>" in com and "<tbody>" in sem                             # há execuções deste escopo no banco do teste
    assert '<th class="num">Custo</th>' in com and '<th class="num">Custo</th>' not in sem and "US$" not in sem
