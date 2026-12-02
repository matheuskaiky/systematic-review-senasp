"""Custos das execuções pagas no mês (SQLite e PostgreSQL): o resumo por pessoa (pedidos confirmados no mês, reservado,
custo real, terminados sem custo real, terminados acima da estimativa) e a lista dos pedidos do mês com a estimativa e o
custo real lado a lado. O mês é o do calendário em Brasília (D174); valores fora do formato no banco falham fechados."""
import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import execucao_paga as EP

AGORA = "2026-12-15T12:00:00+00:00"
M_CUSTO = "valor de custo inválido no banco"
GRANDE = 9223372036854775807


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def repo(request, tmp_path):
    if request.param == "sqlite":
        r = RepositorioSQLite(tmp_path / "vies.db")
        yield r
        r.fechar()
        return
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    from adaptadores.repositorio_postgres import RepositorioPostgres
    url = request.getfixturevalue("pg_url")
    M.aplicar(url)
    pool = criar_pool(url, maximo=4)
    r = RepositorioPostgres(pool, chaves_do_banco(pool))
    yield r
    r.fechar()
    pool.close()


def _pedido(repo, usuario_id=7, login=None, estado="confirmado", estimativa=1.0, custo_real=None,
            confirmado_em="2026-12-10T12:00:00+00:00", terminado_em=None):
    pid = repo.criar_pedido_execucao_paga(usuario_id=usuario_id, login=login or f"u{usuario_id}", banco="vies",
                                          argumentos=["academico"], estimativa_usd=estimativa, codigo="ABCD2345",
                                          codigo_sal="ab" * 16, agora="2026-12-01T00:00:00+00:00")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = ?, confirmado_em = ?, custo_real_usd = ?, terminado_em = ? "
                      "WHERE pedido_id = ?", (estado, confirmado_em, custo_real, terminado_em, pid))
    repo.conn.commit()
    return pid


# ---------------------------------------------------------------- resumo por pessoa

def test_banco_vazio(repo):
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA) == []
    assert repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA) == []


def test_resumo_por_pessoa(repo):
    _pedido(repo, 7, "maria", "confirmado", 1.0)
    _pedido(repo, 7, "maria", "em_execucao", 2.0)
    _pedido(repo, 7, "maria", "concluido", 4.0, custo_real=0.5)
    _pedido(repo, 7, "maria", "falhou", 8.0, custo_real=9.0)                 # acima da estimativa
    _pedido(repo, 7, "maria", "concluido", 16.0, custo_real=None)           # terminado sem custo real
    _pedido(repo, 7, "maria", "recusado", 32.0)                             # não conta
    _pedido(repo, 7, "maria", "aguardando_codigo", 64.0, confirmado_em=None)
    _pedido(repo, 8, "ana", "concluido", 1.0, custo_real=1.0)               # igual à estimativa: não é alerta
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA) == [
        {"usuario_id": 8, "login": "ana", "pedidos": 1, "reservado_usd": 0.0, "real_usd": 1.0,
         "sem_custo_real": 0, "acima_da_estimativa": 0},
        {"usuario_id": 7, "login": "maria", "pedidos": 5, "reservado_usd": 3.0, "real_usd": 9.5,
         "sem_custo_real": 1, "acima_da_estimativa": 1},
    ]


def test_resumo_so_do_mes_e_em_ordem_de_login(repo):
    _pedido(repo, 9, "bia", confirmado_em="2026-12-01T02:59:59+00:00")      # novembro em Brasília
    _pedido(repo, 9, "bia", confirmado_em="2027-01-01T03:00:00+00:00")      # janeiro
    _pedido(repo, 8, "Ana", confirmado_em="2026-12-01T03:00:00+00:00")
    _pedido(repo, 7, "ana", confirmado_em="2026-12-31T23:59:59+00:00")
    assert [(r["login"], r["usuario_id"]) for r in repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)] == [
        ("Ana", 8), ("ana", 7)]                                               # ordem: login (binário), depois id


def test_login_mais_recente_da_pessoa(repo):
    _pedido(repo, 7, "maria", confirmado_em="2026-12-02T12:00:00+00:00")
    _pedido(repo, 7, "maria.s", confirmado_em="2026-12-03T12:00:00+00:00")   # login trocado depois
    [r] = repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
    assert (r["login"], r["pedidos"]) == ("maria.s", 2)


def test_soma_exata(repo):
    _pedido(repo, estado="concluido", estimativa=1.0, custo_real=0.1)
    _pedido(repo, estado="concluido", estimativa=1.0, custo_real=0.2)
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)[0]["real_usd"] == 0.3


# ---------------------------------------------------------------- pedidos do mês

def test_pedidos_do_mes(repo):
    a = _pedido(repo, 7, "maria", "concluido", 1.0, custo_real=1.5, confirmado_em="2026-12-10T12:00:00+00:00",
                terminado_em="2026-12-10T12:30:00+00:00")
    b = _pedido(repo, 8, "ana", "confirmado", 2.0, confirmado_em="2026-12-11T12:00:00+00:00")
    _pedido(repo, 8, "ana", "recusado", 4.0, confirmado_em="2026-12-12T12:00:00+00:00")
    assert repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA) == [
        {"pedido_id": b, "usuario_id": 8, "login": "ana", "estado": "confirmado", "estimativa_usd": 2.0,
         "custo_real_usd": None, "confirmado_em": "2026-12-11T12:00:00+00:00", "terminado_em": None,
         "acima_da_estimativa": False},
        {"pedido_id": a, "usuario_id": 7, "login": "maria", "estado": "concluido", "estimativa_usd": 1.0,
         "custo_real_usd": 1.5, "confirmado_em": "2026-12-10T12:00:00+00:00", "terminado_em": "2026-12-10T12:30:00+00:00",
         "acima_da_estimativa": True},
    ]
    assert [p["pedido_id"] for p in repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA, usuario_id=7)] == [a]


def test_pedidos_no_mesmo_instante_em_ordem_de_id_decrescente(repo):
    a = _pedido(repo, confirmado_em="2026-12-10T12:00:00+00:00")
    b = _pedido(repo, confirmado_em="2026-12-10T12:00:00+00:00")
    assert [p["pedido_id"] for p in repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA)] == [b, a]


# ---------------------------------------------------------------- falha fechada e entradas

@pytest.mark.parametrize("coluna, valor", [("estimativa_usd", -1.0), ("custo_real_usd", -0.5), ("custo_real_usd", 1e300)])
def test_valor_invalido_no_banco_falha_fechado(repo, coluna, valor):
    pid = _pedido(repo, estado="concluido", custo_real=1.0)
    repo.conn.execute(f"UPDATE pedidos_execucao_paga SET {coluna} = ? WHERE pedido_id = ?", (valor, pid))
    repo.conn.commit()
    for metodo in (repo.resumo_mensal_execucao_paga, repo.pedidos_do_mes_execucao_paga):
        with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
            metodo(banco="vies", agora=AGORA)


def test_texto_numa_coluna_de_custo_no_sqlite(tmp_path):
    r = RepositorioSQLite(tmp_path / "v.db")
    pid = _pedido(r, estado="concluido", custo_real=1.0)
    r.conn.execute("UPDATE pedidos_execucao_paga SET custo_real_usd = 'abc' WHERE pedido_id = ?", (pid,))
    r.conn.commit()
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        r.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
    r.fechar()


@pytest.mark.parametrize("mudancas, mensagem", [
    ({"banco": "real"}, EP.M_BANCO),
    ({"banco": [], "agora": None}, EP.M_BANCO),
    ({"agora": "2026-12-15T12:00:00"}, "agora precisa ter fuso horário"),
    ({"agora": None}, "agora precisa ter fuso horário"),
])
def test_entradas(repo, mudancas, mensagem):
    a = dict(banco="vies", agora=AGORA)
    a.update(mudancas)
    for metodo in (repo.resumo_mensal_execucao_paga, repo.pedidos_do_mes_execucao_paga):
        with pytest.raises(ValueError) as e:
            metodo(**a)
        assert str(e.value) == mensagem


@pytest.mark.parametrize("ruim", [0, -1, True, "7", GRANDE + 1, 7.0])
def test_usuario_invalido_na_lista(repo, ruim):
    _pedido(repo)
    with pytest.raises(ValueError, match="^usuario_id inválido$"):
        repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA, usuario_id=ruim)


def test_mes_vem_do_dominio(repo, monkeypatch):
    vistos = []
    monkeypatch.setattr(EP, "limites_do_mes", lambda a: vistos.append(a) or ("2000-01-01T00:00:00+00:00", "2000-01-02T00:00:00+00:00"))
    _pedido(repo)
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA) == []
    assert repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA) == []
    assert len(vistos) == 2


def test_so_le(tmp_path):
    r = RepositorioSQLite(tmp_path / "v.db")
    _pedido(r)
    comandos = []
    r.conn.set_trace_callback(comandos.append)
    r.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
    r.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA)
    r.conn.set_trace_callback(None)
    assert comandos and not [c for c in comandos if c.lstrip().split(None, 1)[0].upper() in
                             {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER",
                              "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "END"}]
    r.fechar()


def test_nao_abre_nem_fecha_transacao(repo):
    _pedido(repo, estado="concluido", custo_real=1.0)
    repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
    repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA)
    assert not repo.conn.in_transaction
    repo.conn.execute("BEGIN IMMEDIATE")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET custo_real_usd = 2.0")
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)[0]["real_usd"] == 2.0   # vê a gravação aberta
    repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA)
    assert repo.conn.in_transaction
    repo.conn.rollback()


def test_expirado_e_outro_banco_nao_contam(repo):
    _pedido(repo, 7, "maria", "expirado", 1.0)
    outro = _pedido(repo, 7, "maria", "confirmado", 2.0)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET banco = 'real' WHERE pedido_id = ?", (outro,))
    repo.conn.commit()
    _pedido(repo, 7, "maria", "confirmado", 4.0)
    [r] = repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
    assert (r["pedidos"], r["reservado_usd"]) == (1, 4.0)
    assert [p["estimativa_usd"] for p in repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA)] == [4.0]


def test_mes_da_confirmacao_mesmo_terminando_no_mes_seguinte(repo):
    _pedido(repo, estado="concluido", estimativa=1.0, custo_real=0.75, confirmado_em="2026-12-31T23:00:00+00:00",
            terminado_em="2027-01-01T04:00:00+00:00")
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)[0]["real_usd"] == 0.75
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora="2027-01-15T12:00:00+00:00") == []


@pytest.mark.parametrize("estado, estimativa, custo", [("concluido", 1.0, 6e8), ("confirmado", 6e8, None)])
def test_soma_acima_do_limite_falha_fechado(repo, estado, estimativa, custo):
    _pedido(repo, estado=estado, estimativa=estimativa, custo_real=custo)
    _pedido(repo, estado=estado, estimativa=estimativa, custo_real=custo)
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)


def test_terminado_sem_custo_real_nao_e_alerta(repo):
    _pedido(repo, estado="concluido", estimativa=1.0, custo_real=None)
    [p] = repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA)
    assert (p["custo_real_usd"], p["acima_da_estimativa"]) == (None, False)


def test_login_no_empate_de_horario_e_o_do_maior_pedido(repo):
    _pedido(repo, 7, "primeiro", confirmado_em="2026-12-03T12:00:00+00:00")
    _pedido(repo, 7, "segundo", confirmado_em="2026-12-03T12:00:00+00:00")
    assert repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)[0]["login"] == "segundo"


@pytest.mark.parametrize("mudancas, mensagem", [
    ({"agora": None, "usuario_id": 0}, "agora precisa ter fuso horário"),
    ({"banco": "real", "usuario_id": True}, EP.M_BANCO),
])
def test_usuario_e_conferido_depois_das_regras_comuns(repo, mudancas, mensagem):
    a = dict(banco="vies", agora=AGORA)
    a.update(mudancas)
    with pytest.raises(ValueError) as e:
        repo.pedidos_do_mes_execucao_paga(**a)
    assert str(e.value) == mensagem


class _Espiao:
    """Conexão que delega tudo e registra o que o método pede (igual nos dois bancos)."""
    def __init__(self, real):
        self._real, self.chamadas = real, []

    def execute(self, sql, *a, **k):
        self.chamadas.append(("execute", sql.lstrip().split(None, 1)[0].upper()))
        return self._real.execute(sql, *a, **k)

    def commit(self):
        self.chamadas.append(("commit", None))
        return self._real.commit()

    def rollback(self):
        self.chamadas.append(("rollback", None))
        return self._real.rollback()

    def __getattr__(self, nome):
        return getattr(self._real, nome)


def test_sem_comando_nem_chamada_de_transacao_nos_dois_bancos(repo):
    _pedido(repo, estado="concluido", custo_real=1.0)
    real = repo.conn
    espiao = _Espiao(real)
    repo.conn = espiao
    try:
        repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
        repo.pedidos_do_mes_execucao_paga(banco="vies", agora=AGORA, usuario_id=7)
    finally:
        repo.conn = real
    assert espiao.chamadas and all(c == ("execute", "SELECT") for c in espiao.chamadas)


def test_resumo_soma_pela_regra_unica_do_repositorio(repo, monkeypatch):
    """Reuso, não cópia: cada total do resumo passa pelo mesmo somador do uso mensal."""
    import adaptadores.repositorio_sqlite as RS
    vistos = []

    def somador(valores):
        vistos.append(sorted(valores))
        return RS.Decimal("7")
    monkeypatch.setattr(RS, "_somar_custos_banco", somador)
    _pedido(repo, 7, "maria", "confirmado", 1.0)
    _pedido(repo, 7, "maria", "concluido", 2.0, custo_real=0.5)
    [r] = repo.resumo_mensal_execucao_paga(banco="vies", agora=AGORA)
    assert (r["reservado_usd"], r["real_usd"]) == (7.0, 7.0)
    assert sorted(vistos) == [[0.5], [1.0]]
