"""Pendentes da matriz numa regra só: a seleção dos artigos sem documento e a última tentativa ficam em funções do
módulo do repositório, usadas pelo repositório e pela leitura do painel; as linhas da planilha saem de uma função da
aplicação, usada pela linha de comando e pronta para a página de pendentes."""
import argparse
import hashlib

import pytest

import main
from adaptadores import repositorio_sqlite as RS
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as matriz_app
from config import settings as S

T = "2026-11-01T00:00:00+00:00"


def _triar(r, item, tipo, status="elegivel", valido=1):
    r._inserir("triagem_escopo", run_id=r.run, fonte="artigo", item_id=item, uf="", status=status, valido=valido,
               criado_em=T, tipo_fonte=tipo)
    r.conn.commit()


def _humano(r, item, decisao):
    r._inserir("triagem", artigo_id=item, decisao=decisao, revisor="ana", revisado_em=T)
    r.conn.commit()


def _tentativa(r, item, erro, status, quando, n):
    r._inserir("chamadas", run_id=r.run, etapa="matriz_documento", provedor="falso", operacao="baixar", alvo_tipo="artigo",
               alvo_id=str(item), parametros_json="{}", chave_idempotencia=f"t{item}-{n}", requisitado_em=quando,
               http_status=status, sucesso=0 if erro else 1, tentativas=1, erro=erro)
    r.conn.commit()


def _povoar(r):
    for i in range(1, 12):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", link=None if i == 11 else f"https://x/{i}")
    r.conn.commit()
    r.run = r.iniciar_execucao("triagem-escopo", "h", "{}", None)
    _triar(r, 1, "Artigo científico")                                   # nunca tentado: pendente
    _triar(r, 2, "Livro")                                               # outro tipo, sem documento: pendente
    #   3: sem triagem: fora
    _triar(r, 4, "Artigo científico")
    r.salvar_documento_artigo(4, "pdf", "envio", "a4", "s4", [(1, "Texto.")], "pypdf")   # com documento: fora
    _triar(r, 5, "TCC", status="excluido")                              # excluído pelo modelo: fora
    _triar(r, 6, "Artigo científico"); _humano(r, 6, "excluir")         # excluído por pessoa: fora
    _triar(r, 7, "Artigo científico", status="excluido"); _humano(r, 7, "incluir")       # incluído por pessoa: pendente
    _triar(r, 8, "Dissertação")
    _tentativa(r, 8, "HTTP 403", 403, "2026-11-27T10:00:00+00:00", 1)
    _tentativa(r, 8, "falha: http_404", 404, "2026-11-01T10:00:00+00:00", 2)            # gravada depois: vale esta
    _triar(r, 9, "Artigo científico")
    _tentativa(r, 9, None, 200, "2026-11-28T10:00:00+00:00", 1)         # abriu, mas não rendeu documento
    _triar(r, 10, "Artigo científico", valido=0)                        # só triagem inválida: sem tipo, fora
    _triar(r, 11, "TCC")                                                # sem link: pendente


@pytest.fixture
def banco(tmp_path):
    caminho = tmp_path / "b.db"
    r = RepositorioSQLite(caminho)
    _povoar(r)
    yield caminho, r
    r.conn.close()


TENT_8 = {"requisitado_em": "2026-11-01T10:00:00+00:00", "http_status": 404, "erro": "falha: http_404"}
TENT_9 = {"requisitado_em": "2026-11-28T10:00:00+00:00", "http_status": 200, "erro": None}


# ---------------------------------------------------------------- leitura do painel = repositório
@pytest.mark.parametrize("kwargs, esperado", [
    ({}, [1, 2, 7, 11]),
    ({"repetir": True}, [1, 2, 7, 8, 9, 11]),
    ({"repetir": True, "limite": 2}, [1, 2]),
    ({"repetir": True, "ids": [11, 8, 3, 4, 99]}, [8, 11]),
    ({"ids": [8, 9]}, []),
    ({"repetir": True, "ids": [11, 11, 8, 11]}, [8, 11]),
    ({"repetir": True, "ids": [3, 4, 11, 8, 1], "limite": 2}, [1, 8]),      # o limite vale depois de todos os filtros
    ({"ids": []}, []),
])
def test_selecao_igual_na_leitura_e_no_repositorio(banco, kwargs, esperado):
    caminho, repo = banco
    lido = LeituraPainelSQLite(caminho).artigos_para_buscar_documento(**kwargs)
    assert [a["artigo_id"] for a in lido] == esperado
    assert lido == repo.artigos_para_buscar_documento(**kwargs)


def test_formato_das_linhas_da_selecao(banco):
    caminho, _ = banco
    lido = LeituraPainelSQLite(caminho).artigos_para_buscar_documento(repetir=True)
    assert lido[0] == {"artigo_id": 1, "titulo": "Artigo 1", "link": "https://x/1"}
    assert lido[-1] == {"artigo_id": 11, "titulo": "Artigo 11", "link": None}


@pytest.mark.parametrize("ids, esperado", [
    ([8, 9, 1, 99], {8: TENT_8, 9: TENT_9}),
    ([9223372036854775807], {}),
    ([8, 8], {8: TENT_8}),
    ([], {}),
])
def test_ultima_tentativa_igual_na_leitura_e_no_repositorio(banco, ids, esperado):
    caminho, repo = banco
    assert LeituraPainelSQLite(caminho).ultima_tentativa_documento(ids) == esperado
    assert repo.ultima_tentativa_documento(ids) == esperado


@pytest.mark.parametrize("limite", [0, -1, True, 1.0, "1"])
def test_limite_invalido_na_leitura(banco, limite):
    caminho, _ = banco
    with pytest.raises(ValueError, match="^O limite deve ser um inteiro positivo.$"):
        LeituraPainelSQLite(caminho).artigos_para_buscar_documento(limite=limite)


@pytest.mark.parametrize("ids", [[0], [-1], [True], ["1"], [1.0], [None]])
def test_id_invalido_na_leitura(banco, ids):
    caminho, _ = banco
    with pytest.raises(ValueError, match=r"^ID de artigo inválido: "):
        LeituraPainelSQLite(caminho).ultima_tentativa_documento(ids)


def test_banco_ausente_nao_cria_arquivo(tmp_path):
    leitura = LeituraPainelSQLite(tmp_path / "nao.db")
    assert leitura.artigos_para_buscar_documento(repetir=True) == []
    assert leitura.ultima_tentativa_documento([1]) == {}
    assert not (tmp_path / "nao.db").exists()


@pytest.mark.parametrize("grande", [9223372036854775808, 10 ** 5000], ids=["2**63", "10**5000"])
def test_id_acima_do_inteiro_do_banco(banco, grande):
    caminho, repo = banco
    for chamar in (LeituraPainelSQLite(caminho).ultima_tentativa_documento, repo.ultima_tentativa_documento):
        with pytest.raises(ValueError) as e:
            chamar([1, grande])
        assert str(e.value) == "ID de artigo inválido: acima de 9223372036854775807"


@pytest.mark.parametrize("ids, mensagem", [
    ([0], "ID de artigo inválido: 0"), ([-1], "ID de artigo inválido: -1"), ([True], "ID de artigo inválido: True"),
    (["1"], "ID de artigo inválido: '1'"), ([1.0], "ID de artigo inválido: 1.0"), ([None], "ID de artigo inválido: None"),
    ([1, "x", 0], "ID de artigo inválido: 'x'"),                            # o primeiro inválido, na ordem da entrada
    ([9223372036854775808, 0], "ID de artigo inválido: acima de 9223372036854775807"),
    ([0, 9223372036854775808], "ID de artigo inválido: 0"),
])
def test_funcao_do_modulo_recusa_ids_sem_consultar(banco, ids, mensagem):
    _, repo = banco
    consultas = []
    repo.conn.set_trace_callback(consultas.append)
    try:
        with pytest.raises(ValueError) as e:
            RS.ultima_tentativa_documento_em(repo.conn, ids)
    finally:
        repo.conn.set_trace_callback(None)
    assert str(e.value) == mensagem and consultas == []


def test_validacao_vale_mesmo_sem_o_banco(tmp_path):
    leitura = LeituraPainelSQLite(tmp_path / "nao.db")
    with pytest.raises(ValueError, match="^O limite deve ser um inteiro positivo.$"):
        leitura.artigos_para_buscar_documento(limite=0)
    with pytest.raises(ValueError, match=r"^ID de artigo inválido: 0$"):
        leitura.ultima_tentativa_documento([0])
    assert not (tmp_path / "nao.db").exists()


def test_funcoes_do_modulo_validam_antes_de_consultar(banco):
    _, repo = banco
    consultas = []
    repo.conn.set_trace_callback(consultas.append)
    try:
        with pytest.raises(ValueError, match="^O limite deve ser um inteiro positivo.$"):
            RS.artigos_para_buscar_documento_em(repo.conn, limite=0)
        with pytest.raises(ValueError, match=r"^ID de artigo inválido: acima de 9223372036854775807$"):
            RS.ultima_tentativa_documento_em(repo.conn, [1, 9223372036854775808])
        assert RS.ultima_tentativa_documento_em(repo.conn, []) == {}
    finally:
        repo.conn.set_trace_callback(None)
    assert consultas == []
    assert [a["artigo_id"] for a in RS.artigos_para_buscar_documento_em(repo.conn, repetir=True)] == [1, 2, 7, 8, 9, 11]
    assert RS.ultima_tentativa_documento_em(repo.conn, [9, 8]) == {9: TENT_9, 8: TENT_8}


def test_banco_sem_as_tabelas_da_matriz(tmp_path):
    import sqlite3
    caminho = tmp_path / "velho.db"
    with sqlite3.connect(caminho) as c:
        c.execute("CREATE TABLE artigos (artigo_id INTEGER PRIMARY KEY, titulo TEXT, link TEXT)")
        c.execute("INSERT INTO artigos VALUES (1, 'A', NULL)")
    leitura = LeituraPainelSQLite(caminho)
    assert leitura.artigos_para_buscar_documento(repetir=True) == []
    assert leitura.ultima_tentativa_documento([1]) == {}


def test_leitura_nao_altera_o_banco(banco):
    caminho, repo = banco
    repo.conn.close()
    antes = hashlib.sha256(caminho.read_bytes()).hexdigest()
    leitura = LeituraPainelSQLite(caminho)
    leitura.artigos_para_buscar_documento(repetir=True)
    leitura.ultima_tentativa_documento([8, 9])
    assert hashlib.sha256(caminho.read_bytes()).hexdigest() == antes


def test_uma_conexao_de_leitura_por_chamada_e_a_mesma_vai_para_o_modulo(banco, monkeypatch):
    caminho, _ = banco
    leitura = LeituraPainelSQLite(caminho)
    original = LeituraPainelSQLite._conexao_somente_leitura
    abertas, recebidas = [], []

    @__import__("contextlib").contextmanager
    def espiao(self):
        with original(self) as conn:
            abertas.append(conn)
            yield conn

    sel, tent = RS.artigos_para_buscar_documento_em, RS.ultima_tentativa_documento_em
    monkeypatch.setattr(LeituraPainelSQLite, "_conexao_somente_leitura", espiao)
    monkeypatch.setattr(RS, "artigos_para_buscar_documento_em", lambda conn, *a, **k: recebidas.append(conn) or sel(conn, *a, **k))
    monkeypatch.setattr(RS, "ultima_tentativa_documento_em", lambda conn, ids: recebidas.append(conn) or tent(conn, ids))
    leitura.artigos_para_buscar_documento(repetir=True)
    assert len(abertas) == 1 and recebidas == abertas
    leitura.ultima_tentativa_documento([8])
    assert len(abertas) == 2 and recebidas[1] is abertas[1]


# ---------------------------------------------------------------- uma regra só: as funções do módulo
def test_repositorio_e_leitura_usam_a_selecao_do_modulo(banco, monkeypatch):
    caminho, repo = banco
    vistos = []

    def falsa(conn, limite=None, ids=None, repetir=False):
        vistos.append((limite, ids, repetir))
        return [{"artigo_id": 42, "titulo": "X", "link": None}]

    monkeypatch.setattr(RS, "artigos_para_buscar_documento_em", falsa)
    assert repo.artigos_para_buscar_documento(limite=3, ids=[1], repetir=True) == [{"artigo_id": 42, "titulo": "X", "link": None}]
    assert LeituraPainelSQLite(caminho).artigos_para_buscar_documento(repetir=True) == [{"artigo_id": 42, "titulo": "X", "link": None}]
    assert vistos == [(3, [1], True), (None, None, True)]


def test_repositorio_e_leitura_usam_a_tentativa_do_modulo(banco, monkeypatch):
    caminho, repo = banco
    vistos = []
    monkeypatch.setattr(RS, "ultima_tentativa_documento_em", lambda conn, ids: vistos.append(list(ids)) or {7: {"erro": "z"}})
    assert repo.ultima_tentativa_documento([7]) == {7: {"erro": "z"}}
    assert LeituraPainelSQLite(caminho).ultima_tentativa_documento([7, 1]) == {7: {"erro": "z"}}
    assert vistos == [[7], [7, 1]]


# ---------------------------------------------------------------- aplicação: as linhas dos pendentes
class _Fonte:
    def __init__(self, sel, tent):
        self.sel, self.tent, self.pedidos = sel, tent, []

    def artigos_para_buscar_documento(self, limite=None, ids=None, repetir=False):
        self.pedidos.append(("selecao", limite, ids, repetir))
        return self.sel

    def ultima_tentativa_documento(self, ids):
        self.pedidos.append(("tentativas", list(ids)))
        return self.tent


def test_linhas_dos_pendentes():
    fonte = _Fonte([{"artigo_id": 3, "titulo": "T3", "link": "https://x/3"}, {"artigo_id": 5, "titulo": "T5", "link": None}],
                   {5: TENT_8, 99: TENT_9})
    assert matriz_app.pendentes_de_documento(fonte) == [
        {"artigo_id": 3, "titulo": "T3", "link": "https://x/3", "tentativa": None},
        {"artigo_id": 5, "titulo": "T5", "link": None, "tentativa": TENT_8},
    ]
    assert fonte.pedidos == [("selecao", None, None, True), ("tentativas", [3, 5])]


def test_sem_pendentes_uma_consulta_de_cada():
    fonte = _Fonte([], {})
    assert matriz_app.pendentes_de_documento(fonte) == []
    assert fonte.pedidos == [("selecao", None, None, True), ("tentativas", [])]


def test_linhas_pela_leitura_do_painel(banco):
    caminho, repo = banco
    lido = matriz_app.pendentes_de_documento(LeituraPainelSQLite(caminho))
    assert lido == matriz_app.pendentes_de_documento(repo)
    assert [(x["artigo_id"], x["tentativa"]) for x in lido] == [(1, None), (2, None), (7, None), (8, TENT_8), (9, TENT_9), (11, None)]


def test_comando_usa_a_funcao_da_aplicacao(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(S, "OUT_DIR", tmp_path)
    vistos = []
    linhas = [{"artigo_id": 9, "titulo": "Nove", "link": None, "tentativa": None}]
    monkeypatch.setattr(matriz_app, "pendentes_de_documento", lambda fonte: vistos.append(fonte) or linhas)

    class _Fab:
        repo = object()

    main.matriz_pendentes(argparse.Namespace(banco="vies", saida=None), _Fab())
    assert vistos == [_Fab.repo]
    assert capsys.readouterr().out.strip() == f"Planilha com 1 artigos sem documento: {tmp_path / 'matriz_pendentes_vies.xlsx'}"


# ---------------------------------------------------------------- PostgreSQL: a leitura herdada dá o mesmo resultado
@pytest.fixture
def bancos_pg(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    caminho = tmp_path / "vies.db"
    r = RepositorioSQLite(caminho)
    _povoar(r)
    r.conn.close()
    M.aplicar(pg_url)
    I.importar(caminho, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        yield LeituraPainelSQLite(caminho), LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
    finally:
        pool.close()


@pytest.mark.postgres
def test_mesmo_resultado_no_postgres(bancos_pg):
    sqlite, postgres = bancos_pg
    for kwargs in ({}, {"repetir": True}, {"repetir": True, "limite": 2}, {"repetir": True, "ids": [11, 8, 3]}):
        assert postgres.artigos_para_buscar_documento(**kwargs) == sqlite.artigos_para_buscar_documento(**kwargs)
    assert postgres.ultima_tentativa_documento([8, 9, 1]) == {8: TENT_8, 9: TENT_9}
    assert matriz_app.pendentes_de_documento(postgres) == matriz_app.pendentes_de_documento(sqlite)


def test_ids_de_uso_unico_dao_o_mesmo_resultado(banco):
    caminho, repo = banco
    leitura = LeituraPainelSQLite(caminho)
    assert leitura.ultima_tentativa_documento(iter([8, 9])) == repo.ultima_tentativa_documento(iter([8, 9])) == {8: TENT_8, 9: TENT_9}
    assert leitura.ultima_tentativa_documento(x for x in (9,)) == {9: TENT_9}
    esperado = [a["artigo_id"] for a in repo.artigos_para_buscar_documento(ids=iter([11, 8]), repetir=True)]
    assert [a["artigo_id"] for a in leitura.artigos_para_buscar_documento(ids=iter([11, 8]), repetir=True)] == esperado == [8, 11]
