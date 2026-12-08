"""Página "Nova execução" (só no painel do banco `vies`, aberta a qualquer pessoa com sessão; quem executa é a concessão individual): o formulário da busca acadêmica e o da busca de
literatura na web, com os termos e conjuntos da configuração; quando a chave geral está desligada ou a pessoa não tem
concessão válida, a página mostra o motivo e o formulário fica visível e desativado. Nada aqui grava ou executa."""
import html
import re
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao.execucao_paga_painel import ConfigExecucaoPaga
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A
from dominio import execucao_paga as EP
from dominio.parametros_coleta import OpcoesBuscaGeral
from painel.app import Contexto, criar_app
from test_painel import demo  # noqa: F401

SENHA = "senha-de-teste-123"
DADOS_REAIS = (Path(__file__).resolve().parents[1] / "data").resolve()
URL = "/nova-execucao"
URL_LIT = URL + "?aba=busca&tipo=buscar-literatura"                 # a aba Busca com a busca de literatura escolhida
TERMOS = {"LA1": "consulta um", "LA2": "consulta dois", "LB1": "consulta tres"}
CONJ = {"LA1": "A", "LA2": "A", "LB1": "B"}
CFG = ConfigExecucaoPaga(True, 5.0, 50.0, 10.0)
OPCOES = OpcoesBuscaGeral(bancos=("vies",), termos_por_banco={"vies": tuple(TERMOS)}, conjuntos=("A", "B"),
                          max_paginas=3, idiomas=())

T_TITULO = "Nova execução"
T_INTRO = ("Monte a busca, confira o comando equivalente da linha de comando e o custo máximo antes de qualquer gasto; "
           "nada é executado sem o código de confirmação.")
T_ACAD = "Busca acadêmica (Google Scholar)"
T_LIT = "Busca de literatura na web"
T_LEG_TERMOS = "Termos (sem nenhum marcado, valem todos os termos do banco)"
T_PAGINAS = "Páginas por termo"
T_PAGINAS_AJUDA = "De 1 a 3. Vazio vale 3."
T_LEG_CONJ = "Conjuntos de consultas"
T_LIMITE = "Máximo de consultas"
T_LIMITE_AJUDA = "Vazio vale todas."
T_BOTAO_ACAD = "Ver a prévia da busca acadêmica"
T_BOTAO_LIT = "Ver a prévia da busca de literatura"
TETOS = [("Teto por execução", "US$ 5,0000"), ("Teto mensal da pesquisa", "US$ 50,0000")]
R_LIMITE = "Seu limite mensal"
B_ATIVO = '<button type="submit" class="botao">'
B_DESATIVADO = '<button type="submit" class="botao" disabled>'
T_NAO_CONF = "não configurado"


@pytest.fixture(autouse=True)
def _nunca_abre_o_data_real(monkeypatch):
    original = sqlite3.connect

    def conectar(caminho, *a, **k):
        alvo = Path(str(caminho)).resolve() if str(caminho) != ":memory:" else None
        if alvo is not None and (alvo == DADOS_REAIS or DADOS_REAIS in alvo.parents):
            raise AssertionError(f"teste tentou abrir {alvo}")
        return original(caminho, *a, **k)
    monkeypatch.setattr(sqlite3, "connect", conectar)


def _montar(demo, tmp_path, banco="vies", config=CFG, autenticacao=True, termos=TERMOS, opcoes=OPCOES, estimar=None, executor=None,
            triagem=None, estadual=None):
    db, raw = demo
    tmp_path.mkdir(parents=True, exist_ok=True)
    copia = tmp_path / "demo.db"
    shutil.copy(db, copia)
    ctx = Contexto(banco=banco, nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "b",
                   ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
                   status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver",), autenticacao=autenticacao,
                   teto_mensal_por_pessoa_usd=10.0, termos=dict(termos), conjunto_da_consulta=dict(CONJ),
                   execucao_paga=config, opcoes_busca_geral=opcoes, estimar_pedido=estimar or (lambda argumentos: None),
                   opcoes_triagem=triagem, opcoes_estadual=estadual)
    contas = ContasSQLite(tmp_path / "contas.db") if autenticacao else None
    app = criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(raw), ctx,
                    **({"contas": contas} if contas else {}), executor=executor or object())
    cli = TestClient(app)
    ids = {}
    if contas:
        agora = datetime.now(timezone.utc).isoformat()
        contas.definir_admin("chefe", "Chefe", A.hash_senha(SENHA), agora)
        gid = contas.criar_grupo("Só painel", agora)
        contas.definir_permissoes(gid, {"ver_painel"})
        executa = contas.criar_grupo("Executa", agora)
        contas.definir_permissoes(executa, {"ver_painel", "ver_custos"})
        ids["maria"] = contas.criar_usuario("maria", "Maria", executa, A.hash_senha(SENHA), agora)
        ids["rui"] = contas.criar_usuario("rui", "Rui", gid, A.hash_senha(SENHA), agora)   # sem ver_custos
        vazio = contas.criar_grupo("Sem permissões", agora)
        contas.definir_permissoes(vazio, set())
        ids["zeca"] = contas.criar_usuario("zeca", "Zeca", vazio, A.hash_senha(SENHA), agora)   # nenhuma permissão
    return cli, contas, ids, copia


@pytest.fixture
def painel(demo, tmp_path):
    return _montar(demo, tmp_path)


def _entrar(cli, login):
    cli.cookies.clear()
    m = re.search(r'name="csrf" value="([^"]+)"', cli.get("/entrar").text)
    cli.post("/entrar", data={"login": login, "senha": SENHA, "proximo": "/", "csrf": m.group(1) if m else ""},
             follow_redirects=False)


def _conceder(contas, uid, limite=4.0, valida_ate=None):
    contas.conceder_execucao_paga(uid, banco="vies", motivo="m", limite_mensal_usd=limite, valida_ate=valida_ate,
                                  admin_login="chefe", agora=datetime.now(timezone.utc).isoformat())


def _texto(r):
    return html.unescape(re.sub(r"\s+", " ", r.text))


def _kpis(t):
    """Os cartões de número da página, na ordem: [(rótulo, valor)], com o texto sem marcação e sem espaços repetidos."""
    limpo = lambda x: html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x))).strip()
    return [(limpo(rot), limpo(val)) for val, rot in
            re.findall(r'<div class="kpi"><span class="kpi-valor">(.*?)</span><span class="kpi-rotulo">(.*?)</span></div>', t, re.S)]


def _forms(t):
    return re.findall(r'<form method="post" action="/nova-execucao">(.*?)</form>', t, re.S)


# ---------------------------------------------------------------- domínio: motivo da concessão

class _TextoSemHash(str):
    __hash__ = None


@pytest.mark.parametrize("estado, esperado", [
    ("vigente", None), ("vigente_sem_validade", None), ("ausente", EP.M_AUSENTE), ("revogada", EP.M_REVOGADA),
    ("vencida", EP.M_VENCIDA), ("usuario_inativo", EP.M_INATIVO), ("outro", EP.M_AUSENTE), (None, EP.M_AUSENTE),
    (5, EP.M_AUSENTE), (["vigente"], EP.M_AUSENTE), (_TextoSemHash("vigente"), EP.M_AUSENTE),
    (_TextoSemHash("revogada"), EP.M_AUSENTE),
])
def test_motivo_da_concessao(estado, esperado):
    assert EP.motivo_da_concessao(estado) == esperado


def test_avaliar_pedido_usa_o_motivo_unico(monkeypatch):
    monkeypatch.setattr(EP, "motivo_da_concessao", lambda estado: "motivo único")
    av = EP.avaliar_pedido(chave_geral=True, banco="vies", estado="revogada", estimativa_usd=0.1, teto_execucao_usd=1.0,
                           limite_mensal_usuario_usd=1.0, teto_mensal_global_usd=1.0, usado_mes_usuario_usd=0.0,
                           usado_mes_global_usd=0.0, execucao_em_andamento=False)
    assert av.motivos == ("motivo único",)


# ---------------------------------------------------------------- permissões e disponibilidade

def test_regras_das_rotas():
    assert A.regra_explicita("GET", URL) == ("GET", URL, A.LOGADO)


def test_sem_ver_custos_com_concessao_ve_a_pagina_e_os_formularios_ativos(painel):
    cli, contas, ids, _ = painel
    _conceder(contas, ids["rui"])
    _entrar(cli, "rui")
    r = cli.get(URL, follow_redirects=False)
    t = _texto(r)
    assert r.status_code == 200 and f"<h1>{T_TITULO}</h1>" in r.text and r.headers["cache-control"] == "no-store"
    assert _kpis(r.text) == TETOS + [(R_LIMITE, "US$ 4,0000")] and 'id="execucao-bloqueada"' not in r.text
    assert f'<div class="ep-acoes">{B_ATIVO}{T_BOTAO_ACAD}</button></div>' in r.text
    assert f'<div class="ep-acoes">{B_ATIVO}{T_BOTAO_LIT}</button></div>' in cli.get(URL_LIT).text


def test_sem_nenhuma_permissao_e_sem_concessao_ve_o_motivo(painel):
    cli, *_ = painel
    _entrar(cli, "zeca")
    r = cli.get(URL, follow_redirects=False)
    assert r.status_code == 200 and f"<h1>{T_TITULO}</h1>" in r.text
    assert re.search(rf'<p class="aviso" id="execucao-bloqueada">{re.escape(html.escape(EP.M_AUSENTE))}</p>', r.text)
    assert f'<div class="ep-acoes">{B_DESATIVADO}{T_BOTAO_ACAD}</button></div>' in r.text


def test_sem_sessao_vai_para_a_entrada(painel):
    cli, *_ = painel
    _entrar(cli, "maria")
    assert cli.get(URL).status_code == 200                  # a página existe para quem entrou
    cli.cookies.clear()
    r = cli.get(URL, follow_redirects=False)
    assert r.status_code in (302, 303) and "/entrar" in r.headers["location"]


def _existe_no_vies(demo, tmp_path):
    cli, *_ = _montar(demo, tmp_path / "vies")
    _entrar(cli, "chefe")
    assert cli.get(URL).status_code == 200                  # a mesma conta vê a página no painel do vies


@pytest.mark.parametrize("banco", ["real", "simulado", "demo"])
def test_so_existe_no_painel_do_vies(demo, tmp_path, banco):
    _existe_no_vies(demo, tmp_path)
    cli, contas, ids, _ = _montar(demo, tmp_path / banco, banco=banco)
    _entrar(cli, "chefe")
    r = cli.get(URL)
    assert r.status_code == 404 and "Página não encontrada" in r.text
    assert r.headers["cache-control"] == "no-store"


def test_sem_configuracao_das_execucoes_pagas_nao_existe(demo, tmp_path):
    _existe_no_vies(demo, tmp_path)
    cli, contas, ids, _ = _montar(demo, tmp_path / "sem", config=None)
    _entrar(cli, "chefe")
    r = cli.get(URL)
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"


def test_sem_autenticacao_nao_existe(demo, tmp_path):
    _existe_no_vies(demo, tmp_path)
    cli, *_ = _montar(demo, tmp_path / "aberto", autenticacao=False)
    assert cli.get(URL).status_code == 404


def test_sem_cache(painel):
    cli, contas, ids, _ = painel
    _entrar(cli, "maria")
    assert cli.get(URL).headers["cache-control"] == "no-store"


# ---------------------------------------------------------------- conteúdo

def test_formularios_com_termos_e_conjuntos(painel):
    cli, contas, ids, _ = painel
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r, r_lit = cli.get(URL), cli.get(URL_LIT)
    assert r.status_code == 200 and r_lit.status_code == 200
    todas = r.text + r_lit.text                              # um tipo de busca por página
    t = _texto(r) + _texto(r_lit)
    for texto in (T_TITULO, T_INTRO, T_ACAD, T_LIT, T_LEG_TERMOS, T_PAGINAS, T_PAGINAS_AJUDA, T_LEG_CONJ, T_LIMITE,
                  T_LIMITE_AJUDA, T_BOTAO_ACAD, T_BOTAO_LIT):
        assert texto in t, texto
    assert "<title>Nova execução" in r.text
    assert f'<p class="sub">{html.escape(T_INTRO)}</p>' in r.text
    assert re.search(r'<div class="kpis ep-tetos">\s*<div class="kpi">', r.text)
    assert _kpis(r.text) == TETOS + [(R_LIMITE, "US$ 4,0000")]
    assert todas.count('<section class="cartao ep-cartao">') == 2
    assert todas.count('<fieldset class="ep-opcoes">') == 1 and todas.count('<fieldset class="ep-opcoes" data-escolha>') == 1
    assert todas.count('<div class="ep-entrada">') == 2 and "ep-campo-curto" not in todas
    ordem = ["<h1>Nova execução</h1>", '<p class="sub">', 'class="kpis ep-tetos"', T_ACAD, T_LIT]
    assert [todas.find(x) for x in ordem] == sorted(todas.find(x) for x in ordem) and -1 not in [todas.find(x) for x in ordem]
    forms = _forms(todas)
    assert len(forms) == 2
    acad, lit = forms
    assert re.search(r'<input type="hidden" name="comando" value="academico">', acad)
    assert re.search(r'<input type="hidden" name="comando" value="buscar-literatura">', lit)
    csrf_da_sessao = re.findall(r'name="csrf" value="([^"]+)"', cli.get("/conta").text)
    assert len(set(csrf_da_sessao)) == 1                   # o token da sessão, o mesmo dos outros formulários
    for f in forms:
        assert re.findall(r'<input type="hidden" name="csrf" value="([^"]+)">', f) == csrf_da_sessao[:1]
        assert "disabled" not in f
        assert "checked" not in f                            # nada vem marcado
        assert re.findall(r"<button\b[^>]*>", f) == [B_ATIVO]   # o botão do painel
        assert re.search(r'<div class="ep-acoes"><button\b[^>]*>[^<]*</button></div>', f)
    assert re.findall(r'<input type="checkbox" name="termos" value="([^"]+)"', acad) == ["LA1", "LA2", "LB1"]
    for i, texto in TERMOS.items():
        assert (f'<label class="ep-opcao"><input type="checkbox" name="termos" value="{i}"><span class="ep-termo">{i}</span>'
                f'<span>{texto}</span></label>') in todas, i
    paginas = re.findall(r'<input type="number" name="paginas" min="1" max="3"[^>]*>', acad)
    assert len(paginas) == 1 and "value" not in paginas[0]   # começa vazio
    assert re.findall(r'<input type="checkbox" name="conjunto" value="([^"]+)"', lit) == ["A", "B"]
    assert ('<label class="ep-opcao"><input type="checkbox" name="conjunto" value="A"><span class="ep-opcao-corpo">'
            '<span>Conjunto A (2 consultas)</span><span class="ep-legenda">'
            '<span class="ep-legenda-item"><span class="ep-termo">LA1</span> consulta um</span>'
            '<span class="ep-legenda-item"><span class="ep-termo">LA2</span> consulta dois</span></span></span></label>') in todas
    assert ('<label class="ep-opcao"><input type="checkbox" name="conjunto" value="B"><span class="ep-opcao-corpo">'
            '<span>Conjunto B (1 consulta)</span><span class="ep-legenda">'
            '<span class="ep-legenda-item"><span class="ep-termo">LB1</span> consulta tres</span></span></span></label>') in todas
    limite = re.findall(r'<input type="number" name="limite" min="1"[^>]*>', lit)
    assert len(limite) == 1 and "value" not in limite[0]     # começa vazio
    assert "execucao-bloqueada" not in todas


def test_textos_dos_termos_sao_escapados(demo, tmp_path):
    hostil_id, hostil_texto = 'L<1>"', '<b id="x">um</b> & "dois"'
    opcoes = OpcoesBuscaGeral(bancos=("vies",), termos_por_banco={"vies": (hostil_id,)}, conjuntos=("A", "B"),
                              max_paginas=3, idiomas=())
    cli, contas, ids, _ = _montar(demo, tmp_path, termos={hostil_id: hostil_texto}, opcoes=opcoes)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r = cli.get(URL)
    assert r.status_code == 200
    assert '<b id="x">' not in r.text and 'L<1>"' not in r.text
    acad = _forms(r.text)[0]
    assert [html.unescape(v) for v in re.findall(r'<input type="checkbox" name="termos" value="([^"]+)"', acad)] == [hostil_id]
    from markupsafe import escape
    assert f'<span class="ep-termo">{escape(hostil_id)}</span><span>{escape(hostil_texto)}</span>' in r.text


def test_o_limite_mostrado_e_o_efetivo(painel):
    cli, contas, ids, _ = painel
    _conceder(contas, ids["maria"], limite=12.0)            # acima do teto por pessoa (10): vale o teto
    _entrar(cli, "maria")
    assert _kpis(cli.get(URL).text)[-1:] == [(R_LIMITE, "US$ 10,0000")]


@pytest.mark.parametrize("teto", [None, True, -1.0, float("nan"), float("inf"), "5"], ids=repr)
def test_teto_nao_configurado(demo, tmp_path, teto):
    cli, contas, ids, _ = _montar(demo, tmp_path, config=ConfigExecucaoPaga(True, teto, teto, 10.0))
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    assert _kpis(cli.get(URL).text)[:2] == [("Teto por execução", T_NAO_CONF), ("Teto mensal da pesquisa", T_NAO_CONF)]


@pytest.mark.parametrize("teto", [None, True, -1.0, float("nan"), float("inf"), "5"], ids=repr)
def test_cada_teto_e_conferido_sozinho(demo, tmp_path, teto):
    cli, contas, ids, _ = _montar(demo, tmp_path / "a", config=ConfigExecucaoPaga(True, teto, 50.0, 10.0))
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    assert _kpis(cli.get(URL).text)[:2] == [("Teto por execução", T_NAO_CONF), ("Teto mensal da pesquisa", "US$ 50,0000")]
    cli, contas, ids, _ = _montar(demo, tmp_path / "b", config=ConfigExecucaoPaga(True, 5.0, teto, 10.0))
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    assert _kpis(cli.get(URL).text)[:2] == [("Teto por execução", "US$ 5,0000"), ("Teto mensal da pesquisa", T_NAO_CONF)]


def _bloqueada(rs, motivo):
    """`rs`: a aba Busca com a busca acadêmica e com a de literatura escolhidas (um tipo de busca por página)."""
    forms = []
    for r in rs:
        t = _texto(r)
        m = re.search(r'<p class="aviso" id="execucao-bloqueada">(.*?)</p>', r.text, re.S)
        assert m and html.unescape(m.group(1)).strip() == motivo
        assert R_LIMITE not in t and _kpis(r.text) == TETOS                 # sem limite mostrado
        forms += _forms(r.text)
    assert len(forms) == 2
    for f in forms:
        campos = re.findall(r"<(?:input|button)\b[^>]*>", f)
        visiveis = [c for c in campos if 'type="hidden"' not in c]
        assert visiveis and all(" disabled" in c for c in visiveis), visiveis
        assert re.findall(r"<button\b[^>]*>", f) == [B_DESATIVADO]   # desativado: a mesma pílula, apagada pela folha de estilo
        assert "checked" not in f


@pytest.mark.parametrize("ajuste, motivo", [("sem", EP.M_AUSENTE), ("revogada", EP.M_REVOGADA)])
def test_sem_concessao_valida_o_formulario_fica_desativado(painel, ajuste, motivo):
    cli, contas, ids, _ = painel
    if ajuste == "revogada":
        _conceder(contas, ids["maria"])
        contas.revogar_execucao_paga(ids["maria"], "vies", "m", "chefe", datetime.now(timezone.utc).isoformat())
    _entrar(cli, "maria")
    _bloqueada([cli.get(URL), cli.get(URL_LIT)], motivo)


def test_o_estado_da_concessao_vem_do_dominio(painel, monkeypatch):
    cli, contas, ids, _ = painel
    _conceder(contas, ids["maria"])
    vistos = []
    monkeypatch.setattr(EP, "estado_concessao", lambda conc, ativo, agora: vistos.append((conc["banco"], ativo)) or "vencida")
    _entrar(cli, "maria")
    _bloqueada([cli.get(URL), cli.get(URL_LIT)], EP.M_VENCIDA)
    assert vistos == [("vies", True)] * 2                   # uma leitura por página


def test_chave_geral_desligada_vem_antes_da_concessao(demo, tmp_path, monkeypatch):
    cli, contas, ids, _ = _montar(demo, tmp_path, config=ConfigExecucaoPaga(False, 5.0, 50.0, 10.0))
    _entrar(cli, "maria")                                     # sem concessão: ainda assim o motivo é a chave
    lidas = []
    original = type(contas).concessao_execucao_paga
    monkeypatch.setattr(type(contas), "concessao_execucao_paga",
                        lambda self, *a, **k: lidas.append(a) or original(self, *a, **k))
    _bloqueada([cli.get(URL), cli.get(URL_LIT)], EP.M_DESLIGADO)
    assert lidas == []                                       # a concessão nem é lida


def test_banco_de_contas_ocupado(painel, monkeypatch):
    cli, contas, ids, _ = painel
    _entrar(cli, "maria")

    def ocupado(*a, **k):
        raise A.ContasOcupadas()
    monkeypatch.setattr(type(contas), "concessao_execucao_paga", ocupado)
    r = cli.get(URL)
    assert r.status_code == 503 and r.headers["cache-control"] == "no-store"


def test_a_pagina_nao_grava_nada(painel):
    cli, contas, ids, copia = painel
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    cli.get(URL)                                             # a sessão já usada (o último uso da sessão é a única escrita aceita)

    def estado():
        pesquisa = list(sqlite3.connect(copia).iterdump())
        conn = sqlite3.connect(contas.caminho)
        tabelas = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name != 'sessoes' ORDER BY name")]
        return pesquisa, {n: conn.execute(f'SELECT * FROM "{n}" ORDER BY 1').fetchall() for n in tabelas}
    antes = estado()
    assert cli.get(URL).status_code == 200
    assert estado() == antes


def test_folhas_de_estilo_da_base(painel):
    cli, contas, ids, _ = painel
    _entrar(cli, "maria")
    r = cli.get(URL)
    assert r.status_code == 200
    base = cli.get("/conta")
    links = lambda t: re.findall(r'<link rel="stylesheet" href="([^"]+)"', t)
    assert links(r.text) == links(base.text)


# ---------------------------------------------------------------- ligação no comando painel

@pytest.mark.parametrize("args, liga", [
    (["painel", "--banco", "vies"], True),
    (["painel", "--banco", "vies", "--somente-leitura"], False),       # sem login
    (["painel"], False),                                               # banco real
    (["painel", "--simulado"], False),
])
def test_main_liga_a_pagina_so_no_vies_com_login(ambiente_cli, monkeypatch, args, liga):
    import sys
    import uvicorn
    import main
    import painel.app as painel_app
    import config.settings as S
    from composicao import Fabrica
    from config import consultas as CC, execucao_paga as CEP
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    capturado, acessos = {}, []
    monkeypatch.setattr(Fabrica, "executor", property(lambda self: acessos.append(1) or "EXECUTOR"))
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw:
                        capturado.update(contexto=contexto, kw=kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    main.main()
    ctx, kw = capturado["contexto"], capturado["kw"]
    if liga:
        assert ctx.execucao_paga == ConfigExecucaoPaga(CEP.EXECUCAO_PAGA_PELO_PAINEL, CEP.TETO_EXECUCAO_USD,
                                                       CEP.TETO_MENSAL_PESQUISA_USD, CEP.TETO_MENSAL_POR_PESSOA_USD)
        assert ctx.opcoes_busca_geral == OpcoesBuscaGeral(
            bancos=("vies",), termos_por_banco={"vies": tuple(t.id for t in S.termos_do_banco("vies"))},
            conjuntos=tuple(CC.CONJUNTOS_LITERATURA), max_paginas=CC.MAX_PAGINAS_ACADEMICO, idiomas=())
        assert ctx.estimar_pedido is main.estimativa_do_pedido
        assert ctx.opcoes_triagem == main.opcoes_triagem_do_pedido()
        assert ctx.opcoes_estadual == main.opcoes_estadual_do_pedido()
        assert kw.get("executor") == "EXECUTOR" and acessos == [1]
    else:
        assert (ctx.execucao_paga, ctx.opcoes_busca_geral, ctx.estimar_pedido, ctx.opcoes_triagem,
            ctx.opcoes_estadual) == (None,) * 5
        assert kw.get("executor") is None and acessos == []


def test_main_nao_liga_a_pagina_na_demonstracao_do_servidor(ambiente_cli, monkeypatch):
    """Demonstração com login (--servidor), mesmo com um atributo banco='vies' no Namespace: nada da execução paga."""
    import types
    import uvicorn
    import main
    import painel.app as painel_app
    import painel_demo
    from composicao import Fabrica
    monkeypatch.setenv("PAINEL_HOSTS", "revisao.exemplo.br")
    capturado, acessos = {}, []
    monkeypatch.setattr(Fabrica, "executor", property(lambda self: acessos.append(1) or "EXECUTOR"))
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw:
                        capturado.update(contexto=contexto, kw=kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    painel_demo.construir(main.S.DATA_DIR)
    a = types.SimpleNamespace(host="127.0.0.1", porta=8000, somente_leitura=False, demo=True, simulado=False,
                              servidor=True, banco="vies")
    main.abrir_painel(a, Fabrica(demo=True))
    ctx, kw = capturado["contexto"], capturado["kw"]
    assert ctx.autenticacao is True and ctx.banco == "demo"
    assert (ctx.execucao_paga, ctx.opcoes_busca_geral, ctx.estimar_pedido, ctx.opcoes_triagem,
            ctx.opcoes_estadual) == (None,) * 5
    assert kw.get("executor") is None and acessos == []
