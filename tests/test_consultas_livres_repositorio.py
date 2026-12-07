"""Tabela `termos_temporarios` (consultas livres do banco `vies`): um código `LX` por texto (pela chave de igualdade),
reaproveitado quando o mesmo texto volta e nunca reaproveitado para outro texto. Banco SQLite descartável em tmp_path."""
import pathlib
import re
import sqlite3
import threading

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite

RAIZ = pathlib.Path(__file__).resolve().parent.parent
AGORA = "2026-12-04T10:00:00+00:00"
COLUNAS = ["codigo", "texto", "chave", "run_id", "criado_em", "promovido_para", "dispensado_em", "dispensado_por"]


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "busca.db")
    yield r
    r.fechar()


def _run(repo):
    return repo.iniciar_execucao("academico", "h", "{}", "teste00")


@pytest.fixture
def run_id(repo):
    return _run(repo)


def _linhas(repo):
    return [tuple(l) for l in repo.conn.execute(
        "SELECT codigo, texto, chave, run_id, criado_em FROM termos_temporarios ORDER BY codigo")]


# ---------------------------------------------------------------- esquema

def test_tabela_tem_exatamente_as_colunas_na_ordem(repo):
    info = repo.conn.execute("PRAGMA table_info(termos_temporarios)").fetchall()
    assert [c["name"] for c in info] == COLUNAS
    por_nome = {c["name"]: c for c in info}
    assert all(por_nome[n]["type"] == "TEXT" for n in COLUNAS)
    assert por_nome["codigo"]["pk"] == 1
    assert all(por_nome[n]["notnull"] == 1 for n in ("texto", "chave", "run_id", "criado_em"))
    assert all(por_nome[n]["notnull"] == 0 for n in ("promovido_para", "dispensado_em", "dispensado_por"))


def test_chave_e_unica_e_codigo_e_chave_primaria(repo):
    run_id = _run(repo)
    repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX1', 'a', 'a', ?, ?)", (run_id, AGORA))
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX2', 'A', 'a', ?, ?)", (run_id, AGORA))
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX1', 'b', 'b', ?, ?)", (run_id, AGORA))
    repo.conn.rollback()


def test_migracao_postgres_cria_a_mesma_tabela_com_colacao_c():
    sql = (RAIZ / "adaptadores" / "postgres" / "migracoes" / "V0015_termos_temporarios.sql").read_text(encoding="utf-8")
    m = re.search(r"CREATE TABLE IF NOT EXISTS termos_temporarios \((.*?)\n\);", sql, re.S)
    assert m, "CREATE TABLE IF NOT EXISTS termos_temporarios"
    linhas = [l.strip().rstrip(",") for l in m.group(1).strip().splitlines() if l.strip() and not l.strip().startswith("--")]
    assert [l.split()[0] for l in linhas] == COLUNAS[:5]                                 # promovido_para vem na V0017
    assert all('TEXT COLLATE "C"' in l for l in linhas)
    assert "PRIMARY KEY" in linhas[0] and "UNIQUE" in linhas[2]
    assert all("NOT NULL" in l for l in linhas[1:])


# ---------------------------------------------------------------- registrar

def test_textos_diferentes_ganham_codigos_em_sequencia(repo):
    run_id = _run(repo)
    assert repo.registrar_termo_temporario("Polícia preditiva", run_id, AGORA) == "LX1"
    assert repo.registrar_termo_temporario("reconhecimento facial", run_id, AGORA) == "LX2"
    assert _linhas(repo) == [("LX1", "Polícia preditiva", "policia preditiva", run_id, AGORA),
                             ("LX2", "reconhecimento facial", "reconhecimento facial", run_id, AGORA)]
    assert not repo.conn.in_transaction


def test_mesma_chave_devolve_o_mesmo_codigo_e_nao_muda_nada(repo):
    run1, run2 = _run(repo), _run(repo)
    assert repo.registrar_termo_temporario("Polícia preditiva", run1, AGORA) == "LX1"
    antes = _linhas(repo)
    assert repo.registrar_termo_temporario("POLICIA PREDITIVA", run2, "2026-12-05T00:00:00+00:00") == "LX1"
    assert repo.registrar_termo_temporario("Polícia preditiva", run1, AGORA) == "LX1"
    assert _linhas(repo) == antes                                       # texto, execução e data da primeira vez
    assert not repo.conn.in_transaction


def test_codigo_novo_vem_depois_do_maior_ja_gravado(repo):
    run_id = _run(repo)
    repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX7', 'antigo', 'antigo', ?, ?)", (run_id, AGORA))
    repo.conn.commit()
    assert repo.registrar_termo_temporario("novo", run_id, AGORA) == "LX8"
    assert repo.registrar_termo_temporario("outro", run_id, AGORA) == "LX9"
    assert repo.registrar_termo_temporario("antigo", run_id, AGORA) == "LX7"


def test_codigo_nunca_e_reaproveitado_depois_de_buraco(repo):
    run_id = _run(repo)
    for codigo in ("LX1", "LX3"):
        repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES (?, ?, ?, ?, ?)", (codigo, codigo, codigo.lower(), run_id, AGORA))
    repo.conn.commit()
    assert repo.registrar_termo_temporario("novo", run_id, AGORA) == "LX4"


def test_registro_confirma_a_gravacao(repo, tmp_path):
    run_id = _run(repo)
    repo.registrar_termo_temporario("Polícia preditiva", run_id, AGORA)
    outra = sqlite3.connect(tmp_path / "busca.db")
    try:
        assert outra.execute("SELECT codigo, texto FROM termos_temporarios").fetchall() == [("LX1", "Polícia preditiva")]
    finally:
        outra.close()


# ---------------------------------------------------------------- leitura

def test_sem_termos_temporarios_devolve_dicionario_vazio(repo):
    assert repo.termos_temporarios() == {}


def test_termos_temporarios_em_ordem_numerica(repo):
    run_id = _run(repo)
    for codigo, texto in (("LX10", "dez"), ("LX2", "dois"), ("LX1", "um")):
        repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES (?, ?, ?, ?, ?)", (codigo, texto, texto, run_id, AGORA))
    repo.conn.commit()
    t = repo.termos_temporarios()
    assert t == {"LX1": "um", "LX2": "dois", "LX10": "dez"}
    assert list(t) == ["LX1", "LX2", "LX10"]


def test_leitura_depois_de_registrar(repo):
    run_id = _run(repo)
    repo.registrar_termo_temporario("b", run_id, AGORA)
    repo.registrar_termo_temporario("a", run_id, AGORA)
    assert list(repo.termos_temporarios().items()) == [("LX1", "b"), ("LX2", "a")]


# ---------------------------------------------------------------- escritores ao mesmo tempo

def _em_paralelo(caminho, pedidos):
    """Cada linha de execução abre a sua conexão; as exceções voltam nos resultados."""
    barreira = threading.Barrier(len(pedidos))
    resultados = [None] * len(pedidos)

    def trabalho(i, texto, chave, run_id):
        try:
            r = RepositorioSQLite(caminho)
            try:
                barreira.wait(timeout=30)
                resultados[i] = r.registrar_termo_temporario(texto, run_id, AGORA)
            finally:
                r.fechar()
        except Exception as e:                                          # noqa: BLE001 - a falha vira resultado
            resultados[i] = e
    fios = [threading.Thread(target=trabalho, args=(i, *p)) for i, p in enumerate(pedidos)]
    for f in fios:
        f.start()
    for f in fios:
        f.join(60)
    return resultados


def test_dois_escritores_com_textos_diferentes_ganham_codigos_diferentes(tmp_path):
    caminho = tmp_path / "busca.db"
    r = RepositorioSQLite(caminho)
    run_id = _run(r)
    r.fechar()
    resultados = _em_paralelo(caminho, [("a", "a", run_id), ("b", "b", run_id), ("c", "c", run_id)])
    assert sorted(resultados) == ["LX1", "LX2", "LX3"], resultados


def test_dois_escritores_com_o_mesmo_texto_ganham_o_mesmo_codigo(tmp_path):
    caminho = tmp_path / "busca.db"
    r = RepositorioSQLite(caminho)
    run_id = _run(r)
    r.fechar()
    resultados = _em_paralelo(caminho, [("a", "a", run_id), ("A", "a", run_id), ("a ", "a", run_id)])
    assert resultados == ["LX1", "LX1", "LX1"], resultados
    c = sqlite3.connect(caminho)
    try:
        assert c.execute("SELECT COUNT(*) FROM termos_temporarios").fetchone()[0] == 1
    finally:
        c.close()


def test_a_chave_gravada_vem_do_proprio_texto(repo, run_id):
    """O método calcula a chave pela regra única (chave_igualdade); quem chama não a informa."""
    from dominio.cadastro_termos import chave_igualdade
    repo.registrar_termo_temporario("  Polícia   Preditiva ", run_id, AGORA)
    linha = repo.conn.execute("SELECT texto, chave FROM termos_temporarios").fetchone()
    assert tuple(linha) == ("  Polícia   Preditiva ", chave_igualdade("  Polícia   Preditiva "))


@pytest.mark.parametrize("texto", [None, 3, ["a"], b"a"])
def test_texto_que_nao_e_str_e_recusado_sem_gravar(repo, run_id, texto):
    repo.registrar_termo_temporario("primeiro", run_id, AGORA)
    with pytest.raises(ValueError, match="^Texto inválido.$"):
        repo.registrar_termo_temporario(texto, run_id, AGORA)
    assert repo.conn.execute("SELECT COUNT(*) FROM termos_temporarios").fetchone()[0] == 1
    assert not repo.conn.in_transaction


@pytest.mark.postgres
def test_no_postgres_registra_e_reaproveita_como_no_sqlite(pg_url, tmp_path):
    """O repositório do PostgreSQL herda os dois métodos: mesma numeração, mesma chave, mesma ordem."""
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        repo = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        rid = _run(repo)
        assert repo.registrar_termo_temporario("Polícia preditiva", rid, AGORA) == "LX1"
        assert repo.registrar_termo_temporario("POLICIA  preditiva", rid, AGORA) == "LX1"
        assert repo.registrar_termo_temporario("reconhecimento facial", rid, AGORA) == "LX2"
        assert repo.termos_temporarios() == {"LX1": "Polícia preditiva", "LX2": "reconhecimento facial"}
    finally:
        pool.close()

