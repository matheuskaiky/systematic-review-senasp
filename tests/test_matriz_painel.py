"""Telas da matriz de revisão de literatura: a grade artigo × coluna, a página de uma célula (evidência marcada na página do
documento, revisão humana e histórico), a criação de coluna, o envio do PDF na ficha do artigo e a planilha."""
import dataclasses
import io
import re
import shutil

import pytest
from fastapi.testclient import TestClient

from adaptadores.bruto_local import BrutoLocal
from adaptadores.contas_sqlite import ContasSQLite
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from apoio_divulgacao import gravar_politica
from apoio_pdf import pdf_com_paginas
from config import consultas as C, vocabulario as V
from dominio import autenticacao as A
from painel.app import Contexto, criar_app
from test_autenticacao import _csrf, _entrar, _usuario
from test_painel import demo  # noqa: F401
from test_menu_e_acoes_por_permissao import vies  # noqa: F401
from test_validacao_vies import banco  # noqa: F401
from test_autenticacao import painel  # noqa: F401

FIXAS = [{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "x"}, {"id": "metodo", "rotulo": "Método", "instrucao": "y"}]
PAGS = [(1, "Este estudo analisa o reconhecimento facial na polícia. <script>alert(1)</script> & cia"),
        (2, "Usamos entrevistas com 30 policiais.")]
GRUPOS = ("Leitor", "Revisor", "Administrador")


def _cel(coluna, valor, evid, pag, confere=True, valido=True, problemas=()):
    return {"coluna_id": coluna, "valor": valor, "evidencia": evid, "pagina": pag, "evidencia_confere": confere,
            "valido": valido, "problemas": list(problemas)}


def tipar_artigos(banco, tipo="Artigo científico"):
    """O demo não tem triagem de escopo; a matriz só mostra artigos com tipo de fonte (D164): todos recebem `tipo`."""
    repo = RepositorioSQLite(banco)
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    for (aid,) in repo.conn.execute("SELECT artigo_id FROM artigos").fetchall():
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=aid, uf="", status="elegivel", valido=1,
                      criado_em="2026-10-01T00:00:00+00:00", tipo_fonte=tipo)
    repo.conn.commit()
    repo.conn.close()


def _montar(demo, tmp_path, extrator=True, logins=True, **ctx_extra):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    tipar_artigos(copia)
    ctx = Contexto(banco="real", nome_banco=copia.name, somente_leitura=False, pasta_backup=tmp_path / "backups",
                   ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
                   status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver",), autenticacao=True)
    ctx = dataclasses.replace(ctx, **ctx_extra)
    contas_db = tmp_path / "contas.db"
    contas = ContasSQLite(contas_db)
    gravar_politica(contas, "real")
    app = criar_app(LeituraPainelSQLite(copia), lambda: RepositorioSQLite(copia), BrutoLocal(tmp_path / "raw"), ctx, contas=contas,
                    extrator_pdf=ExtratorPaginas() if extrator else None)
    clis = {"Visitante": TestClient(app)}
    if not logins:
        return clis, copia
    for nome, perms in (("Sem nomes", {"ver_painel", "triar_artigos", "ver_registros_revisao"}),
                        ("Sem registros", {"ver_painel", "triar_artigos", "ver_nomes_revisores"})):
        gid = contas.criar_grupo(nome, "2026-11-25T00:00:00")
        contas.definir_permissoes(gid, perms)
    for g in GRUPOS + ("Sem nomes", "Sem registros"):
        _usuario(contas, contas_db, g.lower().replace(" ", "_"), g)
        c = TestClient(app)
        assert _entrar(c, g.lower().replace(" ", "_")).status_code == 303
        clis[g] = c
    return clis, copia


@pytest.fixture
def vazio(demo, tmp_path):  # noqa: F811
    return _montar(demo, tmp_path)


@pytest.fixture
def mat(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    sem_doc = repo.conn.execute("SELECT MAX(artigo_id) FROM artigos").fetchone()[0]
    titulo = repo.conn.execute("SELECT titulo FROM artigos WHERE artigo_id=?", (aid,)).fetchone()[0]
    repo.garantir_colunas_fixas(FIXAS)
    did, _ = repo.salvar_documento_artigo(aid, "pdf", "envio", "a", "s", PAGS, "pypdf", enviado_por="ana")
    repo.salvar_celulas_matriz(aid, did, [_cel("objetivo", "Analisar o reconhecimento facial", "ANALISA o reconhecimento   facial", 1),
                                          _cel("metodo", "Questionário", "texto inventado", 2, False, False, ["evidencia_nao_literal"])],
                               None, "m1")
    cels = {c["coluna_id"]: c["celula_id"] for c in repo.celulas_matriz([aid])}
    repo.conn.close()
    return {"cli": clis, "aid": aid, "sem_doc": sem_doc, "titulo": titulo, "cels": cels, "banco": banco}


def _t(h):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))


def _post(cli, url, dados, **k):
    return cli.post(url, data={**dados, "csrf": _csrf(cli)}, follow_redirects=False, **k)


# ---------------------------------------------------------------- permissões e menu
def test_regras_das_rotas_novas():
    regras = {(m, p): perm for m, p, perm in A.REGRAS_ROTAS}
    assert regras[("GET", "/literatura/matriz")] == "ver_painel"
    assert regras[("GET", "/literatura/matriz/celulas/{celula_id}")] == "ver_painel"
    assert regras[("POST", "/literatura/matriz/celulas/{celula_id}")] == "triar_artigos"
    assert regras[("POST", "/literatura/matriz/colunas")] == "triar_artigos"
    assert regras[("POST", "/literatura/artigos/{artigo_id}/pdf")] == "triar_artigos"
    assert regras[("GET", "/literatura/matriz.xlsx")] == "triar_artigos"
    assert A.EXIGENCIAS_EXPORTACOES["/literatura/matriz.xlsx"] == ("triar_artigos", "ver_registros_revisao")


def test_visitante_anonimo_vai_para_a_entrada(mat):
    r = mat["cli"]["Visitante"].get("/literatura/matriz", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/entrar")


def test_item_do_menu_na_literatura(mat):
    h = mat["cli"]["Leitor"].get("/literatura/matriz").text
    barra = h[h.index('<nav class="abas vistas"'):].split("</nav>")[0]                       # Matriz e uma vista de Obras
    assert '<a href="/literatura/matriz" aria-current="page">Matriz de revisão</a>' in barra
    assert barra.index('href="/literatura/artigos"') < barra.index('href="/literatura/matriz"') < barra.index('href="/literatura/referencias"')


# ---------------------------------------------------------------- grade
def test_grade_mostra_colunas_artigo_e_celulas(mat):
    h = mat["cli"]["Leitor"].get("/literatura/matriz").text
    assert "<h1>Matriz de revisão</h1>" in h and 'class="tabela-rolavel matriz-rolavel"' in h
    assert re.findall(r'<th scope="col"[^>]*>([^<]+)</th>', h) == ["Artigo", "Resumo (abstract)", "Objetivo", "Método"]
    for col in ("objetivo", "metodo"):
        assert f'href="/literatura/matriz/celulas/{mat["cels"][col]}"' in h
    t = _t(h)
    assert mat["titulo"] in t and "Analisar o reconhecimento facial" in t and "Questionário" in t
    assert "Segundo o modelo · p. 1" in t and "Segundo o modelo · conferir" in t
    assert "Preenchido pelo modelo a partir do texto do artigo; confira a evidência antes de usar." in t
    assert f'href="/literatura/artigos/{mat["aid"]}#matriz"' in h


def test_grade_vazia_explica_como_comecar(vazio):
    t = _t(vazio[0]["Leitor"].get("/literatura/matriz").text)
    assert "Nenhum artigo tem documento registrado ainda." in t
    assert "Envie o PDF na ficha do artigo." in t and "python main.py" not in t          # Leitor: sem detalhes tecnicos


def test_grade_sem_colunas_no_banco_mostra_as_fixas_da_configuracao(demo, tmp_path):  # noqa: F811
    clis, _ = _montar(demo, tmp_path, colunas_matriz_fixas=tuple(FIXAS))
    h = clis["Leitor"].get("/literatura/matriz").text
    assert re.findall(r'<th scope="col"[^>]*>([^<]+)</th>', h) == ["Artigo", "Resumo (abstract)", "Objetivo", "Método"]


def test_leitor_nao_ve_formularios_e_revisor_ve(mat):
    h_l = mat["cli"]["Leitor"].get("/literatura/matriz").text
    h_r = mat["cli"]["Revisor"].get("/literatura/matriz").text
    assert 'action="/literatura/matriz/colunas"' not in h_l and 'href="/literatura/matriz.xlsx"' not in h_l
    assert 'action="/literatura/matriz/colunas"' in h_r and 'href="/literatura/matriz.xlsx"' in h_r
    assert 'name="rotulo"' in h_r and 'maxlength="60"' in h_r and 'name="instrucao"' in h_r and 'maxlength="600"' in h_r


# ---------------------------------------------------------------- célula
def test_evidencia_marcada_com_o_texto_original_e_escapado(mat):
    h = mat["cli"]["Leitor"].get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text
    t = _t(h)
    assert "Objetivo" in t and mat["titulo"] in t and "Analisar o reconhecimento facial" in t
    assert "Evidência na página 1 do documento" in t
    assert "<mark>analisa o reconhecimento facial</mark>" in h
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; cia" in h and "<script>alert" not in h
    assert 'action="/literatura/matriz/celulas/' not in h


def test_evidencia_nao_localizada_avisa_sem_marcar(mat):
    h = mat["cli"]["Leitor"].get(f'/literatura/matriz/celulas/{mat["cels"]["metodo"]}').text
    assert "A evidência citada pelo modelo não foi localizada no texto da página indicada." in _t(h) and "<mark>" not in h
    assert "evidencia_nao_literal" in h


def test_celula_inexistente_404(mat):
    assert mat["cli"]["Leitor"].get("/literatura/matriz/celulas/999999").status_code == 404


@pytest.mark.parametrize("acao, valor, estado, linha", [
    ("aceitar", "", "Revisada", "Aceitou"),
    ("editar", "Avaliar o uso policial", "Revisada", "Editou: Analisar o reconhecimento facial → Avaliar o uso policial"),
    ("rejeitar", "", "Rejeitada", "Rejeitou"),
])
def test_revisor_decide_e_ve_o_historico(mat, acao, valor, estado, linha):
    url = f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}'
    cli = mat["cli"]["Revisor"]
    r = _post(cli, url, {"acao": acao, "valor": valor})
    assert r.status_code == 303 and r.headers["location"] == url + "?ok=1"
    t = _t(cli.get(url + "?ok=1").text)
    assert "Decisão registrada." in t and estado in t and linha in t and "revisor" in t


def test_historico_vazio(mat):
    t = _t(mat["cli"]["Leitor"].get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text)
    assert "Nenhuma decisão humana registrada." in t


def test_revisao_invalida_volta_com_mensagem_e_nada_grava(mat):
    url = f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}'
    r = _post(mat["cli"]["Revisor"], url, {"acao": "editar", "valor": "   "})
    assert r.status_code == 400 and "Escreva o novo valor da célula." in r.text
    assert "Segundo o modelo" in _t(mat["cli"]["Revisor"].get(url).text)


def test_leitor_nao_pode_revisar(mat):
    assert _post(mat["cli"]["Leitor"], f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}', {"acao": "aceitar"}).status_code == 403


def test_revisar_celula_inexistente_404(mat):
    assert _post(mat["cli"]["Revisor"], "/literatura/matriz/celulas/999999", {"acao": "aceitar"}).status_code == 404


# ---------------------------------------------------------------- colunas
def test_criar_coluna(mat):
    cli = mat["cli"]["Revisor"]
    r = _post(cli, "/literatura/matriz/colunas", {"rotulo": "Lacunas", "instrucao": "Quais lacunas os autores apontam?"})
    assert r.status_code == 303 and r.headers["location"] == "/literatura/matriz?ok=coluna"
    h = cli.get("/literatura/matriz?ok=coluna").text
    assert re.findall(r'<th scope="col"[^>]*>([^<]+)</th>', h) == ["Artigo", "Resumo (abstract)", "Objetivo", "Método", "Lacunas"]
    assert "Coluna criada. Ela será preenchida no próximo preenchimento pelo modelo." in _t(h)


@pytest.mark.parametrize("rotulo, instrucao, mensagem", [("", "x", "Informe o nome da coluna."),
                                                         ("Objetivo", "x", "Já existe uma coluna com esse nome."),
                                                         ("Lacunas", "", "Informe a instrução para o modelo.")])
def test_criar_coluna_invalida_mantem_o_que_foi_digitado(mat, rotulo, instrucao, mensagem):
    r = _post(mat["cli"]["Revisor"], "/literatura/matriz/colunas", {"rotulo": rotulo, "instrucao": instrucao})
    assert r.status_code == 400 and mensagem in r.text
    if rotulo:
        assert f'value="{rotulo}"' in r.text


def test_coluna_com_o_nome_de_uma_fixa_ainda_nao_gravada(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, colunas_matriz_fixas=tuple(FIXAS))
    r = _post(clis["Revisor"], "/literatura/matriz/colunas", {"rotulo": "Objetivo", "instrucao": "x"})
    assert r.status_code == 400 and "Já existe uma coluna com esse nome." in r.text
    repo = RepositorioSQLite(banco)
    assert [c["coluna_id"] for c in repo.colunas_matriz()] == ["objetivo", "metodo"]
    repo.conn.close()


# ---------------------------------------------------------------- documento na ficha do artigo
def test_ficha_do_artigo_mostra_a_secao_da_matriz(mat):
    h = mat["cli"]["Revisor"].get(f'/literatura/artigos/{mat["aid"]}').text
    t = _t(h)
    assert 'id="matriz"' in h and "Matriz de revisão" in t and "Documento registrado: PDF, 2 páginas" in t
    assert 'enctype="multipart/form-data"' in h and f'action="/literatura/artigos/{mat["aid"]}/pdf"' in h
    assert 'accept="application/pdf"' in h
    assert f'href="/literatura/matriz/celulas/{mat["cels"]["objetivo"]}"' in h


def test_ficha_sem_documento(mat):
    h = mat["cli"]["Leitor"].get(f'/literatura/artigos/{mat["sem_doc"]}').text
    assert "Nenhum documento registrado para este artigo." in _t(h) and 'enctype="multipart/form-data"' not in h


def _enviar(cli, aid, conteudo, campo="arquivo"):
    files = {campo: ("a.pdf", io.BytesIO(conteudo), "application/pdf")} if campo else None
    return cli.post(f"/literatura/artigos/{aid}/pdf", data={"csrf": _csrf(cli)}, files=files, follow_redirects=False)


def test_enviar_pdf(mat):
    cli = mat["cli"]["Revisor"]
    pdf = pdf_com_paginas(["Primeira pagina do artigo.", "Segunda pagina."])
    r = _enviar(cli, mat["sem_doc"], pdf)
    assert r.status_code == 303 and r.headers["location"] == f'/literatura/artigos/{mat["sem_doc"]}?documento=novo#matriz'
    assert "Documento registrado." in _t(cli.get(f'/literatura/artigos/{mat["sem_doc"]}?documento=novo').text)
    repo = RepositorioSQLite(mat["banco"])
    d = repo.documento_do_artigo(mat["sem_doc"])
    repo.conn.close()
    assert (d["formato"], d["origem"], d["enviado_por"], d["n_paginas"], d["extrator"]) == ("pdf", "envio", "revisor", 2, "pypdf")
    r2 = _enviar(cli, mat["sem_doc"], pdf)
    assert r2.headers["location"] == f'/literatura/artigos/{mat["sem_doc"]}?documento=existente#matriz'
    assert "Este documento já estava registrado." in _t(cli.get(f'/literatura/artigos/{mat["sem_doc"]}?documento=existente').text)


@pytest.mark.parametrize("conteudo, mensagem", [(b"<html></html>", "O arquivo não é um PDF."),
                                                (b"%PDF-1.4 quebrado", "O arquivo não é um PDF legível."),
                                                (pdf_com_paginas([""]), "O documento não tem texto em nenhuma página."),
                                                (b"%PDF-" + b"0" * 20_000_001, "O arquivo passa de 20 MB.")])
def test_enviar_arquivo_invalido(mat, conteudo, mensagem):
    r = _enviar(mat["cli"]["Revisor"], mat["sem_doc"], conteudo)
    assert r.status_code == 400 and mensagem in r.text


def test_enviar_sem_arquivo(mat):
    r = _enviar(mat["cli"]["Revisor"], mat["sem_doc"], b"", campo=None)
    assert r.status_code == 400 and "Escolha um arquivo PDF." in r.text


def test_enviar_para_artigo_inexistente(mat):
    assert _enviar(mat["cli"]["Revisor"], 999999, pdf_com_paginas(["a"])).status_code == 404


def test_leitor_nao_envia(mat):
    assert _enviar(mat["cli"]["Leitor"], mat["sem_doc"], pdf_com_paginas(["a"])).status_code == 403


def test_sem_arquivos_brutos_aqui_recusa_e_esconde_o_formulario(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, brutos_aqui=False)
    repo = RepositorioSQLite(banco)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    r = _enviar(clis["Revisor"], aid, pdf_com_paginas(["a"]))
    assert r.status_code == 400 and "O envio de PDF só funciona no computador da coleta." in r.text
    assert 'enctype="multipart/form-data"' not in clis["Revisor"].get(f"/literatura/artigos/{aid}").text


# ---------------------------------------------------------------- planilha
def test_planilha_da_matriz(mat):
    import openpyxl
    r = mat["cli"]["Revisor"].get("/literatura/matriz.xlsx")
    assert r.status_code == 200 and "matriz_revisao.xlsx" in r.headers["content-disposition"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Matriz", "Celulas"]
    assert [c.value for c in wb["Matriz"][1]] == ["artigo_id", "titulo", "Resumo (abstract)", "Objetivo", "Método"]
    assert [c.value for c in wb["Matriz"][2]][:4] == [mat["aid"], mat["titulo"], "Resumo não localizado no documento",
                                                     "Analisar o reconhecimento facial"]
    assert [c.value for c in wb["Celulas"][1]] == ["artigo_id", "titulo", "coluna", "valor", "situacao", "evidencia", "pagina",
                                                   "evidencia_localizada", "problemas", "revisor", "prompt_versao"]
    linhas = [[c.value for c in row] for row in wb["Celulas"].iter_rows(min_row=2)]
    assert [l[4] for l in linhas] == ["Segundo o modelo · p. 1", "Segundo o modelo · conferir"]
    assert [l[7] for l in linhas] == ["sim", "não"] and linhas[1][8] == "evidencia_nao_literal"


def test_leitor_nao_baixa_a_planilha(mat):
    assert mat["cli"]["Leitor"].get("/literatura/matriz.xlsx").status_code == 403


def test_grade_le_tudo_em_poucas_consultas(mat):
    import sqlite3
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    repo = RepositorioSQLite(mat["banco"])
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos LIMIT 40")]
    for i in ids:
        repo.salvar_documento_artigo(i, "pdf", "envio", f"x{i}", f"h{i}", [(1, "t")], "pypdf")
    repo.conn.close()
    leitura = LeituraPainelSQLite(mat["banco"])
    contagem = []
    original = sqlite3.connect

    def conectar(*a, **k):
        c = original(*a, **k)
        c.set_trace_callback(lambda s: contagem.append(s) if s.lstrip().upper().startswith("SELECT") else None)
        return c
    sqlite3.connect = conectar
    try:
        m = leitura.matriz_literatura()
    finally:
        sqlite3.connect = original
    assert len(m["linhas"]) >= 40 and len(contagem) <= 8


# ---------------------------------------------------------------- casos de borda adicionais
def test_leituras_formatos_exatos(mat):
    leitura = LeituraPainelSQLite(mat["banco"])
    m = leitura.matriz_literatura()
    assert [(c["coluna_id"], c["rotulo"]) for c in m["colunas"]] == [("objetivo", "Objetivo"), ("metodo", "Método")]
    assert set(m["colunas"][0]) == {"coluna_id", "rotulo", "instrucao", "fixa", "ordem"}
    linha = m["linhas"][0]
    assert set(linha) == {"artigo_id", "titulo", "ano", "documento", "celulas", "tipo_fonte", "decisao_humana", "revisor_triagem"} and linha["artigo_id"] == mat["aid"]
    assert set(linha["documento"]) == {"documento_id", "formato", "n_paginas", "paginas_com_texto", "origem", "extrator",
                                       "enviado_por", "criado_em", "resumo"}
    assert linha["documento"]["paginas_com_texto"] == 2 and set(linha["celulas"]) == {"objetivo", "metodo"}
    cel = linha["celulas"]["objetivo"]
    assert cel["valido"] is True and cel["evidencia_confere"] is True and cel["problemas"] == []
    assert set(cel) == {"celula_id", "artigo_id", "coluna_id", "documento_id", "valor", "evidencia", "pagina", "evidencia_confere",
                        "valido", "problemas", "estado", "chamada_id", "prompt_versao", "revisor", "atualizado_em"}
    assert m["colunas"][0]["fixa"] is True
    c = leitura.celula_matriz(mat["cels"]["metodo"])
    assert {"titulo", "artigo_id", "rotulo", "instrucao", "texto_pagina", "historico"} <= set(c)
    assert c["texto_pagina"] == PAGS[1][1] and c["historico"] == [] and c["problemas"] == ["evidencia_nao_literal"]
    assert leitura.celula_matriz(999999) is None
    a = leitura.matriz_do_artigo(mat["aid"])
    assert set(a) == {"documento", "colunas", "celulas", "fora_da_matriz"} and a["documento"]["formato"] == "pdf"
    assert leitura.matriz_do_artigo(mat["sem_doc"]) == {"documento": None, "colunas": a["colunas"], "celulas": {}, "fora_da_matriz": None}


def test_banco_antigo_sem_as_tabelas(tmp_path):
    import sqlite3
    caminho = tmp_path / "antigo.db"
    con = sqlite3.connect(caminho)
    con.execute("CREATE TABLE artigos (artigo_id INTEGER PRIMARY KEY, titulo TEXT)")
    con.commit()
    con.close()
    leitura = LeituraPainelSQLite(caminho)
    assert leitura.matriz_literatura() == {"colunas": [], "linhas": [], "n_fora": 0, "n_sem_tipo": 0}
    assert leitura.celula_matriz(1) is None
    assert leitura.matriz_do_artigo(1) == {"documento": None, "colunas": [], "celulas": {}, "fora_da_matriz": None}


def test_nomes_mascarados_sem_ver_nomes_revisores(mat):
    url = f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}'
    assert _post(mat["cli"]["Revisor"], url, {"acao": "aceitar"}).status_code == 303
    t = _t(mat["cli"]["Sem nomes"].get(url).text)
    assert "Revisor · Aceitou" in t and " revisor " not in t
    import openpyxl
    r = mat["cli"]["Sem nomes"].get("/literatura/matriz.xlsx")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert all(row[9].value in (None, "") for row in wb["Celulas"].iter_rows(min_row=2))
    assert mat["cli"]["Sem registros"].get("/literatura/matriz.xlsx").status_code == 403
    assert 'href="/literatura/matriz.xlsx"' not in mat["cli"]["Sem registros"].get("/literatura/matriz").text


def test_coluna_criada_sem_espacos_nas_pontas(mat):
    cli = mat["cli"]["Revisor"]
    assert _post(cli, "/literatura/matriz/colunas", {"rotulo": "  Lacunas  ", "instrucao": "  Quais?  "}).status_code == 303
    repo = RepositorioSQLite(mat["banco"])
    c = [x for x in repo.colunas_matriz() if x["coluna_id"] == "lacunas"][0]
    repo.conn.close()
    assert (c["rotulo"], c["instrucao"]) == ("Lacunas", "Quais?")


def test_envio_de_arquivo_vazio(mat):
    r = _enviar(mat["cli"]["Revisor"], mat["sem_doc"], b"")
    assert r.status_code == 400 and "Escolha um arquivo PDF." in r.text


def test_envio_exatamente_no_limite_passa_da_conferencia_de_tamanho(mat):
    r = _enviar(mat["cli"]["Revisor"], mat["sem_doc"], b"%PDF-" + b"0" * (20_000_000 - 5))
    assert r.status_code == 400 and "O arquivo não é um PDF legível." in r.text


def test_painel_sem_extrator_recusa_o_envio(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, extrator=False)
    repo = RepositorioSQLite(banco)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    r = _enviar(clis["Revisor"], aid, pdf_com_paginas(["a"]))
    assert r.status_code == 400 and "O envio de PDF não está configurado neste painel." in r.text


def test_somente_leitura_recusa_e_esconde_formularios(demo, tmp_path):  # noqa: F811
    # somente leitura recusa todo POST, inclusive o de login: o painel local sem autenticação mostra tudo a quem abre
    clis, banco = _montar(demo, tmp_path, logins=False, somente_leitura=True, autenticacao=False)
    clis["Revisor"] = clis["Visitante"]
    repo = RepositorioSQLite(banco)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    r = clis["Revisor"].post(f"/literatura/artigos/{aid}/pdf", data={"csrf": "x"},
                             files={"arquivo": ("a.pdf", io.BytesIO(pdf_com_paginas(["a"])), "application/pdf")}, follow_redirects=False)
    assert r.status_code == 403                                   # a recusa do modo somente leitura vem antes da do formulário
    assert 'enctype="multipart/form-data"' not in clis["Revisor"].get(f"/literatura/artigos/{aid}").text
    assert 'action="/literatura/matriz/colunas"' not in clis["Revisor"].get("/literatura/matriz").text
    repo = RepositorioSQLite(banco)
    repo.garantir_colunas_fixas(FIXAS)
    did, _ = repo.salvar_documento_artigo(aid, "pdf", "envio", "a", "s", PAGS, "pypdf")
    repo.salvar_celulas_matriz(aid, did, [_cel("objetivo", "V", "analisa", 1)], None, "m1")
    cid = repo.celulas_matriz([aid])[0]["celula_id"]
    repo.conn.close()
    assert 'action="/literatura/matriz/celulas/' not in clis["Revisor"].get(f"/literatura/matriz/celulas/{cid}").text


def test_estados_e_vazios_na_grade_na_celula_e_na_planilha(mat):
    repo = RepositorioSQLite(mat["banco"])
    outro = repo.conn.execute("SELECT artigo_id FROM artigos WHERE artigo_id > ? ORDER BY artigo_id LIMIT 1", (mat["aid"],)).fetchone()[0]
    did, _ = repo.salvar_documento_artigo(outro, "html", "download", "h", "sh", [(1, "Texto do artigo dois.")], "trafilatura")
    repo.salvar_celulas_matriz(outro, did, [_cel("objetivo", None, None, None, False, True),
                                            _cel("metodo", "Entrevistas", "artigo dois", 1, True, True)], None, "m1")
    cels = {c["coluna_id"]: c["celula_id"] for c in repo.celulas_matriz([outro])}
    repo.revisar_celula_matriz(cels["metodo"], "rejeitar", None, "ana")
    repo.revisar_celula_matriz(mat["cels"]["objetivo"], "aceitar", None, "ana")
    repo.conn.close()
    t = _t(mat["cli"]["Revisor"].get("/literatura/matriz").text)
    assert "Não informado no texto" in t and "Revisada" in t and "Rejeitada" in t
    h_nao = mat["cli"]["Revisor"].get(f'/literatura/matriz/celulas/{cels["objetivo"]}').text
    assert "Evidência na página" not in h_nao and "Não informado no texto" in _t(h_nao)
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(mat["cli"]["Revisor"].get("/literatura/matriz.xlsx").content))
    sit = [row[4].value for row in wb["Celulas"].iter_rows(min_row=2)]
    assert "Revisada" in sit and "Rejeitada" in sit and "Segundo o modelo" in sit
    assert "Não informado no texto" in [row[3].value for row in wb["Celulas"].iter_rows(min_row=2)]
    assert "Não informado no texto" in [c.value for row in wb["Matriz"].iter_rows(min_row=2) for c in row]


def test_celula_sem_documento_mostra_traco_na_grade(mat):
    repo = RepositorioSQLite(mat["banco"])
    outro = repo.conn.execute("SELECT artigo_id FROM artigos WHERE artigo_id > ? ORDER BY artigo_id LIMIT 1", (mat["aid"],)).fetchone()[0]
    repo.salvar_documento_artigo(outro, "pdf", "envio", "z", "sz", [(1, "x")], "pypdf")
    repo.conn.close()
    h = mat["cli"]["Leitor"].get("/literatura/matriz").text
    linha = h[h.index(f'href="/literatura/artigos/{outro}#matriz"'):]
    linha = linha[:linha.index("</tr>")]
    assert linha.count("—") == 2


def test_evidencia_marcada_como_conferida_mas_nao_localizada(mat):
    repo = RepositorioSQLite(mat["banco"])
    repo.conn.execute("UPDATE matriz_celulas SET evidencia = 'frase que não está na página', evidencia_confere = 1 WHERE celula_id = ?",
                      (mat["cels"]["objetivo"],))
    repo.conn.commit()
    repo.conn.close()
    h = mat["cli"]["Leitor"].get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text
    assert "A evidência citada pelo modelo não foi localizada no texto da página indicada." in _t(h) and "<mark>" not in h


def test_item_do_menu_tambem_no_vies(vies):  # noqa: F811
    h = vies["Leitor"].get("/literatura/artigos").text
    barra = h[h.index('<nav class="abas vistas"'):].split("</nav>")[0]
    assert 'href="/literatura/matriz"' in barra


def test_bloco_de_evidencia_omitido_sem_pagina(mat):
    repo = RepositorioSQLite(mat["banco"])
    repo.conn.execute("UPDATE matriz_celulas SET pagina = NULL WHERE celula_id = ?", (mat["cels"]["objetivo"],))
    repo.conn.commit()
    repo.conn.close()
    h = mat["cli"]["Leitor"].get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text
    assert "Evidência na página" not in h and "Analisar o reconhecimento facial" in _t(h)


def test_menu_do_vies_na_mesma_posicao(vies):  # noqa: F811
    h = vies["Leitor"].get("/literatura/artigos").text
    barra = h[h.index('<nav class="abas vistas"'):].split("</nav>")[0]
    assert barra.index('href="/literatura/artigos"') < barra.index('href="/literatura/matriz"') < barra.index('href="/literatura/referencias"')


# ---------------------------------------------------------------- retrabalho R1 (inspeção visual do cto)
def test_rotulos_do_formulario_de_coluna(mat):
    h = mat["cli"]["Revisor"].get("/literatura/matriz").text
    t = _t(h)
    assert "Nome da coluna" in t and "Instrução para o modelo" in t and "Criar coluna" in t
    assert re.search(r'<label[^>]*for="(\w+)"[^>]*>\s*Nome da coluna', h) and re.search(r'<label[^>]*for="(\w+)"[^>]*>\s*Instrução para o modelo', h)


def test_secao_da_ficha_com_data_rotulo_e_dica(mat):
    import sqlite3
    with sqlite3.connect(mat["banco"]) as con:
        criado = con.execute("SELECT criado_em FROM artigo_documentos WHERE artigo_id=?", (mat["aid"],)).fetchone()[0]
    h = mat["cli"]["Revisor"].get(f'/literatura/artigos/{mat["aid"]}').text
    t = _t(h)
    assert re.search(r'<section class="cartao" id="matriz">', h) and '<div class="cartao" id="matriz">' not in h
    assert f"Documento registrado: PDF, 2 páginas · envio · {criado[:10]}" in t
    assert re.search(r'<label[^>]*for="pdf-artigo"[^>]*>\s*PDF do artigo\s*</label>', h)
    assert "Até 20 MB. O texto de cada página é extraído e guardado; o PDF fica nos arquivos brutos." in t


def test_rotulo_do_novo_valor_na_revisao(mat):
    h = mat["cli"]["Revisor"].get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text
    assert re.search(r'<label[^>]*for="cel-valor"[^>]*>\s*Novo valor\s*</label>', h)
    assert "Valor revisado" not in h


def test_dica_do_envio_com_a_classe_explica(mat):
    h = mat["cli"]["Revisor"].get(f'/literatura/artigos/{mat["aid"]}').text
    assert re.search(r'<p class="explica">\s*Até 20 MB\. O texto de cada página é extraído e guardado; o PDF fica nos arquivos brutos\.\s*</p>', h)


@pytest.mark.parametrize("formato, n, texto", [("html", 3, "HTML, 3 seções"), ("html", 1, "HTML, 1 seção"),
                                               ("pdf", 1, "PDF, 1 página")])
def test_documento_conta_paginas_ou_secoes(mat, formato, n, texto):
    repo = RepositorioSQLite(mat["banco"])
    outro = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos WHERE artigo_id > ?", (mat["aid"],)).fetchone()[0]
    repo.salvar_documento_artigo(outro, formato, "envio", "b", "s2", [(i, f"Texto {i}.") for i in range(1, n + 1)], "x")
    repo.conn.close()
    t = _t(mat["cli"]["Revisor"].get(f"/literatura/artigos/{outro}").text)
    assert f"Documento registrado: {texto} · envio · " in t


def test_envio_de_pdf_preserva_os_filtros_da_fila(mat):
    cli = mat["cli"]["Revisor"]
    aid = mat["sem_doc"]
    h = cli.get(f"/literatura/artigos/{aid}?decisao=pendente&ordem=ano&fila=1").text
    assert f'action="/literatura/artigos/{aid}/pdf?decisao=pendente&amp;ordem=ano&amp;fila=1"' in h
    pdf = pdf_com_paginas(["Primeira pagina do artigo."])
    r = cli.post(f"/literatura/artigos/{aid}/pdf?decisao=pendente&ordem=ano&fila=1&intruso=1", data={"csrf": _csrf(cli)},
                 files={"arquivo": ("a.pdf", io.BytesIO(pdf), "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == f"/literatura/artigos/{aid}?decisao=pendente&ordem=ano&fila=1&documento=novo#matriz"


def test_envio_de_pdf_fora_da_fila_tem_acao_simples(mat):
    h = mat["cli"]["Revisor"].get(f'/literatura/artigos/{mat["sem_doc"]}').text
    assert f'action="/literatura/artigos/{mat["sem_doc"]}/pdf"' in h


def test_envio_de_pdf_reaproveita_a_consulta_da_triagem():
    """A consulta preservada vem da função da página de triagem, entregue às rotas extras; nenhuma cópia da regra."""
    import inspect
    from painel import app as APP
    from painel.rotas_extras import matriz as RM
    fonte = inspect.getsource(RM)
    assert "c.query_triagem(request)" in fonte and "FILTROS_ARTIGOS" not in fonte
    assert "query_triagem=_query_triagem" in inspect.getsource(APP.criar_app)
