"""Tabela embeddings (SQLite e PostgreSQL): o vetor de um artigo para um modelo e uma dimensão, ligado ao sha256 do
texto que o gerou, ao campo do artigo de onde veio o texto (título, resumo, trecho da busca, ou `ficha` nos vetores antigos de
título e resumo juntos) e à chamada que o trouxe. O vetor fica como texto JSON compacto (`[0.1,-0.2,...]`), o mesmo formato que
o pgvector lê. Uma linha por artigo, modelo, dimensão e texto; a primeira fica (rodar de novo não muda nada); entrada fora
do formato é recusada com mensagem exata, sem gravar."""
import json
import math

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite

AGORA = "2026-12-03T12:00:00+00:00"
DEPOIS = "2026-12-04T12:00:00+00:00"
MAX = 9223372036854775807
SHA = "a" * 64
SHA2 = "0123456789abcdef" * 4
MOD = "gemini-embedding-2"
V3 = (0.1, -0.25, 1e-07)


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
    a = dict(artigo_id=1, modelo=MOD, dimensao=3, texto_sha256=SHA, vetor=V3, chamada_id=None, agora=AGORA)
    a.update(k)
    return repo.salvar_embedding(**a)


def _ler(repo, artigo_id=1, modelo=MOD, dimensao=3, texto_sha256=SHA):
    return repo.embedding_do_artigo(artigo_id, modelo, dimensao, texto_sha256)


def _linhas(repo):
    return [tuple(x) for x in repo.conn.execute(
        "SELECT artigo_id, modelo, dimensao, texto_sha256, vetor, chamada_id, criado_em FROM embeddings "
        "ORDER BY embedding_id").fetchall()]


# ---------------------------------------------------------------- gravar e ler

def test_gravar_e_ler(repo):
    assert _salvar(repo, chamada_id=7) is True
    assert _ler(repo) == (0.1, -0.25, 1e-07)
    assert _linhas(repo) == [(1, MOD, 3, SHA, "[0.1,-0.25,1e-07]", 7, AGORA)]   # texto JSON compacto
    assert _ler(repo, artigo_id=2) is None


def test_vetor_volta_identico_e_como_floats(repo):
    v = tuple(math.sin(i) / 3 for i in range(768))
    assert _salvar(repo, dimensao=768, vetor=list(v)) is True                  # lista ou tupla
    lido = _ler(repo, dimensao=768)
    assert lido == v and type(lido) is tuple and all(type(x) is float for x in lido)


def test_inteiros_viram_float(repo):
    assert _salvar(repo, vetor=(0, 1, -1)) is True                             # o JSON da API pode trazer 0
    lido = _ler(repo)
    assert lido == (0.0, 1.0, -1.0) and all(type(x) is float for x in lido)
    assert _linhas(repo)[0][4] == "[0.0,1.0,-1.0]"


def test_rodar_de_novo_nao_muda_nada(repo):
    assert _salvar(repo) is True
    antes = _linhas(repo)
    assert _salvar(repo, vetor=(9.0, 9.0, 9.0), chamada_id=9, agora=DEPOIS) is False
    assert _linhas(repo) == antes


@pytest.mark.parametrize("mudanca", [
    {"texto_sha256": SHA2},                       # o texto mudou: vetor novo, o antigo fica
    {"modelo": "outro-modelo"},
    {"dimensao": 2, "vetor": (0.5, 0.5)},
    {"artigo_id": 2},
])
def test_outra_chave_grava_outra_linha(repo, mudanca):
    assert _salvar(repo) is True
    assert _salvar(repo, **mudanca) is True
    assert len(_linhas(repo)) == 2
    assert _ler(repo) == V3


def test_ler_exige_a_chave_inteira(repo):
    _salvar(repo)
    assert _ler(repo, texto_sha256=SHA2) is None
    assert _ler(repo, modelo="outro") is None
    assert _ler(repo, dimensao=4) is None


# ---------------------------------------------------------------- recusas (texto exato, nada gravado)

@pytest.mark.parametrize("campo, valor, mensagem", [
    ("artigo_id", 999, "artigo inexistente: 999"),
    ("artigo_id", 0, "artigo inexistente: 0"),
    ("artigo_id", -1, "artigo inexistente: -1"),
    ("artigo_id", MAX + 1, f"artigo inexistente: {MAX + 1}"),
    ("artigo_id", True, "artigo inexistente: True"),
    ("artigo_id", "1", "artigo inexistente: '1'"),
    ("artigo_id", 1.0, "artigo inexistente: 1.0"),
    ("artigo_id", None, "artigo inexistente: None"),
    ("artigo_id", [1], "artigo inexistente: [1]"),
    ("modelo", "", "modelo inválido"),
    ("modelo", "   ", "modelo inválido"),
    ("modelo", " gemini", "modelo inválido"),             # espaço nas pontas: recusado, não normalizado
    ("modelo", "gemini ", "modelo inválido"),
    ("modelo", "a\x00b", "modelo inválido"),
    ("modelo", "m" * 201, "modelo inválido"),
    ("modelo", None, "modelo inválido"),
    ("modelo", 5, "modelo inválido"),
    ("modelo", "gemini\ud800", "modelo inválido"),            # surrogate solto: não vira UTF-8
    ("dimensao", 0, "dimensão inválida"),
    ("dimensao", -3, "dimensão inválida"),
    ("dimensao", 8193, "dimensão inválida"),
    ("dimensao", True, "dimensão inválida"),
    ("dimensao", 3.0, "dimensão inválida"),
    ("dimensao", "3", "dimensão inválida"),
    ("dimensao", None, "dimensão inválida"),
    ("texto_sha256", "a" * 63, "sha256 do texto inválido"),
    ("texto_sha256", "a" * 65, "sha256 do texto inválido"),
    ("texto_sha256", "A" * 64, "sha256 do texto inválido"),   # só minúsculas
    ("texto_sha256", "g" * 64, "sha256 do texto inválido"),
    ("texto_sha256", "a" * 63 + "\n", "sha256 do texto inválido"),
    ("texto_sha256", None, "sha256 do texto inválido"),
    ("texto_sha256", b"a" * 64, "sha256 do texto inválido"),
    ("vetor", (0.1, 0.2), "vetor inválido"),                    # tamanho diferente da dimensão
    ("vetor", (0.1, 0.2, 0.3, 0.4), "vetor inválido"),
    ("vetor", (), "vetor inválido"),
    ("vetor", (0.1, float("nan"), 0.3), "vetor inválido"),
    ("vetor", (0.1, float("inf"), 0.3), "vetor inválido"),
    ("vetor", (0.1, True, 0.3), "vetor inválido"),
    ("vetor", (0.1, "0.2", 0.3), "vetor inválido"),
    ("vetor", (0.1, None, 0.3), "vetor inválido"),
    ("vetor", (0.1, 10 ** 400, 0.3), "vetor inválido"),        # inteiro que não cabe num float
    ("vetor", "[0.1,0.2,0.3]", "vetor inválido"),               # texto não é vetor
    ("vetor", {0.1, 0.2, 0.3}, "vetor inválido"),               # conjunto não tem ordem
    ("vetor", None, "vetor inválido"),
    ("chamada_id", 0, "chamada inválida: 0"),
    ("chamada_id", MAX + 1, f"chamada inválida: {MAX + 1}"),
    ("chamada_id", True, "chamada inválida: True"),
    ("chamada_id", "7", "chamada inválida: '7'"),
    ("agora", "", "data inválida"),
    ("agora", "   ", "data inválida"),
    ("agora", "a\x00", "data inválida"),
    ("agora", None, "data inválida"),
    ("agora", "2026\udfff", "data inválida"),
    ("campo", "", "campo inválido"),
    ("campo", "Titulo", "campo inválido"),                   # sem normalizar caixa
    ("campo", "titulo ", "campo inválido"),                  # nem espaços
    ("campo", "título", "campo inválido"),                   # o nome do campo não tem acento
    ("campo", "abstract", "campo inválido"),
    ("campo", None, "campo inválido"),
    ("campo", 1, "campo inválido"),
    ("campo", True, "campo inválido"),
    ("campo", b"titulo", "campo inválido"),
    ("campo", ["titulo"], "campo inválido"),                 # lista: não pode quebrar a busca num conjunto
    ("campo", {"titulo": 1}, "campo inválido"),
])
def test_entrada_recusada_sem_gravar(repo, campo, valor, mensagem):
    assert _salvar(repo, artigo_id=2) is True                  # uma gravação boa antes: a recusa não a desfaz
    with pytest.raises(ValueError) as e:
        _salvar(repo, **{campo: valor})
    assert str(e.value) == mensagem
    assert len(_linhas(repo)) == 1 and _ler(repo, artigo_id=2) == V3
    assert not repo.conn.in_transaction


def test_ordem_das_recusas(repo):
    """Artigo, modelo, dimensão, sha256, vetor, chamada, data e campo, nesta ordem: o primeiro campo errado dá a mensagem."""
    ruins = dict(artigo_id=999, modelo="", dimensao=0, texto_sha256="x", vetor=None, chamada_id=0, agora="", campo="x")
    esperadas = ["artigo inexistente: 999", "modelo inválido", "dimensão inválida", "sha256 do texto inválido",
                 "vetor inválido", "chamada inválida: 0", "data inválida", "campo inválido"]
    campos = list(ruins)
    for i, msg in enumerate(esperadas):
        args = {k: ruins[k] for k in campos[i:]}
        with pytest.raises(ValueError) as e:
            _salvar(repo, **args)
        assert str(e.value) == msg


@pytest.mark.parametrize("campo, valor", [
    ("artigo_id", MAX), ("chamada_id", 1), ("chamada_id", MAX), ("modelo", "m" * 200), ("dimensao", 1),
])
def test_limites_aceitos(repo, campo, valor):
    extra = {"vetor": (0.5,)} if campo == "dimensao" else {}
    assert _salvar(repo, **{campo: valor}, **extra) is True


def _campos(repo):
    return [tuple(x) for x in repo.conn.execute("SELECT artigo_id, texto_sha256, campo FROM embeddings "
                                                "ORDER BY embedding_id").fetchall()]


def test_campo_padrao_e_ficha(repo):
    assert repo.salvar_embedding(1, MOD, 3, SHA, V3, None, AGORA) is True      # chamada antiga, sem o campo
    assert _campos(repo) == [(1, SHA, "ficha")]


@pytest.mark.parametrize("campo", ["ficha", "titulo", "resumo", "trecho"])
def test_campos_aceitos(repo, campo):
    assert _salvar(repo, campo=campo) is True
    assert _campos(repo) == [(1, SHA, campo)] and _ler(repo) == V3


def test_campos_do_mesmo_artigo_em_linhas_separadas(repo):
    assert _salvar(repo, campo="titulo") is True
    assert _salvar(repo, campo="resumo", texto_sha256=SHA2) is True
    assert _campos(repo) == [(1, SHA, "titulo"), (1, SHA2, "resumo")]


def test_mesma_chave_com_outro_campo_nao_grava(repo):
    # a chave única continua (artigo, modelo, dimensão, sha256): a impressão já inclui o campo
    assert _salvar(repo, campo="titulo") is True
    assert _salvar(repo, campo="resumo") is False
    assert _campos(repo) == [(1, SHA, "titulo")]


def test_dimensao_maxima(repo):
    assert _salvar(repo, dimensao=8192, vetor=[0.0] * 8192) is True
    assert len(_ler(repo, dimensao=8192)) == 8192


# ---------------------------------------------------------------- leitura com chave inválida

@pytest.mark.parametrize("args", [
    (0, MOD, 3, SHA), (MAX + 1, MOD, 3, SHA), (True, MOD, 3, SHA), ("1", MOD, 3, SHA), (None, MOD, 3, SHA),
    (1, "", 3, SHA), (1, None, 3, SHA), (1, MOD, 0, SHA), (1, MOD, True, SHA), (1, MOD, "3", SHA),
    (1, MOD, 3, "A" * 64), (1, MOD, 3, None), (1, MOD, 3, ["a" * 64]), (1, [MOD], 3, SHA),
    (1, "gemini\ud800", 3, SHA),
    (1, " " + MOD, 3, SHA), (1, MOD + "\x00", 3, SHA), (1, "m" * 201, 3, SHA),
])
def test_ler_com_chave_invalida_devolve_none_sem_sql(repo, args):
    _salvar(repo)
    if isinstance(repo, RepositorioSQLite) and type(repo) is RepositorioSQLite:
        vistos = []
        repo.conn.set_trace_callback(vistos.append)
        try:
            assert repo.embedding_do_artigo(*args) is None
        finally:
            repo.conn.set_trace_callback(None)
        assert vistos == []
    else:
        assert repo.embedding_do_artigo(*args) is None


@pytest.mark.parametrize("gravado", [
    "x", "", "{}", "1", "null", "[1,2]", "[1,2,3,4]", '[1,"a",3]', "[1,true,3]", "[1,null,3]",
    "[1,NaN,3]", "[1,Infinity,3]", "[1,-Infinity,3]", "[1,1e999,3]", "[[1],2,3]",
    "[1," + "9" * 400 + ",3]", pytest.param("[1," + "9" * 5000 + ",3]", id="inteiro-de-5000-digitos"),
    pytest.param("[" * 100000 + "]" * 100000, id="aninhamento-fundo"),   # o leitor de JSON estoura a pilha
])
def test_vetor_gravado_corrompido_e_recusado_na_leitura(repo, gravado):
    repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) "
                      f"VALUES (1, '{MOD}', 3, '{SHA}', ?, '{AGORA}')",
                      (gravado,))
    repo.conn.commit()
    with pytest.raises(ValueError) as e:
        _ler(repo)
    assert str(e.value) == "vetor gravado inválido"


def test_ler_no_limite(repo):
    _salvar(repo, artigo_id=MAX)
    assert _ler(repo, artigo_id=MAX) == V3


# ---------------------------------------------------------------- transações

def test_gravacao_avulsa_fica_confirmada(repo, request, tmp_path):
    assert _salvar(repo) is True
    assert not repo.conn.in_transaction
    if type(repo) is RepositorioSQLite:
        import sqlite3
        outra = sqlite3.connect(tmp_path / "vies.db")
    else:
        import psycopg
        outra = psycopg.connect(request.getfixturevalue("pg_url"))
    try:
        assert [tuple(l) for l in outra.execute("SELECT vetor FROM embeddings").fetchall()] == [("[0.1,-0.25,1e-07]",)]
    finally:
        outra.close()


def test_dentro_da_transacao_de_quem_chama(tmp_path):
    repo = RepositorioSQLite(tmp_path / "vies.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    repo.conn.commit()
    repo.conn.execute("BEGIN IMMEDIATE")
    assert _salvar(repo) is True
    assert repo.conn.in_transaction                                 # não confirma a transação de quem chamou
    repo.conn.rollback()
    assert _ler(repo) is None
    repo.fechar()


def test_recusa_preserva_a_transacao_de_quem_chama(tmp_path):
    repo = RepositorioSQLite(tmp_path / "vies.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    repo.conn.commit()
    repo.conn.execute("BEGIN IMMEDIATE")
    repo._inserir("artigos", artigo_id=5, chave_dedup="k5", titulo="Artigo 5")
    with pytest.raises(ValueError):
        _salvar(repo, vetor=(0.1,))
    assert repo.conn.in_transaction                                 # a recusa não fecha nem desfaz a transação alheia
    assert repo.conn.execute("SELECT COUNT(*) FROM artigos WHERE artigo_id = 5").fetchone()[0] == 1
    repo.conn.rollback()
    repo.fechar()


# ---------------------------------------------------------------- esquema da tabela

COLUNAS = ["embedding_id", "artigo_id", "modelo", "dimensao", "texto_sha256", "vetor", "chamada_id", "criado_em", "campo"]
OBRIGATORIAS = {"artigo_id", "modelo", "dimensao", "texto_sha256", "vetor", "criado_em", "campo"}


def test_esquema_sqlite(tmp_path):
    repo = RepositorioSQLite(tmp_path / "vies.db")
    info = repo.conn.execute("PRAGMA table_info(embeddings)").fetchall()
    assert [c[1] for c in info] == COLUNAS
    assert {c[1] for c in info if c[3]} == OBRIGATORIAS
    assert [(c[1], c[5]) for c in info if c[5]] == [("embedding_id", 1)]
    assert [c[2] for c in info] == ["INTEGER", "INTEGER", "TEXT", "INTEGER", "TEXT", "TEXT", "INTEGER", "TEXT", "TEXT"]
    assert [c[4] for c in info if c[1] == "campo"] == ["'ficha'"]
    sql = repo.conn.execute("SELECT sql FROM sqlite_master WHERE name = 'embeddings'").fetchone()[0]
    assert "AUTOINCREMENT" in sql
    fks = repo.conn.execute("PRAGMA foreign_key_list(embeddings)").fetchall()
    assert [(f[2], f[3], f[4]) for f in fks] == [("artigos", "artigo_id", "artigo_id")]   # chamada_id sem chave estrangeira
    repo.fechar()


@pytest.mark.postgres
def test_esquema_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        with pool.connection() as c:
            cols = c.execute(
                "SELECT column_name, data_type, is_nullable, collation_name, is_identity, identity_generation "
                "FROM information_schema.columns WHERE table_name = 'embeddings' ORDER BY ordinal_position").fetchall()
            fks = c.execute(
                "SELECT kcu.column_name, ccu.table_name, ccu.column_name FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = tc.constraint_name "
                "JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name "
                "WHERE tc.table_name = 'embeddings' AND tc.constraint_type = 'FOREIGN KEY'").fetchall()
    finally:
        pool.close()
    assert [x[0] for x in cols] == COLUNAS
    assert {x[0] for x in cols if x[2] == "NO"} == OBRIGATORIAS | {"embedding_id"}
    tipos = {x[0]: x[1] for x in cols}
    assert tipos == {"embedding_id": "bigint", "artigo_id": "bigint", "modelo": "text", "dimensao": "bigint",
                     "texto_sha256": "text", "vetor": "text", "chamada_id": "bigint", "criado_em": "text", "campo": "text"}
    assert {x[0] for x in cols if x[3] == "C"} == {"modelo", "texto_sha256", "vetor", "criado_em", "campo"}
    assert [(x[0], x[4], x[5]) for x in cols if x[4] == "YES"] == [("embedding_id", "YES", "BY DEFAULT")]
    assert [tuple(f) for f in fks] == [("artigo_id", "artigos", "artigo_id")]


# ---------------------------------------------------------------- restrições do próprio banco

def _erros_de_integridade():
    import sqlite3
    erros = (sqlite3.IntegrityError,)
    try:
        import psycopg
        erros = erros + (psycopg.errors.IntegrityError,)
    except ImportError:
        pass
    return erros


@pytest.mark.parametrize("sql", [
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (999, 'm', 3, '" + SHA + "', '[1,2,3]', 'x')",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (1, 'm', 0, '" + SHA + "', '[1]', 'x')",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (1, 'm', 3, 'abc', '[1,2,3]', 'x')",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (1, 'm', 3, '" + SHA + "', NULL, 'x')",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) VALUES (1, NULL, 3, '" + SHA + "', '[1,2,3]', 'x')",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em, campo) VALUES (1, 'm', 3, '" + SHA + "', '[1,2,3]', 'x', 'abstract')",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em, campo) VALUES (1, 'm', 3, '" + SHA + "', '[1,2,3]', 'x', NULL)",
    "INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em, campo) VALUES (1, 'm', 3, '" + SHA + "', '[1,2,3]', 'x', 'Titulo')",
])
def test_restricoes_no_banco(repo, sql):
    with pytest.raises(_erros_de_integridade()):
        repo.conn.execute(sql)
    repo.conn.rollback()


def test_chave_repetida_recusada_pelo_banco(repo):
    _salvar(repo)
    with pytest.raises(_erros_de_integridade()):
        repo.conn.execute("INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) "
                          f"VALUES (1, '{MOD}', 3, '{SHA}', '[9,9,9]', 'x')")
    repo.conn.rollback()


# ---------------------------------------------------------------- PostgreSQL: migração e importação

@pytest.mark.postgres
def test_importador_copia_a_tabela(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX, importador as I
    sq = RepositorioSQLite(tmp_path / "vies.db")
    sq._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
    sq.conn.commit()
    sq.salvar_embedding(1, MOD, 3, SHA, V3, 4, AGORA, campo="resumo")
    sq.fechar()
    M.aplicar(pg_url)
    I.importar(tmp_path / "vies.db", pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        with pool.connection() as c:
            linhas = c.execute("SELECT artigo_id, modelo, dimensao, texto_sha256, vetor, chamada_id, criado_em, campo "
                               "FROM embeddings").fetchall()
    finally:
        pool.close()
    assert [tuple(l) for l in linhas] == [(1, MOD, 3, SHA, "[0.1,-0.25,1e-07]", 4, AGORA, "resumo")]
    assert json.loads(linhas[0][4]) == list(V3)


# ---------------------------------------------------------------- bancos de antes da coluna campo

@pytest.mark.parametrize("campo", ["titulo", "resumo", "trecho", "ficha"])
def test_banco_sqlite_antigo_recebe_a_coluna_com_ficha(tmp_path, campo):
    import sqlite3
    c = sqlite3.connect(tmp_path / "antigo.db")
    c.execute("CREATE TABLE embeddings (embedding_id INTEGER PRIMARY KEY AUTOINCREMENT, artigo_id INTEGER NOT NULL, "
              "modelo TEXT NOT NULL, dimensao INTEGER NOT NULL CHECK (dimensao BETWEEN 1 AND 8192), "
              "texto_sha256 TEXT NOT NULL CHECK (length(texto_sha256) = 64), vetor TEXT NOT NULL, chamada_id INTEGER, "
              "criado_em TEXT NOT NULL, UNIQUE (artigo_id, modelo, dimensao, texto_sha256))")
    c.execute(f"INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em) "
              f"VALUES (1, '{MOD}', 3, '{SHA}', '[0.1,-0.25,1e-07]', '{AGORA}')")
    c.commit()
    c.close()
    repo = RepositorioSQLite(tmp_path / "antigo.db")
    try:
        assert [c[1] for c in repo.conn.execute("PRAGMA table_info(embeddings)")] == COLUNAS
        assert _campos(repo) == [(1, SHA, "ficha")]
        repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Artigo 1")
        repo.conn.commit()
        assert _salvar(repo, campo=campo, texto_sha256=SHA2) is True      # os quatro valores do CHECK da coluna nova
        assert _campos(repo) == [(1, SHA, "ficha"), (1, SHA2, campo)]
        with pytest.raises(_erros_de_integridade()):
            repo.conn.execute(f"INSERT INTO embeddings (artigo_id, modelo, dimensao, texto_sha256, vetor, criado_em, campo) "
                              f"VALUES (1, 'm', 3, '{SHA}', '[1,2,3]', 'x', 'abstract')")
        repo.conn.rollback()
    finally:
        repo.fechar()
    repo = RepositorioSQLite(tmp_path / "antigo.db")                # abrir de novo não muda nada
    try:
        assert _campos(repo) == [(1, SHA, "ficha"), (1, SHA2, campo)]
    finally:
        repo.fechar()


def test_migracao_postgres_da_coluna():
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent
    sql = (raiz / "adaptadores" / "postgres" / "migracoes" / "V0023_embeddings_campo.sql").read_text(encoding="utf-8")
    corpo = " ".join(l for l in sql.splitlines() if not l.strip().startswith("--"))
    assert " ".join(corpo.split()) == (
        "ALTER TABLE embeddings ADD COLUMN IF NOT EXISTS campo TEXT COLLATE \"C\" NOT NULL DEFAULT 'ficha' "
        "CHECK (campo IN ('ficha', 'titulo', 'resumo', 'trecho'));")


@pytest.mark.postgres
def test_postgres_linha_antiga_fica_com_ficha(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        with pool.connection() as c:
            padrao = c.execute("SELECT column_default FROM information_schema.columns "
                               "WHERE table_name = 'embeddings' AND column_name = 'campo'").fetchone()[0]
    finally:
        pool.close()
    assert padrao.startswith("'ficha'")
