"""Edição do cadastro de termos pela página Termos do `vies` (D191, D193): a permissão de grupo `editar_termos` mostra o
formulário "Novo termo" e os botões Arquivar/Reativar; as rotas gravam pelo repositório (uma regra só) e voltam à página."""
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-04T22:00:00+00:00"
PERM = "editar_termos"
T_PERM = "Criar, corrigir, arquivar e reativar termos, criar, corrigir, arquivar, reativar e apagar (se vazios) conjuntos e dispensar consultas livres do cadastro de busca do banco vies"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),), "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),)}
FORM_NOVO = '<form method="post" action="/termos/novo" class="termos-novo">'


def _sql(copia, sql, args=()):
    c = sqlite3.connect(copia)
    try:
        r = c.execute(sql, args).fetchall()
        c.commit()
        return r
    finally:
        c.close()


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
    finally:
        r.fechar()
    return cli, contas, ids, copia


def _dar(contas, sim=True):
    gid = next(g["grupo_id"] for g in contas.grupos() if g["nome"] == "Executa")
    contas.definir_permissoes(gid, {"ver_painel"} | ({PERM} if sim else set()))


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _post(cli, url, **dados):
    return cli.post(url, data={"csrf": _csrf(cli), **dados}, follow_redirects=False)


# ---------------------------------------------------------------- permissão e regras
def test_permissao_e_regras():
    assert A.PERMISSOES[PERM] == T_PERM and list(A.PERMISSOES)[-2] == PERM
    assert A.CATALOGO_PERMISSOES[PERM] == {"modulo": "tecnico", "sensibilidade": "escrita", "depende_de": ("ver_painel",)}
    assert PERM in A.PERMISSOES_ESCRITA and PERM in A.PERMISSOES_PROIBIDAS_VISITANTE
    assert PERM in A.GRUPOS_PADRAO["Administrador"] and PERM not in A.GRUPOS_PADRAO["Revisor"]
    for caminho in ("/termos/novo", "/termos/LA1/arquivar", "/termos/LA1/reativar"):
        assert A.regra_explicita("POST", caminho)[2] == PERM, caminho


# ---------------------------------------------------------------- a página mostra os controles só a quem pode
def test_sem_permissao_nao_ha_controles(p):
    cli, contas, ids, copia = p
    _dar(contas, False)
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    assert FORM_NOVO not in t and "/arquivar" not in t and "/reativar" not in t


def test_com_permissao_ha_formulario_e_botoes(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE termos_cadastro SET arquivado = 1 WHERE codigo = 'LB1'")
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    assert t.count(FORM_NOVO) == 1
    form = t.split(FORM_NOVO)[1].split("</form>")[0]
    assert re.findall(r'<option value="([A-Z])"', form) == ["A", "B"]                  # conjuntos ativos, em ordem
    assert 'name="texto"' in form and "Criar termo" in form
    assert 'action="/termos/LA1/arquivar"' in t and 'action="/termos/LB1/reativar"' in t
    assert 'action="/termos/LA1/reativar"' not in t and 'action="/termos/LB1/arquivar"' not in t


def test_conjunto_arquivado_nao_aparece_no_formulario(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE conjuntos_termos SET arquivado = 1 WHERE nome = 'B'")
    _entrar(cli, "maria")
    form = cli.get("/termos").text.split(FORM_NOVO)[1].split("</form>")[0]
    assert re.findall(r'<option value="([A-Z])"', form) == ["A"]


# ---------------------------------------------------------------- gravar
def test_criar_grava_e_volta_a_pagina_do_termo(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, "/termos/novo", conjunto="A", texto="  polícia preditiva ")
    assert r.status_code == 303 and r.headers["location"] == "/termos/LA2"
    assert _sql(copia, "SELECT texto FROM termos_cadastro WHERE codigo = 'LA2'") == [("polícia preditiva",)]
    assert _sql(copia, "SELECT usuario FROM historico_termos WHERE codigo = 'LA2'") == [("maria",)]


def test_criar_usa_o_metodo_do_repositorio(p, monkeypatch):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    vistos = []
    monkeypatch.setattr(RepositorioSQLite, "criar_termo", lambda self, cj, tx, us, ag: vistos.append((cj, tx, us)) or "LA9")
    r = _post(cli, "/termos/novo", conjunto="A", texto="x")
    assert vistos == [("A", "x", "maria")] and r.headers["location"] == "/termos/LA9"


@pytest.mark.parametrize("dados, msg", [
    ({"conjunto": "Z", "texto": "x"}, "Conjunto inexistente: Z."),
    ({"conjunto": "A", "texto": "INTELIGENCIA ARTIFICIAL"}, "Já existe um termo com este texto."),
    ({"conjunto": "A", "texto": ""}, "O texto do termo é obrigatório."),
])
def test_criar_recusado_mostra_o_motivo_e_nada_grava(p, dados, msg):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    antes = _sql(copia, "SELECT * FROM termos_cadastro")
    r = _post(cli, "/termos/novo", **dados)
    assert r.status_code == 400 and "Termo não gravado" in r.text and msg in r.text
    assert _sql(copia, "SELECT * FROM termos_cadastro") == antes


@pytest.mark.parametrize("campos", [{"conjunto": ["A", "B"], "texto": "x"}, {"texto": "x"}, {"conjunto": "A"},
                                    {"conjunto": "A", "texto": "x" * 1001}, {"conjunto": "A", "texto": ["x", "y"]},
                                    {"conjunto": "A" * 1001, "texto": "x"}])
def test_formulario_invalido(p, campos):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post("/termos/novo", data={"csrf": _csrf(cli), **campos}, follow_redirects=False)
    assert r.status_code == 400 and "Formulário inválido." in r.text


def test_arquivar_e_reativar(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, "/termos/LA1/arquivar")
    assert r.status_code == 303 and r.headers["location"] == "/termos"
    assert _sql(copia, "SELECT arquivado FROM termos_cadastro WHERE codigo = 'LA1'") == [(1,)]
    r = _post(cli, "/termos/LA1/reativar")
    assert r.status_code == 303 and r.headers["location"] == "/termos"
    assert _sql(copia, "SELECT arquivado FROM termos_cadastro WHERE codigo = 'LA1'") == [(0,)]
    assert _sql(copia, "SELECT acao, usuario FROM historico_termos WHERE codigo = 'LA1' AND acao != 'carga' ORDER BY historico_id") == [
        ("arquivar", "maria"), ("reativar", "maria")]


def test_sem_contas_quem_grava_e_o_painel(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, autenticacao=False)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
    finally:
        r.fechar()
    csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get("/termos").text)
    dados = {"conjunto": "A", "texto": "termo sem contas"} | ({"csrf": csrf.group(1)} if csrf else {})
    assert cli.post("/termos/novo", data=dados, follow_redirects=False).status_code == 303
    assert _sql(copia, "SELECT usuario FROM historico_termos WHERE acao = 'criar'") == [("painel",)]


def test_arquivar_codigo_desconhecido(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, "/termos/LZ9/arquivar")
    assert r.status_code == 400 and "Termo inexistente: LZ9." in r.text


# ---------------------------------------------------------------- segurança
@pytest.mark.parametrize("url", ["/termos/novo", "/termos/LA1/arquivar", "/termos/LA1/reativar"])
def test_sem_permissao_e_recusado_e_nada_muda(p, url):
    cli, contas, ids, copia = p
    _dar(contas, False)
    _entrar(cli, "maria")
    antes = (_sql(copia, "SELECT * FROM termos_cadastro"), _sql(copia, "SELECT COUNT(*) FROM historico_termos"))
    r = _post(cli, url, conjunto="A", texto="novo")
    assert r.status_code == 403
    assert (_sql(copia, "SELECT * FROM termos_cadastro"), _sql(copia, "SELECT COUNT(*) FROM historico_termos")) == antes


@pytest.mark.parametrize("url", ["/termos/novo", "/termos/LA1/arquivar", "/termos/LA1/reativar"])
def test_sem_csrf_e_recusado(p, url):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post(url, data={"conjunto": "A", "texto": "novo"}, follow_redirects=False)
    assert r.status_code in (400, 403) and _sql(copia, "SELECT COUNT(*) FROM termos_cadastro WHERE texto = 'novo'") == [(0,)]


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
@pytest.mark.parametrize("url", ["/termos/novo", "/termos/LA1/arquivar", "/termos/LA1/reativar"])
def test_fora_do_vies_nao_existe(demo, tmp_path, banco, url):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")                                   # o Administrador passa pela regra; quem barra é a guarda do vies
    r = cli.post(url, data={"csrf": _csrf(cli), "conjunto": "A", "texto": "x"}, follow_redirects=False)
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


def test_formularios_levam_o_token(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE termos_cadastro SET arquivado = 1 WHERE codigo = 'LB1'")
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    forms = re.findall(r'<form method="post" action="(/termos/[^"]+)"[^>]*>(.*?)</form>', t, re.S)
    assert sorted(a for a, _ in forms) == ["/termos/LA1/arquivar", "/termos/LB1/reativar", "/termos/conjuntos/A/arquivar",
                                           "/termos/conjuntos/A/descricao", "/termos/conjuntos/B/arquivar",
                                           "/termos/conjuntos/B/descricao", "/termos/novo", "/termos/novo-conjunto"]
    assert all('name="csrf" value="' in corpo for _, corpo in forms)


def test_cabecalho_da_coluna_de_acoes(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    tabela = re.search(r'<table id="termos-A">(.*?)</table>', cli.get("/termos").text, re.S).group(1)
    cab = re.findall(r"<th[^>]*>(.*?)</th>", tabela.split("</thead>")[0], re.S)
    assert [re.sub(r"<[^>]+>", "", x).strip() for x in cab] == ["Código", "Termo", "Artigos", "Referências", "Situação", "Ações"]


def test_todos_os_conjuntos_arquivados_sem_formulario(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE conjuntos_termos SET arquivado = 1")
    _entrar(cli, "maria")
    assert FORM_NOVO not in cli.get("/termos").text
