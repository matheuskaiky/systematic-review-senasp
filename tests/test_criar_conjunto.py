"""Conjunto novo no cadastro de termos do `vies` (D193 (3)): o nome é a próxima letra livre, nunca a X (reservada às
consultas livres) e nunca uma letra já usada, arquivada ou não; a descrição curta é obrigatória. Quem tem `editar_termos`
cria o conjunto pela página Termos; a mudança entra no histórico."""
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio import cadastro_termos as CT
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T10:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),),
            "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),)}
FORM = '<form method="post" action="/termos/novo-conjunto" class="termos-novo-conjunto">'
M_OBRIGATORIA = "A descrição do conjunto é obrigatória."
M_LONGA = "A descrição do conjunto passa de 200 caracteres."
M_CONTROLE = "A descrição do conjunto não pode ter quebra de linha nem caractere de controle."
M_SEM_CADASTRO = "O cadastro de termos ainda não foi criado."
M_LETRAS = "Não há mais letras livres para um conjunto novo."


# ---------------------------------------------------------------- domínio
@pytest.mark.parametrize("texto, esperado", [
    ("Termos de vigilância", "Termos de vigilância"),
    ("  com espaços nas pontas  ", "com espaços nas pontas"),
    ("x" * 200, "x" * 200),
    ("  " + "x" * 200 + "  ", "x" * 200),                                     # o limite conta depois de tirar as pontas
    ("a  b,  ç; c\u0327!", "a  b,  ç; c\u0327!"),                               # o miolo fica como foi digitado
    ("\ndescrição\t", "descrição"),                                            # as pontas saem com o strip() antes da regra
    ("\x85descrição\x1c", "descrição"),
])
def test_limpar_descricao_aceita(texto, esperado):
    assert CT.limpar_descricao_conjunto(texto) == esperado


@pytest.mark.parametrize("texto, msg", [
    (None, M_OBRIGATORIA), ("", M_OBRIGATORIA), ("   ", M_OBRIGATORIA), (7, M_OBRIGATORIA), (["x"], M_OBRIGATORIA),
    ("x" * 201, M_LONGA), ("linha\noutra", M_CONTROLE), ("tab\tx", M_CONTROLE), ("nulo\x00x", M_CONTROLE),
    ("x" * 150 + "\n" + "x" * 150, M_LONGA),                                    # o tamanho vem antes do controle
    ("\x00descrição", M_CONTROLE),                                               # NUL não é espaço: o strip() não o tira
])
def test_limpar_descricao_recusa(texto, msg):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        CT.limpar_descricao_conjunto(texto)
    assert str(e.value) == msg


# ---------------------------------------------------------------- repositório
@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "vies.db")
    r.garantir_cadastro(INICIAIS, AGORA)
    yield r
    r.fechar()


def _conjuntos(repo):
    return [tuple(x) for x in repo.conn.execute("SELECT nome, descricao, arquivado, criado_em FROM conjuntos_termos ORDER BY nome")]


def _hist(repo):
    return [tuple(x) for x in repo.conn.execute(
        "SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos WHERE acao != 'carga' "
        "ORDER BY historico_id")]


def test_criar_conjunto_grava_e_registra(repo):
    assert repo.criar_conjunto("  Termos de vigilância  ", "ana", AGORA) == "C"
    assert _conjuntos(repo)[-1] == ("C", "Termos de vigilância", 0, AGORA)
    assert _hist(repo) == [("conjunto", "C", "criar", None, "Termos de vigilância", "ana", AGORA)]
    assert not repo.conn.in_transaction
    assert repo.criar_termo("C", "termo do conjunto novo", "ana", AGORA) == "LC1"       # já aceita termos


def test_letra_arquivada_nao_e_reaproveitada(repo):
    repo.criar_conjunto("terceiro", "ana", AGORA)
    repo.conn.execute("UPDATE conjuntos_termos SET arquivado = 1 WHERE nome = 'C'")
    repo.conn.commit()
    assert repo.criar_conjunto("quarto", "ana", AGORA) == "D"


def test_depois_do_w_vem_o_y(repo):
    repo.conn.execute("INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES ('W', 'w', ?)", (AGORA,))
    repo.conn.commit()
    assert repo.criar_conjunto("depois do W", "ana", AGORA) == "Y"


def test_letras_esgotadas_nada_muda(repo):
    repo.conn.execute("INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES ('Z', 'z', ?)", (AGORA,))
    repo.conn.commit()
    antes = (_conjuntos(repo), _hist(repo))
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_conjunto("mais um", "ana", AGORA)
    assert str(e.value) == M_LETRAS and (_conjuntos(repo), _hist(repo)) == antes and not repo.conn.in_transaction


@pytest.mark.parametrize("descricao, msg", [("", M_OBRIGATORIA), ("x" * 201, M_LONGA), ("a\nb", M_CONTROLE), (None, M_OBRIGATORIA)])
def test_descricao_invalida_nada_muda(repo, descricao, msg):
    repo.criar_conjunto("válido antes", "ana", AGORA)                                    # uma chamada válida antes
    antes = (_conjuntos(repo), _hist(repo))
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_conjunto(descricao, "ana", AGORA)
    assert str(e.value) == msg and (_conjuntos(repo), _hist(repo)) == antes and not repo.conn.in_transaction


@pytest.mark.parametrize("usuario, agora", [(None, AGORA), ("", AGORA), ("  ", AGORA), (["ana"], AGORA), ("ana", None),
                                            ("ana", ""), ("ana", ["x"])])
def test_usuario_e_data_invalidos(repo, usuario, agora):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_conjunto("x", usuario, agora)
    assert str(e.value) == "Usuário ou data inválidos." and _hist(repo) == [] and len(_conjuntos(repo)) == 2


def test_letras_esgotadas_vem_antes_da_descricao(repo):
    repo.conn.execute("INSERT INTO conjuntos_termos (nome, descricao, criado_em) VALUES ('Z', 'z', ?)", (AGORA,))
    repo.conn.commit()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_conjunto("", "ana", AGORA)
    assert str(e.value) == M_LETRAS


def test_cadastro_vazio_vem_antes_da_descricao(tmp_path):
    r = RepositorioSQLite(tmp_path / "vazio.db")
    try:
        with pytest.raises(CT.ErroCadastroTermos) as e:
            r.criar_conjunto("", "ana", AGORA)
        assert str(e.value) == M_SEM_CADASTRO
    finally:
        r.fechar()


def test_nomes_lidos_sob_a_trava(repo, monkeypatch):
    vistos = []
    real = CT.proxima_letra
    monkeypatch.setattr(CT, "proxima_letra", lambda nomes: vistos.append(repo.conn.in_transaction) or real(nomes))
    sqls = []
    repo.conn.set_trace_callback(sqls.append)
    try:
        assert repo.criar_conjunto("sob a trava", "ana", AGORA) == "C" and vistos == [True]
    finally:
        repo.conn.set_trace_callback(None)
    inicio = next(i for i, q in enumerate(sqls) if q.strip().upper().startswith("BEGIN IMMEDIATE"))
    leituras = [i for i, q in enumerate(sqls) if re.search(r"SELECT\s+nome\s+FROM\s+conjuntos_termos", q, re.I)]
    assert leituras and all(i > inicio for i in leituras)                         # os nomes são lidos depois da trava


def test_cadastro_vazio_recusa(tmp_path):
    r = RepositorioSQLite(tmp_path / "vazio.db")
    try:
        with pytest.raises(CT.ErroCadastroTermos) as e:
            r.criar_conjunto("primeiro", "ana", AGORA)
        assert str(e.value) == M_SEM_CADASTRO
        assert r.conn.execute("SELECT COUNT(*) FROM conjuntos_termos").fetchone()[0] == 0 and not r.conn.in_transaction
        assert r.garantir_cadastro(INICIAIS, AGORA) is True                         # a carga inicial continua possível
    finally:
        r.fechar()


def test_falha_no_historico_desfaz(repo):
    repo.criar_conjunto("válido antes", "ana", AGORA)
    repo.conn.execute("CREATE TRIGGER falha BEFORE INSERT ON historico_termos BEGIN SELECT RAISE(ABORT, 'falhou'); END")
    repo.conn.commit()
    antes = _conjuntos(repo)
    with pytest.raises(sqlite3.DatabaseError):
        repo.criar_conjunto("outro", "ana", AGORA)
    assert _conjuntos(repo) == antes and not repo.conn.in_transaction


def test_usa_as_regras_do_dominio(repo, monkeypatch):
    monkeypatch.setattr(CT, "proxima_letra", lambda nomes: "Q")
    monkeypatch.setattr(CT, "limpar_descricao_conjunto", lambda texto: "limpa")
    assert repo.criar_conjunto("qualquer", "ana", AGORA) == "Q"
    assert _conjuntos(repo)[-1][:2] == ("Q", "limpa")


@pytest.mark.postgres
def test_no_postgres(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        r.garantir_cadastro(INICIAIS, AGORA)
        assert r.criar_conjunto("Termos de vigilância", "ana", AGORA) == "C"
        assert r.criar_termo("C", "termo do conjunto novo", "ana", AGORA) == "LC1"
        assert [c.nome for c in r.cadastro_termos()[1]] == ["A", "B", "C"]
        with pool.connection() as c:
            hist = c.execute("SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos "
                             "WHERE alvo = 'conjunto' AND acao = 'criar'").fetchall()
        assert [tuple(h) for h in hist] == [("conjunto", "C", "criar", None, "Termos de vigilância", "ana", AGORA)]
    finally:
        pool.close()


# ---------------------------------------------------------------- painel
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
    contas.definir_permissoes(gid, {"ver_painel"} | ({"editar_termos"} if sim else set()))


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _post(cli, **dados):
    return cli.post("/termos/novo-conjunto", data={"csrf": _csrf(cli), **dados}, follow_redirects=False)


def test_regra_da_rota():
    assert A.regra_explicita("POST", "/termos/novo-conjunto") == ("POST", "/termos/novo-conjunto", "editar_termos")


def test_formulario_so_para_quem_pode(p):
    cli, contas, ids, copia = p
    _dar(contas, False)
    _entrar(cli, "maria")
    assert FORM not in cli.get("/termos").text
    _dar(contas)
    t = cli.get("/termos").text
    assert t.count(FORM) == 1
    form = t.split(FORM)[1].split("</form>")[0]
    assert 'name="csrf" value="' in form
    assert '<label>Descrição do conjunto novo <input type="text" name="descricao" maxlength="200" required></label>' in form
    assert '<button type="submit" class="botao">Criar conjunto</button>' in form


def test_formulario_aparece_com_todos_os_conjuntos_arquivados(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE conjuntos_termos SET arquivado = 1")
    _entrar(cli, "maria")
    assert FORM in cli.get("/termos").text                                            # o caminho para sair desse estado


def test_sem_cadastro_nao_ha_formulario(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    _dar(contas)
    _entrar(cli, "maria")
    assert FORM not in cli.get("/termos").text


def test_criar_pela_pagina(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, descricao="  Termos de vigilância ")
    assert r.status_code == 303 and r.headers["location"] == "/termos"
    assert _sql(copia, "SELECT nome, descricao FROM conjuntos_termos WHERE nome = 'C'") == [("C", "Termos de vigilância")]
    assert _sql(copia, "SELECT usuario FROM historico_termos WHERE alvo = 'conjunto' AND acao = 'criar'") == [("maria",)]
    t = cli.get("/termos").text
    assert "<h2>Conjunto C</h2>" in t and '<option value="C">C</option>' in t


def test_criar_usa_o_metodo_do_repositorio(p, monkeypatch):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    vistos = []
    monkeypatch.setattr(RepositorioSQLite, "criar_conjunto", lambda self, d, us, ag: vistos.append((d, us)) or "Q")
    assert _post(cli, descricao="x").status_code == 303 and vistos == [("x", "maria")]


@pytest.mark.parametrize("descricao, msg", [("", M_OBRIGATORIA), ("x" * 201, M_LONGA)])
def test_recusado_mostra_o_motivo(p, descricao, msg):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    antes = _sql(copia, "SELECT * FROM conjuntos_termos")
    r = _post(cli, descricao=descricao)
    assert r.status_code == 400 and "Conjunto não gravado" in r.text and msg in r.text
    assert _sql(copia, "SELECT * FROM conjuntos_termos") == antes


@pytest.mark.parametrize("campos", [{}, {"descricao": ["a", "b"]}, {"descricao": "x" * 1001}])
def test_formulario_invalido(p, campos):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post("/termos/novo-conjunto", data={"csrf": _csrf(cli), **campos}, follow_redirects=False)
    assert r.status_code == 400 and "Formulário inválido." in r.text


def test_sem_permissao_recusado(p):
    cli, contas, ids, copia = p
    _dar(contas, False)
    _entrar(cli, "maria")
    antes = _sql(copia, "SELECT * FROM conjuntos_termos")
    assert _post(cli, descricao="x").status_code == 403 and _sql(copia, "SELECT * FROM conjuntos_termos") == antes


def test_sem_csrf_recusado(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post("/termos/novo-conjunto", data={"descricao": "x"}, follow_redirects=False)
    assert r.status_code in (400, 403) and _sql(copia, "SELECT COUNT(*) FROM conjuntos_termos") == [(2,)]


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
def test_fora_do_vies_nao_existe(demo, tmp_path, banco):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")
    r = cli.post("/termos/novo-conjunto", data={"csrf": _csrf(cli), "descricao": "x"}, follow_redirects=False)
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


def test_sem_banco_nada_grava(p):
    import os
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    csrf = _csrf(cli)
    os.remove(copia)
    r = cli.post("/termos/novo-conjunto", data={"csrf": csrf, "descricao": "x"}, follow_redirects=False)
    assert r.status_code == 503 and not os.path.exists(copia)


def test_limites_do_formulario_e_do_dominio(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, descricao="x" * 1000)                                       # passa o formulário, cai no domínio
    assert r.status_code == 400 and "Conjunto não gravado" in r.text and M_LONGA in r.text
    r = _post(cli, descricao="y" * 200)
    assert r.status_code == 303 and _sql(copia, "SELECT descricao FROM conjuntos_termos WHERE nome = 'C'") == [("y" * 200,)]


def test_formulario_logo_depois_do_de_termo(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    t = cli.get("/termos").text
    assert FORM in t
    i_termo = t.index('<form method="post" action="/termos/novo" class="termos-novo">')
    i_conj = t.index(FORM)
    assert i_termo < i_conj < t.index("<h2>Conjunto A")
    entre = t[t.index("</form>", i_termo) + len("</form>"):i_conj]
    # entre os dois formulários só a troca de cartão (cada cadastro no seu cartão, lado a lado)
    assert re.sub(r"\s+", "", entre) == '</section><sectionclass="cartao"id="novo-conjunto"><h2>Novoconjunto</h2>'
