"""Obras parecidas no PostgreSQL (D200): a leitura do painel na nuvem herda a do SQLite e devolve o mesmo resultado sobre o
mesmo banco importado, com o vetor mais recente de cada artigo, vetores inválidos fora e no máximo três consultas."""
import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite

MOD = "gemini-embedding-2"
AGORA = "2026-12-04T00:00:00"

pytestmark = pytest.mark.postgres


def _sha(n):
    return f"{n:064x}"


@pytest.fixture
def bancos(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    caminho = tmp_path / "vies.db"
    repo = RepositorioSQLite(caminho)
    for i in range(1, 9):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=None)
    repo.conn.commit()
    for aid, vetor, sha in ((1, [1.0, 0.0], 1), (2, [1.0, 0.1], 2), (3, [0.0, 1.0], 3), (4, [-1.0, 0.0], 4),
                            (5, [1.0, 0.1], 50), (3, [1.0, 0.0], 300)):
        repo.salvar_embedding(aid, MOD, 2, _sha(sha), vetor, None, AGORA)
    repo.salvar_embedding(6, "outro-modelo", 2, _sha(6), [1.0, 0.0], None, AGORA)
    repo.salvar_embedding(7, MOD, 3, _sha(7), [1.0, 0.0, 0.0], None, AGORA)
    repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (8, ?, 2, ?, '[1,NaN]', ?)",
                      (MOD, _sha(8), AGORA))
    repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (2, ?, 2, ?, '[0,1]', '2000-01-01T00:00:00')",
                      (MOD, _sha(201)))                    # a linha mais nova do 2, embora com data mais antiga
    repo.conn.commit()
    repo.conn.close()
    M.aplicar(pg_url)
    I.importar(caminho, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        yield LeituraPainelSQLite(caminho), LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
    finally:
        pool.close()


@pytest.mark.parametrize("artigo_id, modelo, dimensao, k", [
    (1, MOD, 2, 10), (1, MOD, 2, 2), (5, MOD, 2, 10), (3, MOD, 2, 1), (8, MOD, 2, 10), (6, MOD, 2, 10),
    (6, "outro-modelo", 2, 10), (7, MOD, 3, 10), (999, MOD, 2, 10), (1, "", 2, 10), (1, MOD, 0, 10),
])
def test_mesmo_resultado_nos_dois_bancos(bancos, artigo_id, modelo, dimensao, k):
    sqlite, postgres = bancos
    assert postgres.obras_parecidas(artigo_id, modelo, dimensao, k) == sqlite.obras_parecidas(artigo_id, modelo, dimensao, k)


def test_resultado_no_postgres(bancos):
    _, postgres = bancos
    r = postgres.obras_parecidas(1, MOD, 2, 10)
    assert [x["artigo_id"] for x in r] == [3, 5, 2, 4]           # 3 e 2 valem pela linha mais nova; 8 inválido fica fora
    assert [x["titulo"] for x in r] == ["Artigo 3", "Artigo 5", "Artigo 2", "Artigo 4"]
    assert r[0]["similaridade"] == pytest.approx(1.0) and r[2]["similaridade"] == pytest.approx(0.0)
    assert postgres.obras_parecidas(8, MOD, 2, 10) is None


def test_no_maximo_tres_consultas_no_postgres(bancos, monkeypatch):
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    _, postgres = bancos
    contagem = []
    original = LeituraPainelPostgres._consulta
    monkeypatch.setattr(LeituraPainelPostgres, "_consulta", lambda self, sql, args=(): contagem.append(sql) or original(self, sql, args))
    postgres.obras_parecidas(1, MOD, 2, 10)
    assert 1 <= len(contagem) <= 3
    contagem.clear()
    assert postgres.obras_parecidas(999, MOD, 2, 10) is None and len(contagem) == 1


def test_k_invalido_no_postgres(bancos):
    _, postgres = bancos
    with pytest.raises(ValueError, match="^k inválido$"):
        postgres.obras_parecidas(1, MOD, 2, 0)
