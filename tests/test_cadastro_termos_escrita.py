"""Escrita do cadastro de termos do `vies` (D193, D201, D207): criar termo num conjunto ativo (código automático, nunca
reaproveitado), arquivar e reativar (nada é apagado), cada mudança com uma linha de histórico. Um texto igual (chave da D201) a uma consulta
livre temporária é recusado por enquanto; a promoção do temporário a termo padrão é outra fatia."""
import threading

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import cadastro_termos as CT
from dominio.modelos import Termo

AGORA = "2026-12-05T01:00:00+00:00"
DEPOIS = "2026-12-05T02:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial", "pt", "conjunto_A"), Termo("LA2", "polícia preditiva", "pt", "conjunto_A")),
            "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),)}


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "vies.db")
    r.garantir_cadastro(INICIAIS, AGORA)
    yield r
    r.fechar()


def _hist(repo):
    return [tuple(l) for l in repo.conn.execute(
        "SELECT alvo, codigo, acao, texto_antes, texto_depois, usuario, em FROM historico_termos WHERE acao != 'carga' "
        "ORDER BY historico_id")]


# ---------------------------------------------------------------- criar
def test_criar_termo_recebe_o_proximo_codigo_do_conjunto(repo):
    assert repo.criar_termo("A", "  viés algorítmico  ", "ana", DEPOIS) == "LA3"
    t = [x for x in repo.cadastro_termos()[0] if x.id == "LA3"][0]
    assert t == CT.TermoCadastro("LA3", "viés algorítmico", "pt", "conjunto_A", "A")
    assert repo.conn.execute("SELECT chave, criado_em FROM termos_cadastro WHERE codigo='LA3'").fetchone()[:] == (
        "vies algoritmico", DEPOIS)
    assert _hist(repo) == [("termo", "LA3", "criar", None, "viés algorítmico", "ana", DEPOIS)]


def test_codigo_nunca_e_reaproveitado(repo):
    repo.arquivar_termo("LA2", "ana", DEPOIS)
    assert repo.criar_termo("A", "novo um", "ana", DEPOIS) == "LA3"
    assert repo.criar_termo("A", "novo dois", "ana", DEPOIS) == "LA4"


@pytest.mark.parametrize("conjunto, texto, msg", [
    ("Z", "x", "Conjunto inexistente: Z."),
    ("a", "x", "Conjunto inexistente: a."),
    ("A", "", "O texto do termo é obrigatório."),
    ("A", "x" * 301, "O texto do termo passa de 300 caracteres."),
    ("A", "POLICIA  PREDITIVA", "Já existe um termo com este texto."),        # D207: caixa, acento e espaços
    ("B", "Polícia preditiva", "Já existe um termo com este texto."),         # repetido vale no banco inteiro
])
def test_criar_recusado_nada_muda(repo, conjunto, texto, msg):
    antes = repo.cadastro_termos()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo(conjunto, texto, "ana", DEPOIS)
    assert str(e.value) == msg
    assert repo.cadastro_termos() == antes and _hist(repo) == [] and not repo.conn.in_transaction


def test_conjunto_arquivado_nao_recebe_termo(repo):
    repo.conn.execute("UPDATE conjuntos_termos SET arquivado = 1 WHERE nome = 'B'")
    repo.conn.commit()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo("B", "x", "ana", DEPOIS)
    assert str(e.value) == "O conjunto B está arquivado."


def test_texto_igual_a_termo_arquivado_tambem_e_repetido(repo):
    repo.arquivar_termo("LA2", "ana", DEPOIS)
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo("A", "polícia preditiva", "ana", DEPOIS)
    assert str(e.value) == "Já existe um termo com este texto."


@pytest.mark.parametrize("arg", [None, 3, ["A"]])
def test_argumentos_de_tipo_errado(repo, arg):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo(arg, "x", "ana", DEPOIS)
    assert str(e.value) == f"Conjunto inexistente: {arg}."
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo("A", arg, "ana", DEPOIS)
    assert str(e.value) == "O texto do termo é obrigatório."
    assert _hist(repo) == [] and not repo.conn.in_transaction


@pytest.mark.parametrize("conjunto, texto, msg", [
    ("Z", "", "Conjunto inexistente: Z."),                               # o conjunto é conferido antes do texto
    ("B*", "POLICIA PREDITIVA", "Conjunto inexistente: B*."),
])
def test_ordem_das_conferencias(repo, conjunto, texto, msg):
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo(conjunto, texto, "ana", DEPOIS)
    assert str(e.value) == msg


def test_conjunto_arquivado_vem_antes_do_texto_repetido(repo):
    repo.conn.execute("UPDATE conjuntos_termos SET arquivado = 1 WHERE nome = 'B'")
    repo.conn.commit()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo("B", "polícia preditiva", "ana", DEPOIS)
    assert str(e.value) == "O conjunto B está arquivado."


@pytest.mark.parametrize("usuario, agora", [(None, DEPOIS), ("", DEPOIS), ("  ", DEPOIS), (["ana"], DEPOIS), ("ana", None),
                                            ("ana", ""), ("ana", ["x"])])
def test_usuario_e_data_invalidos(repo, usuario, agora):
    for chamada in (lambda: repo.criar_termo("A", "novo", usuario, agora), lambda: repo.arquivar_termo("LA1", usuario, agora),
                    lambda: repo.reativar_termo("LA1", usuario, agora)):
        with pytest.raises(CT.ErroCadastroTermos) as e:
            chamada()
        assert str(e.value) == "Usuário ou data inválidos."
    assert _hist(repo) == [] and not repo.conn.in_transaction


def test_codigos_do_conjunto_esgotados(repo):
    repo.conn.execute("INSERT INTO termos_cadastro VALUES ('LA999999999', 'ultimo', 'ultimo', 'pt', 'g', 'A', '', '', 0, ?)", (AGORA,))
    repo.conn.commit()
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo("A", "mais um", "ana", DEPOIS)
    assert str(e.value) == "Códigos do conjunto A esgotados."


@pytest.mark.postgres
def test_no_postgres_criar_e_arquivar(pg_url):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX
    from adaptadores.repositorio_postgres import RepositorioPostgres
    M.aplicar(pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        r.garantir_cadastro(INICIAIS, AGORA)
        assert r.criar_termo("A", "viés algorítmico", "ana", DEPOIS) == "LA3"
        assert r.arquivar_termo("LA3", "ana", DEPOIS) is True and r.arquivar_termo("LA3", "ana", DEPOIS) is False
        with pytest.raises(CT.ErroCadastroTermos):
            r.criar_termo("B", "VIES ALGORITMICO", "ana", DEPOIS)
    finally:
        pool.close()


# ---------------------------------------------------------------- texto igual a uma consulta livre (promoção: fatia F5c)
def test_texto_igual_a_consulta_livre_e_recusado_por_enquanto(repo):
    run = repo.iniciar_execucao("academico", "h", "{}", "teste00")
    lx = repo.registrar_termo_temporario("Policiamento Preditivo", run, AGORA)
    antes = (repo.cadastro_termos(), repo.termos_temporarios())
    with pytest.raises(CT.ErroCadastroTermos) as e:
        repo.criar_termo("A", "policiamento  preditivo", "ana", DEPOIS)
    assert str(e.value) == f"Este texto é o de uma consulta livre ({lx}); a promoção a termo padrão ainda não está disponível."
    assert (repo.cadastro_termos(), repo.termos_temporarios()) == antes and _hist(repo) == [] and not repo.conn.in_transaction


# ---------------------------------------------------------------- arquivar e reativar
def test_arquivar_e_reativar(repo):
    assert repo.arquivar_termo("LA2", "ana", DEPOIS) is True
    assert [t.arquivado for t in repo.cadastro_termos()[0] if t.id == "LA2"] == [True]
    assert repo.arquivar_termo("LA2", "ana", DEPOIS) is False                    # já arquivado: nada muda
    assert repo.reativar_termo("LA2", "rui", DEPOIS) is True
    assert repo.reativar_termo("LA2", "rui", DEPOIS) is False
    assert _hist(repo) == [("termo", "LA2", "arquivar", None, None, "ana", DEPOIS),
                           ("termo", "LA2", "reativar", None, None, "rui", DEPOIS)]


@pytest.mark.parametrize("codigo", ["LZ9", "la2", "", None, 7, ["LA2"]])
def test_arquivar_codigo_desconhecido(repo, codigo):
    for metodo in (repo.arquivar_termo, repo.reativar_termo):
        with pytest.raises(CT.ErroCadastroTermos) as e:
            metodo(codigo, "ana", DEPOIS)
        assert str(e.value) == f"Termo inexistente: {codigo}."
    assert _hist(repo) == [] and not repo.conn.in_transaction


def test_versao_muda_a_cada_mudanca(repo):
    v0 = repo.versao_cadastro()
    repo.criar_termo("A", "x novo", "ana", DEPOIS)
    v1 = repo.versao_cadastro()
    repo.arquivar_termo("LA3", "ana", DEPOIS)
    v2 = repo.versao_cadastro()
    assert len({v0, v1, v2}) == 3


def test_criacao_concorrente_gera_codigos_distintos(tmp_path):
    caminho = tmp_path / "vies.db"
    r = RepositorioSQLite(caminho)
    r.garantir_cadastro(INICIAIS, AGORA)
    r.fechar()
    codigos, erros = [], []

    def trabalho(i):
        x = RepositorioSQLite(caminho)
        try:
            codigos.append(x.criar_termo("A", f"termo concorrente {i}", "ana", DEPOIS))
        except BaseException as e:      # noqa: BLE001
            erros.append(e)
        finally:
            x.fechar()
    ts = [threading.Thread(target=trabalho, args=(i,)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert erros == [] and sorted(codigos) == ["LA3", "LA4", "LA5", "LA6"]
