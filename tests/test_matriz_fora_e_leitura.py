"""Ficha e página da célula avisam quando o artigo não entra na matriz (revisão de 26/11, P10), com a mesma regra da grade e
dos comandos; e a grade lê só o necessário das páginas (B9)."""
import sqlite3

import pytest

from adaptadores import repositorio_sqlite as RS
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from test_matriz_filtro import CASOS, _preparar
from test_matriz_painel import _montar, _t
from test_painel import demo  # noqa: F401

FORA_REGRA = ("Este artigo não entra na matriz: ela vale só para artigos e trabalhos com estrutura de artigo, conforme o tipo "
              "de fonte da triagem de escopo.")
FORA_PESSOA = "Este artigo foi excluído por pessoa na triagem e não entra na matriz."
FORA_MODELO = "Este artigo foi excluído do escopo pelo modelo na triagem e não entra na matriz."


@pytest.fixture
def grade(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    ids = _preparar(banco, CASOS)       # 0 entra; 2 fora pela regra; 4 excluído pelo modelo; 5 excluído por pessoa
    with sqlite3.connect(banco) as c:
        cels = {aid: c.execute("SELECT celula_id FROM matriz_celulas WHERE artigo_id = ?", (aid,)).fetchone()[0] for aid in ids}
    return {"cli": clis, "banco": banco, "ids": ids, "cels": cels}


@pytest.mark.parametrize("indice, texto", [(0, None), (2, FORA_REGRA), (3, FORA_REGRA), (4, FORA_MODELO), (5, FORA_PESSOA)])
def test_aviso_na_ficha_e_na_celula(grade, indice, texto):
    aid = grade["ids"][indice]
    ficha = _t(grade["cli"]["Revisor"].get(f"/literatura/artigos/{aid}").text)
    celula = _t(grade["cli"]["Revisor"].get(f"/literatura/matriz/celulas/{grade['cels'][aid]}").text)
    for t in (ficha, celula):
        if texto is None:
            assert FORA_REGRA not in t and FORA_PESSOA not in t and FORA_MODELO not in t
        else:
            assert texto in t


def test_leituras_dizem_o_motivo(grade):
    leitura = LeituraPainelSQLite(grade["banco"])
    ids = grade["ids"]
    assert [leitura.matriz_do_artigo(ids[i])["fora_da_matriz"] for i in (0, 2, 3, 4, 5)] == [
        None, "regra", "regra", "excluido_pelo_modelo", "excluido_por_pessoa"]
    assert leitura.celula_matriz(grade["cels"][ids[5]])["fora_da_matriz"] == "excluido_por_pessoa"


def test_uma_regra_so_para_grade_ficha_e_comandos(grade, monkeypatch):
    chamadas = []
    original = RS.situacao_na_matriz_em

    def espiao(conn, ids):
        chamadas.append(sorted(ids))
        return original(conn, ids)
    monkeypatch.setattr(RS, "situacao_na_matriz_em", espiao)
    leitura = LeituraPainelSQLite(grade["banco"])
    leitura.matriz_literatura()
    leitura.matriz_do_artigo(grade["ids"][2])
    repo = RS.RepositorioSQLite(grade["banco"])
    repo.artigos_da_matriz()
    repo.conn.close()
    assert len(chamadas) == 3 and chamadas[1] == [grade["ids"][2]]


def test_grade_le_so_as_tres_primeiras_paginas_dos_documentos_atuais(grade):
    repo = RS.RepositorioSQLite(grade["banco"])
    aid = grade["ids"][0]
    repo.salvar_documento_artigo(aid, "pdf", "envio", "velho", "s-velho", [(n, f"pagina {n}") for n in range(1, 301)], "pypdf")
    repo.salvar_documento_artigo(aid, "pdf", "envio", "novo", "s-novo", [(n, f"pagina {n}") for n in range(1, 41)], "pypdf")
    repo.conn.close()
    lidas = []
    original = sqlite3.connect

    def conectar(*a, **k):
        c = original(*a, **k)
        c.row_factory = sqlite3.Row

        def rastrear(s):
            if "FROM documento_paginas" in s:
                lidas.append(s)
        c.set_trace_callback(rastrear)
        return c
    sqlite3.connect = conectar
    try:
        m = LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    finally:
        sqlite3.connect = original
    linha = next(l for l in m["linhas"] if l["artigo_id"] == aid)
    assert linha["documento"]["n_paginas"] == 40 and linha["documento"]["paginas_com_texto"] == 40
    assert lidas and all("numero <= 3" in s or "COUNT(" in s.upper() for s in lidas)
