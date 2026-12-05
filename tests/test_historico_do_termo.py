"""Histórico de cada termo do cadastro do `vies` na página do termo (plano do RD33, seção 1: quem fez, quando, o texto antes
e o texto depois). Os nomes aparecem só para quem tem `ver_nomes_revisores`, como nos outros históricos do painel; para os
demais, a pessoa aparece como "Editor". Consulta livre não tem histórico de cadastro."""
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T11:00:00+00:00"
DEPOIS = "2026-12-05T14:30:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),),
            "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),)}
CARTAO = '<article class="cartao">\n  <h2>Histórico do termo</h2>'


def _sql(copia, sql, args=()):
    c = sqlite3.connect(copia)
    try:
        r = c.execute(sql, args).fetchall()
        c.commit()
        return r
    finally:
        c.close()


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
        r.corrigir_termo("LA1", "IA <generativa>", "ana", DEPOIS)
        r.arquivar_termo("LA1", "rui", DEPOIS)
        r.reativar_termo("LA1", "rui", DEPOIS)
    finally:
        r.fechar()
    return cli, contas, ids, copia


def _grupo(contas, perms):
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Executa")
    contas.definir_permissoes(gid, {"ver_painel"} | set(perms))


def _itens(t):
    assert CARTAO in t
    bloco = t.split(CARTAO)[1].split("</article>")[0]
    return [re.sub(r"\s+", " ", x).strip() for x in re.findall(r"<li>(.*?)</li>", bloco, re.S)]


# ---------------------------------------------------------------- leitura
def test_leitura_em_ordem_e_so_do_codigo(p):
    cli, contas, ids, copia = p
    h = LeituraPainelSQLite(copia).historico_cadastro("termo", "LA1")
    assert [(x["acao"], x["texto_antes"], x["texto_depois"], x["usuario"], x["em"]) for x in h] == [
        ("carga", None, "inteligência artificial", "sistema", AGORA),
        ("corrigir", "inteligência artificial", "IA <generativa>", "ana", DEPOIS),
        ("arquivar", None, None, "rui", DEPOIS),
        ("reativar", None, None, "rui", DEPOIS)]
    assert LeituraPainelSQLite(copia).historico_cadastro("termo", "LZ9") == []
    assert LeituraPainelSQLite(copia).historico_cadastro("conjunto", "LA1") == []


def test_leitura_sem_tabela_e_lista_vazia(tmp_path):
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).historico_cadastro("termo", "LA1") == []


# ---------------------------------------------------------------- página
def test_com_nomes(p):
    cli, contas, ids, copia = p
    _grupo(contas, {"ver_nomes_revisores"})
    _entrar(cli, "maria")
    t = cli.get("/termos/LA1").text
    assert t.count(CARTAO) == 1
    assert _itens(t) == [
        "<strong>sistema</strong> · 05/12/2026 11:00 · carga inicial: «inteligência artificial»",
        "<strong>ana</strong> · 05/12/2026 14:30 · correção: «inteligência artificial» → «IA &lt;generativa&gt;»",
        "<strong>rui</strong> · 05/12/2026 14:30 · arquivamento",
        "<strong>rui</strong> · 05/12/2026 14:30 · reativação"]


def test_sem_nomes_aparece_editor(p):
    cli, contas, ids, copia = p
    _grupo(contas, set())
    _entrar(cli, "maria")
    itens = _itens(cli.get("/termos/LA1").text)
    assert [i.split("</strong>")[0] for i in itens] == ["<strong>Editor"] * 4
    t = cli.get("/termos/LA1").text
    assert ">ana<" not in t and ">rui<" not in t


def test_cartao_depois_das_referencias(p):
    cli, contas, ids, copia = p
    _grupo(contas, set())
    _entrar(cli, "maria")
    t = cli.get("/termos/LA1").text
    assert CARTAO in t and t.index("<h2>Referências") < t.index(CARTAO)


def test_criacao_e_promocao(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        lx = r.registrar_termo_temporario("vigilância algorítmica", run, AGORA)
        promovido = r.criar_termo("B", "vigilância algorítmica", "ana", AGORA)
        novo = r.criar_termo("A", "policiamento preditivo", "ana", AGORA)
    finally:
        r.fechar()
    _grupo(contas, {"ver_nomes_revisores"})
    _entrar(cli, "maria")
    assert _itens(cli.get(f"/termos/{promovido}").text) == [
        f"<strong>ana</strong> · 05/12/2026 11:00 · criação a partir da consulta livre {lx}: «vigilância algorítmica»"]
    assert _itens(cli.get(f"/termos/{novo}").text) == [
        "<strong>ana</strong> · 05/12/2026 11:00 · criação: «policiamento preditivo»"]


def test_consulta_livre_nao_tem_historico(p):
    cli, contas, ids, copia = p
    r = RepositorioSQLite(copia)
    try:
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        lx = r.registrar_termo_temporario("consulta livre", run, AGORA)
    finally:
        r.fechar()
    _grupo(contas, {"ver_nomes_revisores"})
    _entrar(cli, "maria")
    assert "Histórico do termo" not in cli.get(f"/termos/{lx}").text


def test_termo_sem_historico_nao_mostra_cartao(p):
    cli, contas, ids, copia = p
    _sql(copia, "DELETE FROM historico_termos WHERE codigo = 'LB1'")
    _grupo(contas, {"ver_nomes_revisores"})
    _entrar(cli, "maria")
    assert "Histórico do termo" not in cli.get("/termos/LB1").text


def test_uma_leitura_por_pagina(p, monkeypatch):
    cli, contas, ids, copia = p
    _grupo(contas, set())
    _entrar(cli, "maria")
    vistos = []
    real = LeituraPainelSQLite.historico_cadastro
    monkeypatch.setattr(LeituraPainelSQLite, "historico_cadastro", lambda self, a, c: vistos.append((a, c)) or real(self, a, c))
    cli.get("/termos/LA1")
    assert vistos == [("termo", "LA1")]


def test_formatacao_da_data_e_a_do_painel(p, monkeypatch):
    from painel import formatacao
    cli, contas, ids, copia = p
    _grupo(contas, set())
    _entrar(cli, "maria")
    monkeypatch.setattr(formatacao, "data_hora", lambda iso: "DATA")
    assert all(" · DATA · " in i for i in _itens(cli.get("/termos/LA1").text))
