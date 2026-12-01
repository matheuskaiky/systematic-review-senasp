"""Uso mensal das execuções pagas (SQLite e PostgreSQL): o mês do calendário no fuso de Brasília (UTC-3), o uso de cada
pessoa pelos seus pedidos confirmados no mês e o uso da pesquisa pelo custo real das chamadas do mês (a CLI local
incluída) mais as estimativas ainda reservadas. Valores fora do formato no banco falham fechados."""
from datetime import datetime, timedelta, timezone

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


def _sql(repo, sql, params=()):
    repo.conn.execute(sql, params)
    repo.conn.commit()


def _pedido(repo, usuario_id=7, estado="confirmado", estimativa=1.0, confirmado_em="2026-12-10T12:00:00+00:00",
            custo_real=None):
    pid = repo.criar_pedido_execucao_paga(usuario_id=usuario_id, login=f"u{usuario_id}", banco="vies",
                                          argumentos=["academico"], estimativa_usd=estimativa, codigo="ABCD2345",
                                          codigo_sal="ab" * 16, agora="2026-12-01T00:00:00+00:00")
    _sql(repo, "UPDATE pedidos_execucao_paga SET estado = ?, confirmado_em = ?, custo_real_usd = ? WHERE pedido_id = ?",
         (estado, confirmado_em, custo_real, pid))
    return pid


_N = [0]


def _chamada(repo, custo, quando="2026-12-10T12:00:00+00:00"):
    _N[0] += 1
    run = f"run{_N[0]}"
    _sql(repo, "INSERT INTO execucoes (run_id, iniciado_em, config_hash, config_json) VALUES (?, ?, 'h', '{}')", (run, quando))
    _sql(repo, "INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, custo_usd) "
               "VALUES (?, 'classificacao', 'p', '{}', ?, ?, ?)", (run, run, quando, custo))


def _uso(repo, **m):
    a = dict(banco="vies", usuario_id=7, agora=AGORA)
    a.update(m)
    return repo.uso_mensal_execucao_paga(**a)


# ---------------------------------------------------------------- o mês no fuso de Brasília

@pytest.mark.parametrize("agora, limites", [
    (datetime(2026, 12, 15, 12, tzinfo=timezone.utc), ("2026-12-01T03:00:00+00:00", "2027-01-01T03:00:00+00:00")),
    (datetime(2026, 12, 1, 2, 59, 59, tzinfo=timezone.utc), ("2026-11-01T03:00:00+00:00", "2026-12-01T03:00:00+00:00")),
    (datetime(2026, 12, 1, 3, 0, 0, tzinfo=timezone.utc), ("2026-12-01T03:00:00+00:00", "2027-01-01T03:00:00+00:00")),
    (datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc), ("2026-12-01T03:00:00+00:00", "2027-01-01T03:00:00+00:00")),
    (datetime(2027, 2, 28, 23, 0, tzinfo=timezone(timedelta(hours=-3))), ("2027-02-01T03:00:00+00:00", "2027-03-01T03:00:00+00:00")),
    (datetime(2028, 2, 29, 12, tzinfo=timezone.utc), ("2028-02-01T03:00:00+00:00", "2028-03-01T03:00:00+00:00")),
    (datetime(2026, 12, 15, 9, 0, 0, 999999, tzinfo=timezone(timedelta(hours=5))), ("2026-12-01T03:00:00+00:00", "2027-01-01T03:00:00+00:00")),
])
def test_limites_do_mes(agora, limites):
    assert EP.limites_do_mes(agora) == limites


@pytest.mark.parametrize("agora", [
    datetime(9999, 12, 15, tzinfo=timezone.utc),
    datetime(9999, 1, 1, 3, tzinfo=timezone.utc),                         # 00:00 de 01/01/9999 em Brasília
    datetime(1, 1, 1, 1, tzinfo=timezone(timedelta(hours=5))),            # a conversão estouraria
    datetime(2000, 1, 1, 2, 59, 59, tzinfo=timezone.utc),                 # 31/12/1999 em Brasília
])
def test_limites_do_mes_fora_do_intervalo(agora):
    with pytest.raises(ValueError, match="^agora fora do intervalo suportado$"):
        EP.limites_do_mes(agora)


@pytest.mark.parametrize("agora, limites", [
    (datetime(2000, 1, 1, 3, tzinfo=timezone.utc), ("2000-01-01T03:00:00+00:00", "2000-02-01T03:00:00+00:00")),
    (datetime(9998, 12, 31, 12, tzinfo=timezone.utc), ("9998-12-01T03:00:00+00:00", "9999-01-01T03:00:00+00:00")),
])
def test_limites_do_mes_nas_pontas_do_intervalo(agora, limites):
    assert EP.limites_do_mes(agora) == limites


@pytest.mark.parametrize("agora", [datetime(2026, 12, 15), "2026-12-15T12:00:00+00:00", None])
def test_limites_do_mes_exige_fuso(agora):
    with pytest.raises(ValueError, match="^agora precisa ter fuso horário$"):
        EP.limites_do_mes(agora)


def test_constantes():
    assert EP.FUSO_DO_MES == timezone(timedelta(hours=-3))
    assert EP.ESTADOS_COM_RESERVA == ("confirmado", "em_execucao")
    assert EP.ESTADOS_TERMINADOS == ("concluido", "falhou")


# ---------------------------------------------------------------- uso da pessoa

def test_banco_vazio(repo):
    assert _uso(repo) == {"usuario_usd": 0.0, "pesquisa_usd": 0.0}


def test_reservas_e_custos_reais_da_pessoa(repo):
    _pedido(repo, estado="confirmado", estimativa=1.0)
    _pedido(repo, estado="em_execucao", estimativa=2.0)
    _pedido(repo, estado="concluido", estimativa=4.0, custo_real=0.5)
    _pedido(repo, estado="falhou", estimativa=8.0, custo_real=0.25)
    _pedido(repo, estado="concluido", estimativa=16.0, custo_real=None)       # sem custo real: conta a estimativa
    _pedido(repo, estado="aguardando_codigo", estimativa=32.0)                # não confirmado: não conta
    _pedido(repo, estado="recusado", estimativa=64.0)                         # outro estado: não conta
    assert _uso(repo)["usuario_usd"] == 1.0 + 2.0 + 0.5 + 0.25 + 16.0


def test_so_os_pedidos_da_pessoa_e_do_mes(repo):
    _pedido(repo, usuario_id=7, estimativa=1.0)
    _pedido(repo, usuario_id=8, estimativa=2.0)                               # outra pessoa
    _pedido(repo, estimativa=4.0, confirmado_em="2026-12-01T02:59:59+00:00")  # 23:59:59 de 30/11 em Brasília
    _pedido(repo, estimativa=8.0, confirmado_em="2026-12-01T03:00:00+00:00")  # 00:00 de 01/12 em Brasília
    _pedido(repo, estimativa=16.0, confirmado_em="2027-01-01T03:00:00+00:00") # mês seguinte
    _pedido(repo, estimativa=32.0, confirmado_em=None)                        # sem confirmação
    assert _uso(repo)["usuario_usd"] == 1.0 + 8.0


def test_soma_exata(repo):
    _pedido(repo, estimativa=0.1)
    _pedido(repo, estimativa=0.2)
    assert _uso(repo)["usuario_usd"] == 0.3


# ---------------------------------------------------------------- uso da pesquisa

def test_reservas_da_pesquisa_respeitam_o_mes_da_confirmacao(repo):
    """O pedido de fábrica é criado em 01/12 00:00 UTC (30/11 em Brasília): conta pelo mês da confirmação, não da criação."""
    _pedido(repo, usuario_id=8, estimativa=1.0)                                              # confirmado em dezembro
    _pedido(repo, usuario_id=8, estimativa=2.0, confirmado_em="2026-12-01T02:59:59+00:00")   # novembro em Brasília
    _pedido(repo, usuario_id=8, estimativa=4.0, confirmado_em="2026-12-01T03:00:00+00:00")   # primeiro instante de dezembro
    _pedido(repo, usuario_id=8, estimativa=8.0, confirmado_em="2027-01-01T03:00:00+00:00")   # janeiro
    _pedido(repo, usuario_id=8, estimativa=16.0, confirmado_em=None)
    assert _uso(repo) == {"usuario_usd": 0.0, "pesquisa_usd": 1.0 + 4.0}


def test_pesquisa_soma_chamadas_do_mes_e_reservas_de_todos(repo):
    _chamada(repo, 0.5)
    _chamada(repo, 0.25, quando="2026-12-01T03:00:00+00:00")
    _chamada(repo, 100.0, quando="2026-12-01T02:59:59+00:00")                 # mês anterior
    _chamada(repo, 100.0, quando="2027-01-01T03:00:00+00:00")                 # mês seguinte
    _chamada(repo, None)                                                      # chamada sem custo (SerpApi): não soma
    _pedido(repo, usuario_id=7, estado="confirmado", estimativa=1.0)
    _pedido(repo, usuario_id=8, estado="em_execucao", estimativa=2.0)
    _pedido(repo, usuario_id=9, estado="concluido", estimativa=4.0, custo_real=3.0)   # já está nas chamadas: não soma de novo
    _pedido(repo, usuario_id=9, estado="aguardando_codigo", estimativa=8.0)
    assert _uso(repo)["pesquisa_usd"] == 0.5 + 0.25 + 1.0 + 2.0


# ---------------------------------------------------------------- valores do banco fora do formato: falha fechada

@pytest.mark.parametrize("coluna, valor", [("estimativa_usd", -1.0), ("custo_real_usd", -0.5), ("custo_real_usd", 1e300)])
def test_pedido_com_valor_invalido_falha_fechado(repo, coluna, valor):
    pid = _pedido(repo, estado="concluido" if coluna == "custo_real_usd" else "confirmado", custo_real=1.0)
    _sql(repo, f"UPDATE pedidos_execucao_paga SET {coluna} = ? WHERE pedido_id = ?", (valor, pid))
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        _uso(repo)


@pytest.mark.parametrize("tabela, coluna, valor", [
    ("pedidos_execucao_paga", "estimativa_usd", "1x"), ("pedidos_execucao_paga", "custo_real_usd", "abc"),
    ("chamadas", "custo_usd", "abc"), ("chamadas", "custo_usd", b"\x00"),
])
def test_texto_numa_coluna_de_custo_falha_fechado_no_sqlite(tmp_path, tabela, coluna, valor):
    """Só o SQLite guarda qualquer tipo em qualquer coluna."""
    r = RepositorioSQLite(tmp_path / "v.db")
    pid = _pedido(r, estado="concluido", custo_real=1.0)
    _chamada(r, 0.5)
    if tabela == "chamadas":
        _sql(r, "UPDATE chamadas SET custo_usd = ?", (valor,))
    else:
        _sql(r, f"UPDATE pedidos_execucao_paga SET {coluna} = ? WHERE pedido_id = ?", (valor, pid))
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        _uso(r)
    r.fechar()


def test_texto_numerico_vira_numero_no_sqlite(tmp_path):
    """A afinidade REAL do SQLite converte '0.5' em 0.5 ao gravar: o valor lido é um número válido e soma normalmente."""
    r = RepositorioSQLite(tmp_path / "v.db")
    _chamada(r, 0.5)
    _sql(r, "UPDATE chamadas SET custo_usd = ?", ("0.5",))
    assert _uso(r)["pesquisa_usd"] == 0.5
    r.fechar()


def test_chamada_com_custo_invalido_falha_fechado(repo):
    _chamada(repo, -0.01)
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        _uso(repo)


def test_soma_acima_do_limite_falha_fechado(repo):
    _chamada(repo, 6e8)
    _chamada(repo, 6e8)                                       # cada uma válida, a soma passa de US$ 10^9
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        _uso(repo)


def test_soma_no_limite_e_aceita(repo):
    _chamada(repo, 5e8)
    _chamada(repo, 5e8)
    assert _uso(repo)["pesquisa_usd"] == 1e9


def test_soma_da_pessoa_acima_do_limite_falha_fechado(repo):
    _pedido(repo, estimativa=6e8)
    _pedido(repo, estimativa=6e8)
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        _uso(repo)


def test_soma_da_pessoa_no_limite_e_aceita(repo):
    _pedido(repo, usuario_id=7, estado="concluido", estimativa=9.0, custo_real=5e8)
    _pedido(repo, usuario_id=7, estado="falhou", estimativa=9.0, custo_real=5e8)
    assert _uso(repo)["usuario_usd"] == 1e9


@pytest.mark.parametrize("com_transacao", [False, True])
def test_uso_so_le(tmp_path, com_transacao):
    """Nenhum comando que grava, com ou sem transação aberta (o PostgreSQL herda o mesmo código)."""
    r = RepositorioSQLite(tmp_path / "v.db")
    _pedido(r, estimativa=1.0)
    _chamada(r, 0.5)
    if com_transacao:
        r.conn.execute("BEGIN IMMEDIATE")
    comandos = []
    r.conn.set_trace_callback(comandos.append)
    _uso(r)
    r.conn.set_trace_callback(None)
    gravam = [c for c in comandos if c.lstrip().split(None, 1)[0].upper() in
              {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}]
    assert comandos and gravam == []
    if com_transacao:
        r.conn.rollback()
    r.fechar()


def test_valor_gigante_no_banco_falha_fechado(repo):
    _chamada(repo, 1e300)
    with pytest.raises(ValueError, match=f"^{M_CUSTO}$"):
        _uso(repo)


# ---------------------------------------------------------------- entradas

@pytest.mark.parametrize("mudancas, mensagem", [
    ({"banco": "real"}, EP.M_BANCO),
    ({"banco": None, "agora": None}, EP.M_BANCO),
    ({"agora": "2026-12-15T12:00:00"}, "agora precisa ter fuso horário"),
    ({"agora": None, "usuario_id": None}, "agora precisa ter fuso horário"),
    ({"usuario_id": None}, "usuario_id inválido"),
    ({"usuario_id": True}, "usuario_id inválido"),
    ({"usuario_id": 0}, "usuario_id inválido"),
    ({"usuario_id": GRANDE + 1}, "usuario_id inválido"),
    ({"usuario_id": "7"}, "usuario_id inválido"),
])
def test_uso_recusa_entradas(repo, mudancas, mensagem):
    with pytest.raises(ValueError) as e:
        _uso(repo, **mudancas)
    assert str(e.value) == mensagem


def test_uso_usa_os_limites_do_dominio(repo, monkeypatch):
    """Reuso, não cópia: o mês vem de execucao_paga.limites_do_mes."""
    vistos = []
    monkeypatch.setattr(EP, "limites_do_mes", lambda a: vistos.append(a) or ("2000-01-01T00:00:00+00:00", "2000-01-02T00:00:00+00:00"))
    _pedido(repo, estimativa=1.0)
    assert _uso(repo)["usuario_usd"] == 0.0
    assert vistos == [datetime(2026, 12, 15, 12, tzinfo=timezone.utc)]


def test_uso_dentro_de_uma_transacao_aberta_nao_a_fecha(repo):
    """A confirmação calcula o uso sob a própria trava de gravação: o método não abre, não confirma e não desfaz."""
    _pedido(repo, estimativa=1.0)
    repo.conn.execute("BEGIN IMMEDIATE")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estimativa_usd = 2.0")
    assert _uso(repo)["usuario_usd"] == 2.0                  # vê a gravação ainda não confirmada da mesma transação
    assert repo.conn.in_transaction
    repo.conn.rollback()
    assert _uso(repo)["usuario_usd"] == 1.0


def test_uso_sem_transacao_aberta_nao_deixa_nenhuma(repo):
    _uso(repo)
    assert not repo.conn.in_transaction


def test_uso_e_valido_para_a_avaliacao(repo):
    _chamada(repo, 0.5)
    _pedido(repo, estimativa=1.0)
    u = _uso(repo)
    av = EP.avaliar_pedido(chave_geral=True, banco="vies", estado="vigente", estimativa_usd=0.05, teto_execucao_usd=1.0,
                           limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0,
                           usado_mes_usuario_usd=u["usuario_usd"], usado_mes_global_usd=u["pesquisa_usd"],
                           execucao_em_andamento=False)
    assert av.permitido is True
