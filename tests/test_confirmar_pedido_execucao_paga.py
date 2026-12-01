"""Confirmação de um pedido de execução paga pelo código (SQLite e PostgreSQL): numa transação de gravação com trava, o
código é conferido, uma tentativa errada é contada, e o código certo só confirma depois de reavaliar a chave geral, a
concessão, os três tetos (com as reservas do mês) e se já há execução paga em andamento. Duas confirmações ao mesmo
tempo nunca passam juntas do teto."""
import threading
from datetime import datetime, timezone

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import execucao_paga as EP

CRIADO = "2026-12-15T12:00:00+00:00"
AGORA = "2026-12-15T12:05:00+00:00"
GRANDE = 9223372036854775807


def _abrir(request, tmp_path):
    if request.param == "sqlite":
        caminho = tmp_path / "vies.db"
        return (lambda: RepositorioSQLite(caminho)), (lambda: None)
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    from adaptadores.repositorio_postgres import RepositorioPostgres
    url = request.getfixturevalue("pg_url")
    M.aplicar(url)
    pool = criar_pool(url, maximo=6)
    chaves = chaves_do_banco(pool)
    return (lambda: RepositorioPostgres(pool, chaves)), pool.close


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def fabrica(request, tmp_path):
    novo, fechar = _abrir(request, tmp_path)
    abertos = []

    def criar(registrar=True):
        r = novo()
        if registrar:                          # registrado: fechado no fim, na thread principal
            abertos.append(r)
        return r
    yield criar
    for r in abertos:
        r.fechar()
    fechar()


@pytest.fixture
def repo(fabrica):
    return fabrica()


def _pedido(repo, usuario_id=7, estimativa=0.5, codigo="ABCD2345"):
    return repo.criar_pedido_execucao_paga(usuario_id=usuario_id, login=f"u{usuario_id}", banco="vies",
                                           argumentos=["academico", "--banco", "vies"], estimativa_usd=estimativa,
                                           codigo=codigo, codigo_sal="ab" * 16, agora=CRIADO)


def _confirmar(repo, pid, **m):
    a = dict(pedido_id=pid, usuario_id=7, digitado="ABCD2345", agora=AGORA, chave_geral=True, estado_concessao="vigente",
             teto_execucao_usd=1.0, limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0)
    a.update(m)
    return repo.confirmar_pedido_execucao_paga(**a)


def _estados(repo, pid):
    return [(h["de_estado"], h["para_estado"]) for h in repo.historico_pedido_execucao_paga(pid)]


# ---------------------------------------------------------------- código certo e reavaliação

def test_codigo_certo_confirma_e_registra(repo):
    pid = _pedido(repo)
    assert _confirmar(repo, pid, digitado="abcd-2345") == {"resultado": "confirmado", "motivos": ()}
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["confirmado_em"], p["tentativas"]) == ("confirmado", "2026-12-15T12:05:00+00:00", 0)
    assert _estados(repo, pid) == [(None, "aguardando_codigo"), ("aguardando_codigo", "confirmado")]
    assert repo.historico_pedido_execucao_paga(pid)[-1]["quando"] == "2026-12-15T12:05:00+00:00"
    assert not repo.conn.in_transaction


def test_confirmado_em_sempre_em_utc(repo):
    pid = _pedido(repo)
    _confirmar(repo, pid, agora="2026-12-15T09:05:00-03:00")
    assert repo.pedido_execucao_paga(pid)["confirmado_em"] == "2026-12-15T12:05:00+00:00"


def test_codigo_e_de_uso_unico(repo):
    pid = _pedido(repo)
    _confirmar(repo, pid)
    assert _confirmar(repo, pid) == {"resultado": "indisponivel", "motivos": (EP.MENSAGENS_CODIGO["indisponivel"],)}
    assert len(_estados(repo, pid)) == 2


@pytest.mark.parametrize("mudancas, motivos", [
    ({"chave_geral": False}, (EP.M_DESLIGADO,)),
    ({"estado_concessao": "revogada"}, (EP.M_REVOGADA,)),
    ({"estado_concessao": "ausente"}, (EP.M_AUSENTE,)),
    ({"teto_execucao_usd": None}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"teto_execucao_usd": 0.4}, ("A estimativa (US$ 0,5000) passa do teto por execução (US$ 0,4000).",)),
])
def test_codigo_certo_mas_avaliacao_recusa(repo, mudancas, motivos):
    pid = _pedido(repo)
    assert _confirmar(repo, pid, **mudancas) == {"resultado": "recusado", "motivos": motivos}
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["confirmado_em"]) == ("recusado", None)
    h = repo.historico_pedido_execucao_paga(pid)[-1]
    assert (h["de_estado"], h["para_estado"], h["detalhe"]) == ("aguardando_codigo", "recusado", " ".join(motivos))


def test_reservas_do_mes_entram_no_teto_da_pessoa(repo):
    a = _pedido(repo, estimativa=3.0)
    b = _pedido(repo, estimativa=3.0, codigo="WXYZ6789")
    assert _confirmar(repo, a, teto_execucao_usd=10.0)["resultado"] == "confirmado"
    r = _confirmar(repo, b, digitado="WXYZ6789", teto_execucao_usd=10.0)
    assert r["resultado"] == "recusado"
    assert r["motivos"][0] == ("A execução passaria do seu teto mensal: já usado US$ 3,0000 de US$ 5,0000; "
                               "esta execução pode custar até US$ 3,0000.")


def test_outro_pedido_confirmado_conta_como_execucao_em_andamento(repo):
    a = _pedido(repo, usuario_id=8)
    b = _pedido(repo, codigo="WXYZ6789")
    assert _confirmar(repo, a, usuario_id=8)["resultado"] == "confirmado"
    assert _confirmar(repo, b, digitado="WXYZ6789") == {"resultado": "recusado", "motivos": (EP.M_EM_ANDAMENTO,)}


def test_reservas_e_chamadas_entram_no_teto_da_pesquisa(repo):
    repo.conn.execute("INSERT INTO execucoes (run_id, iniciado_em, config_hash, config_json) VALUES ('r', ?, 'h', '{}')", (AGORA,))
    repo.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, "
                      "custo_usd) VALUES ('r', 'classificacao', 'p', '{}', 'k', ?, 19.75)", (AGORA,))
    repo.conn.commit()
    pid = _pedido(repo, estimativa=0.5)
    assert _confirmar(repo, pid) == {"resultado": "recusado", "motivos": (
        "A execução passaria do teto mensal da pesquisa: já usado US$ 19,7500 de US$ 20,0000; "
        "esta execução pode custar até US$ 0,5000.",)}


def test_outro_pedido_em_execucao_tambem_bloqueia(repo):
    a = _pedido(repo, usuario_id=8)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = 'em_execucao', confirmado_em = ? WHERE pedido_id = ?",
                      ("2026-12-15T12:01:00+00:00", a))
    repo.conn.commit()
    b = _pedido(repo, codigo="WXYZ6789")
    assert _confirmar(repo, b, digitado="WXYZ6789") == {"resultado": "recusado", "motivos": (EP.M_EM_ANDAMENTO,)}


def test_pedido_terminado_libera_a_fila(repo):
    a = _pedido(repo, usuario_id=8)
    _confirmar(repo, a, usuario_id=8)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = 'concluido', custo_real_usd = 0.1 WHERE pedido_id = ?", (a,))
    repo.conn.commit()
    b = _pedido(repo, codigo="WXYZ6789")
    assert _confirmar(repo, b, digitado="WXYZ6789")["resultado"] == "confirmado"


def test_reavaliacao_usa_o_dominio(repo, monkeypatch):
    """Reuso, não cópia: a decisão vem de execucao_paga.avaliar_pedido, com o uso calculado no mesmo banco."""
    vistos = []

    def falso(**k):
        vistos.append(k)
        return EP.Avaliacao(False, ("teste",))
    monkeypatch.setattr(EP, "avaliar_pedido", falso)
    pid = _pedido(repo, estimativa=0.25)
    assert _confirmar(repo, pid) == {"resultado": "recusado", "motivos": ("teste",)}
    assert vistos == [dict(chave_geral=True, banco="vies", estado="vigente", estimativa_usd=0.25, teto_execucao_usd=1.0,
                           limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0, usado_mes_usuario_usd=0.0,
                           usado_mes_global_usd=0.0, execucao_em_andamento=False)]


# ---------------------------------------------------------------- código errado, expirado, esgotado

def test_codigo_errado_conta_tentativa(repo):
    pid = _pedido(repo)
    for n in range(1, 6):
        assert _confirmar(repo, pid, digitado="WXYZ6789") == {"resultado": "invalido",
                                                              "motivos": (EP.MENSAGENS_CODIGO["invalido"],)}
        assert repo.pedido_execucao_paga(pid)["tentativas"] == n
    assert _confirmar(repo, pid) == {"resultado": "tentativas_esgotadas",
                                     "motivos": (EP.MENSAGENS_CODIGO["tentativas_esgotadas"],)}
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["tentativas"]) == ("aguardando_codigo", 5)              # esgotado não muda mais nada
    h = repo.historico_pedido_execucao_paga(pid)
    assert [x["detalhe"] for x in h[1:]] == [f"código incorreto (tentativa {n})" for n in range(1, 6)]
    assert all((x["de_estado"], x["para_estado"]) == ("aguardando_codigo", "aguardando_codigo") for x in h[1:])
    assert all(x["quando"] == AGORA for x in h[1:])


@pytest.mark.parametrize("digitado", ["", None, "ABC", 12345678, "ABCD234O"])
def test_codigo_malformado_tambem_conta_tentativa(repo, digitado):
    pid = _pedido(repo)
    assert _confirmar(repo, pid, digitado=digitado)["resultado"] == "invalido"
    assert repo.pedido_execucao_paga(pid)["tentativas"] == 1


def test_codigo_expirado_marca_o_pedido(repo):
    pid = _pedido(repo)
    assert _confirmar(repo, pid, agora="2026-12-15T12:10:00+00:00") == {
        "resultado": "expirado", "motivos": (EP.MENSAGENS_CODIGO["expirado"],)}
    assert repo.pedido_execucao_paga(pid)["estado"] == "expirado"
    assert _estados(repo, pid)[-1] == ("aguardando_codigo", "expirado")
    assert repo.historico_pedido_execucao_paga(pid)[-1]["quando"] == "2026-12-15T12:10:00+00:00"
    assert _confirmar(repo, pid)["resultado"] == "indisponivel"                    # e depois nunca mais aceita
    assert len(_estados(repo, pid)) == 2


def test_tentativas_vem_antes_da_validade(repo):
    pid = _pedido(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET tentativas = 5 WHERE pedido_id = ?", (pid,))
    repo.conn.commit()
    assert _confirmar(repo, pid, agora="2026-12-15T13:00:00+00:00")["resultado"] == "tentativas_esgotadas"
    assert repo.pedido_execucao_paga(pid)["estado"] == "aguardando_codigo"


# ---------------------------------------------------------------- quem pode confirmar

@pytest.mark.parametrize("mudancas", [
    {"usuario_id": 8},                                         # pedido de outra pessoa
    {"usuario_id": 8, "digitado": "WXYZ6789"},                 # de outra pessoa com código errado: não gasta tentativa
    {"pedido_id": 999},
    {"pedido_id": None}, {"pedido_id": True}, {"pedido_id": 0}, {"pedido_id": GRANDE + 1}, {"pedido_id": "1"},
    {"usuario_id": None}, {"usuario_id": True}, {"usuario_id": 0}, {"usuario_id": GRANDE + 1},
])
def test_pedido_alheio_ou_inexistente_fica_indisponivel_sem_gravar(repo, mudancas):
    pid = _pedido(repo)
    m = {"pedido_id": pid, **mudancas}
    assert _confirmar(repo, m.pop("pedido_id"), **m) == {"resultado": "indisponivel", "motivos": (EP.MENSAGENS_CODIGO["indisponivel"],)}
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["tentativas"]) == ("aguardando_codigo", 0)
    assert len(_estados(repo, pid)) == 1


def test_pedido_de_outro_banco_fica_indisponivel(repo):
    pid = _pedido(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET banco = 'real' WHERE pedido_id = ?", (pid,))
    repo.conn.commit()
    for codigo in ("ABCD2345", "WXYZ6789"):
        assert _confirmar(repo, pid, digitado=codigo)["resultado"] == "indisponivel"
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["tentativas"]) == ("aguardando_codigo", 0)


@pytest.mark.parametrize("pedido_id", [None, "pid"])
def test_agora_vem_antes_dos_ids_e_de_qualquer_sql(tmp_path, pedido_id):
    r = RepositorioSQLite(tmp_path / "v.db")
    pid = _pedido(r)
    comandos = []
    r.conn.set_trace_callback(comandos.append)
    with pytest.raises(ValueError, match="^agora precisa ter fuso horário$"):
        _confirmar(r, pid if pedido_id == "pid" else None, usuario_id=None if pedido_id is None else 7,
                   agora="2026-12-15T12:05:00")
    r.conn.set_trace_callback(None)
    assert comandos == []
    r.fechar()


@pytest.mark.parametrize("mudancas", [{"pedido_id": None}, {"pedido_id": 0}, {"usuario_id": True}, {"usuario_id": GRANDE + 1}])
def test_ids_invalidos_nao_abrem_transacao(tmp_path, mudancas):
    r = RepositorioSQLite(tmp_path / "v.db")
    pid = _pedido(r)
    comandos = []
    r.conn.set_trace_callback(comandos.append)
    assert _confirmar(r, pid, **mudancas)["resultado"] == "indisponivel"
    r.conn.set_trace_callback(None)
    assert comandos == []
    r.fechar()


@pytest.mark.parametrize("digitado", ["WXYZ6789", "ABCD2345"])
def test_falha_ao_gravar_o_historico_desfaz_a_mudanca_do_pedido(repo, digitado):
    """Errado (tentativa) ou certo (confirmação): se o histórico não grava, o pedido volta ao que era."""
    pid = _pedido(repo)
    assert _confirmar(repo, pid, digitado="ZZZZ2222")["resultado"] == "invalido"   # o caminho normal funciona antes
    repo.conn.execute("DROP TABLE historico_pedidos_execucao_paga")
    repo.conn.commit()
    with pytest.raises(Exception):
        _confirmar(repo, pid, digitado=digitado)
    assert not repo.conn.in_transaction
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["tentativas"], p["confirmado_em"]) == ("aguardando_codigo", 1, None)


@pytest.mark.parametrize("agora", ["2026-12-15T12:05:00", None, "ontem"])
def test_agora_sem_fuso_e_recusado(repo, agora):
    pid = _pedido(repo)
    with pytest.raises(ValueError, match="^agora precisa ter fuso horário$"):
        _confirmar(repo, pid, agora=agora)


def test_custo_invalido_no_banco_desfaz_e_nao_gasta_tentativa(repo):
    pid = _pedido(repo)
    repo.conn.execute("INSERT INTO execucoes (run_id, iniciado_em, config_hash, config_json) VALUES ('r', ?, 'h', '{}')", (AGORA,))
    repo.conn.execute("INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, "
                      "custo_usd) VALUES ('r', 'classificacao', 'p', '{}', 'k', ?, -1.0)", (AGORA,))
    repo.conn.commit()
    with pytest.raises(ValueError, match="^valor de custo inválido no banco$"):
        _confirmar(repo, pid)
    assert not repo.conn.in_transaction
    p = repo.pedido_execucao_paga(pid)
    assert (p["estado"], p["tentativas"]) == ("aguardando_codigo", 0)
    assert len(_estados(repo, pid)) == 1


# ---------------------------------------------------------------- concorrência

def test_duas_confirmacoes_ao_mesmo_tempo_nao_passam_juntas_do_teto(fabrica):
    """Cada uma cabe sozinha no teto mensal da pessoa (5), as duas juntas não: só uma confirma."""
    base = fabrica()
    a = _pedido(base, estimativa=3.0)
    b = _pedido(base, estimativa=3.0, codigo="WXYZ6789")
    barreira, resultados = threading.Barrier(2), []

    def confirma(pid, codigo):
        r = fabrica(registrar=False)           # cada thread abre, usa e fecha a sua conexão (o SQLite exige a mesma thread)
        try:
            barreira.wait()
            resultados.append(_confirmar(r, pid, digitado=codigo, teto_execucao_usd=10.0)["resultado"])
        except BaseException as e:             # a exceção de uma thread aparece no resultado, nunca some
            resultados.append(f"{type(e).__name__}: {e}")
        finally:
            r.fechar()

    fios = [threading.Thread(target=confirma, args=(a, "ABCD2345")),
            threading.Thread(target=confirma, args=(b, "WXYZ6789"))]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert sorted(resultados) == ["confirmado", "recusado"]
