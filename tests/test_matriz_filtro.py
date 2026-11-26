"""A grade e a planilha da matriz seguem a mesma regra de admissão dos comandos (só artigos e trabalhos com estrutura de
artigo; excluídos pelo modelo sem decisão humana ficam fora) e podem mostrar todos os artigos ou só os triados por pessoas."""
import io
import re

import openpyxl
import pytest

from adaptadores import repositorio_sqlite as RS
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import matriz as DM
from test_painel import demo  # noqa: F401
from test_matriz_painel import FIXAS, _cel, _montar, _t  # noqa: F401

RESUMO = ("Este trabalho analisa o uso de reconhecimento facial pelas polícias em três capitais brasileiras, com entrevistas "
          "e documentos oficiais, e discute os riscos de discriminação.")
COM_RESUMO = [(1, f"Resumo\n{RESUMO}\nPalavras-chave: a"), (2, "Corpo.")]
SEM_RESUMO = [(1, "Texto corrido."), (2, "Corpo.")]
T = "2026-11-01T00:00:00+00:00"


def _preparar(banco, casos):
    """casos: [(tipo, status, paginas, decisao_humana)] para os primeiros artigos do banco, em ordem de id."""
    repo = RepositorioSQLite(banco)
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT ?", (len(casos),))]
    repo.garantir_colunas_fixas(FIXAS)
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    for aid, (tipo, status, paginas, decisao) in zip(ids, casos):
        repo.conn.execute("DELETE FROM triagem_escopo WHERE fonte = 'artigo' AND item_id = ?", (aid,))   # tira a triagem do _montar
        did, _ = repo.salvar_documento_artigo(aid, "pdf", "envio", f"a{aid}", f"s{aid}", paginas, "pypdf")
        repo.salvar_celulas_matriz(aid, did, [_cel("objetivo", f"Objetivo {aid}", "Corpo", 2)], None, "m3")
        if tipo is not False:
            repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=aid, uf="", status=status, valido=1,
                          criado_em=T, tipo_fonte=tipo)
        repo.conn.execute("DELETE FROM triagem WHERE artigo_id = ?", (aid,))
        if decisao:
            repo._inserir("triagem", artigo_id=aid, decisao=decisao, revisor="ana", revisado_em=T)
    repo.conn.commit()
    repo.conn.close()
    return ids


CASOS = [("Artigo científico", "elegivel", SEM_RESUMO, None),          # 0 entra
         ("Livro", "elegivel", COM_RESUMO, "incluir"),                  # 1 entra (estrutura de artigo), triado por pessoa
         ("Livro", "elegivel", SEM_RESUMO, None),                       # 2 fora
         (False, None, COM_RESUMO, None),                               # 3 sem triagem: fora
         ("Artigo científico", "excluido", SEM_RESUMO, None),           # 4 excluído pelo modelo: fora
         ("Artigo científico", "excluido", SEM_RESUMO, "excluir"),      # 5 decisão humana vence: entra, triado
         ("TCC", "quarentena", SEM_RESUMO, "pendente")]                 # 6 entra; "pendente" não é triagem humana


@pytest.fixture
def grade(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    ids = _preparar(banco, CASOS)
    return {"cli": clis, "banco": banco, "ids": ids}


def _linhas(m):
    return [l["artigo_id"] for l in m["linhas"]]


def test_leitura_so_traz_os_admitidos_e_conta_os_de_fora(grade):
    ids = grade["ids"]
    m = LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    assert _linhas(m) == [ids[0], ids[1], ids[5], ids[6]]
    assert (m["n_fora"], m["n_sem_tipo"]) == (3, 1)                  # fora: Livro sem resumo, sem triagem, excluído pelo modelo
    por_id = {l["artigo_id"]: l for l in m["linhas"]}
    assert [por_id[i]["decisao_humana"] for i in (ids[0], ids[1], ids[5], ids[6])] == [None, "incluir", "excluir", None]
    assert por_id[ids[1]]["tipo_fonte"] == "Livro"


def test_leitura_reusa_a_consulta_da_triagem_do_repositorio(grade, monkeypatch):
    vistos = []
    original = RS.triagem_da_matriz_em

    def espiao(conn, ids):
        vistos.append(sorted(ids))
        if len(vistos) == 1:                                          # a leitura passa uma conexão só de leitura
            import sqlite3
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE intrusa (a)")
        return original(conn, ids)
    monkeypatch.setattr(RS, "triagem_da_matriz_em", espiao)
    LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    repo = RepositorioSQLite(grade["banco"])
    repo.triagem_da_matriz(grade["ids"][:2])
    repo.conn.close()
    assert len(vistos) == 2 and vistos[0] == sorted(grade["ids"])


def test_leitura_usa_a_regra_do_dominio(grade, monkeypatch):
    monkeypatch.setattr(DM, "admitido_na_matriz", lambda tipo, tem_resumo: tipo == "TCC")
    assert _linhas(LeituraPainelSQLite(grade["banco"]).matriz_literatura()) == [grade["ids"][6]]


def test_banco_sem_tabelas_da_matriz_continua_vazio(tmp_path):
    assert LeituraPainelSQLite(tmp_path / "vazio.db").matriz_literatura() == {"colunas": [], "linhas": [], "n_fora": 0, "n_sem_tipo": 0}


@pytest.mark.parametrize("consulta, esperado", [
    ("", [0, 1, 5, 6]), ("?mostrar=todos", [0, 1, 5, 6]), ("?mostrar=triados", [1, 5]),
    ("?mostrar=TRIADOS", [0, 1, 5, 6]), ("?mostrar=", [0, 1, 5, 6]), ("?mostrar=x", [0, 1, 5, 6]),
    ("?mostrar=triados&mostrar=todos", [0, 1, 5, 6]), ("?mostrar=todos&mostrar=triados", [1, 5])])
def test_filtro_mostrar(grade, consulta, esperado):
    h = grade["cli"]["Revisor"].get("/literatura/matriz" + consulta).text
    achados = [int(x) for x in re.findall(r'<th scope="row"><a href="/literatura/artigos/(\d+)#matriz"', h)]
    assert achados == [grade["ids"][i] for i in esperado]


def test_controle_mostrar_na_barra(grade):
    h = grade["cli"]["Revisor"].get("/literatura/matriz").text
    barra = h[h.index('class="matriz-barra"'):h.index("<table")]
    assert ('<nav class="matriz-mostrar" aria-label="Mostrar"><a href="/literatura/matriz" aria-current="page">Todos os artigos</a>'
            '<a href="/literatura/matriz?mostrar=triados">Só os triados por pessoas</a></nav>') in barra
    assert '<a class="botao secundario matriz-baixar" href="/literatura/matriz.xlsx">Baixar a planilha</a>' in barra
    h2 = grade["cli"]["Revisor"].get("/literatura/matriz?mostrar=triados").text
    assert ('<nav class="matriz-mostrar" aria-label="Mostrar"><a href="/literatura/matriz">Todos os artigos</a>'
            '<a href="/literatura/matriz?mostrar=triados" aria-current="page">Só os triados por pessoas</a></nav>') in h2
    assert '<a class="botao secundario matriz-baixar" href="/literatura/matriz.xlsx?mostrar=triados">Baixar a planilha</a>' in h2


def test_leitor_tambem_ve_o_controle(grade):
    assert 'class="matriz-mostrar"' in grade["cli"]["Leitor"].get("/literatura/matriz").text


def test_etiqueta_da_decisao_humana(grade):
    h = grade["cli"]["Revisor"].get("/literatura/matriz").text
    ids = grade["ids"]

    def linha(aid):
        t = h[h.index(f'<a href="/literatura/artigos/{aid}#matriz"'):]
        return t[:t.index("</th>")]
    assert '<span class="matriz-decisao">Incluído por pessoa</span>' in linha(ids[1])
    assert '<span class="matriz-decisao">Excluído por pessoa</span>' in linha(ids[5])
    assert "matriz-decisao" not in linha(ids[0]) and "matriz-decisao" not in linha(ids[6])


def test_aviso_dos_documentos_fora_da_matriz(grade):
    t = _t(grade["cli"]["Revisor"].get("/literatura/matriz").text)
    assert ("3 documentos registrados não entram na matriz: ela vale só para artigos e trabalhos com estrutura de artigo, "
            "conforme o tipo de fonte da triagem de escopo.") in t


def test_aviso_no_singular(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    _preparar(banco, [("Artigo científico", "elegivel", SEM_RESUMO, None), ("Livro", "elegivel", SEM_RESUMO, None)])
    t = _t(clis["Revisor"].get("/literatura/matriz").text)
    assert "1 documento registrado não entra na matriz: ela vale só" in t


def test_sem_aviso_quando_todos_entram(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    _preparar(banco, [("Artigo científico", "elegivel", SEM_RESUMO, None)])
    assert "não entra" not in _t(clis["Revisor"].get("/literatura/matriz").text)


def test_banco_sem_tipos_explica_que_a_matriz_nao_se_aplica(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    _preparar(banco, [(False, None, COM_RESUMO, None), (None, "elegivel", COM_RESUMO, None)])
    t = _t(clis["Revisor"].get("/literatura/matriz").text)
    assert ("Nenhum documento registrado entra na matriz: ela vale só para artigos e trabalhos com estrutura de artigo, "
            "conforme o tipo de fonte da triagem de escopo, e os itens deste banco ainda não têm tipo de fonte.") in t
    assert "Nenhum artigo tem documento registrado ainda." not in t


def test_filtro_sem_triados(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    _preparar(banco, [("Artigo científico", "elegivel", SEM_RESUMO, None)])
    t = _t(clis["Revisor"].get("/literatura/matriz?mostrar=triados").text)
    assert "Nenhum artigo da matriz foi triado por uma pessoa ainda." in t


def test_planilha_segue_a_regra_e_o_filtro(grade):
    ids = grade["ids"]
    for consulta, esperado in (("", [0, 1, 5, 6]), ("?mostrar=triados", [1, 5]), ("?mostrar=x", [0, 1, 5, 6])):
        r = grade["cli"]["Revisor"].get("/literatura/matriz.xlsx" + consulta)
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        assert [row[0].value for row in wb["Matriz"].iter_rows(min_row=2)] == [ids[i] for i in esperado], consulta


def test_grade_continua_com_poucas_consultas(grade):
    import sqlite3
    repo = RepositorioSQLite(grade["banco"])
    outros = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 60 OFFSET 10")]
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    for i in outros:
        repo.salvar_documento_artigo(i, "pdf", "envio", f"x{i}", f"h{i}", [(1, "t")], "pypdf")
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=i, uf="", status="elegivel", valido=1,
                      criado_em=T, tipo_fonte="Artigo científico")
    repo.conn.commit()
    repo.conn.close()
    contagem = []
    original = sqlite3.connect

    def conectar(*a, **k):
        c = original(*a, **k)
        c.set_trace_callback(lambda s: contagem.append(s) if s.lstrip().upper().startswith("SELECT") else None)
        return c
    sqlite3.connect = conectar
    try:
        m = LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    finally:
        sqlite3.connect = original
    assert len(m["linhas"]) >= 60 and len(contagem) <= 8


def test_filtro_triados_num_banco_sem_tipos_mostra_o_aviso_do_banco(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    _preparar(banco, [(False, None, COM_RESUMO, "incluir")])
    t = _t(clis["Revisor"].get("/literatura/matriz?mostrar=triados").text)
    assert "e os itens deste banco ainda não têm tipo de fonte." in t
    assert "Nenhum artigo da matriz foi triado por uma pessoa ainda." not in t and "Nenhum artigo tem documento registrado" not in t


def test_filtro_triados_sem_nenhum_documento_mostra_o_vazio_de_sempre(demo, tmp_path):  # noqa: F811
    clis, _ = _montar(demo, tmp_path)
    t = _t(clis["Revisor"].get("/literatura/matriz?mostrar=triados").text)
    assert "Nenhum artigo tem documento registrado ainda." in t and "triado por uma pessoa" not in t


def test_aviso_dos_de_fora_continua_com_o_filtro(grade):
    t = _t(grade["cli"]["Revisor"].get("/literatura/matriz?mostrar=triados").text)
    assert "3 documentos registrados não entram na matriz" in t


# P5: mais de 500 artigos documentados: consultas em lotes
def test_lotes_acima_de_500(demo, tmp_path):  # noqa: F811
    import sqlite3
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    maior = repo.conn.execute("SELECT MAX(artigo_id) FROM artigos").fetchone()[0]
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    novos = list(range(maior + 1, maior + 521))
    for i in novos:
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"n{i}", titulo=f"Novo {i}")
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=i, uf="", status="elegivel", valido=1,
                      criado_em=T, tipo_fonte="Artigo científico")
        repo._inserir("triagem", artigo_id=i, decisao="incluir", revisor="ana", revisado_em=T)
    repo.conn.commit()
    for i in novos:
        repo.salvar_documento_artigo(i, "pdf", "envio", f"x{i}", f"h{i}", [(1, "t")], "pypdf")
    repo.conn.close()
    contagem = []
    original = sqlite3.connect

    def conectar(*a, **k):
        c = original(*a, **k)
        c.set_trace_callback(lambda s: contagem.append(s) if s.lstrip().upper().startswith("SELECT") else None)
        return c
    sqlite3.connect = conectar
    try:
        m = LeituraPainelSQLite(banco).matriz_literatura()
    finally:
        sqlite3.connect = original
    assert len(m["linhas"]) == 520 and all(l["decisao_humana"] == "incluir" for l in m["linhas"])
    assert len([s for s in contagem if "FROM triagem_escopo" in s]) == 2
    assert len([s for s in contagem if "FROM triagem " in s]) == 2
    assert len(contagem) <= 10


def test_leitura_da_grade_usa_uma_so_conexao(grade):
    import sqlite3
    abertas = []
    original = sqlite3.connect

    def conectar(*a, **k):
        abertas.append(a)
        return original(*a, **k)
    sqlite3.connect = conectar
    try:
        LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    finally:
        sqlite3.connect = original
    assert len(abertas) == 1 and "mode=ro" in str(abertas[0][0])
