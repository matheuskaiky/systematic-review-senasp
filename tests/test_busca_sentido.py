"""Busca por frase (RB48-06b, D221): a frase vira vetor por uma chamada paga ao provedor de embeddings, registrada como
execução; até 200 buscas pagas por pessoa por dia; o vetor fica num cache pela impressão da frase normalizada, e a mesma
frase depois não paga de novo nem conta no limite. O texto digitado nunca é guardado."""
import hashlib
import sqlite3

import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.repositorio_sqlite import RepositorioSQLite
from adaptadores.simulados import EmbeddingsSimulado
from aplicacao import busca_sentido as AB
from dominio import busca_sentido as DB
from dominio.erros import ErroBuscaSentido

AGORA = "2026-12-07T10:00:00+00:00"
OUTRO_DIA = "2026-12-08T00:00:01+00:00"
T_FRASE = "Escreva uma frase de 3 a 300 caracteres, sem quebras de linha."
T_FALHA = "A busca por sentido não respondeu agora; tente de novo em instantes."


def t_limite(n):
    return f"Você já fez {n} buscas por sentido hoje; o limite volta amanhã."


# ---------------------------------------------------------------- domínio
@pytest.mark.parametrize("entrada, saida", [
    ("  Viés   ALGORÍTMICO  na polícia ", "viés algorítmico na polícia"),
    ("abc", "abc"),
    ("x" * 300, "x" * 300),
    ("  " + "y" * 300 + "  ", "y" * 300),                                       # o limite vale depois do strip
    ("Straße", "strasse"),                                                       # casefold, não lower
])
def test_limpar_frase_aceita(entrada, saida):
    assert DB.limpar_frase(entrada) == saida


@pytest.mark.parametrize("entrada", [None, 5, b"abc", "", "   ", "ab", "x" * 301, "duas\nlinhas", "com\ttab", "nulo\x00"])
def test_limpar_frase_recusa(entrada):
    with pytest.raises(ErroBuscaSentido) as e:
        DB.limpar_frase(entrada)
    assert str(e.value) == T_FRASE


def test_chave_da_consulta():
    esperado = hashlib.sha256("consulta-v1\x1fgemini\x1fgemini-embedding-2\x1f768\x1fviés algorítmico".encode("utf-8")).hexdigest()
    assert DB.chave_consulta("viés algorítmico", "gemini", "gemini-embedding-2", 768) == esperado
    assert DB.chave_consulta("viés algorítmico", "outro", "gemini-embedding-2", 768) != esperado


# ---------------------------------------------------------------- repositório
@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "v.db")
    yield r
    r.fechar()


def _buscas(repo):
    return [tuple(x) for x in repo.conn.execute("SELECT usuario_id, dia FROM buscas_sentido ORDER BY busca_id")]


def test_reserva_ate_o_limite_por_pessoa_e_por_dia(repo):
    ids = [repo.reservar_busca_sentido(7, AGORA, 2) for _ in range(2)]
    assert all(isinstance(i, int) for i in ids) and ids[0] != ids[1]
    assert repo.reservar_busca_sentido(7, AGORA, 2) is None                      # a terceira do dia
    assert isinstance(repo.reservar_busca_sentido(8, AGORA, 2), int)            # outra pessoa
    assert isinstance(repo.reservar_busca_sentido(7, OUTRO_DIA, 2), int)        # outro dia
    assert _buscas(repo) == [(7, "2026-12-07"), (7, "2026-12-07"), (8, "2026-12-07"), (7, "2026-12-08")]
    assert not repo.conn.in_transaction


@pytest.mark.parametrize("usuario_id, agora, limite", [
    (0, AGORA, 2), (-1, AGORA, 2), (True, AGORA, 2), ("7", AGORA, 2), (2 ** 63, AGORA, 2), (None, AGORA, 2),
    (7, AGORA, 0), (7, AGORA, 10001), (7, AGORA, True), (7, AGORA, "2"),
    (7, "ontem", 2), (7, "2026-12-07T10:00:00", 2), (7, "2026-12-07T10:00:00-03:00", 2), (7, None, 2),
])
def test_reserva_recusa_valores_invalidos(repo, usuario_id, agora, limite):
    with pytest.raises(ValueError):
        repo.reservar_busca_sentido(usuario_id, agora, limite)
    assert _buscas(repo) == [] and not repo.conn.in_transaction


def test_cache_guarda_e_devolve(repo):
    assert repo.vetor_em_cache("k1", "simulado", "simulado", 3) is None
    repo.guardar_vetor_consulta("k1", "simulado", "simulado", 3, [0.1, 0.2, 0.3], AGORA)
    assert repo.vetor_em_cache("k1", "simulado", "simulado", 3) == [0.1, 0.2, 0.3]
    repo.guardar_vetor_consulta("k1", "simulado", "simulado", 3, [0.9, 0.9, 0.9], AGORA)    # válido: o primeiro fica
    assert repo.vetor_em_cache("k1", "simulado", "simulado", 3) == [0.1, 0.2, 0.3]
    assert repo.vetor_em_cache("k1", "outro", "simulado", 3) is None                        # outro provedor
    assert repo.vetor_em_cache("k1", "simulado", "simulado", 4) is None                     # outra dimensão


def test_cache_invalido_conta_como_ausente_e_e_trocado(repo):
    repo.conn.execute("INSERT INTO vetores_consulta (chave, provedor, modelo, dimensao, vetor, criado_em) VALUES "
                      "('k2', 'simulado', 'simulado', 3, '[1, \"x\"]', ?)", (AGORA,))
    repo.conn.commit()
    assert repo.vetor_em_cache("k2", "simulado", "simulado", 3) is None
    repo.guardar_vetor_consulta("k2", "simulado", "simulado", 3, [0.4, 0.5, 0.6], AGORA)
    assert repo.vetor_em_cache("k2", "simulado", "simulado", 3) == [0.4, 0.5, 0.6]


# ---------------------------------------------------------------- aplicação
class _Gerador:
    """Gerador que conta as chamadas; `modo` decide a resposta."""
    nome, modelo, dimensao = "simulado", "simulado", 3

    def __init__(self, modo="ok"):
        self.modo, self.entradas = modo, []
        self._sim = EmbeddingsSimulado(3)

    def gerar(self, entradas, tarefa):
        self.entradas.append((entradas, tarefa))
        if self.modo == "levanta":
            raise RuntimeError("rede caiu")
        vetores, reg = self._sim.gerar(entradas, tarefa)
        if self.modo == "falha":
            reg.erro, vetores = "http 500", None
        if self.modo == "dois":
            vetores = vetores * 2
        return vetores, reg


def _buscar(repo, tmp_path, gerador, frase, usuario_id=7, agora=AGORA, limite=200):
    return AB.vetor_da_frase(repo, BrutoLocal(tmp_path / "raw"), gerador, frase, usuario_id, agora, limite, "hcfg", '{"x": 1}')


def _runs(repo):
    return [tuple(x) for x in repo.conn.execute("SELECT comando, status FROM execucoes ORDER BY iniciado_em, run_id")]


def _chamadas(repo):
    return [tuple(x) for x in repo.conn.execute("SELECT etapa, alvo_tipo, alvo_id, sucesso FROM chamadas ORDER BY chamada_id")]


def test_primeira_busca_paga_e_registra(repo, tmp_path):
    g = _Gerador()
    v = _buscar(repo, tmp_path, g, "  Viés   algorítmico ")
    assert len(v) == 3 and all(isinstance(x, float) for x in v)
    assert g.entradas == [([(None, "viés algorítmico")], "consulta")]            # o texto normalizado vai ao provedor
    assert _runs(repo) == [("buscar-por-sentido", "concluida")]
    chave = DB.chave_consulta("viés algorítmico", "simulado", "simulado", 3)
    assert _chamadas(repo) == [("busca_sentido", "frase", chave[:16], 1)]
    assert _buscas(repo) == [(7, "2026-12-07")]
    assert repo.vetor_em_cache(chave, "simulado", "simulado", 3) == v
    run = repo.conn.execute("SELECT run_id FROM execucoes").fetchone()[0]
    assert repo.conn.execute("SELECT valor FROM metricas_run WHERE run_id = ? AND chave = 'busca_sentido_limite_diario'",
                             (run,)).fetchone()[0] == 200


def test_mesma_frase_usa_o_cache(repo, tmp_path):
    g = _Gerador()
    v1 = _buscar(repo, tmp_path, g, "Viés algorítmico")
    v2 = _buscar(repo, tmp_path, g, "  viés    ALGORÍTMICO", usuario_id=8)
    assert v1 == v2 and len(g.entradas) == 1                                      # uma chamada só
    assert len(_runs(repo)) == 1 and len(_chamadas(repo)) == 1 and _buscas(repo) == [(7, "2026-12-07")]


def test_o_texto_nunca_e_guardado(repo, tmp_path):
    _buscar(repo, tmp_path, _Gerador(), "frase muito particular de teste")
    con = repo.conn
    for (tabela,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for linha in con.execute(f'SELECT * FROM "{tabela}"').fetchall():
            assert not any(isinstance(c, str) and "particular" in c for c in linha), tabela


def test_limite_diario(repo, tmp_path):
    g = _Gerador()
    _buscar(repo, tmp_path, g, "primeira frase", limite=2)
    _buscar(repo, tmp_path, g, "segunda frase", limite=2)
    with pytest.raises(ErroBuscaSentido) as e:
        _buscar(repo, tmp_path, g, "terceira frase", limite=2)
    assert str(e.value) == t_limite(2)
    assert len(g.entradas) == 2 and len(_runs(repo)) == 2                         # sem execução nem chamada na terceira
    assert _buscar(repo, tmp_path, g, "primeira frase", limite=2)                 # do cache: passa mesmo no limite


def test_frase_invalida_nao_grava_nada(repo, tmp_path):
    g = _Gerador()
    with pytest.raises(ErroBuscaSentido) as e:
        _buscar(repo, tmp_path, g, "ab")
    assert str(e.value) == T_FRASE and g.entradas == [] and _runs(repo) == [] and _buscas(repo) == []


@pytest.mark.parametrize("modo", ["falha", "dois", "levanta"])
def test_falha_do_provedor(repo, tmp_path, modo):
    g = _Gerador(modo)
    with pytest.raises(ErroBuscaSentido) as e:
        _buscar(repo, tmp_path, g, "frase que falha")
    assert str(e.value) == T_FALHA
    assert _runs(repo) == [("buscar-por-sentido", "falhou")]
    assert _buscas(repo) == [(7, "2026-12-07")]                                   # a cota fica gasta
    chave = DB.chave_consulta("frase que falha", "simulado", "simulado", 3)
    assert repo.vetor_em_cache(chave, "simulado", "simulado", 3) is None
    if modo == "falha":
        assert _chamadas(repo) == [("busca_sentido", "frase", chave[:16], 0)]    # a chamada paga fica registrada
    assert not repo.conn.in_transaction


# ---------------------------------------------------------------- esquema
def test_tabelas_no_esquema_e_na_migracao():
    from pathlib import Path
    raiz = Path(__file__).resolve().parents[1]
    sql = (raiz / "adaptadores" / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS buscas_sentido" in sql and "CREATE TABLE IF NOT EXISTS vetores_consulta" in sql
    mig = (raiz / "adaptadores" / "postgres" / "migracoes" / "V0022_busca_sentido.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS buscas_sentido" in mig and "CREATE TABLE IF NOT EXISTS vetores_consulta" in mig


@pytest.mark.postgres
def test_reserva_e_cache_no_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        assert isinstance(r.reservar_busca_sentido(7, AGORA, 1), int)
        assert r.reservar_busca_sentido(7, AGORA, 1) is None
        r.guardar_vetor_consulta("k", "simulado", "simulado", 3, [0.1, 0.2, 0.3], AGORA)
        assert r.vetor_em_cache("k", "simulado", "simulado", 3) == [0.1, 0.2, 0.3]
    finally:
        pool.close()
