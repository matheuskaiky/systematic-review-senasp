"""Coluna do resumo original (abstract) na grade e na planilha da matriz: o texto vem do documento, copiado literalmente pela
regra de `dominio.documentos.extrair_resumo_literal`, nunca escrito pelo modelo."""
import io
import re
import shutil

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import documentos as D
from test_painel import demo  # noqa: F401
from test_matriz_painel import FIXAS, _cel, _montar, _t  # noqa: F401

RESUMO = ("Este trabalho analisa o uso de reconhecimento facial pelas polícias em três capitais brasileiras, com entrevistas "
          "e documentos oficiais, e discute os riscos de discriminação.")
PAGS_COM_RESUMO = [(1, f"Título do artigo\nResumo\n{RESUMO}\nPalavras-chave: a; b\nIntrodução\nTexto."),
                   (2, "Usamos entrevistas com 30 policiais.")]
PAGS_SEM_RESUMO = [(1, "Texto corrido sem título de resumo."), (2, "Mais texto.")]


@pytest.fixture
def grade(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 2")]
    repo.garantir_colunas_fixas(FIXAS)
    d1, _ = repo.salvar_documento_artigo(ids[0], "pdf", "envio", "a", "s1", PAGS_COM_RESUMO, "pypdf")
    repo.salvar_documento_artigo(ids[1], "html", "download", "b", "s2", PAGS_SEM_RESUMO, "trafilatura")
    repo.salvar_celulas_matriz(ids[0], d1, [_cel("objetivo", "Analisar", "Usamos entrevistas", 2)], None, "m3")
    repo.conn.close()
    return {"cli": clis, "banco": banco, "com": ids[0], "sem": ids[1]}


def test_leitura_traz_o_resumo_literal_do_documento(grade):
    m = LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    docs = {l["artigo_id"]: l["documento"] for l in m["linhas"]}
    assert docs[grade["com"]]["resumo"] == {"texto": RESUMO, "pagina": 1}
    assert docs[grade["sem"]]["resumo"] is None


def test_leitura_usa_a_regra_do_dominio(grade, monkeypatch):
    chamadas = []

    def falsa(paginas):
        chamadas.append(sorted(paginas))
        return {"texto": "X", "pagina": 9}
    monkeypatch.setattr(D, "extrair_resumo_literal", falsa)
    m = LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    assert all(l["documento"]["resumo"] == {"texto": "X", "pagina": 9} for l in m["linhas"])
    assert [(1, PAGS_COM_RESUMO[0][1]), (2, PAGS_COM_RESUMO[1][1])] in chamadas and len(chamadas) == len(m["linhas"])


def test_grade_mostra_a_coluna_do_resumo_logo_depois_do_artigo(grade):
    h = grade["cli"]["Revisor"].get("/literatura/matriz").text
    cab = re.findall(r'<th scope="col">([^<]+)</th>', h)
    assert cab[:3] == ["Artigo", "Resumo (abstract)", "Objetivo"]


def test_celula_do_resumo_com_texto_ver_mais_e_origem(grade):
    h = grade["cli"]["Revisor"].get("/literatura/matriz").text
    aid = grade["com"]
    assert f'<td class="matriz-celula matriz-resumo"><div class="matriz-conteudo"><span class="matriz-valor" id="mr-{aid}">{RESUMO}</span>' in h
    assert f'<button type="button" class="matriz-ver-mais" aria-controls="mr-{aid}" aria-expanded="false" hidden>Ver mais</button>' in h
    assert '<span class="matriz-selo">Texto original · p. 1</span>' in h


def test_celula_do_resumo_nao_localizado(grade):
    h = grade["cli"]["Revisor"].get("/literatura/matriz").text
    aid = grade["sem"]
    trecho = h[h.index(f'href="/literatura/artigos/{aid}#matriz"'):]
    trecho = trecho[:trecho.index("</tr>")]
    assert '<td class="matriz-celula matriz-resumo"><div class="matriz-conteudo"><span class="matriz-valor">Resumo não localizado no documento</span></div></td>' in trecho
    assert f'aria-controls="mr-{aid}"' not in h


def test_resumo_escapado(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.garantir_colunas_fixas(FIXAS)
    perigoso = RESUMO + " <script>alert(1)</script> & cia"
    repo.salvar_documento_artigo(aid, "pdf", "envio", "a", "s", [(1, f"Resumo\n{perigoso}\nPalavras-chave: a")], "pypdf")
    repo.conn.close()
    h = clis["Revisor"].get("/literatura/matriz").text
    assert "<script>alert(1)</script>" not in h and "&lt;script&gt;alert(1)&lt;/script&gt; &amp; cia" in h


def test_planilha_traz_o_resumo_depois_do_titulo(grade):
    import openpyxl
    r = grade["cli"]["Revisor"].get("/literatura/matriz.xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert [c.value for c in wb["Matriz"][1]] == ["artigo_id", "titulo", "Resumo (abstract)", "Objetivo", "Método"]
    linhas = {row[0].value: [c.value for c in row] for row in wb["Matriz"].iter_rows(min_row=2)}
    assert linhas[grade["com"]][2] == RESUMO
    assert linhas[grade["sem"]][2] == "Resumo não localizado no documento"
