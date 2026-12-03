"""Triagem e matriz gravando no PostgreSQL: `triar-escopo`, `matriz-buscar-documentos` e `matriz-preencher` aceitam
DB_BACKEND=postgres e usam a mesma trava de coleta da busca geral, por um único ajudante. Os testes com PostgreSQL pedem
PG_TESTE_URL."""
import contextlib
import sys

import pytest

import main
from adaptadores import simulados
from composicao import Fabrica
from test_coleta_no_postgres import M_OCUPADO, _cli, _consultar, _repo, pg  # noqa: F401

NOVOS = ("triar-escopo", "matriz-buscar-documentos", "matriz-preencher")


def test_lista_completa():
    assert main.COMANDOS_COLETA_NO_POSTGRES == ("academico", "buscar-literatura") + NOVOS + ("executar-pedido",)


@pytest.mark.parametrize("argv, funcao", [
    (["triar-escopo", "--fonte", "artigos", "--amostra", "1"], "triar_escopo"),
    (["matriz-buscar-documentos", "--limite", "1"], "matriz_buscar_documentos"),
    (["matriz-preencher", "--limite", "1"], "matriz_preencher"),
])
def test_novos_rodam_com_postgres(monkeypatch, argv, funcao):
    vistos = []
    monkeypatch.setattr(main, "banco_do_ambiente", lambda: "postgres")
    monkeypatch.setattr(main, funcao, lambda *a, **k: vistos.append(funcao))
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()
    assert vistos == [funcao]


def test_os_quatro_caminhos_usam_o_mesmo_ajudante(monkeypatch, ambiente_cli):
    """Reuso, não cópia: rodar, triar_escopo e os dois da matriz passam por main._com_trava_de_coleta (aqui no SQLite)."""
    vistos = []

    @contextlib.contextmanager
    def espiao(repo):
        vistos.append(type(repo).__name__)
        yield

    monkeypatch.setattr(main, "_com_trava_de_coleta", espiao)
    for argv in (["academico", "--simulado", "--termos", "T01", "--paginas", "1"],
                 ["triar-escopo", "--simulado", "--fonte", "artigos", "--amostra", "1"],
                 ["matriz-buscar-documentos", "--simulado", "--limite", "1"],
                 ["matriz-preencher", "--simulado", "--limite", "1"]):
        monkeypatch.setattr(sys, "argv", ["main.py", *argv])
        main.main()
    assert vistos == ["RepositorioSQLite"] * 4


def test_ajudante_converte_a_trava_ocupada(monkeypatch):
    from dominio.erros import ColetaEmAndamento

    class Repo:
        @contextlib.contextmanager
        def trava_de_coleta(self):
            raise ColetaEmAndamento()
            yield
    with pytest.raises(SystemExit) as e:
        with main._com_trava_de_coleta(Repo()):
            pass
    assert str(e.value) == M_OCUPADO


# ---------------------------------------------------------------- com PostgreSQL

@pytest.fixture
def pg_com_artigos(pg, monkeypatch):
    monkeypatch.setattr(Fabrica, "triador", property(lambda self: simulados.POR_PORTA["triador"]()))
    monkeypatch.setattr(Fabrica, "fetcher", property(lambda self: simulados.POR_PORTA["fetcher"]()))
    monkeypatch.setattr(Fabrica, "preenchedor_matriz", property(lambda self: simulados.POR_PORTA["preenchedor_matriz"]()))
    _cli(monkeypatch, "academico", "--termos", "T01", "T02", "--paginas", "1")
    return pg


@pytest.mark.parametrize("argv", [
    ["triar-escopo", "--fonte", "artigos", "--amostra", "2"],
    ["matriz-buscar-documentos", "--limite", "1"],
    ["matriz-preencher", "--limite", "1"],
])
def test_rodam_no_postgres(pg_com_artigos, monkeypatch, argv):
    _cli(monkeypatch, *argv)
    assert _consultar(pg_com_artigos, "SELECT comando, status FROM execucoes ORDER BY iniciado_em")[-1] == (argv[0], "concluida")


def test_triagem_grava_no_postgres(pg_com_artigos, monkeypatch):
    _cli(monkeypatch, "triar-escopo", "--fonte", "artigos", "--amostra", "2")
    assert _consultar(pg_com_artigos, "SELECT count(*) FROM triagem_escopo")[0][0] == 2


@pytest.mark.parametrize("argv", [
    ["triar-escopo", "--fonte", "artigos", "--amostra", "1"],
    ["matriz-buscar-documentos", "--limite", "1"],
    ["matriz-preencher", "--limite", "1"],
])
def test_trava_ocupada_recusa_sem_criar_execucao(pg_com_artigos, monkeypatch, argv):
    antes = _consultar(pg_com_artigos, "SELECT count(*) FROM execucoes")[0][0]
    outro, pool = _repo(pg_com_artigos)
    with outro.trava_de_coleta():
        with pytest.raises(SystemExit) as e:
            _cli(monkeypatch, *argv)
        assert str(e.value) == M_OCUPADO
    assert _consultar(pg_com_artigos, "SELECT count(*) FROM execucoes")[0][0] == antes
    pool.close()


# ---------------------------------------------------------------- respostas à revisão da ordem

@pytest.mark.parametrize("argv, modulo, funcao", [
    (["triar-escopo", "--fonte", "artigos", "--amostra", "2"], "aplicacao.triagem_escopo", "executar"),
    (["matriz-buscar-documentos", "--limite", "1"], "aplicacao.matriz", "obter_documentos"),
    (["matriz-preencher", "--limite", "1"], "aplicacao.matriz", "preencher"),
])
def test_trava_dura_a_etapa_e_a_finalizacao(pg_com_artigos, monkeypatch, argv, modulo, funcao):
    import importlib
    from adaptadores.repositorio_postgres import RepositorioPostgres
    from dominio.erros import ColetaEmAndamento
    vistos = []

    def tentar():
        outro, pool = _repo(pg_com_artigos)
        try:
            with outro.trava_de_coleta():
                vistos.append("livre")
        except ColetaEmAndamento:
            vistos.append("ocupada")
        finally:
            pool.close()

    m = importlib.import_module(modulo)
    original, original_fim = getattr(m, funcao), RepositorioPostgres.finalizar_execucao

    def etapa(*a, **k):
        tentar()
        return original(*a, **k)

    def finalizar(self, *a, **k):
        r = original_fim(self, *a, **k)
        tentar()
        return r
    monkeypatch.setattr(m, funcao, etapa)
    monkeypatch.setattr(RepositorioPostgres, "finalizar_execucao", finalizar)
    _cli(monkeypatch, *argv)
    tentar()
    assert vistos == ["ocupada", "ocupada", "livre"]


@pytest.mark.parametrize("argv, metodos", [
    (["triar-escopo", "--fonte", "artigos", "--amostra", "1"], ()),
    (["triar-escopo", "--fonte", "artigos", "--amostra", "1", "--estimar"], ()),    # a prévia também espera a trava
    (["matriz-buscar-documentos", "--limite", "1"], ("artigos_para_buscar_documento",)),
    (["matriz-preencher", "--limite", "1"], ("garantir_colunas_fixas", "artigos_da_matriz")),
])
def test_com_a_trava_ocupada_nada_e_selecionado_nem_gravado(pg_com_artigos, monkeypatch, argv, metodos):
    """A trava vem antes da seleção dos itens e de qualquer gravação (seleção velha não vira tentativa repetida)."""
    from adaptadores.repositorio_postgres import RepositorioPostgres
    from aplicacao import triagem_escopo
    chamados = []
    for nome in metodos:
        monkeypatch.setattr(RepositorioPostgres, nome, lambda self, *a, _n=nome, **k: chamados.append(_n) or [])
    monkeypatch.setattr(triagem_escopo, "selecionar", lambda *a, **k: chamados.append("selecionar") or ([], {}))
    outro, pool = _repo(pg_com_artigos)
    with outro.trava_de_coleta():
        with pytest.raises(SystemExit):
            _cli(monkeypatch, *argv)
    assert chamados == []
    pool.close()
