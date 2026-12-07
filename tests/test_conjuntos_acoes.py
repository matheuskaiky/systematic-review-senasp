"""Ações dos conjuntos de termos (UX-61a, D219): corrigir a descrição, arquivar e reativar, e apagar um conjunto vazio; a
letra nunca muda e uma letra apagada nunca volta a ser usada. Cada mudança grava o histórico na mesma transação."""
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio import cadastro_termos as CT
from test_criar_conjunto import AGORA, INICIAIS, _conjuntos, _csrf, _dar, _hist, p, repo  # noqa: F401
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _nunca_abre_o_data_real  # noqa: F401

DEPOIS = "2026-12-07T10:00:00+00:00"


# ---------------------------------------------------------------- repositório
def test_corrigir_descricao(repo):  # noqa: F811
    antes = [c for c in _conjuntos(repo) if c[0] == "A"][0][1]
    assert repo.corrigir_conjunto("A", "  Viés algorítmico na polícia  ", "ana", DEPOIS) is True
    assert [c for c in _conjuntos(repo) if c[0] == "A"][0][1] == "Viés algorítmico na polícia"
    assert _hist(repo)[-1] == ("conjunto", "A", "corrigir", antes, "Viés algorítmico na polícia", "ana", DEPOIS)


def test_corrigir_igual_nao_grava(repo):  # noqa: F811
    desc = [c for c in _conjuntos(repo) if c[0] == "A"][0][1]
    n = len(_hist(repo))
    assert repo.corrigir_conjunto("A", f"  {desc} ", "ana", DEPOIS) is False
    assert len(_hist(repo)) == n


@pytest.mark.parametrize("descricao", ["", "   ", "x" * 1000])
def test_corrigir_recusa_a_mesma_regra_da_criacao(repo, descricao):  # noqa: F811
    """A descrição nova passa pela mesma limpeza da criação (`limpar_descricao_conjunto`)."""
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_conjunto("A", descricao, "ana", DEPOIS)
    with pytest.raises(CT.ErroCadastroTermos) as e2:
        CT.limpar_descricao_conjunto(descricao)
    assert str(e.value) == str(e2.value)


def test_corrigir_usa_a_limpeza_do_dominio(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(CT, "limpar_descricao_conjunto", lambda d: "MARCA")
    repo.corrigir_conjunto("A", "qualquer", "ana", DEPOIS)
    assert [c for c in _conjuntos(repo) if c[0] == "A"][0][1] == "MARCA"


@pytest.mark.parametrize("nome", ["Z", "", "a", 5, None, ["A"], {"A": 1}, b"A", 1.5])
@pytest.mark.parametrize("metodo", ["corrigir_conjunto", "arquivar_conjunto", "reativar_conjunto", "apagar_conjunto"])
def test_conjunto_inexistente(repo, metodo, nome):  # noqa: F811
    """Um nome que não é texto, ou que não é um conjunto, é recusado com a mesma mensagem e nada muda."""
    antes = (_conjuntos(repo), _hist(repo))
    args = (nome, "Nova descrição") if metodo == "corrigir_conjunto" else (nome,)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        getattr(repo, metodo)(*args, "ana", DEPOIS)
    assert str(e.value) == f"Conjunto inexistente: {nome}."
    assert (_conjuntos(repo), _hist(repo)) == antes
    assert not repo.conn.in_transaction


def test_arquivar_e_reativar(repo):  # noqa: F811
    assert repo.arquivar_conjunto("B", "ana", DEPOIS) is True
    assert [c for c in _conjuntos(repo) if c[0] == "B"][0][2] == 1
    assert repo.arquivar_conjunto("B", "ana", DEPOIS) is False                      # já arquivado: nada muda
    assert repo.reativar_conjunto("B", "bia", DEPOIS) is True
    assert repo.reativar_conjunto("B", "bia", DEPOIS) is False
    assert [h[:3] + h[5:] for h in _hist(repo)[-2:]] == [("conjunto", "B", "arquivar", "ana", DEPOIS),
                                                         ("conjunto", "B", "reativar", "bia", DEPOIS)]


def test_conjunto_arquivado_nao_recebe_termo(repo):  # noqa: F811
    repo.arquivar_conjunto("B", "ana", DEPOIS)
    with pytest.raises(CT.ErroCadastroTermos, match="arquivado"):
        repo.criar_termo("B", "termo novo qualquer", "ana", DEPOIS)


def test_apagar_so_vazio(repo):  # noqa: F811
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.apagar_conjunto("A", "ana", DEPOIS)
    assert str(e.value) == "O conjunto A tem termos e não pode ser apagado; arquive-o."
    novo = repo.criar_conjunto("Conjunto de teste", "ana", AGORA)
    repo.apagar_conjunto(novo, "ana", DEPOIS)
    assert novo not in [c[0] for c in _conjuntos(repo)]


def test_apagar_com_termo_arquivado_tambem_recusa(repo):  # noqa: F811
    novo = repo.criar_conjunto("Conjunto de teste", "ana", AGORA)
    cod = repo.criar_termo(novo, "um termo do conjunto novo", "ana", AGORA)
    repo.arquivar_termo(cod, "ana", DEPOIS)
    with pytest.raises(CT.ErroCadastroTermos, match="tem termos"):
        repo.apagar_conjunto(novo, "ana", DEPOIS)


def test_letra_apagada_nunca_volta(repo):  # noqa: F811
    c1 = repo.criar_conjunto("Primeiro", "ana", AGORA)
    repo.apagar_conjunto(c1, "ana", DEPOIS)
    c2 = repo.criar_conjunto("Segundo", "ana", DEPOIS)
    assert c2 == chr(ord(c1) + 1)
    assert ("conjunto", c1, "criar") in [h[:3] for h in _hist(repo)]                   # o histórico do apagado fica


def test_falha_no_meio_nao_deixa_nada_na_descricao(repo):  # noqa: F811
    """Mudança e histórico na mesma transação: se o histórico falhar, a descrição não muda."""
    antes = _conjuntos(repo)
    original = repo.conn

    class Conexao:
        in_transaction = False

        def execute(self, sql, *a, **k):
            if sql.lstrip().upper().startswith("INSERT INTO HISTORICO_TERMOS"):
                raise sqlite3.OperationalError("disco cheio")
            return original.execute(sql, *a, **k)

        def commit(self):
            return original.commit()

        def rollback(self):
            return original.rollback()

    repo.conn = Conexao()
    try:
        with pytest.raises(sqlite3.OperationalError):
            repo.corrigir_conjunto("A", "Outra descrição", "ana", DEPOIS)
    finally:
        repo.conn = original
    assert _conjuntos(repo) == antes and not original.in_transaction


@pytest.mark.parametrize("metodo", ["arquivar_conjunto", "reativar_conjunto"])
def test_falha_no_historico_desfaz_o_arquivamento(repo, metodo):  # noqa: F811
    if metodo == "reativar_conjunto":
        repo.arquivar_conjunto("B", "ana", DEPOIS)
    antes = _conjuntos(repo)
    original = repo.conn

    class Conexao:
        in_transaction = False

        def execute(self, sql, *a, **k):
            if sql.lstrip().upper().startswith("INSERT INTO HISTORICO_TERMOS"):
                raise sqlite3.OperationalError("disco cheio")
            return original.execute(sql, *a, **k)

        def commit(self):
            return original.commit()

        def rollback(self):
            return original.rollback()

    repo.conn = Conexao()
    try:
        with pytest.raises(sqlite3.OperationalError):
            getattr(repo, metodo)("B", "ana", DEPOIS)
    finally:
        repo.conn = original
    assert _conjuntos(repo) == antes and not original.in_transaction


@pytest.mark.parametrize("metodo", ["apagar_conjunto", "arquivar_conjunto", "reativar_conjunto", "corrigir_conjunto"])
def test_apagar_confere_e_apaga_na_mesma_transacao(repo, monkeypatch, metodo):  # noqa: F811
    """A leitura do estado e a escrita ficam sob a mesma trava de escrita (BEGIN IMMEDIATE antes de ler), em cada ação."""
    novo = repo.criar_conjunto("Vazio", "ana", AGORA)
    if metodo == "reativar_conjunto":
        repo.arquivar_conjunto(novo, "ana", AGORA)
    vistos = []
    original = repo.conn

    class Conexao:
        @property
        def in_transaction(self):
            return original.in_transaction

        def execute(self, sql, *a, **k):
            vistos.append(sql.lstrip().split()[0].upper() + (" IMMEDIATE" if "IMMEDIATE" in sql.upper() else ""))
            return original.execute(sql, *a, **k)

        def commit(self):
            vistos.append("COMMIT")
            return original.commit()

        def rollback(self):
            return original.rollback()

    repo.conn = Conexao()
    try:
        args = (novo, "Descrição nova") if metodo == "corrigir_conjunto" else (novo,)
        getattr(repo, metodo)(*args, "ana", DEPOIS)
    finally:
        repo.conn = original
    assert vistos[0] == "BEGIN IMMEDIATE" and vistos[-1] == "COMMIT"
    assert ("DELETE" if metodo == "apagar_conjunto" else "UPDATE") in vistos


# ---------------------------------------------------------------- rotas e regras
NOVAS = [("POST", "/termos/conjuntos/{nome}/descricao"), ("POST", "/termos/conjuntos/{nome}/arquivar"),
         ("POST", "/termos/conjuntos/{nome}/reativar"), ("POST", "/termos/conjuntos/{nome}/apagar")]


def test_regras():
    regras = [(m, c, p) for m, c, p in A.REGRAS_ROTAS]
    i = regras.index(("POST", "/termos/novo-conjunto", "editar_termos"))
    assert regras[i + 1:i + 5] == [(m, c, "editar_termos") for m, c in NOVAS]


def _postar(cli, url, **dados):
    return cli.post(url, data={"csrf": _csrf(cli), **dados}, follow_redirects=False)


def test_rotas_gravam_e_voltam(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _postar(cli, "/termos/conjuntos/A/descricao", descricao="Descrição nova do A")
    assert r.status_code == 303 and r.headers["location"] == "/termos#conjunto-A"
    assert _postar(cli, "/termos/conjuntos/B/arquivar").headers["location"] == "/termos#conjunto-B"
    assert _postar(cli, "/termos/conjuntos/B/reativar").headers["location"] == "/termos#conjunto-B"
    con = sqlite3.connect(copia)
    assert con.execute("SELECT descricao, arquivado FROM conjuntos_termos WHERE nome = 'A'").fetchone() == ("Descrição nova do A", 0)
    assert con.execute("SELECT usuario FROM historico_termos ORDER BY historico_id DESC LIMIT 1").fetchone()[0] == "maria"


def test_apagar_pela_rota(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    assert _postar(cli, "/termos/novo-conjunto", descricao="Vazio").status_code == 303
    nome = sqlite3.connect(copia).execute("SELECT MAX(nome) FROM conjuntos_termos").fetchone()[0]
    r = _postar(cli, f"/termos/conjuntos/{nome}/apagar")
    assert r.status_code == 303 and r.headers["location"] == "/termos"
    r = _postar(cli, "/termos/conjuntos/A/apagar")
    assert r.status_code == 400 and "O conjunto A tem termos e não pode ser apagado; arquive-o." in r.text


@pytest.mark.parametrize("dados", [{}, {"descricao": ["a", "b"]}, {"descricao": "x" * 1001}])
def test_descricao_formulario_invalido(p, dados):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post("/termos/conjuntos/A/descricao", data={"csrf": _csrf(cli), **dados}, follow_redirects=False)
    assert r.status_code == 400 and "Formulário inválido." in r.text


URLS = ["/termos/conjuntos/A/descricao", "/termos/conjuntos/A/arquivar", "/termos/conjuntos/A/reativar",
        "/termos/conjuntos/A/apagar"]


@pytest.mark.parametrize("url", URLS)
def test_sem_csrf_nada_muda(p, url):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    existe = _postar(cli, url.replace("/A/", "/B/"), descricao="Descrição do B")              # com o token a rota responde
    assert existe.status_code in (303, 400), existe.status_code
    antes = sqlite3.connect(copia).execute("SELECT * FROM conjuntos_termos ORDER BY nome").fetchall()
    r = cli.post(url, data={"descricao": "Outra"}, follow_redirects=False)
    assert r.status_code in (400, 403)
    assert sqlite3.connect(copia).execute("SELECT * FROM conjuntos_termos ORDER BY nome").fetchall() == antes


@pytest.mark.parametrize("url", URLS)
def test_conjunto_desconhecido_pela_rota(p, url):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _postar(cli, url.replace("/A/", "/Z/"), descricao="Outra descrição")
    assert r.status_code == 400 and "Conjunto não gravado" in r.text and "Conjunto inexistente: Z." in r.text


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
@pytest.mark.parametrize("url", URLS)
def test_fora_do_vies_nao_existe(demo, tmp_path, banco, url):  # noqa: F811
    from test_pagina_execucao_paga_nova import _montar
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")
    r = cli.post(url, data={"csrf": _csrf(cli), "descricao": "x"}, follow_redirects=False)
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


@pytest.mark.parametrize("url", URLS)
def test_sem_banco_nada_grava(p, url):  # noqa: F811
    import os
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    assert _postar(cli, url.replace("/A/", "/B/"), descricao="Descrição do B").status_code in (303, 400)   # a rota existe
    csrf = _csrf(cli)
    os.remove(copia)
    r = cli.post(url, data={"csrf": csrf, "descricao": "x"}, follow_redirects=False)
    assert r.status_code == 503 and not os.path.exists(copia)


def test_sem_permissao(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    assert _postar(cli, "/termos/conjuntos/B/arquivar").status_code == 303                  # com a permissão, grava
    _dar(contas, sim=False)
    assert _postar(cli, "/termos/conjuntos/A/arquivar").status_code == 403
    assert "conjuntos/A/arquivar" not in cli.get("/termos").text


# ---------------------------------------------------------------- página
def _cab(t, nome):
    m = re.search(rf'<section class="conjunto-termos" id="conjunto-{nome}"><header class="conjunto-cabecalho">(.*?)</header>', t, re.S)
    assert m, nome
    return m.group(1)


def test_acoes_no_cabecalho(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    _postar(cli, "/termos/novo-conjunto", descricao="Vazio")
    vazio = sqlite3.connect(copia).execute("SELECT MAX(nome) FROM conjuntos_termos").fetchone()[0]
    t = cli.get("/termos").text
    a = _cab(t, "A")
    acoes = re.search(r'<div class="conjunto-acoes">(.*?)</div>', a, re.S)
    assert acoes, "ações ausentes"
    assert '<details class="editar-descricao"><summary>Editar descrição</summary>' in acoes.group(1)
    assert re.search(r'<form method="post" action="/termos/conjuntos/A/descricao">.*?<input type="text" name="descricao" '
                     r'maxlength="200" required value="[^"]*">.*?<button type="submit" class="botao pequeno">Salvar</button>',
                     acoes.group(1), re.S)
    assert ('<form method="post" action="/termos/conjuntos/A/arquivar">' in acoes.group(1)
            and '<button type="submit" class="acao-linha">Arquivar conjunto</button>' in acoes.group(1))
    assert "/termos/conjuntos/A/apagar" not in a                                         # com termos: sem apagar
    v = _cab(t, vazio)
    assert f'<form method="post" action="/termos/conjuntos/{vazio}/apagar">' in v
    assert '<button type="submit" class="acao-linha">Apagar conjunto vazio</button>' in v


def test_arquivado_mostra_reativar(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    _postar(cli, "/termos/conjuntos/B/arquivar")
    b = _cab(cli.get("/termos").text, "B")
    assert '<button type="submit" class="acao-linha">Reativar conjunto</button>' in b and "Arquivar conjunto" not in b


def test_leitor_nao_ve_as_acoes(p):  # noqa: F811
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    assert 'class="conjunto-acoes"' in cli.get("/termos").text
    _dar(contas, sim=False)
    assert 'class="conjunto-acoes"' not in cli.get("/termos").text
