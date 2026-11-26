"""Gravação da matriz de revisão de literatura no repositório: colunas (fixas e personalizadas), PDF de cada artigo com o
texto por página, células preenchidas pelo modelo (a decisão humana nunca é sobrescrita) e revisão humana com histórico."""
import json
import sqlite3

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import matriz as DM

FIXAS = [{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "Qual o objetivo?"},
         {"id": "metodo", "rotulo": "Método", "instrucao": "Qual o método?"}]


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "b.db")
    for i, t in ((1, "Artigo um"), (2, "Artigo dois")):
        r._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=t)
    r.conn.commit()
    yield r
    r.conn.close()


def _cel(coluna, valor="V", evid="e", pag=1, confere=True, valido=True, problemas=()):
    return {"coluna_id": coluna, "valor": valor, "evidencia": evid, "pagina": pag, "evidencia_confere": confere,
            "valido": valido, "problemas": list(problemas)}


def _linhas(repo, tabela):
    return [dict(x) for x in repo.conn.execute(f"SELECT * FROM {tabela} ORDER BY 1")]


# ---------------------------------------------------------------- esquema
def test_tabelas_e_colunas_exatas(repo):
    cols = lambda t: [x[1] for x in repo.conn.execute(f"PRAGMA table_info({t})")]
    assert cols("matriz_colunas") == ["coluna_id", "rotulo", "instrucao", "fixa", "ordem", "ativa", "criado_por", "criado_em"]
    assert cols("artigo_documentos") == ["documento_id", "artigo_id", "formato", "origem", "url", "doi", "extrator", "enviado_por",
                                         "raw_path", "raw_sha256", "n_paginas", "chamada_id", "criado_em"]
    assert cols("documento_paginas") == ["documento_id", "numero", "texto"]
    assert cols("matriz_celulas") == ["celula_id", "artigo_id", "coluna_id", "documento_id", "valor", "evidencia", "pagina",
                                      "evidencia_confere", "valido", "problemas_json", "estado", "chamada_id", "prompt_versao",
                                      "revisor", "atualizado_em"]
    assert cols("matriz_revisoes") == ["revisao_id", "celula_id", "revisor", "acao", "anterior_json", "posterior_json", "criado_em"]


# ---------------------------------------------------------------- colunas
def test_garantir_colunas_fixas_e_idempotente_e_nao_sobrescreve(repo):
    assert repo.garantir_colunas_fixas(FIXAS) == 2
    assert repo.garantir_colunas_fixas(FIXAS) == 0
    repo.conn.execute("UPDATE matriz_colunas SET rotulo = 'Mudado' WHERE coluna_id = 'objetivo'")
    repo.conn.commit()
    assert repo.garantir_colunas_fixas(FIXAS) == 0
    assert [(c["coluna_id"], c["rotulo"], c["fixa"], c["ordem"], c["ativa"]) for c in repo.colunas_matriz()] == [
        ("objetivo", "Mudado", True, 1, True), ("metodo", "Método", True, 2, True)]


def test_criar_coluna_personalizada_vai_para_o_fim(repo):
    repo.garantir_colunas_fixas(FIXAS)
    repo.criar_coluna_matriz("lacunas", "Lacunas", "Liste as lacunas.", "ana")
    c = repo.colunas_matriz()[-1]
    assert (c["coluna_id"], c["rotulo"], c["instrucao"], c["fixa"], c["ordem"], c["ativa"], c["criado_por"]) == (
        "lacunas", "Lacunas", "Liste as lacunas.", False, 3, True, "ana")
    assert c["criado_em"]


def test_criar_coluna_repetida_recusa_sem_gravar(repo):
    repo.garantir_colunas_fixas(FIXAS)
    with pytest.raises(ValueError, match="^Já existe uma coluna com esse nome.$"):
        repo.criar_coluna_matriz("objetivo", "Objetivo", "x", "ana")
    assert len(repo.colunas_matriz()) == 2 and not repo.conn.in_transaction


def test_primeira_coluna_personalizada_sem_fixas_tem_ordem_1(repo):
    repo.criar_coluna_matriz("lacunas", "Lacunas", "x", None)
    assert repo.colunas_matriz()[0]["ordem"] == 1


@pytest.mark.parametrize("coluna, mensagem", [("objetivo", "As colunas fixas não podem ser removidas."),
                                               ("nao_existe", "Coluna inexistente.")])
def test_desativar_coluna_recusa_fixa_e_desconhecida(repo, coluna, mensagem):
    repo.garantir_colunas_fixas(FIXAS)
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        repo.desativar_coluna_matriz(coluna)
    assert all(c["ativa"] for c in repo.colunas_matriz(so_ativas=False)) and not repo.conn.in_transaction


def test_desativar_coluna_personalizada_some_das_ativas_e_fica_no_banco(repo):
    repo.garantir_colunas_fixas(FIXAS)
    repo.criar_coluna_matriz("lacunas", "Lacunas", "x", "ana")
    repo.desativar_coluna_matriz("lacunas")
    assert [c["coluna_id"] for c in repo.colunas_matriz()] == ["objetivo", "metodo"]
    assert [c["coluna_id"] for c in repo.colunas_matriz(so_ativas=False)] == ["objetivo", "metodo", "lacunas"]
    repo.desativar_coluna_matriz("lacunas")                                       # de novo: nada muda, sem erro
    assert len(repo.colunas_matriz(so_ativas=False)) == 3


# ---------------------------------------------------------------- PDF
PAGS = [(1, "Página um."), (2, "Página dois.")]


def test_salvar_pdf_grava_paginas_e_e_idempotente_pelo_conteudo(repo):
    pid, novo = repo.salvar_documento_artigo(1, "pdf", "envio", "matriz/x/a.pdf", "sha1", PAGS, "pypdf", enviado_por="ana")
    assert novo is True
    assert repo.salvar_documento_artigo(1, "pdf", "envio", "matriz/x/b.pdf", "sha1", PAGS, "pypdf", enviado_por="bia") == (pid, False)
    assert len(_linhas(repo, "artigo_documentos")) == 1
    p = repo.documento_do_artigo(1)
    assert {k: p[k] for k in ("documento_id", "artigo_id", "origem", "url", "enviado_por", "raw_path", "raw_sha256", "n_paginas",
                              "chamada_id")} == {"documento_id": pid, "artigo_id": 1, "origem": "envio", "url": None,
                                                 "enviado_por": "ana", "raw_path": "matriz/x/a.pdf", "raw_sha256": "sha1",
                                                 "n_paginas": 2, "chamada_id": None}
    assert p["paginas"] == [(1, "Página um."), (2, "Página dois.")] and p["criado_em"] and p["titulo"] == "Artigo um"


def test_documento_do_artigo_devolve_o_mais_recente_e_none_sem_pdf(repo):
    assert repo.documento_do_artigo(1) is None
    repo.salvar_documento_artigo(1, "pdf", "download", "a", "s1", PAGS, "pypdf", url="https://x/a.pdf")
    p2, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "b", "s2", [(1, "Outro.")], "pypdf")
    assert repo.documento_do_artigo(1)["documento_id"] == p2 and repo.documento_do_artigo(1)["paginas"] == [(1, "Outro.")]
    assert repo.documento_do_artigo(2) is None


def test_mesmo_conteudo_em_outro_artigo_e_outro_pdf(repo):
    a, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s1", PAGS, "pypdf")
    b, novo = repo.salvar_documento_artigo(2, "pdf", "envio", "a", "s1", PAGS, "pypdf")
    assert novo is True and a != b


@pytest.mark.parametrize("artigo, origem, paginas, mensagem", [
    (99, "envio", PAGS, "Artigo inexistente."),
    (1, "outra", PAGS, "Origem do documento inválida."),
    (1, "envio", [], "O documento não tem texto em nenhuma página."),
    (1, "envio", [(1, "  "), (2, "")], "O documento não tem texto em nenhuma página."),
])
def test_salvar_pdf_recusa_sem_gravar(repo, artigo, origem, paginas, mensagem):
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        repo.salvar_documento_artigo(artigo, "pdf", origem, "a", "s", paginas, "pypdf")
    assert _linhas(repo, "artigo_documentos") == [] and _linhas(repo, "documento_paginas") == [] and not repo.conn.in_transaction


def test_paginas_vazias_sao_gravadas_e_contadas(repo):
    pid, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", [(1, "Texto."), (2, ""), (3, "Fim.")], "pypdf")
    assert repo.documento_do_artigo(1)["n_paginas"] == 3
    assert [(x["numero"], x["texto"]) for x in _linhas(repo, "documento_paginas")] == [(1, "Texto."), (2, ""), (3, "Fim.")]


# ---------------------------------------------------------------- células do modelo
@pytest.fixture
def com_doc(repo):
    repo.garantir_colunas_fixas(FIXAS)
    pid, _ = repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", PAGS, "pypdf")
    return repo, pid


def test_salvar_celulas_grava_estado_ia(com_doc):
    repo, pid = com_doc
    r = repo.salvar_celulas_matriz(1, pid, [_cel("objetivo"), _cel("metodo", None, None, None, False, True)], None, "m1")
    assert r == {"gravadas": 2, "inalteradas": 0, "preservadas": 0}
    c = {x["coluna_id"]: x for x in repo.celulas_matriz([1])}
    assert (c["objetivo"]["valor"], c["objetivo"]["evidencia"], c["objetivo"]["pagina"], c["objetivo"]["evidencia_confere"],
            c["objetivo"]["valido"], c["objetivo"]["problemas"], c["objetivo"]["estado"], c["objetivo"]["prompt_versao"],
            c["objetivo"]["documento_id"], c["objetivo"]["revisor"]) == ("V", "e", 1, True, True, [], "ia", "m1", pid, None)
    assert c["metodo"]["valor"] is None and c["metodo"]["evidencia_confere"] is False


def test_reprocessar_o_mesmo_resultado_nao_muda_nada(com_doc):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo")], None, "m1")
    antes = _linhas(repo, "matriz_celulas")
    assert repo.salvar_celulas_matriz(1, pid, [_cel("objetivo")], None, "m1") == {"gravadas": 0, "inalteradas": 1, "preservadas": 0}
    assert _linhas(repo, "matriz_celulas") == antes


def test_novo_resultado_do_modelo_substitui_celula_ia(com_doc):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "A", problemas=["evidencia_ausente"], valido=False, confere=False)],
                               None, "m1")                               # inválida antes: a nova (também inválida) substitui
    r = repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "B", problemas=["evidencia_nao_literal"], valido=False,
                                                 confere=False)], None, "m2")
    assert r["gravadas"] == 1
    c = repo.celulas_matriz([1])[0]
    assert (c["valor"], c["valido"], c["problemas"], c["prompt_versao"], c["estado"]) == (
        "B", False, ["evidencia_nao_literal"], "m2", "ia")
    assert len(_linhas(repo, "matriz_celulas")) == 1


@pytest.mark.parametrize("acao, valor", [("aceitar", None), ("editar", "Humano"), ("rejeitar", None)])
def test_decisao_humana_nunca_e_sobrescrita_pelo_modelo(com_doc, acao, valor):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "A")], None, "m1")
    cid = repo.celulas_matriz([1])[0]["celula_id"]
    repo.revisar_celula_matriz(cid, acao, valor, "ana")
    depois_da_pessoa = _linhas(repo, "matriz_celulas")
    r = repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "Outro do modelo")], None, "m2")
    assert r == {"gravadas": 0, "inalteradas": 0, "preservadas": 1}
    assert _linhas(repo, "matriz_celulas") == depois_da_pessoa


def test_salvar_celulas_recusa_coluna_ou_artigo_desconhecido_sem_gravar_nada(com_doc):
    repo, pid = com_doc
    with pytest.raises(ValueError, match="^Coluna inexistente: nao_existe.$"):
        repo.salvar_celulas_matriz(1, pid, [_cel("objetivo"), _cel("nao_existe")], None, "m1")
    with pytest.raises(ValueError, match="^Artigo inexistente.$"):
        repo.salvar_celulas_matriz(99, pid, [_cel("objetivo")], None, "m1")
    assert _linhas(repo, "matriz_celulas") == [] and not repo.conn.in_transaction


def test_estado_fora_do_vocabulario_e_recusado_pelo_banco(com_doc):
    repo, pid = com_doc
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute("INSERT INTO matriz_celulas (artigo_id, coluna_id, estado, atualizado_em) VALUES (1, 'objetivo', 'x', 'y')")
    repo.conn.rollback()


def test_celulas_matriz_ordena_por_artigo_e_ordem_da_coluna(com_doc):
    repo, pid = com_doc
    p2, _ = repo.salvar_documento_artigo(2, "pdf", "envio", "b", "s2", PAGS, "pypdf")
    repo.salvar_celulas_matriz(2, p2, [_cel("metodo"), _cel("objetivo")], None, "m1")
    repo.salvar_celulas_matriz(1, pid, [_cel("metodo"), _cel("objetivo")], None, "m1")
    assert [(c["artigo_id"], c["coluna_id"]) for c in repo.celulas_matriz()] == [
        (1, "objetivo"), (1, "metodo"), (2, "objetivo"), (2, "metodo")]
    assert [(c["artigo_id"], c["coluna_id"]) for c in repo.celulas_matriz([2])] == [(2, "objetivo"), (2, "metodo")]
    assert repo.celulas_matriz([]) == []


# ---------------------------------------------------------------- revisão humana
def test_revisar_grava_celula_e_historico(com_doc):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "A")], None, "m1")
    cid = repo.celulas_matriz([1])[0]["celula_id"]
    nova, erros = repo.revisar_celula_matriz(cid, "editar", "  Novo  ", "ana")
    assert erros == [] and nova["valor"] == "Novo" and nova["estado"] == "revisada"
    c = repo.celulas_matriz([1])[0]
    assert (c["valor"], c["estado"], c["revisor"]) == ("Novo", "revisada", "ana")
    h = repo.historico_celula_matriz(cid)
    assert [(x["acao"], x["revisor"], x["anterior"]["valor"], x["anterior"]["estado"], x["posterior"]["valor"],
             x["posterior"]["estado"]) for x in h] == [("editar", "ana", "A", "ia", "Novo", "revisada")]
    assert h[0]["criado_em"]


def test_revisao_invalida_nao_grava(com_doc):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "A")], None, "m1")
    cid = repo.celulas_matriz([1])[0]["celula_id"]
    antes = _linhas(repo, "matriz_celulas")
    assert repo.revisar_celula_matriz(cid, "editar", "  ", "ana") == (None, ["Escreva o novo valor da célula."])
    assert _linhas(repo, "matriz_celulas") == antes and _linhas(repo, "matriz_revisoes") == [] and not repo.conn.in_transaction


def test_revisar_celula_inexistente(com_doc):
    repo, _ = com_doc
    with pytest.raises(ValueError, match="^Célula inexistente.$"):
        repo.revisar_celula_matriz(999, "aceitar", None, "ana")
    assert not repo.conn.in_transaction


def test_revisao_usa_a_regra_do_dominio(com_doc, monkeypatch):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "A")], None, "m1")
    cid = repo.celulas_matriz([1])[0]["celula_id"]
    monkeypatch.setattr(DM, "aplicar_revisao", lambda c, a, v=None: ({**c, "valor": "DO DOMINIO", "estado": "revisada"}, []))
    repo.revisar_celula_matriz(cid, "aceitar", None, "ana")
    assert repo.celulas_matriz([1])[0]["valor"] == "DO DOMINIO"


def test_historico_em_ordem_e_vazio_sem_revisao(com_doc):
    repo, pid = com_doc
    repo.salvar_celulas_matriz(1, pid, [_cel("objetivo", "A")], None, "m1")
    cid = repo.celulas_matriz([1])[0]["celula_id"]
    assert repo.historico_celula_matriz(cid) == []
    repo.revisar_celula_matriz(cid, "rejeitar", None, "ana")
    repo.revisar_celula_matriz(cid, "aceitar", None, "bia")
    assert [(x["acao"], x["revisor"]) for x in repo.historico_celula_matriz(cid)] == [("rejeitar", "ana"), ("aceitar", "bia")]
    assert json.loads(_linhas(repo, "matriz_revisoes")[0]["anterior_json"])["estado"] == "ia"


# ---------------------------------------------------------------- transação de quem chama e seleção
@pytest.mark.parametrize("gravar", [
    lambda r: r.salvar_documento_artigo(2, "pdf", "download", "c", "s9", PAGS, "pypdf", url="https://x"),
    lambda r: r.salvar_celulas_matriz(1, None, [_cel("objetivo")], None, "m1"),
])
def test_dentro_de_transacao_aberta_nao_confirma_e_o_desfazer_de_quem_chamou_vale(com_doc, gravar):
    repo, _ = com_doc
    antes = (_linhas(repo, "artigo_documentos"), _linhas(repo, "matriz_celulas"))
    repo.conn.execute("BEGIN IMMEDIATE")
    gravar(repo)
    assert repo.conn.in_transaction
    repo.conn.rollback()
    assert (_linhas(repo, "artigo_documentos"), _linhas(repo, "matriz_celulas")) == antes


def test_artigos_sem_documento_em_ordem_e_com_limite(repo):
    repo._inserir("artigos", artigo_id=3, chave_dedup="k3", titulo="Três", link="https://x/3.pdf")
    repo.conn.execute("UPDATE artigos SET link = 'https://x/1' WHERE artigo_id = 1")
    repo.conn.commit()
    repo.salvar_documento_artigo(2, "pdf", "envio", "a", "s", PAGS, "pypdf")
    assert repo.artigos_sem_documento() == [{"artigo_id": 1, "titulo": "Artigo um", "link": "https://x/1"},
                                      {"artigo_id": 3, "titulo": "Três", "link": "https://x/3.pdf"}]
    assert repo.artigos_sem_documento(limite=1) == [{"artigo_id": 1, "titulo": "Artigo um", "link": "https://x/1"}]
    assert repo.artigos_sem_documento(ids=[3, 2]) == [{"artigo_id": 3, "titulo": "Três", "link": "https://x/3.pdf"}]


def test_artigos_com_documento_em_ordem_com_ids_e_limite(repo):
    repo._inserir("artigos", artigo_id=3, chave_dedup="k3", titulo="Três")
    repo.conn.commit()
    assert repo.artigos_com_documento() == []
    repo.salvar_documento_artigo(3, "pdf", "envio", "c", "s3", PAGS, "pypdf")
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s1", PAGS, "pypdf")
    repo.salvar_documento_artigo(1, "pdf", "envio", "b", "s2", PAGS, "pypdf")
    assert repo.artigos_com_documento() == [1, 3]
    assert repo.artigos_com_documento(limite=1) == [1]
    assert repo.artigos_com_documento(ids=[3, 2]) == [3]


# ---------------------------------------------------------------- respostas à pré-revisão
def test_pdf_de_outro_artigo_e_recusado(com_doc):
    repo, pid = com_doc                                             # pid é do artigo 1
    with pytest.raises(ValueError, match="^O documento não é deste artigo.$"):
        repo.salvar_celulas_matriz(2, pid, [_cel("objetivo")], None, "m1")
    assert _linhas(repo, "matriz_celulas") == [] and not repo.conn.in_transaction


@pytest.mark.parametrize("paginas", [[(0, "a")], [(-1, "a")], [(1, "a"), (1, "b")], [("1", "a")], [(True, "a")], [(1, None)],
                                     [(1, 7)], [(1,)], [(1, "a", "b")], ["texto"], None, [[1, "a"], (2, "b"), (2, "c")]])
def test_paginas_malformadas_sao_recusadas(repo, paginas):
    with pytest.raises(ValueError, match="^Páginas inválidas.$"):
        repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", paginas, "pypdf")
    assert _linhas(repo, "artigo_documentos") == [] and not repo.conn.in_transaction


def test_paginas_como_listas_de_dois_sao_aceitas(repo):
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", [[1, "a"], [2, "b"]], "pypdf")
    assert repo.documento_do_artigo(1)["paginas"] == [(1, "a"), (2, "b")]


@pytest.mark.parametrize("metodo", ["artigos_sem_documento", "artigos_com_documento"])
@pytest.mark.parametrize("limite", [0, -1, True, 1.5, "1"])
def test_limite_invalido_e_recusado(repo, metodo, limite):
    with pytest.raises(ValueError, match="^O limite deve ser um inteiro positivo.$"):
        getattr(repo, metodo)(limite=limite)


@pytest.mark.parametrize("metodo", ["artigos_sem_documento", "artigos_com_documento"])
def test_ids_vazio_e_repetidos(repo, metodo):
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", PAGS, "pypdf")
    assert getattr(repo, metodo)(ids=[]) == []
    alvo = 1 if metodo == "artigos_com_documento" else 2
    r = getattr(repo, metodo)(ids=[alvo, alvo, alvo])
    assert len(r) == 1


@pytest.mark.parametrize("sql", [
    "INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, criado_em) VALUES (1, 'docx', 'envio', 'pypdf', 'a', 'x1', 1, 't')",
    "INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, criado_em) VALUES (1, 'pdf', 'outra', 'pypdf', 'a', 's', 1, 't')",
    "INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, criado_em) VALUES (99, 'pdf', 'envio', 'pypdf', 'a', 's', 1, 't')",
    "INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, criado_em) VALUES (1, 'pdf', 'envio', 'pypdf', 'b', 'dup', 1, 't')",
    "INSERT INTO documento_paginas (documento_id, numero, texto) VALUES ((SELECT MIN(documento_id) FROM artigo_documentos), 1, 'x')",
    "INSERT INTO documento_paginas (documento_id, numero, texto) VALUES (999, 1, 'x')",
    "INSERT INTO matriz_celulas (artigo_id, coluna_id, estado, atualizado_em) VALUES (1, 'objetivo', 'ia', 't')",
    "INSERT INTO matriz_celulas (artigo_id, coluna_id, estado, atualizado_em) VALUES (1, 'nao_existe', 'ia', 't')",
    "INSERT INTO matriz_revisoes (celula_id, acao, anterior_json, posterior_json, criado_em) VALUES (999, 'a', '{}', '{}', 't')",
    "INSERT INTO matriz_celulas (artigo_id, coluna_id, estado, atualizado_em) VALUES (99, 'metodo', 'ia', 't')",
    "INSERT INTO matriz_celulas (artigo_id, coluna_id, documento_id, estado, atualizado_em) VALUES (2, 'metodo', 999, 'ia', 't')",
    "INSERT INTO matriz_celulas (artigo_id, coluna_id, chamada_id, estado, atualizado_em) VALUES (2, 'metodo', 999, 'ia', 't')",
    "INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, chamada_id, criado_em) VALUES (2, 'pdf', 'envio', 'pypdf', 'a', 'z', 1, 999, 't')",
])
def test_restricoes_do_banco(com_doc, sql):
    repo, _ = com_doc
    repo.salvar_documento_artigo(1, "pdf", "envio", "a2", "dup", PAGS, "pypdf")
    repo.salvar_celulas_matriz(1, None, [_cel("objetivo")], None, "m1")
    with pytest.raises(sqlite3.IntegrityError):
        repo.conn.execute(sql)
    repo.conn.rollback()


@pytest.mark.parametrize("artigo, origem, paginas, mensagem", [
    (99, "outra", [], "Artigo inexistente."),
    (1, "outra", None, "Origem do documento inválida."),
    (1, "envio", [(0, "a")], "Páginas inválidas."),
    (1, "envio", [(1, " ")], "O documento não tem texto em nenhuma página."),
])
def test_ordem_das_recusas_do_pdf(repo, artigo, origem, paginas, mensagem):
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        repo.salvar_documento_artigo(artigo, "pdf", origem, "a", "s", paginas, "pypdf")


def test_ordem_das_recusas_das_celulas(com_doc):
    repo, pid = com_doc
    with pytest.raises(ValueError, match="^Artigo inexistente.$"):
        repo.salvar_celulas_matriz(99, 12345, [_cel("nao_existe")], None, "m1")
    with pytest.raises(ValueError, match="^Coluna inexistente: nao_existe.$"):
        repo.salvar_celulas_matriz(2, pid, [_cel("nao_existe")], None, "m1")


# ---------------------------------------------------------------- documentos: formato, extrator, DOI e reaproveitamento
def test_documento_html_com_doi_e_extrator(repo):
    did, novo = repo.salvar_documento_artigo(1, "html", "download", "h", "sh", [(1, "Introdução."), (2, "Métodos.")], "trafilatura",
                                             url="https://revista/art", doi="10.1590/abc.2024")
    d = repo.documento_do_artigo(1)
    assert novo and (d["formato"], d["extrator"], d["doi"], d["url"]) == ("html", "trafilatura", "10.1590/abc.2024", "https://revista/art")


@pytest.mark.parametrize("formato, extrator, mensagem", [("docx", "pypdf", "Formato do documento inválido."),
                                                         ("", "pypdf", "Formato do documento inválido."),
                                                         ("pdf", "", "Informe o extrator do documento."),
                                                         ("pdf", None, "Informe o extrator do documento.")])
def test_formato_e_extrator_invalidos(repo, formato, extrator, mensagem):
    with pytest.raises(ValueError, match=f"^{mensagem}$"):
        repo.salvar_documento_artigo(1, formato, "envio", "a", "s", PAGS, extrator)
    assert _linhas(repo, "artigo_documentos") == [] and not repo.conn.in_transaction


def test_ordem_artigo_formato_origem(repo):
    with pytest.raises(ValueError, match="^Artigo inexistente.$"):
        repo.salvar_documento_artigo(99, "docx", "outra", "a", "s", None, "")
    with pytest.raises(ValueError, match="^Formato do documento inválido.$"):
        repo.salvar_documento_artigo(1, "docx", "outra", "a", "s", None, "")
    with pytest.raises(ValueError, match="^Origem do documento inválida.$"):
        repo.salvar_documento_artigo(1, "pdf", "outra", "a", "s", None, "")
    with pytest.raises(ValueError, match="^Informe o extrator do documento.$"):
        repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", None, "")


def test_documento_por_conteudo_acha_o_de_qualquer_artigo(repo):
    assert repo.documento_por_conteudo("sx") is None
    repo.salvar_documento_artigo(1, "pdf", "download", "a", "sx", PAGS, "mistral_ocr")
    d = repo.documento_por_conteudo("sx")
    assert (d["artigo_id"], d["extrator"], d["paginas"]) == (1, "mistral_ocr", PAGS)


@pytest.mark.parametrize("consulta", ["10.1590/ABC.2024", "https://doi.org/10.1590/abc.2024", " doi:10.1590/abc.2024 "])
def test_documento_por_doi_normaliza(repo, consulta):
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s1", PAGS, "pypdf", doi="10.1590/abc.2024")
    repo.salvar_documento_artigo(2, "html", "download", "b", "s2", PAGS, "trafilatura", doi="10.1590/abc.2024")
    d = repo.documento_por_doi(consulta)
    assert d["artigo_id"] == 2 and d["paginas"] == PAGS
    assert repo.documento_por_doi("10.9999/outro") is None and repo.documento_por_doi("") is None and repo.documento_por_doi(None) is None


def test_doi_e_guardado_normalizado(repo):
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s1", PAGS, "pypdf", doi="https://DOI.org/10.1590/ABC.2024")
    assert repo.documento_do_artigo(1)["doi"] == "10.1590/abc.2024"
    repo.salvar_documento_artigo(2, "pdf", "envio", "a", "s2", PAGS, "pypdf", doi="não é doi")
    assert repo.documento_do_artigo(2)["doi"] is None


# ---------------------------------------------------------------- contrato da porta e normalização do extrator
NOVOS = ("garantir_colunas_fixas", "colunas_matriz", "criar_coluna_matriz", "desativar_coluna_matriz", "salvar_documento_artigo",
         "documento_do_artigo", "documento_por_conteudo", "documento_por_doi", "salvar_celulas_matriz", "celulas_matriz",
         "revisar_celula_matriz", "historico_celula_matriz", "artigos_sem_documento", "artigos_com_documento",
         "triagem_da_matriz", "artigos_da_matriz", "artigos_para_buscar_documento")


@pytest.mark.parametrize("metodo", NOVOS)
def test_metodos_declarados_no_protocolo_do_repositorio(metodo):
    from dominio import portas
    assert metodo in vars(portas.Repositorio) and metodo not in vars(portas.LeituraPainel)


def test_extrator_e_guardado_sem_espacos_nas_pontas(repo):
    repo.salvar_documento_artigo(1, "pdf", "envio", "a", "s", PAGS, "  pypdf  ")
    assert repo.documento_do_artigo(1)["extrator"] == "pypdf"
