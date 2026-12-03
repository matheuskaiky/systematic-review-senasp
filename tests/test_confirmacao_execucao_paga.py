"""Confirmação de uma execução paga (POST /execucoes-pagas/confirmar): o código da prévia confirma o pedido e dispara o
`executar-pedido` pelo executor de coleta. Sem o código certo, sem permissão ou com a chave desligada, nada é executado."""
import html
import re
import sqlite3
from types import SimpleNamespace

import pytest

from aplicacao import execucao_paga_painel as SV
from aplicacao.execucao_paga_painel import ConfigExecucaoPaga, Confirmacao
from dominio import autenticacao as A
from dominio import execucao_paga as EP
from dominio.erros import ErroDisparo
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

URL = "/execucoes-pagas/confirmar"
CODIGO = "ABCD2345"
T_TITULO = "Confirmação da execução paga"
T_INICIADA = "A execução começou."
T_DE_NOVO = "Digite de novo o código mostrado na prévia."
T_NOVA_PREVIA = "Gerar uma nova prévia"
T_INVALIDO = "Formulário de confirmação inválido: gere uma nova prévia."


class Executor:
    def __init__(self, erro=None):
        self.chamadas, self.erro = [], erro

    def disparar(self, argumentos):
        self.chamadas.append(list(argumentos))
        if self.erro:
            raise self.erro
        return "operacao-1"


@pytest.fixture
def conf(demo, tmp_path, monkeypatch):
    executor = Executor()
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=executor,
                                      estimar=lambda argumentos: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                                 custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, executor=executor)


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _previa(p, login="maria"):
    """Gera uma prévia pela própria página e devolve o número do pedido."""
    _conceder(p.contas, p.ids["maria"])
    _entrar(p.cli, login)
    r = p.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(p.cli), "comando": "academico"}, follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    return int(re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1))


def _confirmar(cli, campos, csrf=True):
    dados = {}
    for nome, valor in ([("csrf", _csrf(cli))] if csrf else []) + list(campos):
        dados.setdefault(nome, []).append(valor)
    return cli.post(URL, data=dados, follow_redirects=False)


def _pedido(copia, pid):
    conn = sqlite3.connect(copia)
    try:
        return conn.execute("SELECT estado, tentativas FROM pedidos_execucao_paga WHERE pedido_id = ?", (pid,)).fetchone()
    finally:
        conn.close()


def _texto(r):
    return html.unescape(re.sub(r"\s+", " ", r.text))


def _motivos(r):
    m = re.search(r'<ul class="aviso" id="motivos-da-confirmacao">(.*?)</ul>', r.text, re.S)
    if not m:
        return None
    return [html.unescape(re.sub(r"\s+", " ", x)).strip() for x in re.findall(r"<li>(.*?)</li>", m.group(1), re.S)]


def _forms(r):
    return re.findall(r'<form method="post" action="/execucoes-pagas/confirmar" class="ep-form-codigo">(.*?)</form>', r.text, re.S)


def _sem_execucao(p, r, pid, estado=("aguardando_codigo", 0)):
    assert p.executor.chamadas == [] and r.headers["cache-control"] == "no-store"
    if pid is not None:
        assert _pedido(p.copia, pid) == estado
    assert "execucao-iniciada" not in r.text


def _ver_chamadas(contas):
    """O link para Execuções só aparece para quem pode abrir a página (ver_chamadas)."""
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Executa")
    contas.definir_permissoes(gid, {"ver_painel", "ver_custos", "ver_chamadas"})


def _link_nova_previa(r):
    assert re.search(r'<p class="ep-acoes"><a href="/execucoes-pagas/nova" class="botao secundario">Gerar uma nova prévia</a></p>', r.text)


# ---------------------------------------------------------------- regra, disponibilidade, segurança

def test_regra_da_rota():
    assert A.regra_explicita("POST", URL) == ("POST", URL, A.LOGADO)


@pytest.mark.parametrize("banco", ["real", "simulado"])
def test_fora_do_vies_nao_existe_nem_le_o_formulario(demo, tmp_path, monkeypatch, banco):
    cli, *_ = _montar(demo, tmp_path / banco, banco=banco)
    _entrar(cli, "chefe")
    lidos = []
    from starlette.requests import Request
    original = Request.form
    monkeypatch.setattr(Request, "form", lambda self, *a, **k: lidos.append(1) or original(self, *a, **k))
    r = cli.post(URL, data={"pedido": "1", "codigo": CODIGO}, follow_redirects=False)
    assert r.status_code == 404 and "Página não encontrada" in r.text and r.headers["cache-control"] == "no-store"
    assert lidos == []


def test_sem_configuracao_nao_existe(demo, tmp_path, monkeypatch):
    cli, *_ = _montar(demo, tmp_path, config=None)
    _entrar(cli, "chefe")
    lidos = []
    from starlette.requests import Request
    original = Request.form
    monkeypatch.setattr(Request, "form", lambda self, *a, **k: lidos.append(1) or original(self, *a, **k))
    r = cli.post(URL, data={"pedido": "1", "codigo": CODIGO}, follow_redirects=False)
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store" and lidos == []


def test_sem_csrf_nada_acontece(conf):
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)], csrf=False)
    assert r.status_code == 403 and "Formulário recusado" in r.text
    _sem_execucao(conf, r, pid)
    r = _confirmar(conf.cli, [("pedido", "abc")], csrf=False)          # o token vem antes do formulário
    assert r.status_code == 403 and "Formulário recusado" in r.text


def test_sem_ver_custos_com_concessao_confirma_e_dispara(conf):
    _conceder(conf.contas, conf.ids["rui"])
    _entrar(conf.cli, "rui")
    r = conf.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(conf.cli), "comando": "academico"}, follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    pid = int(re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1))
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and "execucao-iniciada" in r.text and 'href="/execucoes"' not in r.text
    assert conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]] and _pedido(conf.copia, pid)[0] == "confirmado"


# ---------------------------------------------------------------- caminho feliz

def test_codigo_certo_dispara_o_executar_pedido(conf):
    _ver_chamadas(conf.contas)
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]
    assert _pedido(conf.copia, pid)[0] == "confirmado"
    t = _texto(r)
    assert "<title>Confirmação da execução paga" in r.text and f"<h1>{T_TITULO}</h1>" in r.text
    assert '<p class="aviso ok" id="execucao-iniciada">A execução começou.</p>' in r.text
    assert (f'<p class="ep-acoes"><a href="/execucoes-pagas/pedidos/{pid}" class="botao">Acompanhar o andamento</a>'
            '<a href="/execucoes" class="botao secundario">Ver as execuções</a></p>') in r.text
    assert _motivos(r) is None and _forms(r) == [] and "operacao-1" not in r.text and T_NOVA_PREVIA not in t


def test_sem_ver_chamadas_nao_ha_link_para_execucoes(conf):
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and "execucao-iniciada" in r.text and 'href="/execucoes"' not in r.text
    assert (f'<p class="ep-acoes"><a href="/execucoes-pagas/pedidos/{pid}" class="botao">Acompanhar o andamento</a></p>') in r.text


@pytest.mark.parametrize("digitado", ["abcd2345", " ABCD-2345 ", "abcd 2345"])
def test_codigo_digitado_com_minusculas_espacos_ou_hifen(conf, digitado):
    pid = _previa(conf)
    assert _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", digitado)]).status_code == 200
    assert conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]


def test_segunda_confirmacao_nao_dispara_de_novo(conf):
    pid = _previa(conf)
    _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and _motivos(r) == [EP.MENSAGENS_CODIGO["indisponivel"]]
    assert conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]] and _forms(r) == []
    _link_nova_previa(r)


# ---------------------------------------------------------------- código errado, esgotado, expirado, de outra pessoa

def test_codigo_errado_mostra_o_formulario_de_novo(conf):
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", "ZZZZ2222")])
    assert r.status_code == 200 and _motivos(r) == [EP.MENSAGENS_CODIGO["invalido"]]
    _sem_execucao(conf, r, pid, ("aguardando_codigo", 1))
    assert T_DE_NOVO in _texto(r) and T_NOVA_PREVIA not in _texto(r)
    assert f'<section class="cartao ep-cartao-codigo">\n  <p class="ep-dica">{T_DE_NOVO}</p>' in r.text
    [f] = _forms(r)
    assert re.findall(r"<(?:input|button)\b[^>]*>", f) == [
        '<input type="hidden" name="csrf" value="' + _csrf(conf.cli) + '">',
        f'<input type="hidden" name="pedido" value="{pid}">',
        '<input type="text" name="codigo" autocomplete="off" required>',
        '<button type="submit" class="botao">']
    assert re.search(r"<label>Código digitado\s*<input", f) and "Confirmar e executar</button>" in f
    assert CODIGO not in r.text                                      # o código nunca volta à página


def test_tentativas_esgotadas(conf):
    pid = _previa(conf)
    for _ in range(EP.MAX_TENTATIVAS_CODIGO):
        _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", "ZZZZ2222")])
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert _motivos(r) == [EP.MENSAGENS_CODIGO["tentativas_esgotadas"]] and _forms(r) == []
    _sem_execucao(conf, r, pid, ("aguardando_codigo", EP.MAX_TENTATIVAS_CODIGO))
    _link_nova_previa(r)


def test_codigo_expirado(conf):
    pid = _previa(conf)
    conn = sqlite3.connect(conf.copia)
    conn.execute("UPDATE pedidos_execucao_paga SET expira_em = '2000-01-01T00:00:00+00:00' WHERE pedido_id = ?", (pid,))
    conn.commit()
    conn.close()
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert _motivos(r) == [EP.MENSAGENS_CODIGO["expirado"]] and _forms(r) == []
    _sem_execucao(conf, r, pid, ("expirado", 0))
    _link_nova_previa(r)


def test_pedido_de_outra_pessoa(conf):
    pid = _previa(conf)
    outro = conf.contas.criar_usuario("ana", "Ana", next(g["grupo_id"] for g in conf.contas.grupos() if g["nome"] == "Executa"),
                                      A.hash_senha("senha-de-teste-123"), "2026-12-01T12:00:00+00:00")
    _conceder(conf.contas, outro)
    _entrar(conf.cli, "ana")
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert _motivos(r) == [EP.MENSAGENS_CODIGO["indisponivel"]] and _forms(r) == []
    _sem_execucao(conf, r, pid)


# ---------------------------------------------------------------- formulário inválido: 400, nada lido nem gravado

@pytest.mark.parametrize("campos", [
    [("codigo", CODIGO)],
    [("pedido", ""), ("codigo", CODIGO)],
    [("pedido", " "), ("codigo", CODIGO)],
    [("pedido", "abc"), ("codigo", CODIGO)],
    [("pedido", "-1"), ("codigo", CODIGO)],
    [("pedido", "1e2"), ("codigo", CODIGO)],
    [("pedido", "２"), ("codigo", CODIGO)],
    [("pedido", "9223372036854775808"), ("codigo", CODIGO)],
    [("pedido", "1"), ("pedido", "1"), ("codigo", CODIGO)],
    [("pedido", "0" * 100 + "1"), ("codigo", CODIGO)],
    [("pedido", "1")],
    [("pedido", "1"), ("codigo", CODIGO), ("codigo", CODIGO)],
    [("pedido", "1"), ("codigo", "A" * 101)],
    [("pedido", "1"), ("codigo", "")],
    [("pedido", "1"), ("codigo", "   ")],
], ids=lambda v: repr(v)[:50])
def test_formulario_de_confirmacao_invalido(conf, monkeypatch, campos):
    pid = _previa(conf)
    lidas = []
    original = type(conf.contas).concessao_execucao_paga
    monkeypatch.setattr(type(conf.contas), "concessao_execucao_paga", lambda self, *a, **k: lidas.append(a) or original(self, *a, **k))
    r = _confirmar(conf.cli, campos)
    assert r.status_code == 400 and _motivos(r) == [T_INVALIDO] and _forms(r) == [] and lidas == []
    _sem_execucao(conf, r, pid)
    _link_nova_previa(r)


@pytest.mark.parametrize("campo", ["pedido", "codigo"])
def test_arquivo_no_lugar_de_texto(conf, monkeypatch, campo):
    pid = _previa(conf)
    dados = {"csrf": _csrf(conf.cli), "pedido": str(pid), "codigo": CODIGO}
    del dados[campo]
    lidas = []
    original = type(conf.contas).concessao_execucao_paga
    monkeypatch.setattr(type(conf.contas), "concessao_execucao_paga", lambda self, *a, **k: lidas.append(a) or original(self, *a, **k))
    r = conf.cli.post(URL, data=dados, files={campo: ("x.txt", b"1", "text/plain")}, follow_redirects=False)
    assert r.status_code == 400 and _motivos(r) == [T_INVALIDO] and lidas == []
    _sem_execucao(conf, r, pid)


@pytest.mark.parametrize("bruto", ["0{}", " {} ", "{}", "100 caracteres"])
def test_numero_do_pedido_aceito(conf, bruto):
    pid = _previa(conf)
    valor = ("0" * (100 - len(str(pid))) + str(pid)) if bruto == "100 caracteres" else bruto.format(pid)
    assert len(valor) <= 100
    r = _confirmar(conf.cli, [("pedido", valor), ("codigo", CODIGO)])
    assert r.status_code == 200 and conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]


@pytest.mark.parametrize("zero", ["0", "000"])
def test_pedido_zero_vai_ao_servico_e_volta_indisponivel(conf, zero):
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", zero), ("codigo", CODIGO)])
    assert r.status_code == 200 and _motivos(r) == [EP.MENSAGENS_CODIGO["indisponivel"]] and _forms(r) == []
    _sem_execucao(conf, r, pid)
    _link_nova_previa(r)


def test_campos_desconhecidos_sao_ignorados(conf):
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO), ("comando", "triagem"), ("argumentos", "x"),
                              ("banco", "real")])
    assert r.status_code == 200 and conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]


def test_a_ultima_tentativa_errada_ainda_mostra_o_formulario(conf):
    """A quinta tentativa errada é respondida como código incorreto (o serviço não diz quantas restam); a sexta já é
    recusada por tentativas esgotadas, sem contar outra."""
    pid = _previa(conf)
    for i in range(EP.MAX_TENTATIVAS_CODIGO):
        r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", "ZZZZ2222")])
        assert _motivos(r) == [EP.MENSAGENS_CODIGO["invalido"]] and len(_forms(r)) == 1, i
    assert _pedido(conf.copia, pid) == ("aguardando_codigo", EP.MAX_TENTATIVAS_CODIGO)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", "ZZZZ2222")])
    assert _motivos(r) == [EP.MENSAGENS_CODIGO["tentativas_esgotadas"]] and _forms(r) == []
    _sem_execucao(conf, r, pid, ("aguardando_codigo", EP.MAX_TENTATIVAS_CODIGO))


def test_codigo_com_100_caracteres_ainda_chega_a_conferencia(conf):
    pid = _previa(conf)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", " " * 46 + CODIGO + " " * 46)])
    assert r.status_code == 200 and conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]


# ---------------------------------------------------------------- concessão e chave: 403, nada gravado

def test_concessao_revogada_depois_da_previa(conf):
    pid = _previa(conf)
    conf.contas.revogar_execucao_paga(conf.ids["maria"], "vies", "m", "chefe", "2026-12-03T00:00:00+00:00")
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 403 and _motivos(r) == [EP.M_REVOGADA] and _forms(r) == []
    _sem_execucao(conf, r, pid)


def test_chave_desligada_nem_le_a_concessao(demo, tmp_path, monkeypatch):
    executor = Executor()
    cli, contas, ids, copia = _montar(demo, tmp_path, config=ConfigExecucaoPaga(False, 5.0, 50.0, 10.0), executor=executor)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    lidas = []
    original = type(contas).concessao_execucao_paga
    monkeypatch.setattr(type(contas), "concessao_execucao_paga", lambda self, *a, **k: lidas.append(a) or original(self, *a, **k))
    r = _confirmar(cli, [("pedido", "1"), ("codigo", CODIGO)])
    assert r.status_code == 403 and _motivos(r) == [EP.M_DESLIGADO] and lidas == [] and executor.chamadas == []
    assert r.headers["cache-control"] == "no-store"


def test_banco_de_contas_ocupado(conf, monkeypatch):
    pid = _previa(conf)

    def ocupado(*a, **k):
        raise A.ContasOcupadas()
    monkeypatch.setattr(type(conf.contas), "concessao_execucao_paga", ocupado)
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 503 and r.headers["cache-control"] == "no-store"
    _sem_execucao(conf, r, pid)


# ---------------------------------------------------------------- disparo que falha

def test_disparo_que_falha(demo, tmp_path, monkeypatch):
    executor = Executor(ErroDisparo("<b>sem rede</b>", talvez_iniciado=False))
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=executor,
                                      estimar=lambda a: SimpleNamespace(chamadas_maximas=2, ja_feitas=0, custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    p = SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, executor=executor)
    pid = _previa(p)
    r = _confirmar(cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and _motivos(r) == [EP.M_DISPARO_FALHOU] and "sem rede" not in r.text
    assert _pedido(copia, pid)[0] == "falhou" and "execucao-iniciada" not in r.text and _forms(r) == []
    assert executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]             # uma vez só, sem nova tentativa
    _link_nova_previa(r)


def test_disparo_incerto(demo, tmp_path, monkeypatch):
    executor = Executor(ErroDisparo("tempo esgotado", talvez_iniciado=True))
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=executor,
                                      estimar=lambda a: SimpleNamespace(chamadas_maximas=2, ja_feitas=0, custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    p = SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, executor=executor)
    _ver_chamadas(contas)
    pid = _previa(p)
    r = _confirmar(cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 200 and _motivos(r) == [EP.M_DISPARO_INCERTO] and _pedido(copia, pid)[0] == "confirmado"
    assert executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]             # uma vez só, sem nova tentativa
    assert (f'<p class="ep-acoes"><a href="/execucoes-pagas/pedidos/{pid}" class="botao secundario">Acompanhar o andamento</a>'
            '<a href="/execucoes" class="botao secundario">Ver as execuções</a></p>') in r.text
    assert T_NOVA_PREVIA not in _texto(r)


def test_disparo_incerto_sem_ver_chamadas_nao_tem_link(demo, tmp_path, monkeypatch):
    executor = Executor(ErroDisparo("tempo esgotado", talvez_iniciado=True))
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=executor,
                                      estimar=lambda a: SimpleNamespace(chamadas_maximas=2, ja_feitas=0, custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    pid = _previa(SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, executor=executor))
    r = _confirmar(cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert _motivos(r) == [EP.M_DISPARO_INCERTO] and 'href="/execucoes"' not in r.text and T_NOVA_PREVIA not in _texto(r)


# ---------------------------------------------------------------- concorrência

def test_duas_confirmacoes_ao_mesmo_tempo_disparam_uma_vez(conf):
    """Dois envios simultâneos do mesmo pedido e código: um só disparo (a trava do repositório decide)."""
    import threading
    from fastapi.testclient import TestClient
    pid = _previa(conf)
    csrf = _csrf(conf.cli)
    clientes = []
    for _ in range(2):
        c = TestClient(conf.cli.app)
        c.cookies.update(conf.cli.cookies)
        clientes.append(c)
    barreira, respostas, erros = threading.Barrier(2), [], []

    def enviar(c):
        try:
            barreira.wait(timeout=10)
            respostas.append(c.post(URL, data={"csrf": csrf, "pedido": str(pid), "codigo": CODIGO}, follow_redirects=False))
        except BaseException as e:  # noqa: BLE001 - o erro de uma thread se perderia
            erros.append(e)
    fios = [threading.Thread(target=enviar, args=(c,)) for c in clientes]
    for f in fios:
        f.start()
    for f in fios:
        f.join(timeout=60)
    assert erros == [] and len(respostas) == 2
    assert conf.executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]
    assert sorted("execucao-iniciada" in r.text for r in respostas) == [False, True]
    assert _pedido(conf.copia, pid)[0] == "confirmado"


# ---------------------------------------------------------------- âncoras

def test_usa_o_servico_e_o_executor_do_painel(conf, monkeypatch):
    pid = _previa(conf)
    chamadas = []

    def falso(repo, executor, **k):
        chamadas.append((executor is conf.executor, k["pedido_id"], k["usuario_id"], k["digitado"], k["limite_concessao_usd"],
                         k["estado_concessao"]))
        return Confirmacao("recusado", ("<i>motivo do serviço</i>",), None)
    monkeypatch.setattr(SV, "confirmar_e_disparar", falso)
    r = _confirmar(conf.cli, [("pedido", f" 0{pid} "), ("codigo", " abcd-2345 ")])
    assert chamadas == [(True, pid, conf.ids["maria"], " abcd-2345 ", 4.0, "vigente_sem_validade")]
    assert r.status_code == 200 and _motivos(r) == ["<i>motivo do serviço</i>"] and "<i>motivo" not in r.text
    _link_nova_previa(r)


def test_a_situacao_da_concessao_e_a_mesma_das_outras_rotas(conf, monkeypatch):
    pid = _previa(conf)
    vistos = []
    monkeypatch.setattr(ROTA, "situacao_da_concessao", lambda c, usuario_id, agora: vistos.append(usuario_id)
                        or (None, None, "motivo trocado"))
    r = _confirmar(conf.cli, [("pedido", str(pid)), ("codigo", CODIGO)])
    assert r.status_code == 403 and _motivos(r) == ["motivo trocado"] and vistos == [conf.ids["maria"]]
    _sem_execucao(conf, r, pid)


def _contar_repositorios(monkeypatch):
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    contagem = {"abertos": 0, "fechados": 0}
    abrir, fechar = RepositorioSQLite.__init__, RepositorioSQLite.fechar

    def init(self, *a, **k):
        contagem["abertos"] += 1
        abrir(self, *a, **k)

    def fecha(self, *a, **k):
        contagem["fechados"] += 1
        return fechar(self, *a, **k)
    monkeypatch.setattr(RepositorioSQLite, "__init__", init)
    monkeypatch.setattr(RepositorioSQLite, "fechar", fecha)
    return contagem


def test_o_repositorio_e_fechado_mesmo_quando_o_servico_falha(conf, monkeypatch):
    pid = _previa(conf)
    csrf = _csrf(conf.cli)
    contagem = _contar_repositorios(monkeypatch)

    def falha(repo, executor, **k):
        raise RuntimeError("falha do serviço")
    monkeypatch.setattr(SV, "confirmar_e_disparar", falha)
    with pytest.raises(RuntimeError, match="falha do serviço"):
        conf.cli.post(URL, data={"csrf": csrf, "pedido": str(pid), "codigo": CODIGO}, follow_redirects=False)
    assert contagem["abertos"] >= 1 and contagem["fechados"] == contagem["abertos"]
