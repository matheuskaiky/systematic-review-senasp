"""Gravações de métricas e da seleção de download portáveis para o PostgreSQL: `INSERT OR REPLACE` é só do SQLite (a
camada de tradução o recusa); o mesmo efeito vem de `INSERT ... ON CONFLICT (...) DO UPDATE`, que os dois bancos aceitam.
Os testes com PostgreSQL pedem PG_TESTE_URL."""
import pathlib
import re

import pytest

import config.settings as S
from adaptadores.repositorio_sqlite import RepositorioSQLite

FONTE = (pathlib.Path(__file__).resolve().parents[1] / "adaptadores" / "repositorio_sqlite.py").read_text(encoding="utf-8")


def test_sem_insert_or_replace_nas_gravacoes_da_coleta():
    assert not re.search(r"INSERT OR REPLACE INTO (metricas_run|selecao_download)", FONTE)
    assert re.search(r"INSERT INTO metricas_run .*ON CONFLICT ?\(run_id, chave\) DO UPDATE", FONTE.replace("\n", " "))
    assert re.search(r"INSERT INTO selecao_download .*ON CONFLICT ?\(run_id, url_id, uf\) DO UPDATE", FONTE.replace("\n", " "))


def _run(repo):
    snap = S.snapshot_config()
    return repo.iniciar_execucao("teste", snap["hash"], snap["json"], "t", None)


def _metricas(repo, run):
    return sorted(tuple(l) for l in repo.conn.execute("SELECT chave, valor FROM metricas_run WHERE run_id=?", (run,)))


def _verificar_metricas(repo):
    run = _run(repo)
    repo.registrar_metrica(run, "itens", 1)
    repo.registrar_metrica(run, "itens", 5)                                     # a mesma chave: substitui
    repo.registrar_metrica(run, "lotes", 2)
    repo.conn.commit()
    assert _metricas(repo, run) == [("itens", 5), ("lotes", 2)]


def test_metricas_no_sqlite(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    _verificar_metricas(r)
    r.fechar()


def test_metricas_no_postgres(pg_url):
    import adaptadores.migrador_postgres as Mg
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    from adaptadores.repositorio_postgres import RepositorioPostgres
    Mg.aplicar(pg_url)
    pool = criar_pool(pg_url, 2)
    _verificar_metricas(RepositorioPostgres(pool, chaves_do_banco(pool)))
    pool.close()


def test_selecao_substitui_e_completa_a_auditoria(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    run = _run(r)
    r.conn.execute("INSERT INTO urls (url_id, url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
                   "VALUES (1, 'a', 'a', 'a', ?, 't')", (run,))
    r.salvar_selecao(run, [(1, "PI", 1, "ok")])
    r.salvar_selecao(run, [(1, "PI", 0, "descartada", 1)])                      # substitui e grava a auditoria
    r.salvar_selecao(run, [(1, "CE", 1, "ok")])                                  # outra UF: outra linha, auditoria 0
    r.conn.commit()
    linhas = sorted(tuple(l) for l in r.conn.execute(
        "SELECT url_id, uf, selecionada, motivo, auditoria FROM selecao_download WHERE run_id=?", (run,)))
    assert linhas == [(1, "CE", 1, "ok", 0), (1, "PI", 0, "descartada", 1)]
    r.fechar()
