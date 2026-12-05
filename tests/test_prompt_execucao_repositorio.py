"""Tabela imutável `prompts_execucao` (D171 (6)): cada texto de prompt alterado fica guardado uma vez, pelo sha256,
com a versão de base, quem criou e quando; registrar de novo o mesmo texto não muda nada."""
import hashlib
import sqlite3
import threading

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite

AGORA = "2026-12-05T12:00:00+00:00"
DEPOIS = "2026-12-05T13:00:00+00:00"
TEXTO = "Sistema ção.\n\n===== MODELO DA MENSAGEM DO USUÁRIO =====\n\n{n} {origem} {linhas}"
SHA = hashlib.sha256(TEXTO.encode("utf-8")).hexdigest()
T_PARAM = "Parâmetros inválidos para registrar o prompt."


@pytest.fixture
def r(tmp_path):
    repo = RepositorioSQLite(tmp_path / "vies.db")
    yield repo
    repo.fechar()


def _linhas(repo):
    return [tuple(x) for x in repo.conn.execute(
        "SELECT sha256, texto, versao_base, criado_por, criado_em FROM prompts_execucao ORDER BY sha256")]


def test_colunas_da_tabela(r):
    colunas = [(c[1], c[2], c[3], c[5]) for c in r.conn.execute("PRAGMA table_info(prompts_execucao)")]
    assert colunas == [("sha256", "TEXT", 0, 1), ("texto", "TEXT", 1, 0), ("versao_base", "TEXT", 1, 0),
                       ("criado_por", "TEXT", 0, 0), ("criado_em", "TEXT", 1, 0)]


def test_banco_antigo_ganha_a_tabela_ao_abrir(tmp_path):
    caminho = tmp_path / "antigo.db"
    RepositorioSQLite(caminho).fechar()
    con = sqlite3.connect(caminho)
    con.execute("DROP TABLE prompts_execucao")
    con.execute("DELETE FROM meta_schema")              # um banco de antes desta tabela tem outra assinatura
    con.commit()
    con.close()
    RepositorioSQLite(caminho).fechar()
    assert sqlite3.connect(caminho).execute("SELECT COUNT(*) FROM prompts_execucao").fetchone()[0] == 0


def test_registrar_e_ler(r):
    assert r.registrar_prompt_execucao(TEXTO, "v2", "ana", AGORA) == SHA
    assert _linhas(r) == [(SHA, TEXTO, "v2", "ana", AGORA)]
    assert r.prompt_execucao(SHA) == {"sha256": SHA, "texto": TEXTO, "versao_base": "v2", "criado_por": "ana",
                                      "criado_em": AGORA}
    assert not r.conn.in_transaction


def test_criado_por_nulo_vem_da_linha_de_comando(r):
    assert r.registrar_prompt_execucao(TEXTO, "v2", None, AGORA) == SHA
    assert r.prompt_execucao(SHA)["criado_por"] is None


def test_registrar_de_novo_nao_muda_a_linha(r):
    r.registrar_prompt_execucao(TEXTO, "v2", "ana", AGORA)
    assert r.registrar_prompt_execucao(TEXTO, "v3", "bia", DEPOIS) == SHA          # mesmo texto: mesma linha
    assert _linhas(r) == [(SHA, TEXTO, "v2", "ana", AGORA)]
    assert not r.conn.in_transaction


def test_textos_diferentes_viram_linhas_diferentes(r):
    a = r.registrar_prompt_execucao(TEXTO, "v2", "ana", AGORA)
    b = r.registrar_prompt_execucao(TEXTO + " ", "v2", "ana", AGORA)
    c = r.registrar_prompt_execucao(TEXTO.replace("ção", "çao"), "v2", "ana", AGORA)
    assert len({a, b, c}) == 3 and len(_linhas(r)) == 3


def test_o_texto_e_guardado_cru(r):
    texto = "  espaços e \t tabulação \n\n"
    sha = r.registrar_prompt_execucao(texto, "v2", None, AGORA)
    assert r.prompt_execucao(sha)["texto"] == texto and sha == hashlib.sha256(texto.encode()).hexdigest()


def test_o_sha_vem_do_dominio(r, monkeypatch):
    from dominio import prompt_execucao as PE
    monkeypatch.setattr(PE, "sha256_texto", lambda t: "f" * 64)
    assert r.registrar_prompt_execucao(TEXTO, "v2", None, AGORA) == "f" * 64
    assert r.prompt_execucao("f" * 64)["texto"] == TEXTO


@pytest.mark.parametrize("args", [
    (None, "v2", None, AGORA), (b"x", "v2", None, AGORA), (1, "v2", None, AGORA), (["x"], "v2", None, AGORA),
    (TEXTO, "", None, AGORA), (TEXTO, None, None, AGORA), (TEXTO, 2, None, AGORA), (TEXTO, ["v2"], None, AGORA),
    (TEXTO, "v2", 7, AGORA), (TEXTO, "v2", b"ana", AGORA), (TEXTO, "v2", ["ana"], AGORA), (TEXTO, "v2", {"a": 1}, AGORA),
    (TEXTO, "v2", None, None), (TEXTO, "v2", None, 1), (TEXTO, "v2", None, ["x"]),
], ids=lambda v: repr(v)[:20])
def test_parametros_invalidos_nao_gravam(r, args):
    r.registrar_prompt_execucao(TEXTO + "ok", "v2", None, AGORA)       # um registro válido antes: o método existe e grava
    with pytest.raises(ValueError) as e:
        r.registrar_prompt_execucao(*args)
    assert str(e.value) == T_PARAM
    assert len(_linhas(r)) == 1 and not r.conn.in_transaction


def test_dentro_de_transacao_do_chamador_grava_e_confirma(r):
    r.conn.execute("BEGIN IMMEDIATE")
    assert r.registrar_prompt_execucao(TEXTO, "v2", None, AGORA) == SHA
    assert not r.conn.in_transaction and len(_linhas(r)) == 1


def test_falha_no_meio_desfaz_e_sobe(r, monkeypatch):
    r.registrar_prompt_execucao(TEXTO + "ok", "v2", None, AGORA)
    con = r.conn

    class Quebra:
        def __getattr__(self, nome):
            return getattr(con, nome)

        def execute(self, sql, *p):
            if sql.lstrip().upper().startswith("INSERT"):
                raise sqlite3.OperationalError("disco cheio")
            return con.execute(sql, *p)
    monkeypatch.setattr(r, "conn", Quebra())
    with pytest.raises(sqlite3.OperationalError, match="disco cheio"):
        r.registrar_prompt_execucao(TEXTO, "v2", None, AGORA)
    monkeypatch.undo()
    assert not r.conn.in_transaction and len(_linhas(r)) == 1


def test_dois_processos_registram_o_mesmo_texto(tmp_path):
    caminho = tmp_path / "vies.db"
    RepositorioSQLite(caminho).fechar()
    resultados, erros = [], []

    def registrar():
        repo = RepositorioSQLite(caminho)
        try:
            resultados.append(repo.registrar_prompt_execucao(TEXTO, "v2", None, AGORA))
        except BaseException as e:          # o erro da thread entra no resultado
            erros.append(e)
        finally:
            repo.fechar()
    ts = [threading.Thread(target=registrar) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert erros == [] and resultados == [SHA] * 4
    assert sqlite3.connect(caminho).execute("SELECT COUNT(*) FROM prompts_execucao").fetchone()[0] == 1


@pytest.mark.parametrize("valor", [
    "0" * 64, "A" * 64, "a" * 63, "", None, 7, ["a" * 64], {"a": 1}, b"a" * 64, 10 ** 10000, SHA.upper(), SHA + "\n",
], ids=lambda v: type(v).__name__)
def test_ler_sha_desconhecido_ou_invalido_da_none(r, valor):
    r.registrar_prompt_execucao(TEXTO, "v2", None, AGORA)
    assert r.prompt_execucao(SHA)["sha256"] == SHA
    assert r.prompt_execucao(valor) is None


def test_ler_sha_invalido_nao_vai_ao_banco(r):
    r.registrar_prompt_execucao(TEXTO, "v2", None, AGORA)
    sqls = []
    r.conn.set_trace_callback(sqls.append)
    try:
        assert r.prompt_execucao(["x"]) is None and r.prompt_execucao("x") is None
    finally:
        r.conn.set_trace_callback(None)
    assert sqls == []


def test_nenhum_metodo_altera_ou_apaga_prompts():
    import inspect
    import re
    fonte = inspect.getsource(RepositorioSQLite)
    for proibido in (r"UPDATE\s+prompts_execucao\b", r"DELETE\s+FROM\s+prompts_execucao\b",
                     r"REPLACE\s+INTO\s+prompts_execucao\b", r"DROP\s+TABLE\s+(IF\s+EXISTS\s+)?prompts_execucao\b"):
        assert re.search(proibido, fonte, re.IGNORECASE) is None, proibido


# ---------------------------------------------------------------- PostgreSQL
@pytest.mark.postgres
def test_no_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        assert r.registrar_prompt_execucao(TEXTO, "v2", "ana", AGORA) == SHA
        assert r.registrar_prompt_execucao(TEXTO, "v3", None, DEPOIS) == SHA
        assert r.prompt_execucao(SHA) == {"sha256": SHA, "texto": TEXTO, "versao_base": "v2", "criado_por": "ana",
                                          "criado_em": AGORA}
        assert r.prompt_execucao("0" * 64) is None
        with pool.connection() as c:
            assert c.execute("SELECT COUNT(*) FROM prompts_execucao").fetchone()[0] == 1
            colunas = [tuple(x) for x in c.execute(
                "SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name = 'prompts_execucao' "
                "AND table_schema = current_schema() ORDER BY ordinal_position")]
            assert colunas == [("sha256", "NO"), ("texto", "NO"), ("versao_base", "NO"), ("criado_por", "YES"),
                               ("criado_em", "NO")]
            colacoes = [tuple(x) for x in c.execute(
                "SELECT column_name, data_type, collation_name FROM information_schema.columns WHERE table_name = "
                "'prompts_execucao' AND table_schema = current_schema() ORDER BY ordinal_position")]
            assert colacoes == [(n, "text", "C") for n in ("sha256", "texto", "versao_base", "criado_por", "criado_em")]
        import psycopg
        with pytest.raises(psycopg.errors.UniqueViolation):
            with pool.connection() as c:
                c.execute("INSERT INTO prompts_execucao (sha256, texto, versao_base, criado_em) VALUES (%s, 'x', 'v2', 'a')",
                          (SHA,))
    finally:
        pool.close()
