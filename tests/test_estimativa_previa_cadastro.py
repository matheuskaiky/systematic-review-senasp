"""A prévia da página Nova execução paga do `vies` estima o pedido com o cadastro de termos vigente (D207): quando o
cadastro tem ao menos um termo ativo, a função de estimativa recebe `vigente=` com a conversão do domínio
(`cadastro_termos.vigente_do_cadastro`), lida uma só vez por pedido junto com as opções da página. Com o cadastro vazio
ou sem termo ativo, a estimativa é chamada só com os argumentos, como antes."""
import re
import sqlite3
from types import SimpleNamespace

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import cadastro_termos as CT
from dominio.modelos import Termo
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T03:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "consulta um", "pt", "conjunto_A"), Termo("LA2", "consulta dois", "pt", "conjunto_A")),
            "B": (Termo("LB1", "consulta tres", "pt", "conjunto_B"),)}
ESTIMATIVA = SimpleNamespace(chamadas_maximas=2, ja_feitas=0, custo_maximo_usd=0.02)


@pytest.fixture
def p(demo, tmp_path, monkeypatch):  # noqa: F811
    chamadas = []

    def estimar(argumentos, **kw):
        chamadas.append((list(argumentos), kw))
        return ESTIMATIVA

    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: "ABCD2345")
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, copia=copia, chamadas=chamadas)


def _carregar(copia):
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
    finally:
        r.fechar()


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _previa(p, termos="LA1"):
    resp = p.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(p.cli), "comando": "academico", "termos": termos},
                      follow_redirects=False)
    assert resp.status_code == 200, resp.text[:300]
    return resp


def _ler_cadastro(copia):
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    return LeituraPainelSQLite(copia).cadastro_termos()


def test_cadastro_vazio_estima_so_com_os_argumentos(p):
    _previa(p)
    assert len(p.chamadas) == 1 and p.chamadas[0][1] == {}


def test_cadastro_com_termo_ativo_estima_com_o_vigente(p):
    _carregar(p.copia)
    _previa(p)
    esperado = CT.vigente_do_cadastro(*_ler_cadastro(p.copia))
    assert len(p.chamadas) == 1 and list(p.chamadas[0][1]) == ["vigente"]
    lista, por_conjunto, versao = p.chamadas[0][1]["vigente"]
    assert (lista, por_conjunto, versao) == (esperado[0], esperado[1], esperado[2])
    assert [t.id for t in lista] == ["LA1", "LA2", "LB1"] and sorted(por_conjunto) == ["A", "B"]


def test_termo_arquivado_fica_fora_do_vigente(p):
    _carregar(p.copia)
    r = RepositorioSQLite(p.copia)
    try:
        r.arquivar_termo("LA2", "ana", AGORA)
    finally:
        r.fechar()
    _previa(p)
    assert "vigente" in p.chamadas[0][1]
    lista, por_conjunto, versao = p.chamadas[0][1]["vigente"]
    assert [t.id for t in lista] == ["LA1", "LB1"] and versao == CT.vigente_do_cadastro(*_ler_cadastro(p.copia))[2]


def test_sem_termo_ativo_estima_so_com_os_argumentos(p):
    _carregar(p.copia)
    c = sqlite3.connect(p.copia)
    c.execute("UPDATE termos_cadastro SET arquivado = 1")
    c.commit()
    c.close()
    resp = p.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(p.cli), "comando": "academico"}, follow_redirects=False)
    assert (resp.status_code, [kw for _, kw in p.chamadas]) == (200, [{}])        # nenhum termo ativo: como antes


def test_usa_a_conversao_do_dominio(p, monkeypatch):
    _carregar(p.copia)
    marcador = (["marcador"], {"A": ()}, "0123456789ab")                              # versão no formato do domínio
    monkeypatch.setattr(CT, "vigente_do_cadastro", lambda termos, conjuntos: marcador)
    _previa(p)
    assert p.chamadas[0][1] == {"vigente": marcador}


def test_cadastro_lido_uma_vez_por_previa(p, monkeypatch):
    _carregar(p.copia)
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    lidas = []
    real = LeituraPainelSQLite.cadastro_termos
    monkeypatch.setattr(LeituraPainelSQLite, "cadastro_termos", lambda self: lidas.append(1) or real(self))
    _previa(p)
    assert lidas == [1]


def test_cada_previa_le_o_cadastro_de_novo(p):
    _carregar(p.copia)
    _previa(p)
    r = RepositorioSQLite(p.copia)
    try:
        novo = r.criar_termo("A", "criado entre duas prévias", "ana", AGORA)
    finally:
        r.fechar()
    _previa(p, termos=novo)
    assert len(p.chamadas) == 2 and all("vigente" in kw for _, kw in p.chamadas)
    ids = [[t.id for t in kw["vigente"][0]] for _, kw in p.chamadas]
    assert novo not in ids[0] and novo in ids[1] and p.chamadas[0][1]["vigente"][2] != p.chamadas[1][1]["vigente"][2]

