"""Serviço da página Executar: a prévia avalia o pedido (chave geral, concessão, tetos, uso do mês e execução paga em
andamento) e, só quando tudo permite, cria o pedido com um código de confirmação; a confirmação pelo código reavalia
tudo no banco e, confirmada, dispara `executar-pedido --pedido <n>` no executor. Um disparo que com certeza não
começou marca o pedido como `falhou`; um disparo incerto deixa o pedido confirmado. Os testes com PostgreSQL pedem
PG_TESTE_URL."""
from types import SimpleNamespace

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import execucao_paga_painel as SP
from dominio import execucao_paga as EP
from dominio import parametros_coleta
from dominio.erros import ErroDisparo

AGORA = "2026-12-15T12:00:00+00:00"
DEPOIS = "2026-12-15T12:03:00+00:00"
ARGS = ["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"]
CODIGO = "ABCD2345"
SAL = "ab" * 16
CFG = SP.ConfigExecucaoPaga(chave_geral=True, teto_execucao_usd=5.0, teto_mensal_global_usd=50.0,
                            teto_mensal_por_pessoa_usd=10.0)

T_DISPARO_FALHOU = "Não foi possível iniciar a execução; o pedido foi marcado como falhou e nada foi executado."
T_DISPARO_INCERTO = ("Não deu para saber se a execução começou; confira a página Execuções antes de fazer "
                     "outro pedido.")


def test_textos_exatos():
    assert (EP.M_DISPARO_FALHOU, EP.M_DISPARO_INCERTO) == (T_DISPARO_FALHOU, T_DISPARO_INCERTO)
    assert "executar-pedido" in parametros_coleta.COMANDOS_DISPARAVEIS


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
def repo(request, tmp_path):
    novo, fechar = _abrir(request, tmp_path)
    r = novo()
    r.tipo = request.param
    yield r
    r.fechar()
    fechar()


def _est(custo, chamadas=3):
    return SimpleNamespace(chamadas_maximas=chamadas, ja_feitas=0, custo_maximo_usd=custo)


def _previa(repo, *, custo=0.5, config=CFG, estado="vigente", limite=10.0, usuario_id=7, argumentos=None, agora=AGORA,
            codigos=None):
    codigos = [] if codigos is None else codigos

    def gerar_codigo():
        codigos.append("codigo")
        return CODIGO

    def gerar_sal():
        codigos.append("sal")
        return SAL
    return SP.preparar_previa(repo, argumentos=list(argumentos or ARGS), estimar=lambda a: _est(custo), config=config,
                              usuario_id=usuario_id, login=f"u{usuario_id}", estado_concessao=estado,
                              limite_concessao_usd=limite, agora=agora, gerar_codigo=gerar_codigo, gerar_sal=gerar_sal)


def _n_pedidos(repo):
    return repo.conn.execute("SELECT COUNT(*) FROM pedidos_execucao_paga").fetchone()[0]


class Executor:
    def __init__(self, erro=None, operacao="op-1"):
        self.vistos, self.erro, self.operacao = [], erro, operacao

    def disparar(self, argumentos):
        self.vistos.append(list(argumentos))
        if self.erro is not None:
            raise self.erro
        return self.operacao


def _confirmar(repo, executor, pid, *, digitado=CODIGO, config=CFG, estado="vigente", limite=10.0, usuario_id=7,
               agora=DEPOIS):
    return SP.confirmar_e_disparar(repo, executor, pedido_id=pid, usuario_id=usuario_id, digitado=digitado,
                                   agora=agora, config=config, estado_concessao=estado, limite_concessao_usd=limite)


# ---------------------------------------------------------------- limite mensal efetivo

@pytest.mark.parametrize("concessao, teto, esperado", [
    (3.0, 10.0, 3.0),
    (10.0, 10.0, 10.0),
    (12.0, 10.0, 10.0),          # a concessão nunca passa do teto por pessoa do código
    (0.0, 10.0, 0.0),
    (None, 10.0, None),
    (3.0, None, None),
    (None, None, None),
    (3, 10.0, 3),
])
def test_limite_mensal_efetivo(concessao, teto, esperado):
    r = SP.limite_mensal_efetivo(concessao, teto)
    assert r == esperado and type(r) is type(esperado)


@pytest.mark.parametrize("concessao, teto", [
    ("3", 10.0), (3.0, "10"), (True, 10.0), (3.0, False), (float("nan"), 10.0), (3.0, float("inf")), (-1.0, 10.0),
    (3.0, -1.0), ([3.0], 10.0), pytest.param(10 ** 10000, 10.0, id="concessao-enorme"), (3.0, 10 ** 10),
])
def test_limite_mensal_efetivo_com_valor_invalido_bloqueia(concessao, teto):
    assert SP.limite_mensal_efetivo(concessao, teto) is None


# ---------------------------------------------------------------- prévia

def test_previa_permitida_cria_o_pedido_com_codigo(repo):
    codigos = []
    p = _previa(repo, codigos=codigos)
    assert p.motivos == () and p.codigo == CODIGO and isinstance(p.pedido_id, int)
    assert p.argumentos == tuple(ARGS) and p.chamadas_maximas == 3 and p.estimativa_usd == 0.5
    assert p.limite_usuario_usd == 10.0 and p.uso_usuario_usd == 0.0 and p.uso_pesquisa_usd == 0.0
    assert codigos == ["codigo", "sal"]
    ped = repo.pedido_execucao_paga(p.pedido_id)
    assert (ped["estado"], ped["usuario_id"], ped["login"], ped["banco"], ped["estimativa_usd"]) == \
        ("aguardando_codigo", 7, "u7", "vies", 0.5)
    assert ped["comando_sha256"] == EP.comando_sha256(ARGS)
    assert ped["codigo_sha256"] == EP.sha256_codigo(CODIGO, SAL)


@pytest.mark.parametrize("ajuste, motivos", [
    ({"config": SP.ConfigExecucaoPaga(False, 5.0, 50.0, 10.0)}, (EP.M_DESLIGADO,)),
    ({"config": SP.ConfigExecucaoPaga(None, 5.0, 50.0, 10.0)}, (EP.M_DESLIGADO,)),
    ({"config": SP.ConfigExecucaoPaga(1, 5.0, 50.0, 10.0)}, (EP.M_DESLIGADO,)),
    ({"estado": "ausente"}, (EP.M_AUSENTE,)),
    ({"estado": "revogada"}, (EP.M_REVOGADA,)),
    ({"estado": "vencida"}, (EP.M_VENCIDA,)),
    ({"estado": "usuario_inativo"}, (EP.M_INATIVO,)),
    ({"estado": None}, (EP.M_AUSENTE,)),
    ({"config": SP.ConfigExecucaoPaga(True, None, 50.0, 10.0)}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"config": SP.ConfigExecucaoPaga(True, 5.0, None, 10.0)}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"config": SP.ConfigExecucaoPaga(True, 5.0, 50.0, None)}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"limite": None}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"limite": "10"}, (EP.M_TETO_NAO_CONFIGURADO,)),
    ({"custo": None}, (EP.M_SEM_ESTIMATIVA,)),
    ({"custo": 6.0}, ("A estimativa (US$ 6,0000) passa do teto por execução (US$ 5,0000).",)),
    ({"custo": 2.0, "limite": 1.0},
     ("A execução passaria do seu teto mensal: já usado US$ 0,0000 de US$ 1,0000; esta execução pode custar até "
      "US$ 2,0000.",)),
    ({"custo": float("nan")}, (EP.M_VALOR_INVALIDO,)),
    ({"custo": -0.5}, (EP.M_VALOR_INVALIDO,)),
])
def test_previa_recusada_nao_cria_pedido_nem_codigo(repo, ajuste, motivos):
    codigos = []
    p = _previa(repo, codigos=codigos, **ajuste)
    assert p.motivos == motivos and p.pedido_id is None and p.codigo is None and codigos == []
    assert _n_pedidos(repo) == 0
    assert p.argumentos == tuple(ARGS)


def test_previa_no_limite_exato_e_permitida(repo):
    p = _previa(repo, custo=5.0, limite=5.0)
    assert p.motivos == () and p.pedido_id is not None


def test_previa_com_execucao_paga_em_andamento(repo):
    primeira = _previa(repo)
    assert _confirmar(repo, Executor(), primeira.pedido_id).resultado == "disparado"
    p = _previa(repo, usuario_id=8)
    assert p.motivos == (EP.M_EM_ANDAMENTO,) and p.pedido_id is None
    assert _n_pedidos(repo) == 1


def test_pedido_so_aguardando_codigo_nao_esta_em_andamento(repo):
    _previa(repo)
    p = _previa(repo, usuario_id=8)
    assert p.motivos == () and p.pedido_id is not None


def test_previa_mostra_o_uso_do_mes_com_a_reserva(repo):
    primeira = _previa(repo, custo=1.5)
    _confirmar(repo, Executor(), primeira.pedido_id)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = 'concluido', custo_real_usd = 1.25 WHERE pedido_id = ?",
                      (primeira.pedido_id,))
    repo.conn.commit()
    p = _previa(repo, custo=0.5)
    assert (p.uso_usuario_usd, p.uso_pesquisa_usd) == (1.25, 0.0) and p.motivos == ()


def test_previa_com_custo_ilegivel_no_banco_recusa(repo):
    if repo.tipo != "sqlite":
        pytest.skip("o PostgreSQL recusa o tipo errado na própria coluna")
    primeira = _previa(repo)
    _confirmar(repo, Executor(), primeira.pedido_id)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = 'concluido', estimativa_usd = 'x' WHERE pedido_id = ?",
                      (primeira.pedido_id,))
    repo.conn.commit()
    codigos = []
    p = _previa(repo, codigos=codigos)
    assert p.motivos == (EP.M_VALOR_INVALIDO,) and p.pedido_id is None and codigos == []
    assert p.uso_usuario_usd is None and p.uso_pesquisa_usd is None
    assert _n_pedidos(repo) == 1


def test_previa_segue_o_avaliador_unico(repo, monkeypatch):
    vistos = []

    def falso(**k):
        vistos.append(k)
        return EP.Avaliacao(False, ("motivo do avaliador",))
    monkeypatch.setattr(EP, "avaliar_pedido", falso)
    p = _previa(repo, custo=0.5, limite=3.0)
    assert p.motivos == ("motivo do avaliador",)
    assert vistos == [dict(chave_geral=True, banco="vies", estado="vigente", estimativa_usd=0.5, teto_execucao_usd=5.0,
                           limite_mensal_usuario_usd=3.0, teto_mensal_global_usd=50.0, usado_mes_usuario_usd=0.0,
                           usado_mes_global_usd=0.0, execucao_em_andamento=False)]


def test_previa_segue_o_limite_efetivo_unico(repo, monkeypatch):
    monkeypatch.setattr(SP, "limite_mensal_efetivo", lambda c, t: 0.25)
    p = _previa(repo, custo=0.5)
    assert p.limite_usuario_usd == 0.25 and p.pedido_id is None
    assert p.motivos[0].startswith("A execução passaria do seu teto mensal")


def test_previa_segue_a_consulta_unica_de_execucao_em_andamento(repo, monkeypatch):
    vistos = []
    monkeypatch.setattr(type(repo), "execucao_paga_em_andamento",
                        lambda self, **k: vistos.append(k) or True)
    p = _previa(repo)
    assert p.motivos == (EP.M_EM_ANDAMENTO,) and vistos == [{"banco": "vies"}]


@pytest.mark.parametrize("agora", ["2026-12-15T12:00:00", None, "", "ontem", 5])
def test_previa_exige_agora_com_fuso_antes_de_qualquer_leitura(repo, monkeypatch, agora):
    def proibido(self, **k):
        raise AssertionError("leu o banco antes de conferir o instante")
    monkeypatch.setattr(type(repo), "uso_mensal_execucao_paga", proibido)
    monkeypatch.setattr(type(repo), "execucao_paga_em_andamento", proibido)
    vistos = []
    with pytest.raises(ValueError) as e:
        SP.preparar_previa(repo, argumentos=list(ARGS), estimar=lambda a: vistos.append(a) or _est(0.5), config=CFG,
                           usuario_id=7, login="u7", estado_concessao="vigente", limite_concessao_usd=10.0, agora=agora,
                           gerar_codigo=lambda: CODIGO, gerar_sal=lambda: SAL)
    assert str(e.value) == "agora precisa ter fuso horário" and vistos == []
    monkeypatch.undo()
    assert _n_pedidos(repo) == 0


@pytest.mark.parametrize("usuario_id", [0, -1, None, "7", True, 7.0, [7], 2 ** 63])
def test_previa_exige_usuario_valido_antes_de_qualquer_leitura(repo, monkeypatch, usuario_id):
    def proibido(self, **k):
        raise AssertionError("leu o banco antes de conferir o usuário")
    monkeypatch.setattr(type(repo), "uso_mensal_execucao_paga", proibido)
    monkeypatch.setattr(type(repo), "execucao_paga_em_andamento", proibido)
    vistos = []

    def estimar(argumentos):
        vistos.append(argumentos)
        raise ValueError("estimou antes de conferir o usuário")
    with pytest.raises(ValueError) as e:
        SP.preparar_previa(repo, argumentos=list(ARGS), estimar=estimar, config=CFG, usuario_id=usuario_id, login="u7",
                           estado_concessao="vigente", limite_concessao_usd=10.0, agora=AGORA,
                           gerar_codigo=lambda: CODIGO, gerar_sal=lambda: SAL)
    assert str(e.value) == "usuario_id inválido" and vistos == []


def test_a_estimativa_e_calculada_pela_funcao_recebida_com_a_mesma_lista(repo):
    vistos = []

    def estimar(argumentos):
        vistos.append(argumentos)
        return _est(0.75, chamadas=9)
    p = SP.preparar_previa(repo, argumentos=list(ARGS), estimar=estimar, config=CFG, usuario_id=7, login="u7",
                           estado_concessao="vigente", limite_concessao_usd=10.0, agora=AGORA,
                           gerar_codigo=lambda: CODIGO, gerar_sal=lambda: SAL)
    assert vistos == [ARGS] and type(vistos[0]) is list and vistos[0] is not ARGS
    assert (p.chamadas_maximas, p.estimativa_usd) == (9, 0.75)
    assert repo.pedido_execucao_paga(p.pedido_id)["estimativa_usd"] == 0.75


def test_argumentos_recusados_pela_estimativa_viram_motivo(repo, monkeypatch):
    def proibido(self, **k):
        raise AssertionError("leu o banco com argumentos recusados")
    monkeypatch.setattr(type(repo), "uso_mensal_execucao_paga", proibido)
    monkeypatch.setattr(type(repo), "execucao_paga_em_andamento", proibido)

    def estimar(argumentos):
        raise ValueError(EP.M_ARGUMENTOS_RECUSADOS)
    codigos = []
    p = SP.preparar_previa(repo, argumentos=list(ARGS), estimar=estimar, config=CFG, usuario_id=7, login="u7",
                           estado_concessao="vigente", limite_concessao_usd=10.0, agora=AGORA,
                           gerar_codigo=lambda: codigos.append(1) or CODIGO, gerar_sal=lambda: SAL)
    assert p.motivos == (EP.M_ARGUMENTOS_RECUSADOS,) and p.pedido_id is None and p.codigo is None and codigos == []
    assert (p.chamadas_maximas, p.estimativa_usd, p.uso_usuario_usd, p.uso_pesquisa_usd) == (None, None, None, None)
    assert p.argumentos == tuple(ARGS) and p.limite_usuario_usd == 10.0
    monkeypatch.undo()
    assert _n_pedidos(repo) == 0


def test_previa_nao_altera_a_lista_recebida(repo):
    argumentos = list(ARGS)
    SP.preparar_previa(repo, argumentos=argumentos, estimar=lambda a: _est(0.5), config=CFG, usuario_id=7, login="u7",
                       estado_concessao="vigente", limite_concessao_usd=10.0, agora=AGORA,
                       gerar_codigo=lambda: CODIGO, gerar_sal=lambda: SAL)
    assert argumentos == ARGS


# ---------------------------------------------------------------- confirmação e disparo

def test_confirma_e_dispara_executar_pedido(repo):
    p = _previa(repo)
    ex = Executor(operacao="operations/abc")
    r = _confirmar(repo, ex, p.pedido_id)
    assert (r.resultado, r.motivos, r.operacao) == ("disparado", (), "operations/abc")
    assert ex.vistos == [["executar-pedido", "--pedido", str(p.pedido_id)]]
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == "confirmado"


@pytest.mark.parametrize("digitado, resultado", [("ZZZZ2345", "invalido"), ("", "invalido")])
def test_codigo_errado_nao_dispara(repo, digitado, resultado):
    p = _previa(repo)
    ex = Executor()
    r = _confirmar(repo, ex, p.pedido_id, digitado=digitado)
    assert r.resultado == resultado and r.motivos == (EP.MENSAGENS_CODIGO["invalido"],) and r.operacao is None
    assert ex.vistos == []


def test_codigo_expirado_nao_dispara(repo):
    p = _previa(repo)
    ex = Executor()
    r = _confirmar(repo, ex, p.pedido_id, agora="2026-12-15T12:11:00+00:00")
    assert (r.resultado, r.motivos) == ("expirado", (EP.MENSAGENS_CODIGO["expirado"],)) and ex.vistos == []


def test_pedido_de_outra_pessoa_fica_indisponivel(repo):
    p = _previa(repo)
    ex = Executor()
    r = _confirmar(repo, ex, p.pedido_id, usuario_id=8)
    assert r.resultado == "indisponivel" and ex.vistos == []


def test_confirmacao_recusada_pela_reavaliacao_nao_dispara(repo):
    p = _previa(repo)
    ex = Executor()
    r = _confirmar(repo, ex, p.pedido_id, estado="revogada")
    assert (r.resultado, r.motivos) == ("recusado", (EP.M_REVOGADA,)) and ex.vistos == []


def test_confirmacao_usa_o_limite_efetivo(repo):
    p = _previa(repo, custo=2.0)
    ex = Executor()
    r = _confirmar(repo, ex, p.pedido_id, limite=12.0,
                   config=SP.ConfigExecucaoPaga(True, 5.0, 50.0, 1.0))
    assert r.resultado == "recusado" and r.motivos[0].startswith("A execução passaria do seu teto mensal")
    assert ex.vistos == []


def test_confirmacao_segue_o_repositorio(repo, monkeypatch):
    vistos = []

    def falso(self, **k):
        vistos.append(k)
        return {"resultado": "tentativas_esgotadas", "motivos": ("m",)}
    monkeypatch.setattr(type(repo), "confirmar_pedido_execucao_paga", falso)
    ex = Executor()
    r = _confirmar(repo, ex, 41, limite=3.0)
    assert (r.resultado, r.motivos, r.operacao) == ("tentativas_esgotadas", ("m",), None) and ex.vistos == []
    assert vistos == [dict(pedido_id=41, usuario_id=7, digitado=CODIGO, agora=DEPOIS, chave_geral=True,
                           estado_concessao="vigente", teto_execucao_usd=5.0, limite_mensal_usuario_usd=3.0,
                           teto_mensal_global_usd=50.0)]


@pytest.mark.parametrize("erro", [ErroDisparo("Falha ao disparar a coleta no Cloud Run: token indisponível", False),
                                  ErroDisparo("Falha ao disparar a coleta no computador: OSError")])
def test_disparo_que_nao_comecou_falha_o_pedido(repo, erro):
    p = _previa(repo)
    r = _confirmar(repo, Executor(erro=erro), p.pedido_id)
    assert (r.resultado, r.motivos, r.operacao) == ("falhou", (T_DISPARO_FALHOU,), None)
    ped = repo.pedido_execucao_paga(p.pedido_id)
    assert (ped["estado"], ped["terminado_em"], ped["custo_real_usd"], ped["run_id"]) == ("falhou", DEPOIS, None, None)
    hist = repo.historico_pedido_execucao_paga(p.pedido_id)
    assert (hist[-1]["de_estado"], hist[-1]["para_estado"], hist[-1]["detalhe"]) == ("confirmado", "falhou", str(erro))
    assert _previa(repo, usuario_id=8).pedido_id is not None        # a reserva não bloqueia mais


def test_disparo_sem_mensagem_grava_o_nome_do_erro(repo):
    p = _previa(repo)
    r = _confirmar(repo, Executor(erro=ErroDisparo("  ", False)), p.pedido_id)
    assert r.resultado == "falhou"
    assert repo.historico_pedido_execucao_paga(p.pedido_id)[-1]["detalhe"] == "ErroDisparo"


def test_disparo_incerto_deixa_o_pedido_confirmado(repo):
    p = _previa(repo)
    r = _confirmar(repo, Executor(erro=ErroDisparo("Falha ao disparar a coleta no Cloud Run: sem resposta", True)),
                   p.pedido_id)
    assert (r.resultado, r.motivos, r.operacao) == ("incerto", (T_DISPARO_INCERTO,), None)
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == "confirmado"


@pytest.mark.parametrize("erro", [RuntimeError("x"), ValueError("argumentos da coleta inválidos"), OSError("y")])
def test_outro_erro_do_disparo_se_propaga_e_deixa_o_pedido_confirmado(repo, erro):
    p = _previa(repo)
    with pytest.raises(type(erro)) as e:
        _confirmar(repo, Executor(erro=erro), p.pedido_id)
    assert e.value is erro
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == "confirmado"


def test_falha_ao_marcar_o_pedido_nao_esconde_o_erro_do_disparo(repo, monkeypatch):
    p = _previa(repo)

    def quebra(self, **k):
        raise RuntimeError("banco caiu")
    monkeypatch.setattr(type(repo), "falhar_pedido_confirmado_execucao_paga", quebra)
    erro = ErroDisparo("Falha ao disparar a coleta no computador: OSError", False)
    with pytest.raises(ErroDisparo) as e:
        _confirmar(repo, Executor(erro=erro), p.pedido_id)
    assert e.value is erro


# ---------------------------------------------------------------- repositório: pedido confirmado que não começou

def test_falhar_pedido_confirmado(repo):
    p = _previa(repo)
    _confirmar(repo, Executor(erro=ErroDisparo("x", True)), p.pedido_id)
    assert repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="motivo", agora=DEPOIS) is True
    assert repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="motivo", agora=DEPOIS) is False
    hist = repo.historico_pedido_execucao_paga(p.pedido_id)
    assert [(h["de_estado"], h["para_estado"], h["detalhe"]) for h in hist][-1] == ("confirmado", "falhou", "motivo")
    assert len([h for h in hist if h["para_estado"] == "falhou"]) == 1


@pytest.mark.parametrize("estado", ["aguardando_codigo", "em_execucao", "concluido", "falhou", "recusado", "expirado"])
def test_falhar_so_vale_para_confirmado(repo, estado):
    p = _previa(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = ? WHERE pedido_id = ?", (estado, p.pedido_id))
    repo.conn.commit()
    n = len(repo.historico_pedido_execucao_paga(p.pedido_id))
    assert repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="m", agora=DEPOIS) is False
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == estado
    assert len(repo.historico_pedido_execucao_paga(p.pedido_id)) == n


def test_falhar_com_execucao_ligada_nao_vale(repo):
    p = _previa(repo)
    _confirmar(repo, Executor(erro=ErroDisparo("x", True)), p.pedido_id)
    run = repo.iniciar_execucao("academico", "h", "{}", "c", None)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET run_id = ? WHERE pedido_id = ?", (run, p.pedido_id))
    repo.conn.commit()
    assert repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="m", agora=DEPOIS) is False
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == "confirmado"


@pytest.mark.parametrize("pid", [0, -1, None, "1", True, 1.0, [1], 2 ** 63])
def test_falhar_com_id_invalido_devolve_falso(repo, pid):
    assert repo.falhar_pedido_confirmado_execucao_paga(pedido_id=pid, detalhe="m", agora=DEPOIS) is False


@pytest.mark.parametrize("campo, valor", [("agora", "2026-12-15T12:00:00"), ("agora", None), ("detalhe", None),
                                          ("detalhe", 5), ("detalhe", "a\x00b")])
def test_falhar_recusa_tipos_errados(repo, campo, valor):
    p = _previa(repo)
    _confirmar(repo, Executor(erro=ErroDisparo("x", True)), p.pedido_id)
    k = {"pedido_id": p.pedido_id, "detalhe": "m", "agora": DEPOIS, campo: valor}
    with pytest.raises(ValueError):
        repo.falhar_pedido_confirmado_execucao_paga(**k)
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == "confirmado"
    assert not repo.conn.in_transaction


def test_falhar_desfaz_tudo_se_o_historico_falha(repo, monkeypatch):
    p = _previa(repo)
    _confirmar(repo, Executor(erro=ErroDisparo("x", True)), p.pedido_id)

    def quebra(*a, **k):
        raise RuntimeError("historico")
    monkeypatch.setattr(type(repo), "_gravar_historico_pedido", quebra)
    with pytest.raises(RuntimeError):
        repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="m", agora=DEPOIS)
    monkeypatch.undo()
    assert repo.pedido_execucao_paga(p.pedido_id)["estado"] == "confirmado"
    assert not repo.conn.in_transaction


# ---------------------------------------------------------------- repositório: execução paga em andamento

def test_falhar_com_transacao_aberta_do_chamador_confirma_junto(repo):
    """Como nos outros métodos dos pedidos: quem chama com uma transação aberta a vê confirmada junto."""
    if repo.tipo != "sqlite":
        pytest.skip("a transação explícita do chamador é do SQLite")
    p = _previa(repo)
    _confirmar(repo, Executor(erro=ErroDisparo("x", True)), p.pedido_id)
    repo.conn.execute("BEGIN IMMEDIATE")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET login = 'outro' WHERE pedido_id = ?", (p.pedido_id,))
    assert repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="m", agora=DEPOIS) is True
    assert not repo.conn.in_transaction
    outro = RepositorioSQLite(repo.conn.execute("PRAGMA database_list").fetchone()[2])     # outra conexão vê o commit
    ped = outro.pedido_execucao_paga(p.pedido_id)
    outro.fechar()
    assert (ped["login"], ped["estado"]) == ("outro", "falhou")


def test_falhar_que_quebra_desfaz_tambem_a_transacao_do_chamador(repo, monkeypatch):
    if repo.tipo != "sqlite":
        pytest.skip("a transação explícita do chamador é do SQLite")
    p = _previa(repo)
    _confirmar(repo, Executor(erro=ErroDisparo("x", True)), p.pedido_id)
    repo.conn.execute("BEGIN IMMEDIATE")
    repo.conn.execute("UPDATE pedidos_execucao_paga SET login = 'outro' WHERE pedido_id = ?", (p.pedido_id,))
    with monkeypatch.context() as m:
        m.setattr(type(repo), "_gravar_historico_pedido", lambda *a, **k: (_ for _ in ()).throw(OSError("disco")))
        with pytest.raises(OSError):
            repo.falhar_pedido_confirmado_execucao_paga(pedido_id=p.pedido_id, detalhe="m", agora=DEPOIS)
    assert not repo.conn.in_transaction
    ped = repo.pedido_execucao_paga(p.pedido_id)
    assert (ped["login"], ped["estado"]) == ("u7", "confirmado")


def test_consulta_de_andamento_nao_abre_transacao_e_faz_uma_leitura(repo):
    if repo.tipo != "sqlite":
        pytest.skip("o rastreio de comandos é do SQLite")
    _previa(repo)
    comandos = []
    repo.conn.set_trace_callback(comandos.append)
    try:
        assert repo.execucao_paga_em_andamento(banco="vies") is False
    finally:
        repo.conn.set_trace_callback(None)
    assert len(comandos) == 1 and comandos[0].lstrip().upper().startswith("SELECT") and "LIMIT 1" in comandos[0].upper()
    assert not repo.conn.in_transaction


@pytest.mark.parametrize("estado, esperado", [
    ("aguardando_codigo", False), ("confirmado", True), ("em_execucao", True), ("concluido", False), ("falhou", False),
    ("recusado", False), ("expirado", False),
])
def test_execucao_paga_em_andamento(repo, estado, esperado):
    assert repo.execucao_paga_em_andamento(banco="vies") is False
    p = _previa(repo)
    repo.conn.execute("UPDATE pedidos_execucao_paga SET estado = ? WHERE pedido_id = ?", (estado, p.pedido_id))
    repo.conn.commit()
    assert repo.execucao_paga_em_andamento(banco="vies") is esperado
    assert repo.execucao_paga_em_andamento(banco="vies", exceto_pedido_id=p.pedido_id) is False


@pytest.mark.parametrize("banco", ["real", "demo", None, 5, " vies"])
def test_execucao_paga_em_andamento_so_no_vies(repo, banco):
    with pytest.raises(ValueError) as e:
        repo.execucao_paga_em_andamento(banco=banco)
    assert str(e.value) == EP.M_BANCO


@pytest.mark.parametrize("pid", [0, -1, "1", True, 1.0, [1], 2 ** 63])
def test_execucao_paga_em_andamento_recusa_id_invalido(repo, pid):
    with pytest.raises(ValueError):
        repo.execucao_paga_em_andamento(banco="vies", exceto_pedido_id=pid)


def test_confirmacao_do_repositorio_segue_a_consulta_unica(repo, monkeypatch):
    p = _previa(repo)
    vistos = []
    monkeypatch.setattr(type(repo), "execucao_paga_em_andamento", lambda self, **k: vistos.append(k) or True)
    r = repo.confirmar_pedido_execucao_paga(pedido_id=p.pedido_id, usuario_id=7, digitado=CODIGO, agora=DEPOIS,
                                            chave_geral=True, estado_concessao="vigente", teto_execucao_usd=5.0,
                                            limite_mensal_usuario_usd=10.0, teto_mensal_global_usd=50.0)
    assert r == {"resultado": "recusado", "motivos": (EP.M_EM_ANDAMENTO,)}
    assert vistos == [{"banco": "vies", "exceto_pedido_id": p.pedido_id}]
