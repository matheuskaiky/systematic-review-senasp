"""Tabela artigo_metadados (SQLite e PostgreSQL): o DOI e o resumo que uma fonte aberta (Crossref ou OpenAlex) deu a um
artigo pelo titulo, com o titulo e o ano da fonte e a chamada que os trouxe. Uma linha por artigo e fonte; a primeira fica
(rodar de novo nao muda nada); entrada fora do formato e recusada com mensagem exata, sem gravar."""
import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite

AGORA = "2026-12-02T12:00:00+00:00"
DEPOIS = "2026-12-03T12:00:00+00:00"
MAX = 9223372036854775807


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def repo(request, tmp_path):
    if request.param == "sqlite":
        r = RepositorioSQLite(tmp_path / "vies.db")
    else:
        from adaptadores import migrador_postgres as M
        from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
        from adaptadores.repositorio_postgres import RepositorioPostgres
        url = request.getfixturevalue("pg_url")
        M.aplicar(url)
        pool = criar_pool(url, maximo=4)
        r = RepositorioPostgres(pool, chaves_do_banco(pool))
        r._pool_teste = pool
    for i in (1, 2, MAX):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    r.conn.commit()
    yield r
    r.fechar()
    if hasattr(r, "_pool_teste"):
        r._pool_teste.close()


def _salvar(repo, **k):
    base = dict(artigo_id=1, fonte="crossref", doi="10.1234/abc", resumo="Resumo.", titulo_fonte="Artigo 1",
                ano_fonte=2021, chamada_id=None, agora=AGORA)
    base.update(k)
    return repo.salvar_metadados_artigo(**base)


def test_gravar_e_ler(repo):
    assert _salvar(repo) is True
    assert repo.metadados_do_artigo(1) == [{"fonte": "crossref", "doi": "10.1234/abc", "resumo": "Resumo.",
                                            "titulo_fonte": "Artigo 1", "ano_fonte": 2021, "chamada_id": None,
                                            "criado_em": AGORA}]
    assert repo.metadados_do_artigo(2) == []


def test_rodar_de_novo_nao_muda_nada(repo):
    assert _salvar(repo) is True
    antes = repo.metadados_do_artigo(1)
    assert _salvar(repo, doi="10.9999/outro", resumo="Outro", titulo_fonte="Outro", ano_fonte=1999, chamada_id=9,
                   agora=DEPOIS) is False                                             # a primeira fica, inteira
    assert repo.metadados_do_artigo(1) == antes


def test_duas_fontes_em_ordem(repo):
    _salvar(repo, fonte="openalex", doi="10.5555/x", resumo=None)
    _salvar(repo, fonte="crossref")
    assert [m["fonte"] for m in repo.metadados_do_artigo(1)] == ["crossref", "openalex"]
    assert repo.metadados_do_artigo(1)[1]["resumo"] is None


def test_chamada_guardada_como_numero(repo):
    assert _salvar(repo, chamada_id=7) is True                     # sem chave estrangeira: so o numero da chamada
    assert repo.metadados_do_artigo(1)[0]["chamada_id"] == 7


@pytest.mark.parametrize("campo, valor, mensagem", [
    ("fonte", "core", "fonte inválida: 'core'"), ("fonte", "Crossref", "fonte inválida: 'Crossref'"),
    ("fonte", None, "fonte inválida: None"), ("fonte", ["crossref"], "fonte inválida: ['crossref']"),
    ("doi", "nao-doi", "DOI inválido"), ("doi", "10.1234/ABC", "DOI inválido"),          # so o DOI ja normalizado
    ("doi", "https://doi.org/10.1234/abc", "DOI inválido"), ("doi", None, "DOI inválido"), ("doi", 5, "DOI inválido"),
    ("resumo", 5, "resumo inválido"), ("resumo", ["x"], "resumo inválido"),
    ("titulo_fonte", "", "título da fonte vazio"), ("titulo_fonte", "   ", "título da fonte vazio"),
    ("titulo_fonte", None, "título da fonte vazio"), ("titulo_fonte", 5, "título da fonte vazio"),
    ("ano_fonte", None, "ano da fonte inválido"), ("ano_fonte", True, "ano da fonte inválido"),
    ("ano_fonte", "2021", "ano da fonte inválido"), ("ano_fonte", 2021.0, "ano da fonte inválido"),
    ("ano_fonte", 10 ** 30, "ano da fonte inválido"), ("ano_fonte", -1, "ano da fonte inválido"),
    ("artigo_id", 999, "artigo inexistente: 999"), ("artigo_id", True, "artigo inexistente: True"),
    ("artigo_id", "1", "artigo inexistente: '1'"), ("artigo_id", 10 ** 30, "artigo inexistente: " + str(10 ** 30)),
    ("chamada_id", "x", "chamada inválida: 'x'"), ("chamada_id", True, "chamada inválida: True"),
    ("chamada_id", 0, "chamada inválida: 0"), ("chamada_id", 10 ** 30, "chamada inválida: " + str(10 ** 30)),
    ("chamada_id", -1, "chamada inválida: -1"), ("chamada_id", 1.5, "chamada inválida: 1.5"),
    ("chamada_id", [1], "chamada inválida: [1]"), ("chamada_id", False, "chamada inválida: False"),
    ("chamada_id", MAX + 1, f"chamada inválida: {MAX + 1}"),
    ("artigo_id", 0, "artigo inexistente: 0"), ("artigo_id", -1, "artigo inexistente: -1"),
    ("artigo_id", None, "artigo inexistente: None"), ("artigo_id", 1.0, "artigo inexistente: 1.0"),
    ("artigo_id", [1], "artigo inexistente: [1]"), ("artigo_id", False, "artigo inexistente: False"),
    ("artigo_id", MAX + 1, f"artigo inexistente: {MAX + 1}"),
    ("ano_fonte", False, "ano da fonte inválido"),
    ("doi", "10.1234/a\x00b", "DOI inválido"), ("resumo", "a\x00b", "resumo inválido"),
    ("titulo_fonte", "a\x00b", "título da fonte vazio"),
    ("agora", None, "data inválida"), ("agora", 5, "data inválida"), ("agora", "", "data inválida"),
    ("agora", "   ", "data inválida"), ("agora", "2026\x00", "data inválida"),
    ("ano_fonte", 0, "ano da fonte inválido"), ("ano_fonte", 10000, "ano da fonte inválido"),
])
def test_entrada_recusada_sem_gravar(repo, campo, valor, mensagem):
    _salvar(repo, artigo_id=2)                                     # uma gravacao valida antes: a recusa nao a desfaz
    with pytest.raises(ValueError) as e:
        _salvar(repo, **{campo: valor})
    assert str(e.value) == mensagem
    assert repo.metadados_do_artigo(1) == [] and len(repo.metadados_do_artigo(2)) == 1
    assert not repo.conn.in_transaction


def test_ordem_das_recusas(repo):
    with pytest.raises(ValueError) as e:                            # artigo antes de fonte, fonte antes de DOI
        _salvar(repo, artigo_id=999, fonte="core", doi="x")
    assert str(e.value) == "artigo inexistente: 999"
    with pytest.raises(ValueError) as e:
        _salvar(repo, fonte="core", doi="x", titulo_fonte="")
    assert str(e.value) == "fonte inválida: 'core'"
    for kw, msg in ((dict(doi="x", resumo=5, titulo_fonte="", ano_fonte=None, chamada_id="x", agora=None), "DOI inválido"),
                    (dict(resumo=5, titulo_fonte="", ano_fonte=None, chamada_id="x", agora=None), "resumo inválido"),
                    (dict(titulo_fonte="", ano_fonte=None, chamada_id="x", agora=None), "título da fonte vazio"),
                    (dict(ano_fonte=None, chamada_id="x", agora=None), "ano da fonte inválido"),
                    (dict(chamada_id="x", agora=None), "chamada inválida: 'x'")):
        with pytest.raises(ValueError) as e:
            _salvar(repo, **kw)
        assert str(e.value) == msg


def test_dentro_da_transacao_de_quem_chama(tmp_path):
    repo = RepositorioSQLite(tmp_path / "t.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    repo.conn.commit()
    repo.conn.execute("BEGIN IMMEDIATE")
    assert repo.conn.in_transaction
    assert _salvar(repo) is True
    assert repo.conn.in_transaction                                 # nao confirma a transacao de quem chamou
    repo.conn.rollback()
    assert repo.metadados_do_artigo(1) == []
    repo.fechar()


def test_ler_valida_o_artigo(repo):
    for v in (None, "1", True, [1]):
        assert repo.metadados_do_artigo(v) == []



# ---------------------------------------------------------------- respostas a pre-revisao
@pytest.mark.parametrize("campo, valor", [("artigo_id", MAX), ("chamada_id", 1), ("chamada_id", MAX),
                                          ("ano_fonte", 1), ("ano_fonte", 9999)])
def test_limites_aceitos(repo, campo, valor):
    assert _salvar(repo, **{campo: valor}) is True
    alvo = valor if campo == "artigo_id" else 1
    assert repo.metadados_do_artigo(alvo)[0][campo if campo != "artigo_id" else "fonte"] == (valor if campo != "artigo_id" else "crossref")


def test_titulo_da_fonte_guardado_como_veio(repo):
    _salvar(repo, titulo_fonte="  Título  com espaços ")
    assert repo.metadados_do_artigo(1)[0]["titulo_fonte"] == "  Título  com espaços "


@pytest.mark.parametrize("valor", [0, -1, MAX + 1, None, "1", True, [1], 1.0])
def test_ler_fora_do_intervalo(repo, valor):
    _salvar(repo)
    assert repo.metadados_do_artigo(valor) == []


def test_ler_no_limite(repo):
    _salvar(repo, artigo_id=MAX)
    assert len(repo.metadados_do_artigo(MAX)) == 1


def test_recusa_preserva_a_transacao_de_quem_chama(tmp_path):
    repo = RepositorioSQLite(tmp_path / "t.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    repo.conn.commit()
    repo.conn.execute("BEGIN IMMEDIATE")
    repo._inserir("artigos", artigo_id=5, chave_dedup="k5", titulo="Artigo 5")            # escrita anterior de quem chama
    with pytest.raises(ValueError):
        _salvar(repo, fonte="core")
    assert repo.conn.in_transaction                                    # a recusa nao fecha nem desfaz a transacao alheia
    assert repo.conn.execute("SELECT COUNT(*) FROM artigos WHERE artigo_id = 5").fetchone()[0] == 1
    repo.conn.rollback()
    repo.fechar()


@pytest.mark.parametrize("sql, args", [
    ("INSERT INTO artigo_metadados (artigo_id, fonte, doi, titulo_fonte, ano_fonte, criado_em) VALUES (1, 'core', '10.1234/a', 'T', 2021, 'x')", ()),
    ("INSERT INTO artigo_metadados (artigo_id, fonte, doi, titulo_fonte, ano_fonte, criado_em) VALUES (1, 'crossref', NULL, 'T', 2021, 'x')", ()),
])
def test_restricoes_no_banco(repo, sql, args):
    import sqlite3
    erros = (sqlite3.IntegrityError,)
    try:
        import psycopg
        erros = erros + (psycopg.errors.IntegrityError,)
    except ImportError:
        pass
    with pytest.raises(erros):
        repo.conn.execute(sql, args)
    repo.conn.rollback()


def test_par_repetido_recusado_pelo_banco(repo):
    import sqlite3
    erros = (sqlite3.IntegrityError,)
    try:
        import psycopg
        erros = erros + (psycopg.errors.IntegrityError,)
    except ImportError:
        pass
    _salvar(repo)
    with pytest.raises(erros):
        repo.conn.execute("INSERT INTO artigo_metadados (artigo_id, fonte, doi, titulo_fonte, ano_fonte, criado_em) "
                          "VALUES (1, 'crossref', '10.1234/b', 'T', 2021, 'x')")
    repo.conn.rollback()


@pytest.mark.postgres
def test_importador_copia_a_tabela(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX, importador as I
    sq = RepositorioSQLite(tmp_path / "vies.db")
    sq._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    sq.conn.commit()
    sq.salvar_metadados_artigo(1, "openalex", "10.1234/abc", "R", "Artigo 1", 2021, 3, AGORA)
    sq.fechar()
    M.aplicar(pg_url)
    I.importar(tmp_path / "vies.db", pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        with pool.connection() as c:
            linhas = c.execute("SELECT artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, chamada_id, criado_em "
                               "FROM artigo_metadados").fetchall()
    finally:
        pool.close()
    assert [tuple(l) for l in linhas] == [(1, "openalex", "10.1234/abc", "R", "Artigo 1", 2021, 3, AGORA)]
