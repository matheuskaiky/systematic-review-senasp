"""Dados estaduais no PostgreSQL: a leitura do painel na nuvem herda a do SQLite e responde o mesmo sobre o mesmo banco
importado, com e sem linhas em resultados_web."""
import shutil
import sqlite3

import pytest

import painel_demo
from adaptadores.leitura_sqlite import LeituraPainelSQLite

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("esvaziar, esperado", [(False, True), (True, False)], ids=["com", "sem"])
def test_mesmo_resultado_nos_dois_bancos(pg_url, tmp_path, esvaziar, esperado):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    caminho = tmp_path / "vies.db"
    shutil.copy(painel_demo.construir(tmp_path / "modelo"), caminho)
    if esvaziar:
        con = sqlite3.connect(caminho)
        con.execute("DELETE FROM resultados_web")
        con.commit()
        con.close()
    M.aplicar(pg_url)
    I.importar(caminho, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        postgres = LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
        assert postgres.tem_dados_estaduais() is esperado
        assert LeituraPainelSQLite(caminho).tem_dados_estaduais() is esperado
    finally:
        pool.close()
