"""Corrigir o texto de um termo do cadastro do `vies` (plano do RD33, seção 1; D193): o código não muda, o texto novo passa
pelas mesmas regras de um termo novo (repetido pela chave da D201, contra os outros termos), a mudança entra no histórico
com o texto antes e o depois, e os compostos do termo guardam o próprio texto. Um texto igual ao de uma consulta livre é
recusado: a promoção vale só para um termo novo. Quem tem `editar_termos` corrige pela página do termo."""
import re
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio import cadastro_termos as CT
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T11:00:00+00:00"
DEPOIS = "2026-12-05T11:05:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"),
                  Termo("LA2", "policiamento preditivo", "pt", "conjunto_A")),
            "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),)}
T_PERM = "Criar, corrigir, arquivar e reativar termos, criar, corrigir, arquivar, reativar e apagar (se vazios) conjuntos e dispensar consultas livres do cadastro de busca do banco vies"
FORM = '<form method="post" action="/termos/LA1/corrigir" class="termos-corrigir">'


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "vies.db")
    r.garantir_cadastro(INICIAIS, AGORA)
    yield r
    r.fechar()


def _termos(repo):
    return [tuple(x) for x in repo.conn.execute("SELECT codigo, texto, chave, arquivado FROM termos_cadastro ORDER BY codigo")]


def _hist(repo):
    return [tuple(x) for x in repo.conn.execute(
        "SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos WHERE acao != 'carga' "
        "ORDER BY historico_id")]


# ---------------------------------------------------------------- permissão
def test_texto_da_permissao():
    assert A.PERMISSOES["editar_termos"] == T_PERM


def test_regra_da_rota():
    assert A.regra_explicita("POST", "/termos/LA1/corrigir") == ("POST", "/termos/{codigo}/corrigir", "editar_termos")


# ---------------------------------------------------------------- repositório
def test_corrigir_grava_e_registra(repo):
    assert repo.corrigir_termo("LA1", "  inteligência artificial generativa ", "ana", DEPOIS) is True
    assert _termos(repo)[0] == ("LA1", "inteligência artificial generativa", "inteligencia artificial generativa", 0)
    assert _hist(repo) == [("termo", "LA1", "corrigir", "inteligência artificial", "inteligência artificial generativa", "ana", DEPOIS)]
    assert not repo.conn.in_transaction


def test_correcao_so_de_caixa_e_aceita(repo):
    assert repo.corrigir_termo("LA1", "Inteligência Artificial", "ana", DEPOIS) is True             # mesma chave: é ele mesmo
    assert _termos(repo)[0][:3] == ("LA1", "Inteligência Artificial", "inteligencia artificial")


def test_mesmo_texto_nao_muda_nada(repo):
    antes = (_termos(repo), _hist(repo))
    assert repo.corrigir_termo("LA1", " inteligência artificial ", "ana", DEPOIS) is False          # igual depois de limpo
    assert (_termos(repo), _hist(repo)) == antes and not repo.conn.in_transaction


def test_termo_arquivado_tambem_se_corrige(repo):
    repo.arquivar_termo("LA2", "ana", AGORA)
    assert repo.corrigir_termo("LA2", "policiamento preditivo algorítmico", "ana", DEPOIS) is True
    assert _termos(repo)[1][1:] == ("policiamento preditivo algorítmico", "policiamento preditivo algoritmico", 1)


@pytest.mark.parametrize("codigo, texto, msg", [
    ("LZ9", "x", "Termo inexistente: LZ9."),
    ("LX1", "x", "Termo inexistente: LX1."),                                    # consulta livre não é termo do cadastro
    (None, "x", "Termo inexistente: None."),
    (["LA1"], "x", "Termo inexistente: ['LA1']."),
    ("LA1", "", "O texto do termo é obrigatório."),
    ("LA1", "   ", "O texto do termo é obrigatório."),
    ("LA1", None, "O texto do termo é obrigatório."),
    ("LA1", "x" * 301, "O texto do termo passa de 300 caracteres."),
    ("LA1", "a\nb", "O texto do termo não pode ter quebra de linha nem caractere de controle."),
    ("LA1", "RECONHECIMENTO  facial", "Já existe um termo com este texto."),     # D201: outro termo, outro conjunto
    ("LA1", "Policiamento Preditivo", "Já existe um termo com este texto."),
])
def test_recusado_nada_muda(repo, codigo, texto, msg):
    repo.corrigir_termo("LA1", "texto válido antes", "ana", AGORA)                       # uma chamada válida antes
    antes = (_termos(repo), _hist(repo))
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo(codigo, texto, "ana", DEPOIS)
    assert str(e.value) == msg and (_termos(repo), _hist(repo)) == antes and not repo.conn.in_transaction


def test_inexistente_vem_antes_do_texto(repo):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo("LZ9", "", "ana", DEPOIS)
    assert str(e.value) == "Termo inexistente: LZ9."


def test_texto_de_consulta_livre_e_recusado(repo):
    run = repo.iniciar_execucao("academico", "h", "{}", "teste00")
    lx = repo.registrar_termo_temporario("Vigilância Algorítmica", run, AGORA)
    antes = (_termos(repo), _hist(repo), repo.termos_temporarios())
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo("LA1", "vigilancia  algoritmica", "ana", DEPOIS)
    assert str(e.value) == f"Este texto é o de uma consulta livre ({lx}); crie um termo novo com ele para promovê-la."
    assert (_termos(repo), _hist(repo), repo.termos_temporarios()) == antes and not repo.conn.in_transaction


def test_texto_de_consulta_ja_promovida_cai_no_repetido(repo):
    run = repo.iniciar_execucao("academico", "h", "{}", "teste00")
    repo.registrar_termo_temporario("vigilância algorítmica", run, AGORA)
    repo.criar_termo("B", "vigilância algorítmica", "ana", AGORA)                       # promove o LX1 a LB2
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo("LA1", "Vigilância Algorítmica", "ana", DEPOIS)
    assert str(e.value) == "Já existe um termo com este texto."


def test_termo_vindo_de_consulta_livre_nao_se_corrige(repo):
    run = repo.iniciar_execucao("academico", "h", "{}", "teste00")
    lx = repo.registrar_termo_temporario("vigilância algorítmica", run, AGORA)
    novo = repo.criar_termo("B", "vigilância algorítmica", "ana", AGORA)               # promove o LX
    antes = (_termos(repo), _hist(repo))
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo(novo, "reconhecimento de placas", "ana", DEPOIS)
    assert str(e.value) == (f"O termo {novo} veio da consulta livre {lx} e não pode ter o texto corrigido; "
                            "crie um termo novo com o texto certo.")
    assert (_termos(repo), _hist(repo)) == antes and not repo.conn.in_transaction
    for texto in ("vigilância algorítmica", ""):                                       # nem o mesmo texto, nem texto vazio
        with pytest.raises(CT.ErroCadastroTermos) as e:
            repo.corrigir_termo(novo, texto, "ana", DEPOIS)
        assert str(e.value).startswith(f"O termo {novo} veio da consulta livre {lx}")


def test_so_caixa_nao_confere_consulta_livre_de_mesma_chave(repo):
    repo.arquivar_termo("LA2", "ana", AGORA)
    repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) "
                      "VALUES ('LX1', 'policiamento preditivo', 'policiamento preditivo', 'r', ?)", (AGORA,))
    repo.conn.commit()
    assert repo.corrigir_termo("LA2", "Policiamento Preditivo", "ana", DEPOIS) is True         # a chave não muda


def test_repetido_vem_antes_da_consulta_livre(repo):
    repo.arquivar_termo("LA2", "ana", AGORA)
    repo.conn.execute("INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) "
                      "VALUES ('LX1', 'policiamento preditivo', 'policiamento preditivo', 'r', ?)", (AGORA,))
    repo.conn.commit()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo("LA1", "policiamento preditivo", "ana", DEPOIS)
    assert str(e.value) == "Já existe um termo com este texto."


def test_composto_tambem_se_corrige(repo):
    repo.conn.execute("INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, pai, variante, criado_em) "
                      "VALUES ('LA3', 'ia segurança', 'ia seguranca', 'pt', 'conjunto_A', 'A', 'LA1', 'A', ?)", (AGORA,))
    repo.conn.commit()
    assert repo.corrigir_termo("LA3", "ia e segurança pública", "ana", DEPOIS) is True
    assert repo.conn.execute("SELECT texto, pai, variante FROM termos_cadastro WHERE codigo = 'LA3'").fetchone()[:] == (
        "ia e segurança pública", "LA1", "A")


def test_composto_guarda_o_proprio_texto(repo):
    repo.conn.execute("INSERT INTO termos_cadastro (codigo, texto, chave, idioma, grupo, conjunto, pai, variante, criado_em) "
                      "VALUES ('LA3', 'inteligência artificial segurança pública', 'inteligencia artificial seguranca publica', "
                      "'pt', 'conjunto_A', 'A', 'LA1', 'A', ?)", (AGORA,))
    repo.conn.commit()
    repo.corrigir_termo("LA1", "IA", "ana", DEPOIS)
    assert repo.conn.execute("SELECT texto, pai FROM termos_cadastro WHERE codigo = 'LA3'").fetchone()[:] == (
        "inteligência artificial segurança pública", "LA1")


@pytest.mark.parametrize("usuario, agora", [(None, DEPOIS), ("", DEPOIS), ("  ", DEPOIS), (["ana"], DEPOIS), ("ana", None),
                                            ("ana", ""), ("ana", ["x"])])
def test_usuario_e_data_invalidos(repo, usuario, agora):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.corrigir_termo("LZ9", "x", usuario, agora)                                  # vem antes do código
    assert str(e.value) == "Usuário ou data inválidos." and _hist(repo) == []


def test_falha_no_historico_desfaz(repo):
    repo.corrigir_termo("LA1", "válido antes", "ana", AGORA)
    repo.conn.execute("CREATE TRIGGER falha BEFORE INSERT ON historico_termos BEGIN SELECT RAISE(ABORT, 'falhou'); END")
    repo.conn.commit()
    antes = _termos(repo)
    with pytest.raises(sqlite3.DatabaseError):
        repo.corrigir_termo("LA1", "outro texto", "ana", DEPOIS)
    assert _termos(repo) == antes and not repo.conn.in_transaction


def test_le_sob_a_trava_e_usa_o_dominio(repo, monkeypatch):
    vistos = []
    real = CT.limpar_texto_termo
    monkeypatch.setattr(CT, "limpar_texto_termo",
                        lambda t, outros, frase_exata=False: (lambda lista: vistos.append((repo.conn.in_transaction, sorted(lista)))
                                                                  or real(t, lista))(list(outros)))
    sqls = []
    repo.conn.set_trace_callback(sqls.append)
    try:
        assert repo.corrigir_termo("LA1", "nova redação", "ana", DEPOIS) is True
    finally:
        repo.conn.set_trace_callback(None)
    assert vistos == [(True, ["policiamento preditivo", "reconhecimento facial"])]           # os outros termos, sem ele
    inicio = next(i for i, q in enumerate(sqls) if q.strip().upper().startswith("BEGIN IMMEDIATE"))
    leituras = [i for i, q in enumerate(sqls) if re.search(r"FROM\s+termos_cadastro", q, re.I) and q.lstrip().upper().startswith("SELECT")]
    assert leituras and all(i > inicio for i in leituras)


def test_versao_do_cadastro_muda(repo):
    v = repo.versao_cadastro()
    repo.corrigir_termo("LA1", "nova redação", "ana", DEPOIS)
    assert repo.versao_cadastro() != v                                                   # pedido pendente é recusado (F276)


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
        assert r.corrigir_termo("LA1", "IA generativa", "ana", DEPOIS) is True
        assert [t.texto for t in r.cadastro_termos()[0] if t.id == "LA1"] == ["IA generativa"]
        with pool.connection() as c:
            hist = c.execute("SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos "
                             "WHERE acao = 'corrigir'").fetchall()
        assert [tuple(h) for h in hist] == [("termo", "LA1", "corrigir", "inteligência artificial", "IA generativa", "ana", DEPOIS)]
        with pytest.raises(CT.ErroCadastroTermos):
            r.corrigir_termo("LA1", "Reconhecimento Facial", "ana", DEPOIS)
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


def _post(cli, url="/termos/LA1/corrigir", **dados):
    return cli.post(url, data={"csrf": _csrf(cli), **dados}, follow_redirects=False)


def test_formulario_so_para_quem_pode(p):
    cli, contas, ids, copia = p
    _dar(contas, False)
    _entrar(cli, "maria")
    assert FORM not in cli.get("/termos/LA1").text
    _dar(contas)
    t = cli.get("/termos/LA1").text
    assert t.count(FORM) == 1
    form = t.split(FORM)[1].split("</form>")[0]
    assert 'name="csrf" value="' in form
    assert ('<label>Texto do termo <input type="text" name="texto" value="inteligência artificial" maxlength="300" required>'
            '</label>') in form
    assert '<button type="submit" class="botao">Corrigir texto</button>' in form
    i_voltar = t.index('<p><a href="/termos">Voltar aos termos</a></p>')
    assert i_voltar < t.index(FORM) < t.index("<h2>Artigos")                          # entre o "Voltar" e os artigos


def test_valor_do_campo_escapado(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE termos_cadastro SET texto = '\"<b>x</b>' WHERE codigo = 'LA1'")
    _entrar(cli, "maria")
    t = cli.get("/termos/LA1").text
    assert 'value="&#34;&lt;b&gt;x&lt;/b&gt;"' in t or 'value="&quot;&lt;b&gt;x&lt;/b&gt;"' in t


def test_consulta_livre_nao_tem_formulario(p):
    cli, contas, ids, copia = p
    _dar(contas)
    r = RepositorioSQLite(copia)
    try:
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        lx = r.registrar_termo_temporario("consulta livre", run, AGORA)
    finally:
        r.fechar()
    _entrar(cli, "maria")
    t = cli.get(f"/termos/{lx}").text
    assert 'class="termos-corrigir"' not in t


def test_corrigir_pela_pagina(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, texto=" IA generativa ")
    assert r.status_code == 303 and r.headers["location"] == "/termos/LA1"
    assert _sql(copia, "SELECT texto FROM termos_cadastro WHERE codigo = 'LA1'") == [("IA generativa",)]
    assert _sql(copia, "SELECT usuario FROM historico_termos WHERE acao = 'corrigir'") == [("maria",)]
    assert "<p class=\"sub\">IA generativa</p>" in cli.get("/termos/LA1").text


def test_mesmo_texto_volta_sem_gravar(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, texto="inteligência artificial")
    assert r.status_code == 303 and r.headers["location"] == "/termos/LA1"
    assert _sql(copia, "SELECT COUNT(*) FROM historico_termos WHERE acao = 'corrigir'") == [(0,)]


def test_usa_o_metodo_do_repositorio(p, monkeypatch):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    vistos = []
    monkeypatch.setattr(RepositorioSQLite, "corrigir_termo", lambda self, cod, tx, us, ag: vistos.append((cod, tx, us)) or True)
    assert _post(cli, texto="x").status_code == 303 and vistos == [("LA1", "x", "maria")]


@pytest.mark.parametrize("url, texto, msg", [
    ("/termos/LA1/corrigir", "reconhecimento facial", "Já existe um termo com este texto."),
    ("/termos/LA1/corrigir", "", "O texto do termo é obrigatório."),
    ("/termos/LZ9/corrigir", "x", "Termo inexistente: LZ9."),
])
def test_recusado_mostra_o_motivo(p, url, texto, msg):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    antes = _sql(copia, "SELECT * FROM termos_cadastro")
    r = _post(cli, url, texto=texto)
    assert r.status_code == 400 and "Termo não gravado" in r.text and msg in r.text
    assert _sql(copia, "SELECT * FROM termos_cadastro") == antes


@pytest.mark.parametrize("campos", [{}, {"texto": ["a", "b"]}, {"texto": "x" * 1001}])
def test_formulario_invalido(p, campos):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post("/termos/LA1/corrigir", data={"csrf": _csrf(cli), **campos}, follow_redirects=False)
    assert r.status_code == 400 and "Formulário inválido." in r.text


def test_sem_permissao_recusado(p):
    cli, contas, ids, copia = p
    _dar(contas, False)
    _entrar(cli, "maria")
    antes = _sql(copia, "SELECT * FROM termos_cadastro")
    assert _post(cli, texto="x").status_code == 403 and _sql(copia, "SELECT * FROM termos_cadastro") == antes


def test_sem_csrf_recusado(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = cli.post("/termos/LA1/corrigir", data={"texto": "x"}, follow_redirects=False)
    assert r.status_code in (400, 403) and _sql(copia, "SELECT texto FROM termos_cadastro WHERE codigo = 'LA1'") == [
        ("inteligência artificial",)]


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
def test_fora_do_vies_nao_existe(demo, tmp_path, banco):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")
    r = cli.post("/termos/LA1/corrigir", data={"csrf": _csrf(cli), "texto": "x"}, follow_redirects=False)
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


def test_termo_arquivado_tem_formulario(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _sql(copia, "UPDATE termos_cadastro SET arquivado = 1 WHERE codigo = 'LA1'")
    _entrar(cli, "maria")
    assert FORM in cli.get("/termos/LA1").text


def test_limite_do_formulario_e_do_dominio(p):
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    r = _post(cli, texto="x" * 1000)                                            # passa o formulário, cai no domínio
    assert r.status_code == 400 and "O texto do termo passa de 300 caracteres." in r.text


def test_termo_vindo_de_consulta_livre_sem_formulario(p):
    cli, contas, ids, copia = p
    _dar(contas)
    r = RepositorioSQLite(copia)
    try:
        run = r.iniciar_execucao("academico", "h", "{}", "teste00")
        r.registrar_termo_temporario("vigilância algorítmica", run, AGORA)
        novo = r.criar_termo("B", "vigilância algorítmica", "ana", AGORA)
    finally:
        r.fechar()
    _entrar(cli, "maria")
    assert 'class="termos-corrigir"' not in cli.get(f"/termos/{novo}").text
    assert FORM in cli.get("/termos/LA1").text


def test_pagina_consulta_a_origem_uma_vez(p, monkeypatch):
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    cli, contas, ids, copia = p
    _dar(contas)
    _entrar(cli, "maria")
    vistos = []
    real = LeituraPainelSQLite.consulta_de_origem
    monkeypatch.setattr(LeituraPainelSQLite, "consulta_de_origem", lambda self, cod: vistos.append(cod) or real(self, cod))
    cli.get("/termos/LA1")
    assert vistos == ["LA1"]
