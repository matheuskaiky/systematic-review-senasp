"""Cadastro de termos do banco `vies` (D189 revista pela D207): tabelas `conjuntos_termos`, `termos_cadastro`,
`historico_termos` e `execucao_consultas`; carga inicial idempotente a partir dos conjuntos que quem chama entrega (o
repositório não lê `config/`); leitura do cadastro; e o registro do texto exato de cada consulta de uma execução.
SQLite em tmp_path; PostgreSQL pela migração V0016 com PG_TESTE_URL."""
import pathlib
import sqlite3
import threading

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import cadastro_termos as CT
from dominio.modelos import Termo

RAIZ = pathlib.Path(__file__).resolve().parent.parent
AGORA = "2026-12-04T22:00:00+00:00"
DEPOIS = "2026-12-05T08:00:00+00:00"
INICIAIS = {
    "A": (Termo("LA1", "inteligência artificial segurança pública", "pt", "conjunto_A"),
          Termo("LA2", "Polícia  Preditiva", "pt", "conjunto_A")),
    "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),),
}
DESCRICAO_CARGA = "Conjunto carregado de config/consultas.py"


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "vies.db")
    yield r
    r.fechar()


def _cols(repo, tabela):
    return [(c["name"], c["type"], c["notnull"], c["pk"]) for c in repo.conn.execute(f"PRAGMA table_info({tabela})")]


# ---------------------------------------------------------------- esquema
def test_colunas_das_quatro_tabelas(repo):
    assert _cols(repo, "conjuntos_termos") == [("nome", "TEXT", 0, 1), ("descricao", "TEXT", 1, 0), ("arquivado", "INTEGER", 1, 0),
                                               ("criado_em", "TEXT", 1, 0)]
    assert _cols(repo, "termos_cadastro") == [("codigo", "TEXT", 0, 1), ("texto", "TEXT", 1, 0), ("chave", "TEXT", 1, 0),
                                              ("idioma", "TEXT", 1, 0), ("grupo", "TEXT", 1, 0), ("conjunto", "TEXT", 1, 0),
                                              ("pai", "TEXT", 1, 0), ("variante", "TEXT", 1, 0), ("arquivado", "INTEGER", 1, 0),
                                              ("criado_em", "TEXT", 1, 0)]
    assert _cols(repo, "historico_termos") == [("historico_id", "INTEGER", 0, 1), ("alvo", "TEXT", 1, 0), ("codigo", "TEXT", 1, 0),
                                               ("acao", "TEXT", 1, 0), ("texto_antes", "TEXT", 0, 0), ("texto_depois", "TEXT", 0, 0),
                                               ("usuario", "TEXT", 1, 0), ("em", "TEXT", 1, 0)]
    assert _cols(repo, "execucao_consultas") == [("run_id", "TEXT", 1, 1), ("ordem", "INTEGER", 1, 2), ("codigo", "TEXT", 1, 0),
                                                 ("texto", "TEXT", 1, 0)]


def test_restricoes(repo):
    c = repo.conn
    c.execute("INSERT INTO conjuntos_termos VALUES ('A', 'd', 0, ?)", (AGORA,))
    c.execute("INSERT INTO termos_cadastro VALUES ('LA1', 'x', 'x', 'pt', 'g', 'A', '', '', 0, ?)", (AGORA,))
    for sql in ("INSERT INTO termos_cadastro VALUES ('LA2', 'X', 'x', 'pt', 'g', 'A', '', '', 0, ?)",      # chave única
                "INSERT INTO termos_cadastro VALUES ('LA1', 'y', 'y', 'pt', 'g', 'A', '', '', 0, ?)",      # código único
                "INSERT INTO termos_cadastro VALUES ('LZ1', 'z', 'z', 'pt', 'g', 'Z', '', '', 0, ?)",      # conjunto inexistente
                "INSERT INTO termos_cadastro VALUES ('LA3', 'w', 'w', 'pt', 'g', 'A', '', '', 2, ?)",      # arquivado 0 ou 1
                "INSERT INTO conjuntos_termos VALUES ('B', 'd', 5, ?)",
                "INSERT INTO historico_termos (alvo, codigo, acao, usuario, em) VALUES ('termo', 'LA1', 'apagar', 'u', ?)",
                "INSERT INTO historico_termos (alvo, codigo, acao, usuario, em) VALUES ('outro', 'LA1', 'criar', 'u', ?)"):
        with pytest.raises(sqlite3.IntegrityError):
            c.execute(sql, (AGORA,))
    c.rollback()


def test_migracao_postgres_v0016_tem_as_quatro_tabelas_com_colacao_c():
    sql = (RAIZ / "adaptadores" / "postgres" / "migracoes" / "V0016_cadastro_termos.sql").read_text(encoding="utf-8")
    for t in ("conjuntos_termos", "termos_cadastro", "historico_termos", "execucao_consultas"):
        assert f"CREATE TABLE IF NOT EXISTS {t} (" in sql, t
    assert 'COLLATE "C"' in sql and "REFERENCES conjuntos_termos(nome)" in sql
    assert "DROP " not in sql.upper() and "ALTER " not in sql.upper()


# ---------------------------------------------------------------- carga inicial
def test_carga_inicial_grava_conjuntos_termos_e_historico(repo):
    assert repo.garantir_cadastro(INICIAIS, AGORA) is True
    termos, conjuntos = repo.cadastro_termos()
    assert conjuntos == [CT.ConjuntoCadastro("A", DESCRICAO_CARGA), CT.ConjuntoCadastro("B", DESCRICAO_CARGA)]
    assert termos == [CT.TermoCadastro("LA1", "inteligência artificial segurança pública", "pt", "conjunto_A", "A"),
                      CT.TermoCadastro("LA2", "Polícia  Preditiva", "pt", "conjunto_A", "A"),
                      CT.TermoCadastro("LB1", "reconhecimento facial", "pt", "conjunto_B", "B")]
    chaves = dict(repo.conn.execute("SELECT codigo, chave FROM termos_cadastro"))
    assert chaves["LA2"] == CT.chave_igualdade("Polícia  Preditiva") == "policia preditiva"
    hist = [tuple(l) for l in repo.conn.execute(
        "SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos ORDER BY historico_id")]
    assert hist == [("conjunto", "A", "carga", None, DESCRICAO_CARGA, "sistema", AGORA),
                    ("conjunto", "B", "carga", None, DESCRICAO_CARGA, "sistema", AGORA),
                    ("termo", "LA1", "carga", None, "inteligência artificial segurança pública", "sistema", AGORA),
                    ("termo", "LA2", "carga", None, "Polícia  Preditiva", "sistema", AGORA),
                    ("termo", "LB1", "carga", None, "reconhecimento facial", "sistema", AGORA)]


def test_carga_e_idempotente_e_nao_le_a_configuracao_de_novo(repo):
    assert repo.garantir_cadastro(INICIAIS, AGORA) is True
    antes = [tuple(l) for l in repo.conn.execute("SELECT * FROM historico_termos")]
    outros = {"A": (Termo("LA9", "outro texto", "pt", "conjunto_A"),)}
    assert repo.garantir_cadastro(outros, DEPOIS) is False                   # cadastro já existe: nada muda
    assert [tuple(l) for l in repo.conn.execute("SELECT * FROM historico_termos")] == antes
    assert [t.id for t in repo.cadastro_termos()[0]] == ["LA1", "LA2", "LB1"]


def test_carga_com_duplicata_pela_chave_e_recusada_sem_gravar(repo):
    dup = {"A": (Termo("LA1", "Reconhecimento Facial", "pt", "conjunto_A"),), "B": (Termo("LB1", "reconhecimento  facial", "pt", "conjunto_B"),)}
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.garantir_cadastro(dup, AGORA)
    assert str(e.value) == "Termo repetido na carga inicial: LB1."
    assert repo.cadastro_termos() == ([], []) and not repo.conn.in_transaction


@pytest.mark.parametrize("ruim, msg", [
    ({}, "A carga inicial precisa de ao menos um conjunto."),
    ({"A": ()}, "A carga inicial precisa de ao menos um termo no conjunto A."),
    ({"a": (Termo("La1", "x", "pt", "g"),)}, "Conjunto inválido na carga inicial: a."),
    ({"X": (Termo("LX1", "x", "pt", "conjunto_X"),)}, "Conjunto inválido na carga inicial: X."),     # LX é dos temporários
    ({"AB": (Termo("LAB1", "x", "pt", "conjunto_AB"),)}, "Conjunto inválido na carga inicial: AB."),
    ({"A": (Termo("LB1", "x", "pt", "conjunto_A"),)}, "Código fora do conjunto na carga inicial: LB1."),
    ({"A": (Termo("LA1", "  ", "pt", "conjunto_A"),)}, "O texto do termo é obrigatório."),
    ({"A": (Termo("LA01", "x", "pt", "conjunto_A"),)}, "Código fora do conjunto na carga inicial: LA01."),     # sem zero à esquerda
    ({"A": (Termo("LA1234567890", "x", "pt", "conjunto_A"),)}, "Código fora do conjunto na carga inicial: LA1234567890."),
    ({"A": (Termo("LA1", "x", "pt", "conjunto_A"), Termo("LA1", "y", "pt", "conjunto_A"))},
     "Código repetido na carga inicial: LA1."),
    ({"A": (Termo("LA1", "x", "pt", "conjunto_A"),), "B": (Termo("LB1", "", "pt", "conjunto_B"),), "C": ()},
     "O texto do termo é obrigatório."),                                       # o primeiro erro na ordem da entrada
])
def test_carga_invalida_e_recusada_sem_gravar(repo, ruim, msg):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.garantir_cadastro(ruim, AGORA)
    assert str(e.value) == msg
    assert repo.cadastro_termos() == ([], []) and not repo.conn.in_transaction


def test_carga_le_cada_conjunto_uma_vez(repo):
    gen = {"A": (t for t in INICIAIS["A"]), "B": iter(INICIAIS["B"])}            # iteráveis de uma passada
    assert repo.garantir_cadastro(gen, AGORA) is True
    assert [t.id for t in repo.cadastro_termos()[0]] == ["LA1", "LA2", "LB1"]


def test_historico_na_ordem_da_entrada(repo):
    ent = {"B": (Termo("LB2", "b2", "pt", "conjunto_B"), Termo("LB1", "b1", "pt", "conjunto_B")),
           "A": (Termo("LA1", "a1", "pt", "conjunto_A"),)}
    repo.garantir_cadastro(ent, AGORA)
    assert [tuple(l) for l in repo.conn.execute("SELECT alvo, codigo FROM historico_termos ORDER BY historico_id")] == [
        ("conjunto", "B"), ("conjunto", "A"), ("termo", "LB2"), ("termo", "LB1"), ("termo", "LA1")]


def test_cadastro_com_conjunto_ja_gravado_nao_e_recarregado(repo):
    repo.conn.execute("INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES ('A', 'd', ?)", (AGORA,))
    repo.conn.commit()
    assert repo.garantir_cadastro(INICIAIS, DEPOIS) is False
    assert repo.conn.execute("SELECT COUNT(*) FROM termos_cadastro").fetchone()[0] == 0 and not repo.conn.in_transaction


def test_so_historico_nao_conta_como_cadastro(repo):
    repo.conn.execute("INSERT INTO historico_termos (alvo, codigo, acao, usuario, em) VALUES ('termo', 'LA9', 'criar', 'u', ?)", (AGORA,))
    repo.conn.commit()
    assert repo.garantir_cadastro(INICIAIS, AGORA) is True


def test_as_cinco_acoes_sao_aceitas(repo):
    for acao in ("carga", "criar", "corrigir", "arquivar", "reativar"):
        repo.conn.execute("INSERT INTO historico_termos (alvo, codigo, acao, usuario, em) VALUES ('termo', 'LA1', ?, 'u', ?)",
                          (acao, AGORA))
    repo.conn.rollback()


@pytest.mark.parametrize("arg", [{}, {"a": ()}, iter([]), None])
def test_com_cadastro_existente_o_argumento_nem_e_conferido(repo, arg):
    repo.garantir_cadastro(INICIAIS, AGORA)
    assert repo.garantir_cadastro(arg, DEPOIS) is False


def test_carga_concorrente_grava_uma_vez(tmp_path):
    caminho = tmp_path / "vies.db"
    RepositorioSQLite(caminho).fechar()
    resultados, erros = [], []

    def trabalho():
        r = RepositorioSQLite(caminho)
        try:
            resultados.append(r.garantir_cadastro(INICIAIS, AGORA))
        except BaseException as e:      # noqa: BLE001
            erros.append(e)
        finally:
            r.fechar()
    ts = [threading.Thread(target=trabalho) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert erros == [] and sorted(resultados) == [False, False, False, True]
    r = RepositorioSQLite(caminho)
    try:
        assert r.conn.execute("SELECT COUNT(*) FROM termos_cadastro").fetchone()[0] == 3
    finally:
        r.fechar()


def test_leitura_ordena_por_conjunto_e_numero(repo):
    muitos = {"B": (Termo("LB2", "b2", "pt", "conjunto_B"), Termo("LB10", "b10", "pt", "conjunto_B")),
              "A": (Termo("LA10", "a10", "pt", "conjunto_A"), Termo("LA2", "a2", "pt", "conjunto_A"))}
    repo.garantir_cadastro(muitos, AGORA)
    termos, conjuntos = repo.cadastro_termos()
    assert [t.id for t in termos] == ["LA2", "LA10", "LB2", "LB10"] and [c.nome for c in conjuntos] == ["A", "B"]


def test_leitura_traz_todos_os_campos_e_os_padroes(repo):
    c = repo.conn
    c.execute("INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES ('A', 'desc', ?)", (AGORA,))
    c.execute("INSERT INTO conjuntos_termos (nome, descricao, arquivado, criado_em) VALUES ('B', 'arq', 1, ?)", (AGORA,))
    c.execute("INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, criado_em) "
              "VALUES ('LA1', 'pai', 'pai', 'pt', 'g', 'A', ?)", (AGORA,))
    c.execute("INSERT INTO termos_cadastro VALUES ('LA2', 'filho', 'filho', 'en', 'g2', 'A', 'LA1', 'B', 1, ?)", (AGORA,))
    c.commit()
    assert tuple(c.execute("SELECT pai, variante, arquivado FROM termos_cadastro WHERE codigo='LA1'").fetchone()) == ("", "", 0)
    termos, conjuntos = repo.cadastro_termos()
    assert termos == [CT.TermoCadastro("LA1", "pai", "pt", "g", "A", "", "", False),
                      CT.TermoCadastro("LA2", "filho", "en", "g2", "A", "LA1", "B", True)]
    assert conjuntos == [CT.ConjuntoCadastro("A", "desc", False), CT.ConjuntoCadastro("B", "arq", True)]


def test_versao_do_cadastro_pela_regra_do_dominio(repo):
    repo.garantir_cadastro(INICIAIS, AGORA)
    termos, conjuntos = repo.cadastro_termos()
    assert repo.versao_cadastro() == CT.versao_cadastro(termos, conjuntos)


def test_versao_le_a_regra_do_dominio(repo, monkeypatch):
    repo.garantir_cadastro(INICIAIS, AGORA)
    monkeypatch.setattr(CT, "versao_cadastro", lambda t, c: "versao-falsa")
    assert repo.versao_cadastro() == "versao-falsa"


# ---------------------------------------------------------------- consultas de cada execução
def _run(repo):
    return repo.iniciar_execucao("academico", "h", "{}", "teste00")


def test_registrar_e_ler_as_consultas_da_execucao(repo):
    run = _run(repo)
    itens = [("LA1", "inteligência artificial"), ("LX1", '"reconhecimento facial" site:gov.br')]
    repo.registrar_consultas_da_execucao(run, itens)
    assert repo.consultas_da_execucao(run) == itens
    assert repo.consultas_da_execucao("outra") == []


def test_regravar_igual_nao_muda_e_diferente_e_recusado(repo):
    run = _run(repo)
    repo.registrar_consultas_da_execucao(run, [("LA1", "a")])
    repo.registrar_consultas_da_execucao(run, iter([("LA1", "a")]))                # idempotente, iterável de uma passada
    with pytest.raises(ValueError) as e:
        repo.registrar_consultas_da_execucao(run, [("LA1", "b")])
    assert str(e.value) == "As consultas desta execução já foram gravadas com outro conteúdo."
    assert repo.consultas_da_execucao(run) == [("LA1", "a")] and not repo.conn.in_transaction


@pytest.mark.parametrize("nova", [[("LA2", "a"), ("LX1", "b")], [("LX1", "b"), ("LA1", "a")], [("LA1", "a")],
                                  [("LA1", "a"), ("LX1", "b"), ("LX2", "c")]])
def test_regravar_com_codigo_ordem_ou_tamanho_diferente_e_recusado(repo, nova):
    run = _run(repo)
    repo.registrar_consultas_da_execucao(run, [("LA1", "a"), ("LX1", "b")])
    with pytest.raises(ValueError):
        repo.registrar_consultas_da_execucao(run, nova)
    assert repo.consultas_da_execucao(run) == [("LA1", "a"), ("LX1", "b")]


@pytest.mark.parametrize("itens", [[], [("LA1",)], [("LA1", 3)], [(None, "a")], [("", "a")], [("LA1", "")], "LA1", "ab",
                                   [("LA1", "a", "x")], ["ab"], [{"LA1", "a"}], None, 5,
                                   [("  ", "a")], [("LA1", "   ")]])
def test_itens_invalidos_sao_recusados_sem_gravar(repo, itens):
    run = _run(repo)
    with pytest.raises(ValueError) as e:
        repo.registrar_consultas_da_execucao(run, itens)
    assert str(e.value) == "Consultas da execução inválidas."
    assert repo.consultas_da_execucao(run) == [] and not repo.conn.in_transaction


# ---------------------------------------------------------------- PostgreSQL herda os mesmos métodos
@pytest.mark.postgres
def test_no_postgres_como_no_sqlite(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        assert r.garantir_cadastro(INICIAIS, AGORA) is True and r.garantir_cadastro(INICIAIS, AGORA) is False
        termos, conjuntos = r.cadastro_termos()
        assert [t.id for t in termos] == ["LA1", "LA2", "LB1"] and [c.nome for c in conjuntos] == ["A", "B"]
        assert r.versao_cadastro() == CT.versao_cadastro(termos, conjuntos)
        run = _run(r)
        r.registrar_consultas_da_execucao(run, [("LA1", "a"), ("LX1", "b")])
        assert r.consultas_da_execucao(run) == [("LA1", "a"), ("LX1", "b")]
    finally:
        pool.close()


@pytest.mark.postgres
def test_no_postgres_as_colunas_e_a_colacao_sao_as_do_sqlite(pg_url, tmp_path):
    import psycopg
    from adaptadores import migrador_postgres as M
    M.aplicar(pg_url)
    sq = RepositorioSQLite(tmp_path / "x.db")
    try:
        with psycopg.connect(pg_url) as c:
            for t in ("conjuntos_termos", "termos_cadastro", "historico_termos", "execucao_consultas"):
                pg = c.execute("SELECT column_name, is_nullable, data_type, collation_name FROM information_schema.columns "
                               "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position", (t,)).fetchall()
                lite = [(x["name"], x["notnull"], x["pk"]) for x in sq.conn.execute(f"PRAGMA table_info({t})")]
                assert [r[0] for r in pg] == [x[0] for x in lite], t
                assert all(r[3] == "C" for r in pg if r[2] == "text"), t
                assert all((r[1] == "NO") == bool(x[1] or x[2]) for r, x in zip(pg, lite)), t
    finally:
        sq.fechar()
