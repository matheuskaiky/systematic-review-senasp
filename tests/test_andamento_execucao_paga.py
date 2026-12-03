"""Andamento de uma execução paga: a página do pedido e a resposta JSON curta que ela consulta. Quem fez o pedido vê o
próprio andamento; quem tem `ver_chamadas` vê o de qualquer pedido; os outros recebem a página de endereço inexistente.
O custo até agora só aparece para quem fez o pedido ou tem `ver_custos`."""
import json
import re
import sqlite3
from datetime import datetime, timezone

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao.execucao_paga_painel import ConfigExecucaoPaga
from dominio import autenticacao as A
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import SENHA, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

CRIADO = "2026-12-03T10:00:00+00:00"
CONF = "2026-12-03T10:01:00+00:00"
INICIO = "2026-12-03T10:02:00+00:00"
T_TITULO = "Andamento da execução paga"
ROTULOS = {"aguardando_codigo": "Aguardando o código de confirmação", "confirmado": "Confirmada, esperando o início",
           "em_execucao": "Em execução", "concluido": "Concluída", "falhou": "Falhou", "expirado": "Expirada",
           "recusado": "Recusada"}
TERMINADOS = {"concluido", "falhou", "expirado", "recusado"}
CHAVES = ["estado", "estado_rotulo", "terminado", "chamadas", "com_erro", "custo_usd", "ultima_chamada_em", "proxima_em_s",
          "custo_texto", "ultima_chamada_texto"]


def _pagina(pid):
    return f"/execucoes-pagas/pedidos/{pid}"


def _json(pid):
    return f"/execucoes-pagas/pedidos/{pid}/andamento"


def _pedido(copia, usuario_id, login="maria"):
    """Um pedido confirmado do usuário, criado pelo repositório como no painel."""
    repo = RepositorioSQLite(copia)
    try:
        pid = repo.criar_pedido_execucao_paga(usuario_id=usuario_id, login=login, banco="vies",
                                              argumentos=["buscar-literatura", "--conjunto", "A"], estimativa_usd=0.5,
                                              codigo="ABCD2345", codigo_sal="ab" * 16, agora=CRIADO)
        r = repo.confirmar_pedido_execucao_paga(pedido_id=pid, usuario_id=usuario_id, digitado="ABCD2345", agora=CONF,
                                                chave_geral=True, estado_concessao="vigente", teto_execucao_usd=1.0,
                                                limite_mensal_usuario_usd=5.0, teto_mensal_global_usd=20.0)
        assert r["resultado"] == "confirmado"
        return pid
    finally:
        repo.fechar()


def _em_execucao(copia, pid):
    """Inicia o pedido e vincula uma execução nova; devolve o run_id."""
    repo = RepositorioSQLite(copia)
    try:
        assert repo.iniciar_pedido_execucao_paga(pedido_id=pid, agora=INICIO, chave_geral=True)["resultado"] == "iniciado"
        run_id = repo.iniciar_execucao("executar-pedido", "h" * 12, "{}", None)
        repo.vincular_run_pedido_execucao_paga(pedido_id=pid, run_id=run_id)
        return run_id
    finally:
        repo.fechar()


def _chamadas(copia, run_id, linhas):
    """linhas: [(etapa, sucesso, custo_usd, requisitado_em)], gravadas na ordem dada."""
    con = sqlite3.connect(copia)
    with con:
        for i, (etapa, ok, custo, quando) in enumerate(linhas):
            con.execute("""INSERT INTO chamadas (run_id, etapa, provedor, parametros_json, chave_idempotencia, requisitado_em,
                                                 sucesso, custo_usd) VALUES (?, ?, 'serpapi', '{}', ?, ?, ?, ?)""",
                        (run_id, etapa, f"{run_id}-{i}", quando, ok, custo))
    con.close()


def _estado(copia, pid, estado):
    con = sqlite3.connect(copia)
    with con:
        con.execute("UPDATE pedidos_execucao_paga SET estado = ? WHERE pedido_id = ?", (estado, pid))
    con.close()


def _grupo(contas, nome, permissoes, login):
    agora = datetime.now(timezone.utc).isoformat()
    g = contas.criar_grupo(nome, agora)
    contas.definir_permissoes(g, set(permissoes))
    return contas.criar_usuario(login, login.capitalize(), g, A.hash_senha(SENHA), agora)


@pytest.fixture
def p(demo, tmp_path):
    cli, contas, ids, copia = _montar(demo, tmp_path)
    ids["auditor"] = _grupo(contas, "Auditoria", {"ver_painel", "ver_chamadas"}, "auditor")
    return cli, contas, ids, copia


def _espiar(monkeypatch):
    """Conta as leituras do pedido (repositório) e do agregado das chamadas (leitura do painel)."""
    contagem = {"abrir": 0, "pedido": 0, "agregado": 0}
    orig_i, orig_p, orig_a = RepositorioSQLite.__init__, RepositorioSQLite.pedido_execucao_paga, LeituraPainelSQLite.andamento_da_execucao

    def abrir(self, *a, **k):
        contagem["abrir"] += 1
        return orig_i(self, *a, **k)

    def pedido(self, *a, **k):
        contagem["pedido"] += 1
        return orig_p(self, *a, **k)

    def agregado(self, *a, **k):
        contagem["agregado"] += 1
        return orig_a(self, *a, **k)
    monkeypatch.setattr(RepositorioSQLite, "__init__", abrir)
    monkeypatch.setattr(RepositorioSQLite, "pedido_execucao_paga", pedido)
    monkeypatch.setattr(LeituraPainelSQLite, "andamento_da_execucao", agregado)
    return contagem


def _e_404_do_painel(r):
    """O 404 das duas rotas é a página do painel, sem cache, nunca um corpo JSON."""
    return (r.status_code == 404 and r.headers["content-type"].startswith("text/html")
            and "Página não encontrada" in r.text and r.headers.get("cache-control") == "no-store")


def _kpis(r):
    """{id do valor: texto} dos cartões do andamento, e os rótulos na ordem."""
    t = r.text
    m = re.search(r'<div class="kpis ep-numeros" id="andamento" data-andamento-url="([^"]*)" data-proxima-em-s="([^"]*)">(.*?)\n</div>',
                  t, re.S)
    assert m, t[:2000]
    cartoes = re.findall(r'<div class="kpi"><span class="kpi-valor" id="(andamento-[a-z-]+)">(.*?)</span>'
                         r'<span class="kpi-rotulo">(.*?)</span></div>', m.group(3))
    return m.group(1), m.group(2), {i: v for i, v, _ in cartoes}, [r for _, _, r in cartoes]


# ---------------------------------------------------------------- regras de rota

def test_regras_das_rotas():
    for u in ("/execucoes-pagas/pedidos/7", "/execucoes-pagas/pedidos/7/andamento"):
        regra = A.regra_explicita("GET", u)
        assert regra is not None and regra[2] == A.LOGADO, u


# ---------------------------------------------------------------- quem fez o pedido

def test_dono_ve_a_pagina_em_execucao(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00"),
                           ("busca_literatura", 0, None, "2026-12-03T10:04:00+00:00"),
                           ("busca_literatura", 1, 0.02, "2026-12-03T10:05:30+00:00")])
    _entrar(cli, "rui")                                                  # sem ver_custos e sem ver_chamadas
    _entrar(cli, "maria")
    r = cli.get(_pagina(pid))
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert f"<title>{T_TITULO}" in r.text and f"<h1>{T_TITULO}</h1>" in r.text
    assert f'<p class="sub">Pedido nº {pid}.</p>' in r.text
    url, proxima, valores, rotulos = _kpis(r)
    assert url == _json(pid) and proxima == "5"
    assert rotulos == ["Situação", "Chamadas feitas", "Chamadas com erro", "Custo até agora", "Última chamada"]
    assert valores == {"andamento-estado": "Em execução", "andamento-chamadas": "3", "andamento-com-erro": "1",
                       "andamento-custo": "US$ 0,03", "andamento-ultima": "03/12/2026 10:05"}


def test_dono_sem_ver_custos_ve_o_proprio_custo(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["rui"], login="rui")
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_academica", 1, 0.5, "2026-12-03T10:03:00+00:00")])
    _entrar(cli, "rui")
    r = cli.get(_pagina(pid))
    assert r.status_code == 200 and _kpis(r)[2]["andamento-custo"] == "US$ 0,50"
    assert cli.get(_json(pid)).json()["custo_usd"] == 0.5


def test_json_do_dono(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00"),
                           ("busca_literatura", 0, None, "2026-12-03T10:04:00+00:00"),
                           ("busca_literatura", 1, 0.02, "2026-12-03T10:05:30+00:00")])
    _entrar(cli, "maria")
    r = cli.get(_json(pid))
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.headers["content-type"].startswith("application/json")
    j = r.json()
    assert list(j) == CHAVES
    assert j == {"estado": "em_execucao", "estado_rotulo": "Em execução", "terminado": False, "chamadas": 3, "com_erro": 1,
                 "custo_usd": 0.03, "ultima_chamada_em": "2026-12-03T10:05:30+00:00", "proxima_em_s": 5,
                 "custo_texto": "US$ 0,03", "ultima_chamada_texto": "03/12/2026 10:05"}


def test_so_conta_as_chamadas_da_execucao_do_pedido(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00")])
    _chamadas(copia, "outra_execucao_qualquer", [("busca_literatura", 0, 9.0, "2026-12-03T11:00:00+00:00")] * 2)
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert (j["chamadas"], j["com_erro"], j["custo_usd"], j["ultima_chamada_em"]) == (1, 0, 0.01, "2026-12-03T10:03:00+00:00")


def test_custo_sem_nenhum_valor_e_zero(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 0, None, "2026-12-03T10:03:00+00:00")])
    _entrar(cli, "maria")
    assert cli.get(_json(pid)).json()["custo_usd"] == 0.0
    assert _kpis(cli.get(_pagina(pid)))[2]["andamento-custo"] == "US$ 0,00"


def test_soma_do_custo_arredondada_em_seis_casas(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.1, "2026-12-03T10:03:00+00:00"),
                           ("busca_literatura", 1, 0.2, "2026-12-03T10:04:00+00:00")])   # 0.1 + 0.2 = 0.30000000000000004
    _entrar(cli, "maria")
    assert cli.get(_json(pid)).json()["custo_usd"] == 0.3


# ---------------------------------------------------------------- estados

@pytest.mark.parametrize("estado", ["aguardando_codigo", "confirmado"])
def test_antes_de_comecar_nao_ha_chamadas(p, estado):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _estado(copia, pid, estado)
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert j == {"estado": estado, "estado_rotulo": ROTULOS[estado], "terminado": False, "chamadas": 0, "com_erro": 0,
                 "custo_usd": 0.0, "ultima_chamada_em": None, "proxima_em_s": 5, "custo_texto": "US$ 0,00",
                 "ultima_chamada_texto": "—"}
    url, proxima, valores, _ = _kpis(cli.get(_pagina(pid)))
    assert proxima == "5" and valores["andamento-ultima"] == "—" and valores["andamento-chamadas"] == "0"
    assert valores["andamento-estado"] == ROTULOS[estado]


@pytest.mark.parametrize("estado", sorted(TERMINADOS))
def test_terminado_para_de_pedir_atualizacao(p, estado):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00")])
    _estado(copia, pid, estado)
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert (j["estado"], j["estado_rotulo"], j["terminado"], j["proxima_em_s"], j["chamadas"]) == (estado, ROTULOS[estado], True, None, 1)
    url, proxima, valores, _ = _kpis(cli.get(_pagina(pid)))
    assert proxima == "" and valores["andamento-estado"] == ROTULOS[estado]


@pytest.mark.parametrize("estado", ["", "desconhecido", "EM_EXECUCAO", "<script>alert(1)</script>"])
def test_estado_fora_da_lista_mostra_o_codigo_e_termina(p, estado):
    """Um estado gravado que não está na lista não derruba a página: o rótulo é o próprio código, e a página para de pedir."""
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _estado(copia, pid, estado)
    _entrar(cli, "maria")
    j = cli.get(_json(pid)).json()
    assert (j["estado"], j["estado_rotulo"], j["terminado"], j["proxima_em_s"]) == (estado, estado, True, None)


# ---------------------------------------------------------------- quem pode ver

def test_outra_pessoa_sem_ver_chamadas_recebe_endereco_inexistente(p, monkeypatch):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _em_execucao(copia, pid)
    _entrar(cli, "rui")
    contagem = _espiar(monkeypatch)
    for url in (_pagina(pid), _json(pid)):
        r = cli.get(url)
        assert _e_404_do_painel(r) and "Em execução" not in r.text and "US$" not in r.text and "andamento-" not in r.text
    assert contagem == {"abrir": 2, "pedido": 2, "agregado": 0}                    # recusa antes de ler as chamadas


def test_ver_chamadas_ve_o_pedido_de_outra_pessoa_sem_o_custo(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00")])
    _entrar(cli, "auditor")                                               # ver_chamadas, sem ver_custos
    r = cli.get(_pagina(pid))
    assert r.status_code == 200
    _, _, valores, rotulos = _kpis(r)
    assert "andamento-custo" not in valores and "Custo até agora" not in rotulos and "US$" not in r.text
    assert cli.get(_json(pid)).json()["custo_usd"] is None


def test_ver_custos_ve_o_custo_de_outro_pedido(p):
    cli, contas, ids, copia = p
    ids["chefe_custos"] = _grupo(contas, "Custos e chamadas", {"ver_painel", "ver_chamadas", "ver_custos"}, "contadora")
    pid = _pedido(copia, ids["rui"], login="rui")
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", 1, 0.01, "2026-12-03T10:03:00+00:00")])
    _entrar(cli, "contadora")
    assert cli.get(_json(pid)).json()["custo_usd"] == 0.01
    assert _kpis(cli.get(_pagina(pid)))[2]["andamento-custo"] == "US$ 0,01"


def test_cartao_do_custo_sob_a_condicao_ver_custos_do_pedido():
    """A página mostra o custo a quem fez o pedido ou tem ver_custos; no modelo, o cartão fica sob uma condição com esse nome
    (a regra geral do painel exige `ver_custos` na condição de todo valor de custo)."""
    from pathlib import Path
    s = Path("painel/templates/execucao_paga_andamento.html").read_text(encoding="utf-8")
    assert s.count('{% if ver_custos_do_pedido %}<div class="kpi"><span class="kpi-valor" id="andamento-custo">') == 1
    assert "custo_usd is not none" not in s


def test_ver_custos_sem_ver_chamadas_nao_ve_pedido_alheio(p, monkeypatch):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["rui"], login="rui")
    _entrar(cli, "maria")                                                 # ver_custos, sem ver_chamadas
    contagem = _espiar(monkeypatch)
    assert _e_404_do_painel(cli.get(_pagina(pid))) and _e_404_do_painel(cli.get(_json(pid)))
    assert contagem == {"abrir": 2, "pedido": 2, "agregado": 0}


def test_anonimo_vai_para_a_entrada(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    cli.cookies.clear()
    for url in (_pagina(pid), _json(pid)):
        r = cli.get(url, follow_redirects=False)
        assert r.status_code in (302, 303) and "/entrar" in r.headers["location"]


@pytest.mark.parametrize("pid", ["0", "-1", "abc", "1.0", " 1", "1 ", "+1", "9223372036854775808", pytest.param("1" * 4400, id="4400-digitos"), "99999"])
def test_id_invalido_ou_inexistente(p, pid, monkeypatch):
    cli, contas, ids, copia = p
    _pedido(copia, ids["maria"])
    _entrar(cli, "maria")
    contagem = _espiar(monkeypatch)
    for url in (_pagina(pid), _json(pid)):
        r = cli.get(url)
        assert _e_404_do_painel(r), (url[:60], r.status_code)
    # o id fora da forma canônica nunca chega ao banco; o inexistente lê o pedido e para ali
    assert contagem == ({"abrir": 2, "pedido": 2, "agregado": 0} if pid in ("0", "99999") else {"abrir": 0, "pedido": 0, "agregado": 0})


def test_id_com_zeros_a_esquerda_vale_o_numero(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _entrar(cli, "maria")
    assert cli.get(_pagina("0" + str(pid))).status_code == 200
    assert cli.get(_json("00" + str(pid))).json()["estado"] == "confirmado"


def test_fora_do_banco_vies_ou_sem_execucao_paga(demo, tmp_path, monkeypatch):
    for k in ({"banco": "real"}, {"config": None}):
        cli, contas, ids, copia = _montar(demo, tmp_path / str(len(k)) / next(iter(k)), **k)
        _entrar(cli, "maria")
        contagem = _espiar(monkeypatch)
        for url in (_pagina(1), _json(1)):
            assert _e_404_do_painel(cli.get(url))
        assert contagem == {"abrir": 0, "pedido": 0, "agregado": 0}                # nenhum acesso ao banco antes da recusa


# ---------------------------------------------------------------- leitura

def _contar_selects(monkeypatch):
    instrucoes = []
    original = sqlite3.connect

    def conectar(*a, **k):
        c = original(*a, **k)
        c.set_trace_callback(lambda s: instrucoes.append(s) if s.lstrip().upper().startswith("SELECT") else None)
        return c
    monkeypatch.setattr(sqlite3, "connect", conectar)
    return instrucoes


def test_leitura_do_andamento_em_uma_consulta(p, monkeypatch):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    run = _em_execucao(copia, pid)
    _chamadas(copia, run, [("busca_literatura", int(i % 3 != 0), 0.001, f"2026-12-03T10:{i // 60:02d}:{i % 60:02d}+00:00")
                           for i in range(600)])
    leitura = LeituraPainelSQLite(copia)
    instrucoes = _contar_selects(monkeypatch)
    a = leitura.andamento_da_execucao(run)
    assert a == {"chamadas": 600, "com_erro": 200, "custo_usd": 0.6, "ultima_chamada_em": "2026-12-03T10:09:59+00:00"}
    assert len(instrucoes) == 1, instrucoes


@pytest.mark.parametrize("run_id", [None, "", "inexistente"])
def test_leitura_sem_execucao_ou_sem_chamadas(p, monkeypatch, run_id):
    """Sem run_id (o pedido ainda não começou) a leitura não vai ao banco; com um run_id sem chamadas, uma consulta."""
    cli, contas, ids, copia = p
    leitura = LeituraPainelSQLite(copia)
    instrucoes = _contar_selects(monkeypatch)
    assert leitura.andamento_da_execucao(run_id) == {"chamadas": 0, "com_erro": 0, "custo_usd": 0.0, "ultima_chamada_em": None}
    assert len(instrucoes) == (1 if run_id else 0)


def test_id_usa_o_inteiro_canonico_da_execucao_paga(p, monkeypatch):
    """O id do caminho passa por `execucao_paga_nova._inteiro_canonico` (chamado pelo módulo), não por uma cópia."""
    from painel.rotas_extras import execucao_paga_nova as NOVA
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _entrar(cli, "maria")
    vistos = []
    monkeypatch.setattr(NOVA, "_inteiro_canonico", lambda t: vistos.append(t) or pid)
    assert cli.get(_pagina("qualquer")).status_code == 200 and cli.get(_json("outro")).json()["estado"] == "confirmado"
    assert vistos == ["qualquer", "outro"]


def test_estado_com_marcacao_sai_escapado_na_pagina(p):
    cli, contas, ids, copia = p
    pid = _pedido(copia, ids["maria"])
    _estado(copia, pid, '<script>alert("x")</script>')
    _entrar(cli, "maria")
    r = cli.get(_pagina(pid))
    assert r.status_code == 200 and '<script>alert("x")</script>' not in r.text
    assert _kpis(r)[2]["andamento-estado"] == "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;"
