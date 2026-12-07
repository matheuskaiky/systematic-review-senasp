"""Execução de um pedido pago confirmado no painel: `executar-pedido --pedido <n>` passa o pedido de `confirmado` a
`em_execucao` uma única vez (conferindo a chave geral e a impressão digital do comando guardado), roda a etapa com os
argumentos guardados, liga a execução ao pedido e, ao terminar, grava `concluido` (só se a execução terminou
`concluida`) ou `falhou`, com o custo real (soma das chamadas da execução). Dentro de um Job do Cloud Run só roda
`executar-pedido` (ou um comando com `--simulado`). Os testes com PostgreSQL pedem PG_TESTE_URL."""
import json
import sys
import threading
from datetime import datetime, timezone

import pytest

import config.execucao_paga as CEP
import main
from adaptadores import simulados
from adaptadores.repositorio_sqlite import RepositorioSQLite
from composicao import Fabrica, banco_escolhido
from dominio import autenticacao
from dominio import execucao_paga as EP

CRIADO = "2026-12-15T12:00:00+00:00"
CONF = "2026-12-15T12:05:00+00:00"
AGORA = "2026-12-15T12:06:00+00:00"
FIM = "2026-12-15T12:30:00+00:00"
ARGS = ["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"]
LIT = ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"]
GRANDE = 9223372036854775807

# os textos exatos da Ordem (literais: um texto errado na constante e no uso não passa)
T_INVALIDO = "Pedido inválido: use o número do pedido."
T_INDISPONIVEL = "Este pedido não está confirmado para execução (ou já foi executado)."
T_ALTERADO = "O comando guardado no pedido não confere com o que foi confirmado; nada foi executado."
T_NAO_EXECUTADO = "O painel ainda não executa o comando {comando}; nada foi executado."
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_NUVEM = "No Job da nuvem só roda executar-pedido --pedido <n> (ou um comando com --simulado)."
T_TERMINOU = "A execução terminou com o estado {estado}; o pedido foi marcado como falhou."
T_SEM_EXECUCAO = "Nenhuma execução foi criada; o pedido foi marcado como falhou."
T_CUSTO = "Custo das chamadas ilegível no banco: vale a estimativa."
T_DESLIGADO = "As execuções pagas pelo painel estão desligadas na configuração."
T_BANCO = "Execuções pagas pelo painel não existem neste banco."
T_AJUDA = "Roda um pedido de execução paga já confirmado no painel (o Job da nuvem só aceita este comando)."


def test_textos_exatos():
    assert (EP.M_PEDIDO_INVALIDO, EP.M_PEDIDO_INDISPONIVEL, EP.M_COMANDO_ALTERADO, EP.M_COMANDO_NAO_EXECUTADO,
            EP.M_ARGUMENTOS_RECUSADOS, EP.M_NUVEM_SEM_PEDIDO, EP.M_EXECUCAO_TERMINOU, EP.M_SEM_EXECUCAO,
            EP.M_CUSTO_ILEGIVEL) == (T_INVALIDO, T_INDISPONIVEL, T_ALTERADO, T_NAO_EXECUTADO, T_ARGS, T_NUVEM,
                                     T_TERMINOU, T_SEM_EXECUCAO, T_CUSTO)
    assert EP.COMANDOS_EXECUTAVEIS_POR_PEDIDO == ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                                  "baixar", "classificar", "pipeline-uf",
                                                  "matriz-buscar-documentos", "matriz-preencher", "indexar-embeddings")
    sub = next(a for a in main.construir_parser()._subparsers._group_actions if hasattr(a, "_choices_actions"))
    assert [a.help for a in sub._choices_actions if a.dest == "executar-pedido"] == [T_AJUDA]


# ---------------------------------------------------------------- banco (SQLite e PostgreSQL)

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
        if registrar:
            abertos.append(r)
        return r
    criar.tipo = request.param
    yield criar
    for r in abertos:
        r.fechar()
    fechar()


@pytest.fixture
def repo(fabrica):
    r = fabrica()
    r.tipo = fabrica.tipo
    return r


def _confirmado(repo, argumentos=None, usuario_id=7):
    pid = repo.criar_pedido_execucao_paga(usuario_id=usuario_id, login=f"u{usuario_id}", banco="vies",
                                          argumentos=list(argumentos or ARGS), estimativa_usd=0.5, codigo="ABCD2345",
                                          codigo_sal="ab" * 16, agora=CRIADO)
    r = repo.confirmar_pedido_execucao_paga(pedido_id=pid, usuario_id=usuario_id, digitado="ABCD2345", agora=CONF,
                                            chave_geral=True, estado_concessao="vigente", teto_execucao_usd=1.0,
                                            limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0)
    assert r["resultado"] == "confirmado"
    return pid


def _estado(repo, pid):
    p = repo.pedido_execucao_paga(pid)
    return p["estado"], p["run_id"], p["custo_real_usd"], p["terminado_em"]


def _historico(repo, pid):
    return [(h["de_estado"], h["para_estado"], h["detalhe"]) for h in repo.historico_pedido_execucao_paga(pid)]


def _n_historico(repo):
    return repo.conn.execute("SELECT COUNT(*) FROM historico_pedidos_execucao_paga").fetchone()[0]


def _iniciar(repo, pid, chave_geral=True, agora=AGORA):
    return repo.iniciar_pedido_execucao_paga(pedido_id=pid, agora=agora, chave_geral=chave_geral)


def _sem_sql(repo, chamada):
    """A chamada não executa nenhum comando SQL (SQLite: conta pelo trace)."""
    if repo.tipo != "sqlite":
        return chamada()
    vistos = []
    repo.conn.set_trace_callback(vistos.append)
    try:
        return chamada()
    finally:
        repo.conn.set_trace_callback(None)
        assert vistos == []


def test_iniciar_passa_a_em_execucao_uma_vez(repo):
    pid = _confirmado(repo)
    assert _iniciar(repo, pid) == {"resultado": "iniciado", "argumentos": ARGS}
    assert _estado(repo, pid) == ("em_execucao", None, None, None)
    assert _historico(repo, pid)[-1] == ("confirmado", "em_execucao", None)
    n = _n_historico(repo)
    assert _iniciar(repo, pid) == {"resultado": "indisponivel"}             # uso único
    assert _estado(repo, pid)[0] == "em_execucao" and _n_historico(repo) == n


@pytest.mark.parametrize("estado", ["aguardando_codigo", "recusado", "expirado", "em_execucao", "concluido", "falhou"])
def test_iniciar_so_aceita_confirmado(repo, estado):
    pid = _confirmado(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = ? WHERE pedido_id = ?", (estado, pid))
    repo.conn.commit()
    n = _n_historico(repo)
    assert _iniciar(repo, pid) == {"resultado": "indisponivel"}
    assert _estado(repo, pid)[0] == estado and _n_historico(repo) == n and not repo.conn.in_transaction


def test_indisponivel_vem_antes_da_chave_desligada(repo):
    pid = _confirmado(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = 'aguardando_codigo' WHERE pedido_id = ?", (pid,))
    repo.conn.commit()
    assert _iniciar(repo, pid, chave_geral=False) == {"resultado": "indisponivel"}
    assert _estado(repo, pid)[0] == "aguardando_codigo"


@pytest.mark.parametrize("pid", [None, "1", 1.0, True, 0, -1, GRANDE + 1, [1], {"a": 1}])
def test_iniciar_com_id_invalido_fica_indisponivel_sem_sql(repo, pid):
    _confirmado(repo)
    n = _n_historico(repo)
    assert _sem_sql(repo, lambda: _iniciar(repo, pid)) == {"resultado": "indisponivel"}
    assert _n_historico(repo) == n and not repo.conn.in_transaction


def test_iniciar_pedido_inexistente_ou_de_outro_banco(repo):
    pid = _confirmado(repo)
    assert _iniciar(repo, pid + 1000) == {"resultado": "indisponivel"}
    repo.conn.execute("UPDATE pedidos_execucao_paga SET banco = 'real' WHERE pedido_id = ?", (pid,))
    repo.conn.commit()
    assert _iniciar(repo, pid) == {"resultado": "indisponivel"}
    assert _estado(repo, pid)[0] == "confirmado" and not repo.conn.in_transaction


@pytest.mark.parametrize("chave", [False, None, "True", 1])
def test_iniciar_com_a_chave_desligada_falha_e_libera_a_reserva(repo, chave):
    pid = _confirmado(repo)
    assert _iniciar(repo, pid, chave_geral=chave) == {"resultado": "recusado", "motivo": T_DESLIGADO}
    assert _estado(repo, pid) == ("falhou", None, None, AGORA)
    assert _historico(repo, pid)[-1] == ("confirmado", "falhou", T_DESLIGADO)


@pytest.mark.parametrize("guardado", [
    json.dumps(ARGS[:-1] + ["2"]),                     # outro comando, impressão digital antiga
    "não é json", "null", "{}", "[]", json.dumps(["academico", 1]), json.dumps("academico"), "",
])
def test_iniciar_com_comando_alterado_falha(repo, guardado):
    pid = _confirmado(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET argumentos_json = ? WHERE pedido_id = ?", (guardado, pid))
    repo.conn.commit()
    assert _iniciar(repo, pid) == {"resultado": "recusado", "motivo": T_ALTERADO}
    assert _estado(repo, pid) == ("falhou", None, None, AGORA)
    assert _historico(repo, pid)[-1] == ("confirmado", "falhou", T_ALTERADO)
    assert not repo.conn.in_transaction


@pytest.mark.parametrize("fabrica", ["sqlite"], indirect=True)
@pytest.mark.parametrize("guardado", [7, 1.5, b"[\"academico\"]"])
def test_iniciar_com_argumentos_guardados_sem_ser_texto_falha(repo, guardado):
    pid = _confirmado(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET argumentos_json = ? WHERE pedido_id = ?", (guardado, pid))
    repo.conn.commit()
    assert _iniciar(repo, pid) == {"resultado": "recusado", "motivo": T_ALTERADO}
    assert _estado(repo, pid)[0] == "falhou" and not repo.conn.in_transaction


def test_chave_desligada_vem_antes_do_comando_alterado(repo):
    pid = _confirmado(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET argumentos_json = '[]' WHERE pedido_id = ?", (pid,))
    repo.conn.commit()
    assert _iniciar(repo, pid, chave_geral=False)["motivo"] == T_DESLIGADO


@pytest.mark.parametrize("agora", ["2026-12-15T12:06:00", "", None, 5])
def test_iniciar_exige_agora_com_fuso_antes_de_tudo(repo, agora):
    with pytest.raises(ValueError):
        _sem_sql(repo, lambda: _iniciar(repo, "nem-id", agora=agora))


@pytest.mark.parametrize("chave", [True, False])
def test_falha_ao_gravar_o_historico_desfaz_o_inicio(repo, monkeypatch, chave):
    pid = _confirmado(repo)
    n = _n_historico(repo)

    def quebra(*a, **k):
        raise OSError("disco")
    monkeypatch.setattr(type(repo), "_gravar_historico_pedido", quebra)
    with pytest.raises(OSError):
        _iniciar(repo, pid, chave_geral=chave)
    monkeypatch.undo()
    assert _estado(repo, pid)[0] == "confirmado" and _n_historico(repo) == n and not repo.conn.in_transaction


def test_dois_inicios_ao_mesmo_tempo_so_um_inicia(fabrica):
    pid = _confirmado(fabrica())
    barreira, resultados = threading.Barrier(2), []

    def inicia():
        r = fabrica(registrar=False)            # cada thread abre, usa e fecha a sua conexão
        try:
            barreira.wait()
            resultados.append(_iniciar(r, pid)["resultado"])
        except BaseException as e:              # a exceção de uma thread aparece no resultado
            resultados.append(f"{type(e).__name__}: {e}")
        finally:
            r.fechar()

    fios = [threading.Thread(target=inicia) for _ in range(2)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert sorted(resultados) == ["indisponivel", "iniciado"]


@pytest.mark.parametrize("fabrica", ["sqlite"], indirect=True)
def test_transacao_aberta_do_chamador_e_confirmada_junto(fabrica):
    """Como nos outros métodos dos pedidos: quem chama com uma transação aberta a vê confirmada junto."""
    repo = fabrica()
    pid = _confirmado(repo)
    repo.conn.execute("BEGIN IMMEDIATE")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET login = 'outro' WHERE pedido_id = ?", (pid,))
    assert _iniciar(repo, pid)["resultado"] == "iniciado"
    assert not repo.conn.in_transaction
    assert fabrica().pedido_execucao_paga(pid)["login"] == "outro"


@pytest.mark.parametrize("fabrica", ["sqlite"], indirect=True)
def test_transacao_do_chamador_e_desfeita_junto_quando_falha(fabrica, monkeypatch):
    repo = fabrica()
    pid = _confirmado(repo)

    def quebra(*a, **k):
        raise OSError("disco")
    repo.conn.execute("BEGIN IMMEDIATE")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET login = 'outro' WHERE pedido_id = ?", (pid,))
    with monkeypatch.context() as m:
        m.setattr(RepositorioSQLite, "_gravar_historico_pedido", quebra)
        with pytest.raises(OSError):
            _iniciar(repo, pid)
    assert not repo.conn.in_transaction
    p = fabrica().pedido_execucao_paga(pid)
    assert (p["login"], p["estado"]) == ("u7", "confirmado")


def test_vincular_run_so_uma_vez_e_so_em_execucao(repo):
    pid = _confirmado(repo)
    with pytest.raises(ValueError):
        repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id="r1")    # ainda confirmado
    _iniciar(repo, pid)
    for invalido in ("", "   ", None, 5, "a\x00b"):
        with pytest.raises(ValueError):
            repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id=invalido)
    repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id="r1")
    with pytest.raises(ValueError, match="O pedido não está em execução ou já tem uma execução ligada."):
        repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id="r2")
    assert _estado(repo, pid)[1] == "r1" and not repo.conn.in_transaction


@pytest.mark.parametrize("pid", [None, "1", 1.0, True, 0, -1, GRANDE + 1, [1], {"a": 1}])
def test_vincular_com_id_invalido_sem_sql(repo, pid):
    with pytest.raises(ValueError, match="pedido_id inválido"):
        _sem_sql(repo, lambda: repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id="r1"))


def _execucao_com_chamadas(repo, custos):
    run = repo.iniciar_execucao("academico", "h", "{}", "c", None)
    for i, c in enumerate(custos):
        repo.conn.execute(
            "INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em, custo_usd) "
            "VALUES (?, 'busca_academica', 'p', '{}', ?, ?, ?)", (run, f"k{i}", CRIADO, c))
    repo.conn.commit()
    return run


def _em_execucao_com(repo, custos):
    pid = _confirmado(repo)
    _iniciar(repo, pid)
    run = _execucao_com_chamadas(repo, custos)
    repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id=run)
    return pid, run


@pytest.mark.parametrize("sucesso, estado", [(True, "concluido"), (False, "falhou")])
def test_terminar_grava_estado_e_custo_real(repo, sucesso, estado):
    pid, run = _em_execucao_com(repo, [0.25, None, 0.5])
    assert repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=sucesso, detalhe="d", agora=FIM) is True
    assert _estado(repo, pid) == (estado, run, pytest.approx(0.75), FIM)
    assert _historico(repo, pid)[-1] == ("em_execucao", estado, "d")
    assert repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=True, detalhe=None, agora=FIM) is False


def test_terminar_sem_chamadas_custa_zero_e_sem_execucao_fica_sem_custo(repo):
    a, _ = _em_execucao_com(repo, [])
    repo.terminar_pedido_execucao_paga(pedido_id=a, sucesso=True, detalhe=None, agora=FIM)
    assert _estado(repo, a)[2] == 0.0
    b = _confirmado(repo, usuario_id=8)
    _iniciar(repo, b)
    repo.terminar_pedido_execucao_paga(pedido_id=b, sucesso=False, detalhe="x", agora=FIM)
    assert _estado(repo, b) == ("falhou", None, None, FIM)


@pytest.mark.parametrize("custos", [[-0.1], [float("inf")], [1e308, 1e308], [10.0 ** 12]])
def test_custo_ilegivel_deixa_o_custo_em_branco_e_vale_a_estimativa(repo, custos):
    pid, run = _em_execucao_com(repo, custos)
    assert repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=True, detalhe=None, agora=FIM) is True
    assert _estado(repo, pid) == ("concluido", run, None, FIM)
    assert _historico(repo, pid)[-1] == ("em_execucao", "concluido", T_CUSTO)


def test_custo_ilegivel_junta_se_ao_detalhe(repo):
    pid, _ = _em_execucao_com(repo, [-1.0])
    repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=False, detalhe="RuntimeError", agora=FIM)
    assert _historico(repo, pid)[-1] == ("em_execucao", "falhou", "RuntimeError " + T_CUSTO)


@pytest.mark.parametrize("fabrica", ["sqlite"], indirect=True)
@pytest.mark.parametrize("valor", ["abc", b"\x00"])
def test_custo_de_tipo_errado_no_sqlite(repo, valor):
    pid, _ = _em_execucao_com(repo, [0.1, valor])
    repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=True, detalhe=None, agora=FIM)
    assert _estado(repo, pid)[2] is None and _historico(repo, pid)[-1][2] == T_CUSTO


@pytest.mark.parametrize("estado", ["confirmado", "concluido", "falhou"])
def test_terminar_fora_de_execucao_nao_grava(repo, estado):
    pid = _confirmado(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = ? WHERE pedido_id = ?", (estado, pid))
    repo.conn.commit()
    n = _n_historico(repo)
    assert repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=True, detalhe=None, agora=FIM) is False
    assert _n_historico(repo) == n and not repo.conn.in_transaction


def test_falha_ao_gravar_o_historico_desfaz_o_fim(repo, monkeypatch):
    pid, _ = _em_execucao_com(repo, [0.1])
    n = _n_historico(repo)

    def quebra(*a, **k):
        raise OSError("disco")
    monkeypatch.setattr(type(repo), "_gravar_historico_pedido", quebra)
    with pytest.raises(OSError):
        repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=True, detalhe=None, agora=FIM)
    monkeypatch.undo()
    assert _estado(repo, pid)[0] == "em_execucao" and _estado(repo, pid)[2] is None
    assert _n_historico(repo) == n and not repo.conn.in_transaction


@pytest.mark.parametrize("campo, valor", [("sucesso", 1), ("sucesso", None), ("sucesso", "True"), ("detalhe", 5),
                                          ("agora", "2026-12-15T12:30:00"), ("agora", None)])
def test_terminar_recusa_tipos_errados(repo, campo, valor):
    pid = _confirmado(repo)
    _iniciar(repo, pid)
    a = dict(pedido_id=pid, sucesso=True, detalhe=None, agora=FIM)
    a[campo] = valor
    with pytest.raises(ValueError):
        _sem_sql(repo, lambda: repo.terminar_pedido_execucao_paga(**a))
    assert _estado(repo, pid)[0] == "em_execucao"


@pytest.mark.parametrize("pid", [None, "1", True, 0, -1, GRANDE + 1])
def test_terminar_com_id_invalido_devolve_falso_sem_sql(repo, pid):
    assert _sem_sql(repo, lambda: repo.terminar_pedido_execucao_paga(pedido_id=pid, sucesso=True, detalhe=None,
                                                                      agora=FIM)) is False


def test_status_da_execucao(repo):
    run = _execucao_com_chamadas(repo, [])
    assert repo.status_execucao(run) == "em_andamento"
    repo.finalizar_execucao(run, "concluida")
    assert repo.status_execucao(run) == "concluida"
    for nada in ("nao-existe", None, 5, "", "   ", [run], {"a": run}, b"x"):
        assert repo.status_execucao(nada) is None


# ---------------------------------------------------------------- linha de comando

@pytest.fixture
def cli(ambiente_cli, monkeypatch):
    """Banco `vies` no tmp, chave geral ligada, Scholar e busca web simulados (nenhuma rede) e sem a variável do Job."""
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", True)
    monkeypatch.setattr(Fabrica, "academico", property(lambda self: simulados.POR_PORTA["academico"]()))
    monkeypatch.setattr(Fabrica, "busca_web", property(lambda self: simulados.POR_PORTA["busca_web"]()))
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.delenv("DB_BACKEND", raising=False)
    return ambiente_cli


def _repo_vies():
    with banco_escolhido("vies"):
        return Fabrica().repo


def _novo_pedido(argumentos=None):
    r = _repo_vies()
    r.tipo = "sqlite"
    pid = _confirmado(r, argumentos=argumentos)
    r.fechar()
    return pid


def _ver(pid):
    r = _repo_vies()
    try:
        return _estado(r, pid), _historico(r, pid)
    finally:
        r.fechar()


def _rodar_cli(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()


def _rodar_falso(vistos, status="concluida"):
    """Substitui `rodar`: registra os argumentos, cria a execução, liga ao pedido e a termina com `status`."""
    def rodar(args, etapas):
        vistos.append((args.cmd, args.banco, getattr(args, "termos", None), getattr(args, "paginas", None),
                       args.pedido, etapas))
        r = Fabrica().repo                       # já dentro do banco vies escolhido pelo comando
        run = r.iniciar_execucao(args.cmd, "h", "{}", "c", None)
        r.vincular_run_pedido_execucao_paga(pedido_id=args.pedido, run_id=run)
        r.finalizar_execucao(run, status)
        r.fechar()
    return rodar


@pytest.mark.parametrize("argumentos", [ARGS, LIT])
def test_executa_o_pedido_e_grava_execucao_e_custo(cli, monkeypatch, argumentos):
    pid = _novo_pedido(argumentos)
    antes = datetime.now(timezone.utc)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    r = _repo_vies()
    estado, run, custo, fim = _estado(r, pid)
    runs = [x[0] for x in r.conn.execute("SELECT run_id FROM execucoes")]
    soma = r.conn.execute("SELECT COALESCE(SUM(custo_usd), 0) FROM chamadas WHERE run_id = ?", (run,)).fetchone()[0]
    n_chamadas = r.conn.execute("SELECT COUNT(*) FROM chamadas WHERE run_id = ?", (run,)).fetchone()[0]
    hist = r.historico_pedido_execucao_paga(pid)
    r.fechar()
    assert (estado, runs, custo) == ("concluido", [run], pytest.approx(soma)) and n_chamadas >= 1
    assert [(h["de_estado"], h["para_estado"]) for h in hist] == [
        (None, "aguardando_codigo"), ("aguardando_codigo", "confirmado"), ("confirmado", "em_execucao"),
        ("em_execucao", "concluido")]
    inicio = autenticacao.ler_instante(hist[2]["quando"])
    assert autenticacao.ler_instante(fim) >= inicio >= antes                               # instantes novos, em UTC
    assert fim.endswith("+00:00") and hist[2]["quando"].endswith("+00:00")


@pytest.mark.parametrize("argumentos, esperado", [
    (ARGS, ("academico", "vies", ["LA1"], 1)),
    (LIT, ("buscar-literatura", "vies", None, None)),
])
def test_roda_os_argumentos_guardados_pela_funcao_da_cli(cli, monkeypatch, argumentos, esperado):
    vistos = []
    monkeypatch.setattr(main, "rodar", _rodar_falso(vistos))
    pid = _novo_pedido(argumentos)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert vistos == [esperado + (pid, main.ETAPAS[argumentos[0]])]
    assert _ver(pid)[0][0] == "concluido"


@pytest.mark.parametrize("status", ["falhou", "interrompida"])
def test_execucao_que_nao_concluiu_falha_o_pedido(cli, monkeypatch, status):
    monkeypatch.setattr(main, "rodar", _rodar_falso([], status=status))
    pid = _novo_pedido()
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    texto = T_TERMINOU.format(estado=status)
    assert str(e.value) == texto
    (estado, *_), hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", texto)


def test_falha_real_da_busca_dentro_de_rodar_falha_o_pedido(cli, monkeypatch):
    """O `rodar` de verdade captura o erro da etapa e termina a execução como `falhou`, sem repassar: o pedido falha."""
    class Quebrado(simulados.POR_PORTA["academico"]):
        def saldo(self):
            raise RuntimeError("provedor caiu")
    monkeypatch.setattr(Fabrica, "academico", property(lambda self: Quebrado()))
    pid = _novo_pedido()
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_TERMINOU.format(estado="falhou")
    assert _ver(pid)[0][0] == "falhou"


def _liga_fantasma(args, etapas):
    r = Fabrica().repo                           # já dentro do banco vies escolhido pelo comando
    r.vincular_run_pedido_execucao_paga(pedido_id=args.pedido, run_id="fantasma")    # execução que não existe
    r.fechar()


@pytest.mark.parametrize("falso", [lambda args, etapas: None, _liga_fantasma])
def test_rodar_sem_criar_execucao_falha_o_pedido(cli, monkeypatch, falso):
    monkeypatch.setattr(main, "rodar", falso)
    pid = _novo_pedido()
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_SEM_EXECUCAO
    assert _ver(pid)[1][-1] == ("em_execucao", "falhou", T_SEM_EXECUCAO)


@pytest.mark.parametrize("erro, detalhe", [(RuntimeError("caiu"), "RuntimeError"),
                                           (SystemExit("Outra coleta está em andamento"), "Outra coleta está em andamento"),
                                           (SystemExit(2), "SystemExit"), (SystemExit(None), "SystemExit"),
                                           (KeyboardInterrupt(), "KeyboardInterrupt")])
def test_falha_da_etapa_marca_o_pedido_e_repassa_o_erro(cli, monkeypatch, erro, detalhe):
    def falha(args, etapas):
        raise erro
    monkeypatch.setattr(main, "rodar", falha)
    pid = _novo_pedido()
    antes = datetime.now(timezone.utc)
    with pytest.raises(type(erro)) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert e.value is erro
    (estado, _, _, fim), hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", detalhe)
    assert autenticacao.ler_instante(fim) >= antes and fim.endswith("+00:00")


def test_falha_ao_marcar_o_pedido_nao_esconde_o_erro_original(cli, monkeypatch):
    def falha(args, etapas):
        raise RuntimeError("original")

    def terminar_quebrado(self, **k):
        raise OSError("banco caiu")
    monkeypatch.setattr(main, "rodar", falha)
    monkeypatch.setattr(RepositorioSQLite, "terminar_pedido_execucao_paga", terminar_quebrado)
    pid = _novo_pedido()
    with pytest.raises(RuntimeError, match="original"):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))


@pytest.mark.parametrize("argumentos, mensagem", [
    (["matriz-metadados", "--banco", "vies", "--limite", "1"], "cmd"),
    (["matriz-metadados", "--paginas", "x"], "cmd"),                               # comando vem antes dos argumentos
    (["triar-escopo", "--paginas", "x"], "args"),                                  # a triagem é executável: argumento errado
    (["academico", "--banco", "vies", "--paginas", "x"], "args"),
    (["academico", "--banco", "real", "--termos", "T01", "--paginas", "1"], "banco"),
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--simulado"], "args"),
    (["academico", "--banco", "real", "--termos", "T01", "--paginas", "1", "--simulado"], "args"),   # simulado antes do banco
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--retomar", "20261201_000000_abcdef"], "args"),
    (["academico", "--banco", "real", "--retomar", "20261201_000000_abcdef"], "args"),               # retomar antes do banco
])
def test_pedido_que_a_cli_nao_executa_falha_sem_rodar(cli, monkeypatch, argumentos, mensagem):
    vistos = []
    monkeypatch.setattr(main, "rodar", lambda *a: vistos.append(a))
    esperado = {"cmd": T_NAO_EXECUTADO.format(comando=argumentos[0]), "args": T_ARGS, "banco": T_BANCO}[mensagem]
    pid = _novo_pedido(argumentos)
    antes = datetime.now(timezone.utc)
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == esperado and vistos == []
    (estado, _, _, fim), hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", esperado)
    assert autenticacao.ler_instante(fim) >= antes and fim.endswith("+00:00")


def test_chave_desligada_na_execucao(cli, monkeypatch):
    monkeypatch.setattr(main, "rodar", lambda *a: pytest.fail("não deveria rodar"))
    pid = _novo_pedido()
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", False)          # lida na hora, não na importação
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_DESLIGADO and _ver(pid)[0][0] == "falhou"


@pytest.mark.parametrize("chave", [True, False])
def test_pedido_nao_confirmado_nao_roda_nem_muda(cli, monkeypatch, chave):
    monkeypatch.setattr(main, "rodar", lambda *a: pytest.fail("não deveria rodar"))
    r = _repo_vies()
    r.tipo = "sqlite"
    pid = _confirmado(r)
    _iniciar(r, pid)
    r.fechar()
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", chave)
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_INDISPONIVEL and _ver(pid)[0][0] == "em_execucao"


@pytest.mark.parametrize("banco", ["real"])
def test_executar_pedido_so_no_banco_vies(cli, monkeypatch, banco):
    monkeypatch.setattr(main, "rodar", lambda *a: pytest.fail("não deveria rodar"))
    pid = _novo_pedido()
    with monkeypatch.context() as m:
        m.setattr(Fabrica, "repo", property(lambda self: pytest.fail("abriu o banco")))
        with pytest.raises(SystemExit) as e:
            _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid), "--banco", banco)
    assert str(e.value) == T_BANCO and _ver(pid)[0][0] == "confirmado"


def test_numero_invalido_vem_antes_do_banco(cli, monkeypatch):
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", "abc", "--banco", "real")
    assert str(e.value) == T_INVALIDO


@pytest.mark.parametrize("texto", ["abc", "1.0", " 1", "1 ", "+1", "-1", "0", "000", "1_0", "１", "١",
                                   "9223372036854775808", "1" * 5000, ""])
def test_numero_do_pedido_invalido(cli, monkeypatch, texto):
    monkeypatch.setattr(main, "rodar", lambda *a: pytest.fail("não deveria rodar"))
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", texto)
    assert str(e.value) == T_INVALIDO


def test_numero_com_zeros_a_esquerda_vale(cli, monkeypatch):
    vistos = []
    monkeypatch.setattr(main, "rodar", _rodar_falso(vistos))
    pid = _novo_pedido()
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", "00" + str(pid))
    assert [v[4] for v in vistos] == [pid]


def test_numero_com_milhares_de_zeros_a_esquerda_vale(cli, monkeypatch):
    """O limite de dígitos do Python vale para o texto convertido: a conversão usa o número sem os zeros à esquerda."""
    vistos = []
    monkeypatch.setattr(main, "rodar", _rodar_falso(vistos))
    pid = _novo_pedido()
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", "0" * 5000 + str(pid))
    assert [v[4] for v in vistos] == [pid]


def test_falha_ao_ligar_a_execucao_termina_a_execucao_e_o_pedido(cli, monkeypatch):
    """A ligação da execução ao pedido fica dentro da proteção de `rodar`: se falhar, a execução termina `falhou` (nunca
    fica `em_andamento`) e o pedido falha sem execução ligada."""
    def quebra(self, **k):
        raise RuntimeError("ligação caiu")
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", quebra)
    pid = _novo_pedido()
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_SEM_EXECUCAO
    r = _repo_vies()
    estados = [x[0] for x in r.conn.execute("SELECT status FROM execucoes")]
    r.fechar()
    assert estados == ["falhou"] and _ver(pid)[0][:2] == ("falhou", None)


def test_pedido_e_obrigatorio(cli, monkeypatch, capsys):
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido")
    assert e.value.code == 2 and "the following arguments are required: --pedido" in capsys.readouterr().err


def test_executar_pedido_roda_no_postgres():
    assert "executar-pedido" in main.COMANDOS_COLETA_NO_POSTGRES


@pytest.mark.postgres
@pytest.mark.parametrize("argumentos", [ARGS, LIT])
def test_executa_o_pedido_no_postgres(pg_url, ambiente_cli, monkeypatch, tmp_path, argumentos):
    import adaptadores.migrador_postgres as Mg
    from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
    from adaptadores.repositorio_postgres import RepositorioPostgres
    from config import settings as S
    Mg.aplicar(pg_url)
    Mg.aplicar(pg_url, esquema="vies")
    monkeypatch.setenv("DB_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.setitem(S.OPCOES["local"], "raiz", tmp_path / "raw")
    monkeypatch.setattr(CEP, "EXECUCAO_PAGA_PELO_PAINEL", True)
    monkeypatch.setattr(Fabrica, "academico", property(lambda self: simulados.POR_PORTA["academico"]()))
    monkeypatch.setattr(Fabrica, "busca_web", property(lambda self: simulados.POR_PORTA["busca_web"]()))
    pool = criar_pool(pg_url, 2, "vies")
    r = RepositorioPostgres(pool, chaves_do_banco(pool))
    r.tipo = "postgres"
    pid = _confirmado(r, argumentos=argumentos)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    estado, run, _, _ = _estado(r, pid)
    assert estado == "concluido" and run is not None
    r.fechar()
    pool.close()


# ---------------------------------------------------------------- dentro do Job do Cloud Run

@pytest.mark.parametrize("argv", [
    ["academico", "--banco", "vies", "--termos", "T01", "--paginas", "1"],
    ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"],
    ["triar-escopo", "--fonte", "artigos", "--amostra", "1"],
    ["matriz-preencher", "--limite", "1"],
    ["pg-migrar"],
    ["exportar"],
])
def test_no_job_so_roda_executar_pedido_ou_simulado(cli, monkeypatch, argv):
    for nome in ("rodar", "triar_escopo", "matriz_preencher", "_pg_migrar", "_executar_comando"):
        monkeypatch.setattr(main, nome, lambda *a, **k: pytest.fail("não deveria rodar"))
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "coleta-abc12")
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, *argv)
    assert str(e.value) == T_NUVEM


def test_no_job_a_recusa_vem_antes_da_do_postgres(cli, monkeypatch):
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "coleta-abc12")
    monkeypatch.setenv("DB_BACKEND", "postgres")                       # `exportar` também seria recusado por isso
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "exportar")
    assert str(e.value) == T_NUVEM


@pytest.mark.parametrize("argv", [["academico", "--simulado", "--termos", "T01", "--paginas", "1"],
                                  ["buscar-literatura", "--simulado", "--conjunto", "A", "--limite", "1"]])
def test_no_job_o_simulado_roda(cli, monkeypatch, argv):
    vistos = []
    monkeypatch.setattr(main, "rodar", lambda args, etapas: vistos.append(args.cmd))
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "coleta-abc12")
    _rodar_cli(monkeypatch, *argv)
    assert vistos == [argv[0]]


def test_no_job_executar_pedido_roda(cli, monkeypatch):
    vistos = []
    monkeypatch.setattr(main, "rodar", _rodar_falso(vistos))
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", "coleta-abc12")
    pid = _novo_pedido()
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert [v[4] for v in vistos] == [pid]


@pytest.mark.parametrize("valor", ["", "   "])
def test_variavel_do_job_em_branco_e_como_ausente(cli, monkeypatch, valor):
    vistos = []
    monkeypatch.setattr(main, "rodar", lambda args, etapas: vistos.append(args.cmd))
    monkeypatch.setenv("CLOUD_RUN_EXECUTION", valor)
    _rodar_cli(monkeypatch, "academico", "--banco", "vies", "--termos", "T01", "--paginas", "1")
    assert vistos == ["academico"]


def test_executar_pedido_segue_a_validacao_unica_dos_argumentos(cli, monkeypatch):
    vistos, rodados = [], []

    def falso(argumentos, vigente=None):
        vistos.append(list(argumentos))
        raise ValueError("recusado pela regra única")
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", falso)
    monkeypatch.setattr(main, "rodar", lambda *a: rodados.append(a))
    pid = _novo_pedido(ARGS)
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == "recusado pela regra única" and vistos == [ARGS] and rodados == []
    (estado, _, _, _), hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", "recusado pela regra única")


def test_executar_pedido_roda_o_que_a_validacao_unica_devolve(cli, monkeypatch):
    vistos = []
    ns = main.construir_parser().parse_args(LIT)
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos, vigente=None: ns)
    monkeypatch.setattr(main, "rodar", _rodar_falso(vistos))
    pid = _novo_pedido(ARGS)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert [v[0] for v in vistos] == ["buscar-literatura"] and vistos[0][4] == pid
