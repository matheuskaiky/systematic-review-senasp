"""Quem entra na matriz de revisão (D164 e D165): artigos e trabalhos com estrutura de artigo. Tipos de fonte admitidos sempre;
os demais só quando o documento tem um resumo literal delimitado; item sem tipo de fonte (ainda não triado) fica de fora."""
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import documentos as D
from dominio import matriz as DM

RESUMO = ("Este trabalho analisa o uso de reconhecimento facial pelas polícias em três capitais brasileiras, com entrevistas "
          "e documentos oficiais, e discute os riscos de discriminação.")
COM_RESUMO = [(1, f"Resumo\n{RESUMO}\nPalavras-chave: a; b"), (2, "Corpo.")]
SEM_RESUMO = [(1, "Texto corrido sem resumo."), (2, "Corpo.")]


# ---------------------------------------------------------------- regra pura
def test_tipos_admitidos():
    assert DM.TIPOS_ADMITIDOS_MATRIZ == (
        "Artigo científico", "Artigo jurídico", "Artigo técnico", "Revisão sistemática", "Revisão de escopo",
        "Revisão narrativa", "Revisão bibliométrica", "Dissertação", "TCC")


@pytest.mark.parametrize("tipo, tem_resumo, esperado", [
    ("Artigo científico", False, True),
    ("Artigo jurídico", False, True),
    ("Artigo técnico / literatura cinzenta", False, True),
    ("Revisão sistemática", False, True),
    ("Revisão de escopo", False, True),
    ("Revisão narrativa", False, True),
    ("Revisão bibliométrica", False, True),
    ("Dissertação", False, True),
    ("TCC", False, True),
    ("  Artigo científico  ", False, True),
    ("Livro", False, False),
    ("Livro", True, True),
    ("Capítulo de livro", True, True),
    ("Reportagem / literatura cinzenta", False, False),
    ("Reportagem / literatura cinzenta", True, True),
    ("Norma / fonte primária", True, True),
    ("Norma / fonte primária", False, False),
    ("artigo científico", False, False),           # caixa diferente: não é um tipo da lista; só entra com resumo
    ("artigo científico", True, True),
    ("Artigo científico / literatura cinzenta", False, True),
    ("Artigo científico / outra coisa", False, False),
    (None, True, False),
    ("", True, False),
    ("   ", True, False),
    (123, True, False),                             # tipo que não é texto (lido do banco): fecha para fora
    ("Artigo científico".encode(), True, False),
    ("Livro", 1, False),                            # só True conta como "tem resumo"
    ("Livro", {"texto": "x", "pagina": 1}, False),
])
def test_admitido_na_matriz(tipo, tem_resumo, esperado):
    assert DM.admitido_na_matriz(tipo, tem_resumo) is esperado


@pytest.mark.parametrize("tipo, base", [
    ("Artigo técnico / literatura cinzenta", "Artigo técnico"), ("Norma / fonte primária", "Norma"),
    ("Artigo científico", "Artigo científico"), ("  TCC ", "TCC"), (None, None), ("", None), ("  ", None),
    ("Relatório / literatura cinzenta / literatura cinzenta", "Relatório / literatura cinzenta"),
    (123, None), (b"Livro", None), (["Livro"], None),
])
def test_tipo_base(tipo, base):
    assert DM.tipo_base(tipo) == base


def test_admissao_usa_os_sufixos_do_dominio(monkeypatch):
    from dominio import analises_vies as AV
    monkeypatch.setattr(AV, "SUFIXO_CINZENTA", " | cinza")
    assert DM.tipo_base("Artigo técnico | cinza") == "Artigo técnico"
    assert DM.tipo_base("Artigo técnico / literatura cinzenta") == "Artigo técnico / literatura cinzenta"


# ---------------------------------------------------------------- repositório
@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    for i in range(1, 12):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}")
    r.conn.commit()
    r.run = r.iniciar_execucao("triagem-escopo", "h", "{}", None)
    yield r
    r.conn.close()


def _run(r):
    return r.iniciar_execucao("triagem-escopo", "h", "{}", None)


def _triar(r, item, tipo, valido=1, quando="2026-11-01T00:00:00+00:00", fonte="artigo", uf="", status="elegivel", nova=False):
    r._inserir("triagem_escopo", run_id=_run(r) if nova else r.run, fonte=fonte, item_id=item, uf=uf, status=status,
               valido=valido, criado_em=quando, tipo_fonte=tipo)
    r.conn.commit()


def _humano(r, item, decisao):
    r._inserir("triagem", artigo_id=item, decisao=decisao, revisor="ana", revisado_em="2026-11-02T00:00:00+00:00")
    r.conn.commit()


T1, T2, T3 = "2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00", "2026-11-03T00:00:00+00:00"


def test_triagem_da_matriz_pela_triagem_valida_com_tipo_mais_recente(repo):
    _triar(repo, 1, "Artigo científico")
    _triar(repo, 2, "Livro", quando=T1)
    _triar(repo, 2, "Artigo jurídico", quando=T2, nova=True)                      # mais recente vence
    _triar(repo, 3, "Artigo científico", quando=T1)
    _triar(repo, 3, "Livro", valido=0, quando=T2, nova=True)                      # inválida mais recente: não conta
    _triar(repo, 4, "Artigo científico", fonte="web")                             # outra fonte: não conta
    _triar(repo, 5, "Artigo científico", uf="PI")                                 # com UF: não conta
    _triar(repo, 6, None)                                                         # válida sem tipo
    _triar(repo, 7, "Livro", quando=T3)
    _triar(repo, 7, "TCC", quando=T3, nova=True)                                  # empate de data: maior id vence
    _triar(repo, 8, "Dissertação", quando=T1)
    _triar(repo, 8, None, quando=T2, nova=True)                                   # mais recente sem tipo: vale a com tipo
    _triar(repo, 9, "Livro", valido=2)                                            # só valido = 1 conta
    r = repo.triagem_da_matriz([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 999])
    assert {k: v["tipo_fonte"] for k, v in r.items()} == {
        1: "Artigo científico", 2: "Artigo jurídico", 3: "Artigo científico", 4: None, 5: None, 6: None, 7: "TCC",
        8: "Dissertação", 9: None, 10: None, 999: None}
    assert all(v["excluido_pelo_modelo"] is False for v in r.values())


def test_excluido_pelo_modelo_so_sem_decisao_humana(repo):
    _triar(repo, 1, "Artigo científico", status="excluido")
    _triar(repo, 2, "Artigo científico", status="excluido"); _humano(repo, 2, "incluir")
    _triar(repo, 3, "Artigo científico", status="excluido"); _humano(repo, 3, "excluir")
    _triar(repo, 4, "Artigo científico", status="excluido"); _humano(repo, 4, "pendente")
    _triar(repo, 5, "Artigo científico", status="quarentena")
    _triar(repo, 6, "Artigo científico", status="excluido", valido=0)
    r = repo.triagem_da_matriz([1, 2, 3, 4, 5, 6])
    assert {k: v["excluido_pelo_modelo"] for k, v in r.items()} == {1: True, 2: False, 3: False, 4: True, 5: False, 6: False}


def test_tipo_que_nao_e_texto_vira_nenhum(repo):
    repo.conn.execute("INSERT INTO triagem_escopo (run_id, fonte, item_id, uf, status, valido, criado_em, tipo_fonte) "
                      "VALUES (?, 'artigo', 1, '', 'elegivel', 1, ?, ?)", (repo.run, T1, b"Livro"))
    repo.conn.commit()
    assert repo.triagem_da_matriz([1])[1]["tipo_fonte"] is None


def test_triagem_da_matriz_sem_ids_e_repetidos(repo):
    _triar(repo, 1, "TCC")
    assert repo.triagem_da_matriz([]) == {}
    assert repo.triagem_da_matriz([1, 1]) == {1: {"tipo_fonte": "TCC", "excluido_pelo_modelo": False, "excluido_por_pessoa": False}}


def test_triagem_da_matriz_sem_a_tabela_de_triagem(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    r.conn.execute("DROP TABLE triagem_escopo")
    assert r.triagem_da_matriz([1, 2]) == {1: {"tipo_fonte": None, "excluido_pelo_modelo": False, "excluido_por_pessoa": False},
                                           2: {"tipo_fonte": None, "excluido_pelo_modelo": False, "excluido_por_pessoa": False}}
    r.conn.close()


def test_erro_do_banco_na_consulta_nao_e_engolido(repo):
    _triar(repo, 1, "TCC")

    def negar(acao, tabela, *resto):
        return sqlite3.SQLITE_DENY if tabela == "triagem_escopo" and acao == sqlite3.SQLITE_READ else sqlite3.SQLITE_OK
    repo.conn.set_authorizer(negar)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            repo.triagem_da_matriz([1])
    finally:
        repo.conn.set_authorizer(None)


def test_triagem_da_matriz_em_lotes_de_500(repo):
    consultas = []
    repo.conn.set_trace_callback(lambda s: consultas.append(s) if "FROM triagem_escopo" in s else None)
    r = repo.triagem_da_matriz(list(range(1, 1002)))
    repo.conn.set_trace_callback(None)
    assert len(r) == 1001 and len(consultas) == 3


def _doc(r, i, paginas):
    r.salvar_documento_artigo(i, "pdf", "envio", f"a{i}", f"s{i}", paginas, "pypdf")


@pytest.fixture
def corpus(repo):
    _triar(repo, 1, "Artigo científico"); _doc(repo, 1, SEM_RESUMO)              # tipo admitido
    _triar(repo, 2, "Livro"); _doc(repo, 2, COM_RESUMO)                          # outro tipo com resumo
    _triar(repo, 3, "Livro"); _doc(repo, 3, SEM_RESUMO)                          # outro tipo sem resumo
    _doc(repo, 4, COM_RESUMO)                                                    # sem tipo
    _triar(repo, 5, "TCC")                                                       # sem documento
    _triar(repo, 6, "Dissertação"); _doc(repo, 6, SEM_RESUMO)
    _triar(repo, 7, "Artigo científico", status="excluido"); _doc(repo, 7, SEM_RESUMO)   # excluído pelo modelo
    _triar(repo, 8, "Artigo científico", status="excluido"); _doc(repo, 8, SEM_RESUMO); _humano(repo, 8, "incluir")
    return repo


def test_artigos_da_matriz(corpus):
    assert corpus.artigos_da_matriz() == [1, 2, 6, 8]
    assert corpus.artigos_da_matriz(limite=2) == [1, 2]
    assert corpus.artigos_da_matriz(ids=[6, 3, 1, 6]) == [1, 6]
    assert corpus.artigos_da_matriz(ids=[]) == []
    assert corpus.artigos_da_matriz(limite=1, ids=[6, 2]) == [2]
    assert corpus.artigos_da_matriz(ids=[3, 6, 1], limite=2) == [1, 6]           # o limite vale depois do filtro
    assert corpus.artigos_da_matriz(ids=[3, 4, 7, 8], limite=1) == [8]


def test_artigos_da_matriz_usa_a_regra_e_o_extrator_do_dominio(corpus, monkeypatch):
    monkeypatch.setattr(D, "extrair_resumo_literal", lambda paginas: {"texto": "x", "pagina": 1})
    assert corpus.artigos_da_matriz() == [1, 2, 3, 6, 8]
    vistos = []
    monkeypatch.setattr(DM, "admitido_na_matriz", lambda tipo, tem_resumo: vistos.append((tipo, tem_resumo)) or tipo == "Livro")
    assert corpus.artigos_da_matriz() == [2, 3]
    assert ("Artigo científico", False) in vistos and ("Livro", True) in vistos


def test_resumo_so_e_lido_para_tipos_que_dependem_dele(corpus, monkeypatch):
    chamadas = []
    original = D.extrair_resumo_literal
    monkeypatch.setattr(D, "extrair_resumo_literal", lambda paginas: chamadas.append(1) or original(paginas))
    corpus.artigos_da_matriz()
    assert len(chamadas) == 2                                                    # só os dois "Livro"; nada para o sem tipo


@pytest.mark.parametrize("limite", [0, -1, True, 1.5])
@pytest.mark.parametrize("metodo", ["artigos_da_matriz", "artigos_para_buscar_documento"])
def test_limite_invalido(corpus, metodo, limite):
    with pytest.raises(ValueError):
        getattr(corpus, metodo)(limite=limite)
    with pytest.raises(ValueError):
        getattr(corpus, metodo)(limite=limite, ids=[])


def test_artigos_para_buscar_documento(repo):
    _triar(repo, 1, None)                                                        # sem tipo: nunca buscado
    _triar(repo, 2, "Artigo científico")
    _triar(repo, 3, "Livro")
    _triar(repo, 4, "Artigo científico"); _doc(repo, 4, SEM_RESUMO)              # já tem documento
    _triar(repo, 5, "Reportagem / literatura cinzenta")
    _triar(repo, 6, "Artigo científico", status="excluido")                      # excluído pelo modelo
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento()] == [2, 3, 5]
    assert repo.artigos_para_buscar_documento(limite=1) == [{"artigo_id": 2, "titulo": "Artigo 2", "link": None}]
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(ids=[5, 4, 3, 2, 1, 6])] == [2, 3, 5]
    assert repo.artigos_para_buscar_documento(ids=[]) == []


def test_comandos_usam_as_selecoes_da_matriz():
    import inspect
    import main
    preencher, buscar = inspect.getsource(main.matriz_preencher), inspect.getsource(main.matriz_buscar_documentos)
    assert "repo.artigos_da_matriz(a.limite, a.ids, refazer=a.refazer)" in preencher and "artigos_com_documento" not in preencher
    assert "repo.artigos_para_buscar_documento(a.limite, a.ids, repetir=a.repetir_falhas)" in buscar and "artigos_sem_documento" not in buscar
