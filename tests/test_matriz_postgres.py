"""A matriz de revisão no painel com PostgreSQL (nuvem): a leitura da grade, a da célula e a da ficha devolvem o mesmo que no
SQLite para os mesmos dados importados."""
import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from test_painel import demo  # noqa: F401
from test_matriz_filtro import CASOS, _preparar
from test_matriz_painel import tipar_artigos


@pytest.fixture
def bancos(pg_url, demo, tmp_path):  # noqa: F811
    import shutil
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    copia = tmp_path / "demo.db"
    shutil.copy(demo[0], copia)
    tipar_artigos(copia)
    ids = _preparar(copia, CASOS)
    M.aplicar(pg_url)
    I.importar(copia, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        yield LeituraPainelSQLite(copia), LeituraPainelPostgres(pool, CX.chaves_do_banco(pool)), ids
    finally:
        pool.close()


def _normal(m):
    linhas = []
    for l in m["linhas"]:
        d = dict(l)
        d["documento"] = {k: v for k, v in l["documento"].items() if k != "criado_em"}
        d["celulas"] = {k: {c: v for c, v in cel.items() if c not in ("atualizado_em", "celula_id", "documento_id", "chamada_id")}
                        for k, cel in l["celulas"].items()}
        d["documento"].pop("documento_id", None)
        linhas.append(d)
    return {**m, "linhas": linhas, "colunas": [dict(c) for c in m["colunas"]]}


def test_grade_no_postgres_igual_ao_sqlite(bancos):
    sqlite, pg, _ = bancos
    esperado = _normal(sqlite.matriz_literatura())
    obtido = _normal(pg.matriz_literatura())
    assert [l["artigo_id"] for l in obtido["linhas"]] == [l["artigo_id"] for l in esperado["linhas"]]
    assert obtido == esperado


def test_ficha_e_celula_no_postgres(bancos):
    sqlite, pg, ids = bancos
    a_sq, a_pg = sqlite.matriz_do_artigo(ids[0]), pg.matriz_do_artigo(ids[0])
    assert set(a_pg["celulas"]) == set(a_sq["celulas"]) and a_pg["documento"]["formato"] == "pdf"
    cid = next(iter(a_sq["celulas"].values()))["celula_id"]
    c_pg = pg.celula_matriz(cid)
    assert c_pg is not None and c_pg["valor"] == sqlite.celula_matriz(cid)["valor"]
