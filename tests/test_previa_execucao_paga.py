"""Prévia de uma execução paga (POST /nova-execucao): o formulário vira a lista de argumentos da linha de comando, a
estimativa e os tetos são conferidos e, só quando tudo permite, o pedido é gravado com o código de confirmação. Nada é
executado aqui."""
import html
import json
import re
import sqlite3
from types import SimpleNamespace

import pytest

from aplicacao import execucao_paga_painel as SV
from aplicacao.execucao_paga_painel import ConfigExecucaoPaga
from dominio import autenticacao as A
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

URL = "/nova-execucao"
CODIGO = "ABCD2345"
T_TITULO = "Prévia da execução paga"
T_NADA = "Nada foi gravado nem executado."
T_VOLTAR = "Voltar à nova execução paga"
T_INSTRUCAO = ("Digite o código abaixo em até 10 minutos para executar. Depois de 5 tentativas erradas, a prévia deixa "
               "de valer.")
T_FORMULARIO_INVALIDO = ("Formulário inválido: escolha a busca acadêmica, a de literatura, a estadual ou a triagem "
                         "de escopo.")
M_PAGINAS = "--paginas precisa ser um inteiro de 1 a 3"
M_LIMITE = "--limite precisa ser um inteiro de 1 a 9223372036854775807"


def _estimativa(chamadas=4, custo=0.04):
    return SimpleNamespace(chamadas_maximas=chamadas, ja_feitas=0, custo_maximo_usd=custo)


@pytest.fixture
def previa(demo, tmp_path, monkeypatch):
    vistos, atual = [], {}

    def estimar(argumentos):
        vistos.append(list(argumentos))
        return atual["f"](argumentos)
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, vistos=vistos, atual=atual)


def _ligar_estimativa(p, monkeypatch, estimar=None):
    """A função de estimativa do painel; cada linha pode trocar o que ela devolve."""
    p.atual["f"] = estimar or (lambda argumentos: _estimativa())


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _postar(cli, campos, csrf=True):
    """Envia os campos na ordem dada; um nome repetido vira vários valores do mesmo campo."""
    dados = {}
    for nome, valor in ([("csrf", _csrf(cli))] if csrf else []) + list(campos):
        dados.setdefault(nome, []).append(valor)
    return cli.post(URL, data=dados, follow_redirects=False)


def _pedidos(copia):
    conn = sqlite3.connect(copia)
    try:
        return conn.execute("SELECT pedido_id, usuario_id, estado, argumentos_json, estimativa_usd FROM pedidos_execucao_paga "
                            "ORDER BY pedido_id").fetchall()
    finally:
        conn.close()


def _texto(r):
    return html.unescape(re.sub(r"\s+", " ", r.text))


def _motivos(r):
    m = re.search(r'<ul class="aviso" id="motivos-da-previa">(.*?)</ul>', r.text, re.S)
    if not m:
        return None
    return [html.unescape(re.sub(r"\s+", " ", x)).strip() for x in re.findall(r"<li>(.*?)</li>", m.group(1), re.S)]


def _kpis(t):
    """Os cartões de número da prévia, na ordem: [(rótulo, valor)], com o texto sem marcação e sem espaços repetidos."""
    limpo = lambda x: html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x))).strip()
    return [(limpo(rot), limpo(val)) for val, rot in
            re.findall(r'<div class="kpi"><span class="kpi-valor">(.*?)</span><span class="kpi-rotulo">(.*?)</span></div>', t, re.S)]


def _codigo(r):
    """O bloco do código de confirmação, exatamente como o painel o mostra."""
    return (f'<p class="ep-rotulo">Código de confirmação</p>\n  <p id="codigo-de-confirmacao" class="ep-codigo"><strong>{CODIGO}</strong></p>'
            in r.text)


def _sem_confirmacao(r):
    """Uma página com motivos: nada gravado, sem código e sem formulário de confirmação."""
    assert T_NADA in _texto(r) and "/execucoes-pagas/confirmar" not in r.text and CODIGO not in r.text
    assert "codigo-de-confirmacao" not in r.text and r.headers["cache-control"] == "no-store"


def _pronto(p, monkeypatch, login="maria"):
    _conceder(p.contas, p.ids["maria"])
    _entrar(p.cli, login)
    _ligar_estimativa(p, monkeypatch)


# ---------------------------------------------------------------- regra, disponibilidade, segurança

def test_regra_da_rota():
    assert A.regra_explicita("POST", URL) == ("POST", URL, A.LOGADO)


@pytest.mark.parametrize("banco", ["real", "simulado"])
def test_fora_do_vies_nao_existe_nem_confere_o_formulario(demo, tmp_path, monkeypatch, banco):
    cli, contas, ids, _ = _montar(demo, tmp_path / banco, banco=banco)
    _entrar(cli, "chefe")
    lidos = []
    from starlette.requests import Request
    original = Request.form
    monkeypatch.setattr(Request, "form", lambda self, *a, **k: lidos.append(1) or original(self, *a, **k))
    r = cli.post(URL, data={"comando": "academico"}, follow_redirects=False)     # sem csrf: o 404 vem antes
    assert r.status_code == 404 and "Página não encontrada" in r.text and r.headers["cache-control"] == "no-store"
    assert lidos == []                                       # o formulário nem é lido


def test_sem_configuracao_nao_existe(demo, tmp_path):
    cli, *_ = _montar(demo, tmp_path, config=None)
    _entrar(cli, "chefe")
    r = cli.post(URL, data={"comando": "academico"}, follow_redirects=False)
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"


def test_sem_csrf_e_recusado_sem_gravar(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    assert _postar(previa.cli, [("comando", "academico")]).status_code == 200      # com o token, a prévia sai
    antes = _pedidos(previa.copia)
    previa.vistos.clear()
    r = _postar(previa.cli, [("comando", "academico")], csrf=False)
    assert r.status_code == 403 and "Formulário recusado" in r.text and r.headers["cache-control"] == "no-store"
    assert _pedidos(previa.copia) == antes and previa.vistos == []
    r = _postar(previa.cli, [("comando", "triagem"), ("paginas", "0")], csrf=False)   # o token vem antes do formulário
    assert r.status_code == 403 and "Formulário recusado" in r.text


def test_sem_ver_custos_a_previa_sai_sem_o_uso_da_pesquisa(previa, monkeypatch):
    """Quem não vê os custos do projeto vê a própria estimativa e o próprio uso, nunca o uso da pesquisa inteira."""
    _conceder(previa.contas, previa.ids["rui"])
    _ligar_estimativa(previa, monkeypatch)
    _entrar(previa.cli, "rui")
    antes = _pedidos(previa.copia)
    r = _postar(previa.cli, [("comando", "academico"), ("termos", "LA1")])
    t = _texto(r)
    assert r.status_code == 200
    assert _kpis(r.text) == [("Chamadas pagas no máximo", "4"), ("Custo máximo desta execução", "US$ 0,0400"),
                             ("Seu uso no mês", "US$ 0,0000 de US$ 4,0000")]
    assert "Uso da pesquisa no mês" not in t and "US$ 50,0000" not in t
    assert _codigo(r)
    novos = _pedidos(previa.copia)[len(antes):]
    assert [(n[1], n[2]) for n in novos] == [(previa.ids["rui"], "aguardando_codigo")]


def test_com_ver_custos_a_mesma_previa_mostra_o_uso_da_pesquisa(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    uso_pesquisa = _uso_da_pesquisa(previa.copia, previa.ids["maria"])
    r = _postar(previa.cli, [("comando", "academico"), ("termos", "LA1")])
    assert r.status_code == 200
    assert _kpis(r.text)[-1:] == [("Uso da pesquisa no mês", f"{EP.formatar_usd(uso_pesquisa)} de US$ 50,0000")]


# ---------------------------------------------------------------- caminho feliz

def _uso_da_pesquisa(copia, usuario_id):
    """O uso do mês que o repositório devolve (os dados de demonstração já têm gasto da pesquisa)."""
    from datetime import datetime, timezone
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    repo = RepositorioSQLite(copia)
    try:
        return repo.uso_mensal_execucao_paga(banco="vies", usuario_id=usuario_id,
                                             agora=datetime.now(timezone.utc).isoformat())["pesquisa_usd"]
    finally:
        repo.fechar()


def test_previa_academica_grava_o_pedido_e_mostra_o_codigo(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    uso_pesquisa = _uso_da_pesquisa(previa.copia, previa.ids["maria"])
    r = _postar(previa.cli, [("comando", "academico"), ("termos", "LA1"), ("termos", "LB1"), ("paginas", "2")])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    args = ["academico", "--banco", "vies", "--termos", "LA1", "LB1", "--paginas", "2"]
    assert previa.vistos == [args]
    t = _texto(r)
    for texto in (T_TITULO, "python main.py academico --banco vies --termos LA1 LB1 --paginas 2", T_INSTRUCAO, T_VOLTAR):
        assert texto in t, texto
    assert '<p class="ep-rotulo">Comando equivalente na linha de comando</p>' in r.text
    assert re.search(r'<div class="kpis ep-numeros">\s*<div class="kpi">', r.text)
    assert _kpis(r.text) == [("Chamadas pagas no máximo", "4"), ("Custo máximo desta execução", "US$ 0,0400"),
                             ("Seu uso no mês", "US$ 0,0000 de US$ 4,0000"),
                             ("Uso da pesquisa no mês", f"{EP.formatar_usd(uso_pesquisa)} de US$ 50,0000")]
    assert '<span class="kpi-valor">US$ 0,0000 <small>de US$ 4,0000</small></span>' in r.text
    assert '<section class="cartao ep-cartao-codigo">' in r.text and _codigo(r)
    assert f'<p class="ep-dica">{T_INSTRUCAO}</p>' in r.text
    assert "<title>Prévia da execução paga" in r.text
    assert re.search(r'<pre class="comando"><code id="comando-equivalente">python main.py academico --banco vies --termos LA1 LB1 '
                     r"--paginas 2</code></pre>", r.text)       # a classe do painel que quebra a linha no celular
    assert _motivos(r) is None and T_NADA not in t
    ordem = ["<h1>Prévia da execução paga</h1>", 'id="comando-equivalente"', "Chamadas pagas no máximo",
             "Custo máximo desta execução", "Seu uso no mês", "Uso da pesquisa no mês", 'id="codigo-de-confirmacao"',
             "Digite o código abaixo", 'action="/execucoes-pagas/confirmar"', 'href="/nova-execucao?aba=busca&amp;tipo=academico" class="botao secundario">Voltar']
    posicoes = [r.text.find(x) for x in ordem]
    assert -1 not in posicoes and posicoes == sorted(posicoes), list(zip(ordem, posicoes))
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(previa.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (previa.ids["maria"], "aguardando_codigo", args, 0.04)
    forms = re.findall(r'<form method="post" action="/execucoes-pagas/confirmar" class="ep-form-codigo">(.*?)</form>', r.text, re.S)
    assert len(forms) == 1
    f = forms[0]
    assert re.findall(r'<input type="hidden" name="csrf" value="([^"]+)">', f) == [_csrf(previa.cli)]
    assert re.findall(r'<input type="hidden" name="pedido" value="([^"]+)">', f) == [str(pid)]
    campos = re.findall(r"<(?:input|button)\b[^>]*>", f)
    assert campos == ['<input type="hidden" name="csrf" value="' + _csrf(previa.cli) + '">',
                      f'<input type="hidden" name="pedido" value="{pid}">',
                      '<input type="text" name="codigo" autocomplete="off" required>',
                      '<button type="submit" class="botao">']
    assert re.search(r"<label>Código digitado\s*<input", f)
    assert re.search(r'<button type="submit" class="botao">Confirmar e executar</button>', f)
    assert re.search(r'<p class="ep-acoes"><a href="/nova-execucao\?aba=busca&amp;tipo=academico" class="botao secundario">Voltar à nova execução paga</a></p>',
                     r.text)


def test_previa_de_literatura(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", "buscar-literatura"), ("conjunto", "A"), ("conjunto", "B"), ("limite", "")])
    assert r.status_code == 200
    assert previa.vistos == [["buscar-literatura", "--banco", "vies", "--conjunto", "A", "B"]]
    assert "python main.py buscar-literatura --banco vies --conjunto A B" in _texto(r)
    assert len(_pedidos(previa.copia)) == 1


def test_sem_termo_marcado_valem_todos(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    assert _postar(previa.cli, [("comando", "academico"), ("paginas", "")]).status_code == 200
    assert previa.vistos == [["academico", "--banco", "vies"]]


def test_espacos_em_volta_dos_ids_sao_tirados(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", " academico "), ("termos", " LA1"), ("termos", "LB1 ")])
    assert r.status_code == 200 and previa.vistos == [["academico", "--banco", "vies", "--termos", "LA1", "LB1"]]
    previa.vistos.clear()
    r = _postar(previa.cli, [("comando", "buscar-literatura\t"), ("conjunto", " B ")])
    assert r.status_code == 200 and previa.vistos == [["buscar-literatura", "--banco", "vies", "--conjunto", "B"]]


@pytest.mark.parametrize("bruto, numero", [(" 2 ", "2"), ("002", "2"), ("3", "3"), ("1", "1")])
def test_paginas_aceitas(previa, monkeypatch, bruto, numero):
    _pronto(previa, monkeypatch)
    assert _postar(previa.cli, [("comando", "academico"), ("paginas", bruto)]).status_code == 200
    assert previa.vistos == [["academico", "--banco", "vies", "--paginas", numero]]


@pytest.mark.parametrize("bruto, numero", [("1", "1"), (" 7 ", "7"), ("0009223372036854775807", "9223372036854775807")])
def test_limite_aceito(previa, monkeypatch, bruto, numero):
    _pronto(previa, monkeypatch)
    assert _postar(previa.cli, [("comando", "buscar-literatura"), ("conjunto", "A"), ("limite", bruto)]).status_code == 200
    assert previa.vistos == [["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", numero]]


# ---------------------------------------------------------------- formulário inválido: 400, nada gravado, sem estimativa

def _recusado(previa, r, motivos):
    assert r.status_code == 400 and r.headers["cache-control"] == "no-store"
    assert _motivos(r) == motivos
    t = _texto(r)
    assert T_NADA in t and T_VOLTAR in t and "/execucoes-pagas/confirmar" not in r.text
    assert "comando-equivalente" not in r.text
    assert _pedidos(previa.copia) == [] and previa.vistos == []
    _sem_confirmacao(r)


@pytest.mark.parametrize("campos, motivos", [
    ([("comando", "academico"), ("paginas", "0")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "4")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "abc")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "-1")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "1e2")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "２")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "9" * 25)], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", "1"), ("paginas", "2")], [M_PAGINAS]),
    ([("comando", "academico"), ("paginas", " ")], None),
    ([("comando", "buscar-literatura"), ("conjunto", "A"), ("limite", "0")], [M_LIMITE]),
    ([("comando", "buscar-literatura"), ("conjunto", "A"), ("limite", "9223372036854775808")], [M_LIMITE]),
    ([("comando", "buscar-literatura"), ("conjunto", "A"), ("limite", "x")], [M_LIMITE]),
    ([("comando", "academico"), ("termos", "ZZ9")], ["--termos: 'ZZ9' não é termo do banco vies"]),
    ([("comando", "academico"), ("termos", "LA1"), ("termos", "LA1")], ["--termos: 'LA1' repetido"]),
    ([("comando", "academico"), ("termos", "LA1"), ("termos", " LA1 ")], ["--termos: 'LA1' repetido"]),
    ([("comando", "academico"), ("termos", " ")], ["--termos: '' não é termo do banco vies"]),
    ([("comando", "academico"), ("termos", "ZZ9"), ("paginas", "9")],
     ["--termos: 'ZZ9' não é termo do banco vies", M_PAGINAS]),
    ([("comando", "buscar-literatura")], ["--conjunto é obrigatório"]),
    ([("comando", "buscar-literatura"), ("conjunto", "Z")], ["--conjunto: 'Z' não é um conjunto; use um de: A, B"]),
    ([("comando", "buscar-literatura"), ("conjunto", "A"), ("conjunto", "A")], ["--conjunto: 'A' repetido"]),
], ids=lambda v: repr(v)[:60])
def test_formulario_invalido(previa, monkeypatch, campos, motivos):
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, campos)
    if motivos is None:                                       # só espaços: vale o vazio
        assert r.status_code == 200 and previa.vistos == [["academico", "--banco", "vies"]]
        return
    _recusado(previa, r, motivos)


@pytest.mark.parametrize("campos", [[], [("comando", "")], [("comando", "triagem")], [("comando", "Academico")],
                                    [("comando", "academico"), ("comando", "academico")]], ids=repr)
def test_comando_do_formulario_invalido(previa, monkeypatch, campos):
    _pronto(previa, monkeypatch)
    _recusado(previa, _postar(previa.cli, campos), [T_FORMULARIO_INVALIDO])


def test_comando_invalido_nao_confere_o_resto(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", "triagem"), ("termos", "ZZ9"), ("paginas", "0"), ("conjunto", "Z")])
    _recusado(previa, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campos", [
    [("comando", "a" * 101)],
    [("comando", "academico"), ("termos", "L" * 101)],
    [("comando", "academico"), ("paginas", "0" * 100 + "1")],
    [("comando", "buscar-literatura"), ("conjunto", "A"), ("limite", " " * 101)],
    [("comando", "buscar-literatura"), ("conjunto", "A" + " " * 100)],
], ids=["comando", "termo", "paginas", "limite", "conjunto"])
def test_valor_com_mais_de_100_caracteres(previa, monkeypatch, campos):
    _pronto(previa, monkeypatch)
    _recusado(previa, _postar(previa.cli, campos), [T_FORMULARIO_INVALIDO])


def test_100_caracteres_ainda_valem(previa, monkeypatch):
    """O limite é do texto bruto; os 19 algarismos da conferência numérica contam depois de tirar os zeros à esquerda."""
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", "academico"), ("paginas", "0" * 99 + "1"), ("termos", " " * 48 + "LA1" + " " * 49)])
    assert r.status_code == 200 and previa.vistos == [["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"]]
    previa.vistos.clear()
    r = _postar(previa.cli, [("comando", "buscar-literatura"), ("conjunto", "A"), ("limite", "0" * 99 + "1")])
    assert r.status_code == 200 and previa.vistos == [["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"]]


@pytest.mark.parametrize("campos, arquivo", [
    ([("comando", "academico"), ("conjunto", "A" * 101)], None),
    ([("comando", "buscar-literatura"), ("conjunto", "A"), ("termos", "L" * 101)], None),
    ([("comando", "academico")], "conjunto"),
    ([("comando", "buscar-literatura"), ("conjunto", "A")], "paginas"),
], ids=["conjunto-longo-na-academica", "termo-longo-na-literatura", "arquivo-conjunto-na-academica",
        "arquivo-paginas-na-literatura"])
def test_tipo_e_tamanho_valem_tambem_para_os_campos_do_outro_comando(previa, monkeypatch, campos, arquivo):
    _pronto(previa, monkeypatch)
    dados = {"csrf": [_csrf(previa.cli)]}
    for nome, valor in campos:
        dados.setdefault(nome, []).append(valor)
    extra = {"files": {arquivo: ("x.txt", b"1", "text/plain")}} if arquivo else {}
    r = previa.cli.post(URL, data=dados, follow_redirects=False, **extra)
    _recusado(previa, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campo", ["comando", "termos", "paginas", "conjunto", "limite"])
def test_arquivo_no_lugar_de_texto(previa, monkeypatch, campo):
    _pronto(previa, monkeypatch)
    comando = "academico" if campo in ("comando", "termos", "paginas") else "buscar-literatura"
    dados = {"csrf": _csrf(previa.cli)}
    if campo != "comando":
        dados["comando"] = comando
    if campo == "limite":
        dados["conjunto"] = "A"
    r = previa.cli.post(URL, data=dados, files={campo: ("x.txt", b"academico", "text/plain")}, follow_redirects=False)
    _recusado(previa, r, [T_FORMULARIO_INVALIDO])


def test_campos_de_outro_comando_sao_ignorados(previa, monkeypatch):
    """Só os campos do comando escolhido entram; os do outro formulário e os desconhecidos ficam de fora."""
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", "academico"), ("conjunto", "A"), ("limite", "2"), ("banco", "real"),
                             ("retomar", "x"), ("outro", "1")])
    assert r.status_code == 200 and previa.vistos == [["academico", "--banco", "vies"]]


# ---------------------------------------------------------------- concessão e chave geral: 403, nada gravado

def test_sem_concessao(previa, monkeypatch):
    _entrar(previa.cli, "maria")
    _ligar_estimativa(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", "academico")])
    assert r.status_code == 403 and _motivos(r) == [EP.M_AUSENTE]
    _sem_confirmacao(r)
    assert "python main.py academico --banco vies" in _texto(r)    # o comando já conferido aparece
    assert _pedidos(previa.copia) == [] and previa.vistos == []


def test_chave_desligada_nem_le_a_concessao(demo, tmp_path, monkeypatch):
    cli, contas, ids, copia = _montar(demo, tmp_path, config=ConfigExecucaoPaga(False, 5.0, 50.0, 10.0))
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    lidas = []
    original = type(contas).concessao_execucao_paga
    monkeypatch.setattr(type(contas), "concessao_execucao_paga", lambda self, *a, **k: lidas.append(a) or original(self, *a, **k))
    r = cli.post(URL, data={"csrf": _csrf(cli), "comando": "academico"}, follow_redirects=False)
    assert r.status_code == 403 and _motivos(r) == [EP.M_DESLIGADO] and lidas == [] and _pedidos(copia) == []
    _sem_confirmacao(r)


def test_formulario_invalido_e_sem_concessao_mostra_o_formulario(previa, monkeypatch):
    """O formulário é conferido antes da concessão: um erro de formulário sai como 400 mesmo sem permissão."""
    _entrar(previa.cli, "maria")
    _ligar_estimativa(previa, monkeypatch)
    lidas = []
    original = type(previa.contas).concessao_execucao_paga
    monkeypatch.setattr(type(previa.contas), "concessao_execucao_paga",
                        lambda self, *a, **k: lidas.append(a) or original(self, *a, **k))
    _recusado(previa, _postar(previa.cli, [("comando", "academico"), ("paginas", "0")]), [M_PAGINAS])
    _recusado(previa, _postar(previa.cli, [("comando", "triagem")]), [T_FORMULARIO_INVALIDO])
    assert lidas == []


def test_banco_de_contas_ocupado(previa, monkeypatch):
    _pronto(previa, monkeypatch)

    def ocupado(*a, **k):
        raise A.ContasOcupadas()
    monkeypatch.setattr(type(previa.contas), "concessao_execucao_paga", ocupado)
    r = _postar(previa.cli, [("comando", "academico")])
    assert r.status_code == 503 and r.headers["cache-control"] == "no-store"
    assert _pedidos(previa.copia) == [] and previa.vistos == []


# ---------------------------------------------------------------- regras do pedido: 200 com os motivos, nada gravado

def test_acima_do_teto_por_execucao(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    _ligar_estimativa(previa, monkeypatch, lambda argumentos: _estimativa(custo=6.0))
    r = _postar(previa.cli, [("comando", "academico")])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    esperado = list(EP.avaliar_pedido(chave_geral=True, banco="vies", estado="vigente_sem_validade", estimativa_usd=6.0,
                                      teto_execucao_usd=5.0, limite_mensal_usuario_usd=4.0, teto_mensal_global_usd=50.0,
                                      usado_mes_usuario_usd=0.0,
                                      usado_mes_global_usd=_uso_da_pesquisa(previa.copia, previa.ids["maria"]),
                                      execucao_em_andamento=False).motivos)
    assert len(esperado) == 2 and _motivos(r) == esperado
    t = _texto(r)
    assert T_NADA in t and ("Custo máximo desta execução", "US$ 6,0000") in _kpis(r.text) and "python main.py academico --banco vies" in t
    assert "/execucoes-pagas/confirmar" not in r.text and CODIGO not in r.text and _pedidos(previa.copia) == []


def test_estimativa_recusada(previa, monkeypatch):
    _pronto(previa, monkeypatch)

    def recusa(argumentos):
        raise ValueError("<b>sem preço</b>")
    _ligar_estimativa(previa, monkeypatch, recusa)
    r = _postar(previa.cli, [("comando", "academico")])
    assert r.status_code == 200 and _motivos(r) == ["<b>sem preço</b>"] and "<b>sem preço</b>" not in r.text
    _sem_confirmacao(r)
    t = _texto(r)
    assert "Chamadas pagas no máximo" not in t and "Custo máximo desta execução" not in t
    assert "Seu uso no mês" not in t and _pedidos(previa.copia) == []


def test_sem_preco_a_estimativa_nao_tem_custo(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    _ligar_estimativa(previa, monkeypatch, lambda argumentos: _estimativa(custo=None))
    r = _postar(previa.cli, [("comando", "academico")])
    t = _texto(r)
    assert r.status_code == 200 and _motivos(r) == [EP.M_SEM_ESTIMATIVA]
    _sem_confirmacao(r)
    assert _pedidos(previa.copia) == []
    assert _kpis(r.text)[:1] == [("Chamadas pagas no máximo", "4")] and "Custo máximo desta execução" not in t


# ---------------------------------------------------------------- âncoras

def test_usa_o_comando_equivalente_e_a_previa_do_servico(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    chamadas = []
    original_cmd = PC.comando_equivalente
    monkeypatch.setattr(PC, "comando_equivalente", lambda cmd, valores, opcoes: chamadas.append(("cmd", cmd, dict(valores)))
                        or original_cmd(cmd, valores, opcoes))
    original_previa = SV.preparar_previa
    monkeypatch.setattr(SV, "preparar_previa", lambda repo, **k: chamadas.append(("previa", k["argumentos"], k["login"],
                                                                                   k["limite_concessao_usd"]))
                        or original_previa(repo, **k))
    assert _postar(previa.cli, [("comando", "academico"), ("paginas", "2")]).status_code == 200
    assert chamadas == [("cmd", "academico", {"banco": "vies", "paginas": 2}),
                        ("previa", ["academico", "--banco", "vies", "--paginas", "2"], "maria", 4.0)]


def test_a_situacao_da_concessao_e_a_mesma_da_pagina(previa, monkeypatch):
    """GET e POST leem a concessão pelo mesmo helper do módulo."""
    _pronto(previa, monkeypatch)
    chamadas = []
    monkeypatch.setattr(ROTA, "situacao_da_concessao", lambda c, usuario_id, agora: chamadas.append(usuario_id)
                        or (None, None, "motivo trocado"))
    g = previa.cli.get(URL)
    p = _postar(previa.cli, [("comando", "academico")])
    assert "motivo trocado" in _texto(g) and _motivos(p) == ["motivo trocado"] and p.status_code == 403
    assert chamadas == [previa.ids["maria"], previa.ids["maria"]] and previa.vistos == []


def test_situacao_da_concessao(previa, monkeypatch):
    _conceder(previa.contas, previa.ids["maria"], limite=7.0)
    c = SimpleNamespace(contexto=SimpleNamespace(execucao_paga=ConfigExecucaoPaga(True, 5.0, 50.0, 10.0)), contas=previa.contas)
    from datetime import datetime, timezone
    agora = datetime.now(timezone.utc)
    concessao, estado, motivo = ROTA.situacao_da_concessao(c, previa.ids["maria"], agora)
    assert (concessao["limite_mensal_usd"], estado, motivo) == (7.0, "vigente_sem_validade", None)
    assert ROTA.situacao_da_concessao(c, previa.ids["rui"], agora) == (None, "ausente", EP.M_AUSENTE)
    desligada = SimpleNamespace(contexto=SimpleNamespace(execucao_paga=ConfigExecucaoPaga(False, 5.0, 50.0, 10.0)),
                                contas=None)                  # a concessão nem é lida
    assert ROTA.situacao_da_concessao(desligada, previa.ids["maria"], agora) == (None, None, EP.M_DESLIGADO)


def test_codigo_e_sal_vem_do_modulo_secrets(monkeypatch):
    import secrets
    monkeypatch.setattr(secrets, "choice", lambda seq: seq[-1])
    monkeypatch.setattr(secrets, "token_hex", lambda n: f"hex{n}")
    assert ROTA.gerar_codigo() == EP.ALFABETO_CODIGO[-1] * EP.TAMANHO_CODIGO and ROTA.gerar_sal() == "hex16"


def test_codigo_e_sal_gerados():
    codigos = {ROTA.gerar_codigo() for _ in range(50)}
    assert len(codigos) > 45
    for k in codigos:
        assert len(k) == EP.TAMANHO_CODIGO and set(k) <= set(EP.ALFABETO_CODIGO) and EP.normalizar_codigo(k) == k
    assert re.fullmatch(r"[0-9a-f]{32}", ROTA.gerar_sal())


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


def test_o_repositorio_e_fechado(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    contagem = _contar_repositorios(monkeypatch)
    assert _postar(previa.cli, [("comando", "academico")]).status_code == 200
    assert contagem["abertos"] >= 1 and contagem["fechados"] == contagem["abertos"]


def test_o_repositorio_e_fechado_quando_a_previa_falha(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    csrf = _csrf(previa.cli)
    contagem = _contar_repositorios(monkeypatch)

    def falha(repo, **k):
        raise RuntimeError("falha da prévia")
    monkeypatch.setattr(SV, "preparar_previa", falha)
    with pytest.raises(RuntimeError, match="falha da prévia"):
        previa.cli.post(URL, data={"csrf": csrf, "comando": "academico"}, follow_redirects=False)
    assert contagem["abertos"] >= 1 and contagem["fechados"] == contagem["abertos"]


# ---------------------------------------------------------------- legenda dos códigos

LEG_TERMOS = {"LA1": "consulta um", "LA2": "consulta dois", "LB1": "consulta tres"}
LEG_CONJ = {"LA1": "A", "LA2": "A", "LB1": "B"}


@pytest.mark.parametrize("argumentos, esperado", [
    (["academico", "--banco", "vies"], []),                                                     # todos os termos: nada a explicar
    (["academico", "--banco", "vies", "--termos", "LB1", "LA1", "--paginas", "2"], [("LB1", "consulta tres"), ("LA1", "consulta um")]),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "B", "A"],
     [("LB1", "consulta tres"), ("LA1", "consulta um"), ("LA2", "consulta dois")]),            # na ordem dos conjuntos pedidos
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "A"], [("LA1", "consulta um"), ("LA2", "consulta dois")]),
    (["academico", "--termos", "LA1", "LA1"], [("LA1", "consulta um")]),                        # sem repetir
    (["academico", "--termos", "XX9"], [("XX9", "")]),                                          # id fora da configuração: texto vazio
    (["buscar-literatura", "--conjunto", "Z"], []),                                             # conjunto sem consultas
    (["buscar-literatura", "--banco", "A", "--limite", "LA1"], []),                             # valores de outras opções não entram
    ([], []),
])
def test_legenda_da_execucao(argumentos, esperado):
    assert ROTA.legenda_da_execucao(argumentos, LEG_TERMOS, LEG_CONJ) == esperado


def test_previa_mostra_a_legenda_das_consultas(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    r = _postar(previa.cli, [("comando", "buscar-literatura"), ("conjunto", "A")])
    assert r.status_code == 200
    assert ('<p class="ep-rotulo">Consultas desta execução</p>\n<dl class="ep-legenda-previa">\n  '
            '<div><dt class="ep-termo">LA1</dt><dd>consulta um</dd></div>'
            '<div><dt class="ep-termo">LA2</dt><dd>consulta dois</dd></div>\n</dl>') in r.text
    ordem = ['id="comando-equivalente"', "Consultas desta execução", 'class="kpis ep-numeros"']
    posicoes = [r.text.find(x) for x in ordem]
    assert -1 not in posicoes and posicoes == sorted(posicoes)


def test_previa_sem_codigos_nao_tem_legenda(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    assert "ep-legenda-previa" in _postar(previa.cli, [("comando", "academico"), ("termos", "LA1")]).text
    r = _postar(previa.cli, [("comando", "academico")])
    assert r.status_code == 200 and "ep-legenda-previa" not in r.text and "Consultas desta execução" not in r.text


def test_legenda_usa_a_funcao_do_modulo(previa, monkeypatch):
    _pronto(previa, monkeypatch)
    monkeypatch.setattr(ROTA, "legenda_da_execucao", lambda argumentos, termos, conj: [("QQ1", "texto trocado")])
    r = _postar(previa.cli, [("comando", "academico")])
    assert '<dt class="ep-termo">QQ1</dt><dd>texto trocado</dd>' in r.text
