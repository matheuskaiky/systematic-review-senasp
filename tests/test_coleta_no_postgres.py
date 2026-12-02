"""Busca geral gravando no PostgreSQL (o Neon é o banco principal do viés): `academico` e `buscar-literatura` aceitam
DB_BACKEND=postgres, gravam as mesmas linhas que no SQLite e rodam uma coleta por vez em cada banco (trava consultiva
de sessão, liberada em erro e em Ctrl+C). Os testes com PostgreSQL pedem PG_TESTE_URL."""
import sys

import pytest

import composicao
import config.settings as S
import main
from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import AcademicoSimulado, BuscaSimulada
from aplicacao import busca_academica
from composicao import Fabrica
from dominio.erros import ColetaEmAndamento

M_OCUPADO = "Outra coleta está em andamento neste banco: tente de novo quando ela terminar."


def test_lista_e_mensagem():
    assert main.COMANDOS_COLETA_NO_POSTGRES == ("academico", "buscar-literatura")
    assert main.M_COLETA_EM_ANDAMENTO == M_OCUPADO


@pytest.mark.parametrize("argv, roda", [
    (["academico", "--banco", "vies", "--paginas", "1"], True),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"], True),
    (["busca-web", "--ufs", "PI", "--limite", "1"], False),
    (["triar-escopo", "--fonte", "artigos", "--amostra", "1"], False),
    (["matriz-buscar-documentos", "--limite", "1"], False),
])
def test_quem_roda_com_postgres(monkeypatch, argv, roda):
    vistos = []
    monkeypatch.setattr(main, "banco_do_ambiente", lambda: "postgres")
    monkeypatch.setattr(main, "rodar", lambda a, etapas: vistos.append(a.cmd))
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    if roda:
        main.main()
        assert vistos == [argv[0]]
    else:
        with pytest.raises(SystemExit) as e:
            main.main()
        assert str(e.value) == f"O comando {argv[0]} roda só no SQLite local: tire DB_BACKEND=postgres do ambiente."


def test_sqlite_trava_nao_faz_nada(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    with r.trava_de_coleta():
        with r.trava_de_coleta():                           # local: um usuário só; nada a travar
            pass
    r.fechar()


# ---------------------------------------------------------------- com PostgreSQL

@pytest.fixture
def pg(pg_url, monkeypatch, ambiente_cli, tmp_path):
    import adaptadores.migrador_postgres as Mg
    Mg.aplicar(pg_url)
    Mg.aplicar(pg_url, esquema="vies")
    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setitem(S.OPCOES["local"], "raiz", tmp_path / "raw")
    monkeypatch.setattr(Fabrica, "academico", property(lambda self: AcademicoSimulado()))
    monkeypatch.setattr(Fabrica, "busca_web", property(lambda self: BuscaSimulada()))
    return pg_url


def _consultar(url, sql, esquema="public"):
    import psycopg
    with psycopg.connect(url) as c:
        c.execute(f"SET search_path TO {esquema}")
        return [tuple(x) for x in c.execute(sql).fetchall()]


def _repo(url, esquema="public"):
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    from adaptadores.repositorio_postgres import RepositorioPostgres
    pool = criar_pool(url, 2, esquema)
    return RepositorioPostgres(pool, chaves_do_banco(pool)), pool


def _cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


def test_fabrica_entrega_o_repositorio_postgres(pg):
    from adaptadores.repositorio_postgres import RepositorioPostgres
    f = Fabrica()
    assert isinstance(f.repo, RepositorioPostgres)
    f.postgres[0].close()


def test_academico_grava_no_postgres_como_no_sqlite(pg, monkeypatch):
    _cli(monkeypatch, "academico", "--termos", "T01", "T02", "--paginas", "1")
    assert _consultar(pg, "SELECT comando, status, commit_git FROM execucoes") == [("academico", "concluida", "teste00")]
    assert _consultar(pg, "SELECT count(*) FROM chamadas")[0][0] == 2
    assert _consultar(pg, "SELECT count(*) FROM artigos")[0][0] == 6


def test_literatura_grava_no_esquema_do_vies(pg, monkeypatch):
    _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "2")
    assert _consultar(pg, "SELECT comando, status FROM execucoes", "vies") == [("buscar-literatura", "concluida")]
    assert _consultar(pg, "SELECT count(*) FROM chamadas", "vies")[0][0] == 2
    assert _consultar(pg, "SELECT count(*) FROM execucoes")[0][0] == 0          # o banco real não foi tocado


def test_segunda_coleta_no_mesmo_banco_e_recusada(pg, monkeypatch):
    outro, pool = _repo(pg)
    with outro.trava_de_coleta():
        with pytest.raises(SystemExit) as e:
            _cli(monkeypatch, "academico", "--termos", "T01", "--paginas", "1")
        assert str(e.value) == M_OCUPADO
    assert _consultar(pg, "SELECT count(*) FROM execucoes")[0][0] == 0            # nenhuma execução criada
    _cli(monkeypatch, "academico", "--termos", "T01", "--paginas", "1")          # liberada: agora roda
    assert _consultar(pg, "SELECT status FROM execucoes") == [("concluida",)]
    pool.close()


def test_trava_de_um_banco_nao_bloqueia_o_outro(pg, monkeypatch):
    outro, pool = _repo(pg, "public")
    with outro.trava_de_coleta():
        _cli(monkeypatch, "buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1")
    assert _consultar(pg, "SELECT status FROM execucoes", "vies") == [("concluida",)]
    pool.close()


@pytest.mark.parametrize("excecao, status", [(RuntimeError("falha da etapa"), "falhou"), (KeyboardInterrupt(), "interrompida")])
def test_trava_e_liberada_em_erro_e_em_ctrl_c(pg, monkeypatch, excecao, status):
    def quebra(*a, **k):
        raise excecao
    monkeypatch.setattr(busca_academica, "executar", quebra)
    try:
        _cli(monkeypatch, "academico", "--termos", "T01", "--paginas", "1")
    except (RuntimeError, KeyboardInterrupt, SystemExit):
        pass
    assert _consultar(pg, "SELECT status FROM execucoes") == [(status,)]
    outro, pool = _repo(pg)
    with outro.trava_de_coleta():                                                # livre de novo
        pass
    pool.close()


def test_trava_ocupada_e_erro_de_dominio(pg):
    a, pa = _repo(pg)
    b, pb = _repo(pg)
    with a.trava_de_coleta():
        with pytest.raises(ColetaEmAndamento):
            with b.trava_de_coleta():
                pass
    with b.trava_de_coleta():                                                    # liberada ao sair
        pass
    pa.close()
    pb.close()


# ---------------------------------------------------------------- respostas à revisão da ordem

def test_trava_fica_com_a_coleta_durante_a_etapa_e_ate_finalizar(pg, monkeypatch):
    from adaptadores.repositorio_postgres import RepositorioPostgres
    vistos = []
    original_exec, original_fim = busca_academica.executar, RepositorioPostgres.finalizar_execucao

    def tentar():
        outro, pool = _repo(pg)
        try:
            with outro.trava_de_coleta():
                vistos.append("livre")
        except ColetaEmAndamento:
            vistos.append("ocupada")
        finally:
            pool.close()

    def executar(*a, **k):
        tentar()
        return original_exec(*a, **k)

    def finalizar(self, *a, **k):
        r = original_fim(self, *a, **k)
        tentar()                                                                 # depois de gravar o fim: ainda presa
        return r
    monkeypatch.setattr(busca_academica, "executar", executar)
    monkeypatch.setattr(RepositorioPostgres, "finalizar_execucao", finalizar)
    _cli(monkeypatch, "academico", "--termos", "T01", "--paginas", "1")
    tentar()
    assert vistos == ["ocupada", "ocupada", "livre"]


def test_falha_ao_liberar_a_trava_nao_derruba_o_comando(pg, monkeypatch):
    from adaptadores.postgres.conexao import ConexaoPostgres
    import sqlite3

    def falha(self):
        raise sqlite3.OperationalError("database is unavailable")                # não libera de verdade
    monkeypatch.setattr(ConexaoPostgres, "liberar_trava_de_coleta", falha)
    _cli(monkeypatch, "academico", "--termos", "T01", "--paginas", "1")
    (run,), = _consultar(pg, "SELECT run_id FROM execucoes")
    assert _consultar(pg, "SELECT status FROM execucoes") == [("concluida",)]
    log = (S.LOG_DIR / f"{run}.log").read_text(encoding="utf-8")               # o log da execução (iniciar_log)
    assert "WARNING | Trava de coleta não liberada: OperationalError" in log
    monkeypatch.undo()
    outro, pool = _repo(pg)
    with outro.trava_de_coleta():                                                # a conexão foi descartada: a trava caiu
        pass
    pool.close()


def test_falha_ao_liberar_nao_esconde_o_erro_original(pg, monkeypatch):
    from adaptadores.postgres.conexao import ConexaoPostgres
    from adaptadores.repositorio_postgres import RepositorioPostgres
    import sqlite3

    def falha(self):
        raise sqlite3.OperationalError("database is unavailable")
    monkeypatch.setattr(ConexaoPostgres, "liberar_trava_de_coleta", falha)
    r, pool = _repo(pg)
    with pytest.raises(ValueError, match="original"):
        with r.trava_de_coleta():
            raise ValueError("original")
    pool.close()


def test_falha_ao_pegar_a_trava_nao_cria_execucao(pg, monkeypatch):
    from adaptadores.postgres.conexao import ConexaoPostgres
    import sqlite3
    liberou = []

    def falha(self):
        raise sqlite3.OperationalError("database is unavailable")
    monkeypatch.setattr(ConexaoPostgres, "tentar_trava_de_coleta", falha)
    monkeypatch.setattr(ConexaoPostgres, "liberar_trava_de_coleta", lambda self: liberou.append(1))
    with pytest.raises(sqlite3.OperationalError):                                # propaga, sem conversão
        _cli(monkeypatch, "academico", "--termos", "T01", "--paginas", "1")
    assert _consultar(pg, "SELECT count(*) FROM execucoes")[0][0] == 0 and liberou == []


def test_painel_grava_enquanto_a_coleta_segura_a_trava(pg):
    import time
    coleta, p1 = _repo(pg)
    painel, p2 = _repo(pg)
    with coleta.trava_de_coleta():
        t0 = time.monotonic()
        run = painel.iniciar_execucao("teste-painel", "h", "{}", None)            # usa a trava de escrita, não a da coleta
        painel.finalizar_execucao(run, "concluida")
        assert time.monotonic() - t0 < 5
    assert _consultar(pg, "SELECT status FROM execucoes") == [("concluida",)]
    p1.close()
    p2.close()
