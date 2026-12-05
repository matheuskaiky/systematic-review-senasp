"""Painel do `vies`: a prévia grava no pedido a versão do cadastro de termos que a estimativa usou (D207), e a
confirmação recusa, sem disparar nada, quando o cadastro mudou entre a prévia e o código."""
import re
import sqlite3
from types import SimpleNamespace

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import execucao_paga_painel as APP
from dominio import cadastro_termos as CT
from dominio.modelos import Termo
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_confirmacao_execucao_paga import CODIGO, Executor, _confirmar, _csrf, _motivos, _pedido
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T03:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "consulta um", "pt", "conjunto_A"),)}
M = "O cadastro de termos mudou depois da prévia; gere uma nova prévia."


@pytest.fixture
def p(demo, tmp_path, monkeypatch):  # noqa: F811
    executor = Executor()
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=executor,
                                      estimar=lambda a, **kw: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                              custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, copia=copia, executor=executor)


def _carregar(copia):
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
    finally:
        r.fechar()


def _criar_termo(copia):
    r = RepositorioSQLite(copia)
    try:
        r.criar_termo("A", "termo criado depois da prévia", "ana", AGORA)
    finally:
        r.fechar()


def _previa(p):
    r = p.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(p.cli), "comando": "academico"}, follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    return int(re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1))


def _versao(copia, pid):
    c = sqlite3.connect(copia)
    try:
        return c.execute("SELECT versao_cadastro FROM pedidos_execucao_paga WHERE pedido_id = ?", (pid,)).fetchone()[0]
    finally:
        c.close()


def test_previa_grava_a_versao_do_cadastro(p):
    _carregar(p.copia)
    pid = _previa(p)
    assert _versao(p.copia, pid) == CT.vigente_do_cadastro(*LeituraPainelSQLite(p.copia).cadastro_termos())[2]


def test_cadastro_vazio_grava_sem_versao(p):
    assert _versao(p.copia, _previa(p)) is None


def test_sem_termo_ativo_grava_sem_versao(p):
    _carregar(p.copia)
    c = sqlite3.connect(p.copia)
    c.execute("UPDATE termos_cadastro SET arquivado = 1")
    c.commit()
    c.close()
    assert _versao(p.copia, _previa(p)) is None


def test_versao_da_previa_vem_do_vigente(p, monkeypatch):
    _carregar(p.copia)
    monkeypatch.setattr(CT, "vigente_do_cadastro", lambda t, c: (["x"], {"A": ()}, "abcdef012345"))
    assert _versao(p.copia, _previa(p)) == "abcdef012345"                          # a mesma leitura da estimativa


def test_preparar_previa_repassa_a_versao(monkeypatch):
    vistos = []

    class Repo:
        def uso_mensal_execucao_paga(self, **k):
            return {"usuario_usd": 0.0, "pesquisa_usd": 0.0}

        def execucao_paga_em_andamento(self, **k):
            return False

        def criar_pedido_execucao_paga(self, **k):
            vistos.append(k.get("versao_cadastro", "ausente"))
            return 1
    from test_execucao_paga_painel import CFG
    for versao in ("abcdef012345", None):
        APP.preparar_previa(Repo(), argumentos=["academico"], estimar=lambda a: SimpleNamespace(
            chamadas_maximas=1, ja_feitas=0, custo_maximo_usd=0.01), config=CFG, usuario_id=7, login="maria",
            estado_concessao="vigente", limite_concessao_usd=5.0, agora=AGORA, gerar_codigo=lambda: CODIGO,
            gerar_sal=lambda: "0" * 32, versao_cadastro=versao)
    APP.preparar_previa(Repo(), argumentos=["academico"], estimar=lambda a: SimpleNamespace(
        chamadas_maximas=1, ja_feitas=0, custo_maximo_usd=0.01), config=CFG, usuario_id=7, login="maria",
        estado_concessao="vigente", limite_concessao_usd=5.0, agora=AGORA, gerar_codigo=lambda: CODIGO,
        gerar_sal=lambda: "0" * 32)
    assert vistos == ["abcdef012345", None, None]                                  # sem o argumento: None


def test_cadastro_mudou_entre_previa_e_codigo(p):
    _carregar(p.copia)
    pid = _previa(p)
    _criar_termo(p.copia)
    r = _confirmar(p.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and _motivos(r) == [M]
    assert p.executor.chamadas == [] and _pedido(p.copia, pid)[0] == "recusado"


def test_cadastro_igual_confirma_e_dispara(p):
    _carregar(p.copia)
    pid = _previa(p)
    r = _confirmar(p.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and p.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]
