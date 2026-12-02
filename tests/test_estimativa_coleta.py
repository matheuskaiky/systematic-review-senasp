"""Estimativa sem custo da busca geral: quantas chamadas pagas a execução fará no máximo (e quantas a retomada pula), com
as mesmas chaves de idempotência das etapas. A conferência é feita contra as próprias etapas: a estimativa é o número de
chamadas que elas fazem quando cada página vem cheia."""
import pytest

import config.settings as S
from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import busca_academica, busca_literatura
from aplicacao import estimativa_coleta as E
from dominio.modelos import (ArtigoAcademico, FiltrosAcademicos, FiltrosBusca, PaginaAcademica, RegistroChamada,
                             RespostaBusca, ResultadoWeb, Termo)
from dominio.servicos import chave_filtros_busca, hash_chave
from infra.util import agora
import json
from dataclasses import asdict

FA = FiltrosAcademicos(por_pagina=20)
FW = FiltrosBusca(max_resultados=20, idiomas=("pt",), pais="BR")
T1, T2, T3 = (Termo(f"LA{i}", f"consulta {i}", "pt", "A") for i in (1, 2, 3))


@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "t.db")
    yield repo, BrutoLocal(tmp_path / "raw")
    repo.fechar()


def _run(repo):
    snap = S.snapshot_config()
    return repo.iniciar_execucao("teste", snap["hash"], snap["json"], "teste00", None)


def _reg(erro=None):
    return RegistroChamada(provedor="contado", operacao="x", parametros={}, requisitado_em=agora(), http_status=200,
                           erro=erro, raw=b"{}")


class AcademicoContado:
    """Página cheia por padrão; `n[(termo_id, inicio)]` muda o tamanho; `falhas` = chaves que falham."""
    nome = "contado"

    def __init__(self, n=None, falhas=()):
        self.n, self.falhas, self.pedidos = n or {}, set(falhas), []

    def buscar_pagina(self, termo, inicio, filtros):
        self.pedidos.append((termo.id, inicio))
        if (termo.id, inicio) in self.falhas:
            return PaginaAcademica([], None, _reg("HTTP 500"))
        k = self.n.get((termo.id, inicio), filtros.por_pagina)
        arts = [ArtigoAcademico(f"A {termo.id} {inicio + i}", None, "Autor - Revista, 2023", 2023, "r", i, inicio + i)
                for i in range(k)]
        return PaginaAcademica(arts, 100, _reg())


class BuscaContada:
    nome = "contado"

    def __init__(self, falhas=()):
        self.falhas, self.pedidos = set(falhas), []

    def buscar(self, consulta, filtros):
        self.pedidos.append(consulta.id)
        if consulta.id in self.falhas:
            return RespostaBusca([], _reg("HTTP 500"))
        return RespostaBusca([ResultadoWeb(f"https://exemplo.org/{consulta.id}/1", "t", "s", None, 1)], _reg())


def _acad(amb, termos, paginas, adaptador, run_id=None, filtros=FA):
    repo, bruto = amb
    run_id = run_id or _run(repo)
    busca_academica.executar(repo, bruto, adaptador, run_id, termos, filtros, paginas, [], 0)
    return run_id


def _lit(amb, conjuntos, adaptador, limite=None, run_id=None):
    repo, bruto = amb
    run_id = run_id or _run(repo)
    busca_literatura.executar(repo, bruto, adaptador, run_id, conjuntos, FW, [], 0, limite)
    return run_id


# ---------------------------------------------------------------- chaves: uma só regra

def test_chave_da_pagina_academica():
    esperado = hash_chave("busca_academica", "contado", "LA1", json.dumps(asdict(FA), sort_keys=True), 40)
    assert busca_academica.chave_pagina("contado", "LA1", FA, 40) == esperado


def test_chave_da_consulta_de_literatura():
    esperado = hash_chave("busca_literatura", "contado", "LA1", chave_filtros_busca(FW))
    assert busca_literatura.chave_consulta("contado", "LA1", FW) == esperado


def test_etapas_usam_as_funcoes_de_chave(monkeypatch, amb):
    vistos = []
    monkeypatch.setattr(busca_academica, "chave_pagina", lambda *a: vistos.append(("a",) + a) or f"k{len(vistos)}")
    monkeypatch.setattr(busca_literatura, "chave_consulta", lambda *a: vistos.append(("l",) + a) or f"k{len(vistos)}")
    _acad(amb, [T1], 1, AcademicoContado())
    _lit(amb, [("A", [T2])], BuscaContada())
    assert vistos == [("a", "contado", "LA1", FA, 0), ("l", "contado", "LA2", FW)]


def test_estimativas_usam_as_funcoes_de_chave(monkeypatch, amb):
    vistos = []
    monkeypatch.setattr(busca_academica, "chave_pagina", lambda *a: vistos.append(("a",) + a) or "k")
    monkeypatch.setattr(busca_literatura, "chave_consulta", lambda *a: vistos.append(("l",) + a) or "k")
    E.estimar_academico(amb[0], "contado", [T1], FA, 2)
    E.estimar_literatura(amb[0], "contado", [("A", [T2])], FW)
    assert vistos == [("a", "contado", "LA1", FA, 0), ("a", "contado", "LA1", FA, 20), ("l", "contado", "LA2", FW)]


# ---------------------------------------------------------------- acadêmico: estimativa = chamadas da etapa

def test_academico_execucao_nova(amb):
    est = E.estimar_academico(amb[0], "contado", [T1, T2], FA, 3)
    a = AcademicoContado()
    _acad(amb, [T1, T2], 3, a)
    assert est == E.Estimativa(chamadas_maximas=6, ja_feitas=0, custo_maximo_usd=None) and len(a.pedidos) == 6


def test_academico_pagina_incompleta_a_estimativa_e_o_maximo(amb):
    est = E.estimar_academico(amb[0], "contado", [T1, T2], FA, 3)
    a = AcademicoContado(n={("LA1", 0): 5})
    _acad(amb, [T1, T2], 3, a)
    assert est.chamadas_maximas == 6 and len(a.pedidos) == 4          # pior caso: toda página cheia


@pytest.mark.parametrize("primeira, esperado, ja", [
    (AcademicoContado(), 4, 2),                                       # p1 de cada termo feita e cheia: faltam p2 e p3
    (AcademicoContado(n={("LA1", 0): 5}), 2, 2),                      # p1 de LA1 incompleta: LA1 acabou (C8)
    (AcademicoContado(falhas={("LA1", 0)}), 5, 1),                    # falha não conta como feita: LA1 inteiro de novo
])
def test_academico_retomada(amb, primeira, esperado, ja):
    run = _acad(amb, [T1, T2], 1, primeira)
    est = E.estimar_academico(amb[0], "contado", [T1, T2], FA, 3, retomar=run)
    a = AcademicoContado()
    _acad(amb, [T1, T2], 3, a, run_id=run)
    assert (est.chamadas_maximas, est.ja_feitas) == (esperado, ja) and len(a.pedidos) == esperado


def test_academico_retomada_com_n_retornados_desconhecido_segue(amb):
    run = _acad(amb, [T1], 1, AcademicoContado(n={("LA1", 0): 5}))
    amb[0].conn.execute("UPDATE chamadas SET n_retornados = NULL")
    amb[0].conn.commit()
    est = E.estimar_academico(amb[0], "contado", [T1], FA, 3, retomar=run)
    a = AcademicoContado()
    _acad(amb, [T1], 3, a, run_id=run)
    assert (est.chamadas_maximas, est.ja_feitas) == (2, 1) and len(a.pedidos) == 2


def test_academico_outra_execucao_nao_conta(amb):
    """Só a execução retomada pula chaves: uma execução nova pede tudo de novo, mesmo com as mesmas páginas no banco."""
    _acad(amb, [T1], 2, AcademicoContado())
    est = E.estimar_academico(amb[0], "contado", [T1], FA, 2)
    assert est == E.Estimativa(2, 0, None)


def test_academico_filtro_diferente_muda_a_chave(amb):
    run = _acad(amb, [T1], 2, AcademicoContado())
    est = E.estimar_academico(amb[0], "contado", [T1], FiltrosAcademicos(idioma_resultados="lang_pt"), 2, retomar=run)
    assert est == E.Estimativa(2, 0, None)


@pytest.mark.parametrize("termos, paginas, esperado", [([], 3, 0), ([T1], 1, 1), ([T1, T2, T3], 2, 6)])
def test_academico_contagens(amb, termos, paginas, esperado):
    assert E.estimar_academico(amb[0], "contado", termos, FA, paginas).chamadas_maximas == esperado


def test_academico_retomar_desconhecido_e_como_novo(amb):
    assert E.estimar_academico(amb[0], "contado", [T1], FA, 2, retomar="20990101_000000_abcdef") == E.Estimativa(2, 0, None)


# ---------------------------------------------------------------- literatura: estimativa = chamadas da etapa

@pytest.mark.parametrize("limite, esperado", [(None, 3), (0, 3), (1, 1), (2, 2), (3, 3), (9, 3)])
def test_literatura_execucao_nova(amb, limite, esperado):
    conj = [("A", [T1, T2]), ("B", [T3])]
    est = E.estimar_literatura(amb[0], "contado", conj, FW, limite=limite)
    b = BuscaContada()
    _lit(amb, conj, b, limite=limite)
    assert est == E.Estimativa(esperado, 0, None) and len(b.pedidos) == esperado


@pytest.mark.parametrize("falhas, limite, esperado, ja", [
    ((), 2, 0, 2),                    # o --limite vale para a execução inteira
    ((), None, 1, 2),
    (("LA2",), 2, 1, 1),              # a falha já conta no limite, mas é repetida
    (("LA2",), None, 2, 1),
    (("LA1", "LA2"), 2, 2, 0),
])
def test_literatura_retomada(amb, falhas, limite, esperado, ja):
    conj = [("A", [T1, T2, T3])]
    run = _lit(amb, conj, BuscaContada(falhas=falhas), limite=2)
    est = E.estimar_literatura(amb[0], "contado", conj, FW, limite=limite, retomar=run)
    b = BuscaContada()
    _lit(amb, conj, b, limite=limite, run_id=run)
    assert (est.chamadas_maximas, est.ja_feitas) == (esperado, ja) and len(b.pedidos) == esperado


def test_literatura_sem_conjuntos(amb):
    assert E.estimar_literatura(amb[0], "contado", [], FW) == E.Estimativa(0, 0, None)


# ---------------------------------------------------------------- custo

@pytest.mark.parametrize("preco, custo", [(None, None), (0.005, 0.015), (0.0, 0.0), (0.001, 0.003), (0, 0.0), (1, 3.0)])
def test_custo_maximo(amb, preco, custo):
    for est in (E.estimar_literatura(amb[0], "contado", [("A", [T1, T2, T3])], FW, preco_por_chamada_usd=preco),
                E.estimar_academico(amb[0], "contado", [T1], FA, 3, preco_por_chamada_usd=preco)):
        assert est.custo_maximo_usd == custo
        assert custo is None or type(est.custo_maximo_usd) is float               # preço inteiro também dá float


def test_custo_zero_chamadas(amb):
    assert E.estimar_academico(amb[0], "contado", [], FA, 3, preco_por_chamada_usd=0.005).custo_maximo_usd == 0.0


# ---------------------------------------------------------------- só lê

def test_estimar_nao_grava_nada(amb):
    run_l = _lit(amb, [("A", [T1])], BuscaContada())
    run_a = _acad(amb, [T1, T2], 1, AcademicoContado(n={("LA1", 0): 5}))         # passa pelo ramo C8
    antes = amb[0].conn.total_changes
    E.estimar_literatura(amb[0], "contado", [("A", [T1, T2])], FW, limite=1, retomar=run_l)
    assert E.estimar_academico(amb[0], "contado", [T1, T2], FA, 3, retomar=run_a) == E.Estimativa(2, 2, None)
    assert amb[0].conn.total_changes == antes and amb[0].conn.in_transaction is False


class RepoQueNaoPodeSerLido:
    def __getattr__(self, nome):
        raise AssertionError(f"execução nova não lê o banco ({nome})")


@pytest.mark.parametrize("retomar", [None, ""])
def test_execucao_nova_nao_le_o_banco(retomar):
    repo = RepoQueNaoPodeSerLido()
    assert E.estimar_academico(repo, "contado", [T1, T2], FA, 2, retomar=retomar) == E.Estimativa(4, 0, None)
    assert E.estimar_literatura(repo, "contado", [("A", [T1, T2])], FW, limite=1, retomar=retomar) == E.Estimativa(1, 0, None)
