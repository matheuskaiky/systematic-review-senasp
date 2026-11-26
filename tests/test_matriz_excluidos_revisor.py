"""D166: artigo excluído por pessoa fica fora da matriz (busca, preenchimento, grade e planilha), com o filtro
"Incluir excluídos" na grade e na planilha; filtro "Revisado por" pela pessoa que decidiu a triagem, só para quem vê nomes."""
import io
import re
import sqlite3

import openpyxl
import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from test_matriz_admissao import SEM_RESUMO, _doc, _triar, repo  # noqa: F401
from test_matriz_filtro import CASOS, _preparar
from test_matriz_painel import _montar, _post
from test_painel import demo  # noqa: F401

T = "2026-11-02T00:00:00+00:00"


# ---------------------------------------------------------------- regra: fora da busca e do preenchimento
def _humano(r, item, decisao, revisor="ana"):
    r.conn.execute("DELETE FROM triagem WHERE artigo_id = ?", (item,))
    r._inserir("triagem", artigo_id=item, decisao=decisao, revisor=revisor, revisado_em=T)
    r.conn.commit()


def test_triagem_da_matriz_marca_o_excluido_por_pessoa(repo):
    for i in (1, 2, 3, 4):
        _triar(repo, i, "Artigo científico")
    _humano(repo, 2, "excluir")
    _humano(repo, 3, "incluir")
    _humano(repo, 4, "pendente")
    r = repo.triagem_da_matriz([1, 2, 3, 4, 5])
    assert {k: v["excluido_por_pessoa"] for k, v in r.items()} == {1: False, 2: True, 3: False, 4: False, 5: False}


def test_excluido_por_pessoa_fora_da_busca_e_do_preenchimento(repo):
    for i in (1, 2, 3):
        _triar(repo, i, "Artigo científico")
    _humano(repo, 2, "excluir")
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento()] == [1, 3]
    for i in (1, 2, 3):
        _doc(repo, i, SEM_RESUMO)
    repo.garantir_colunas_fixas([{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "x"}])
    assert repo.artigos_da_matriz() == [1, 3]
    assert repo.artigos_da_matriz(refazer=True) == [1, 3]


def test_excluido_pelo_modelo_e_incluido_por_pessoa_continua(repo):
    _triar(repo, 1, "Artigo científico", status="excluido")
    _humano(repo, 1, "incluir")
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento()] == [1]


# ---------------------------------------------------------------- grade e planilha
@pytest.fixture
def grade(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    ids = _preparar(banco, CASOS)                       # CASOS: 1 incluir (ana), 5 excluir (ana)
    with sqlite3.connect(banco) as c:
        c.execute("DELETE FROM triagem WHERE artigo_id = ?", (ids[0],))
        c.execute("INSERT INTO triagem (artigo_id, decisao, revisor, revisado_em) VALUES (?, 'incluir', 'bruno', ?)", (ids[0], T))
    return {"cli": clis, "banco": banco, "ids": ids}


def _linhas(h):
    return [int(x) for x in re.findall(r'<th scope="row"><a href="/literatura/artigos/(\d+)#matriz"', h)]


def test_leitura_traz_quem_decidiu(grade):
    m = LeituraPainelSQLite(grade["banco"]).matriz_literatura()
    por = {l["artigo_id"]: l for l in m["linhas"]}
    ids = grade["ids"]
    assert (por[ids[0]]["revisor_triagem"], por[ids[1]]["revisor_triagem"], por[ids[5]]["revisor_triagem"],
            por[ids[6]]["revisor_triagem"]) == ("bruno", "ana", "ana", None)


@pytest.mark.parametrize("consulta, esperado", [
    ("", [0, 1, 6]),                                                  # o excluído por pessoa (5) sai por padrão
    ("?incluir_excluidos=1", [0, 1, 5, 6]),
    ("?incluir_excluidos=0", [0, 1, 6]), ("?incluir_excluidos=sim", [0, 1, 6]),
    ("?mostrar=triados", [0, 1]),                                       # 0 (bruno) e 1 (ana) foram incluídos por pessoa
    ("?mostrar=triados&incluir_excluidos=1", [0, 1, 5]),
    ("?revisor=ana", [1]), ("?revisor=ana&incluir_excluidos=1", [1, 5]), ("?revisor=bruno", [0]),
    ("?revisor=ninguem", []), ("?revisor=", [0, 1, 6]), ("?revisor=ANA", []),
])
def test_filtros_da_grade(grade, consulta, esperado):
    h = grade["cli"]["Administrador"].get("/literatura/matriz" + consulta).text
    assert _linhas(h) == [grade["ids"][i] for i in esperado]


def test_revisor_ignorado_sem_permissao_de_ver_nomes(grade):
    h = grade["cli"]["Sem nomes"].get("/literatura/matriz?revisor=ana").text
    assert _linhas(h) == [grade["ids"][i] for i in (0, 1, 6)]
    assert 'name="revisor"' not in h


def test_controles_dos_filtros(grade):
    h = grade["cli"]["Administrador"].get("/literatura/matriz?incluir_excluidos=1&revisor=ana").text
    barra = h[h.index('class="matriz-barra"'):h.index("<table")]
    assert '<form class="matriz-filtros" method="get" action="/literatura/matriz">' in barra
    assert '<input type="checkbox" name="incluir_excluidos" value="1" checked> Incluir excluídos' in barra
    assert re.search(r'<label for="filtro-revisor">Revisado por</label>\s*<select id="filtro-revisor" name="revisor">'
                     r'\s*<option value="">Todas as pessoas</option>\s*<option selected>ana</option>\s*<option>bruno</option>\s*</select>', barra)
    assert '<button class="botao secundario" type="submit">Filtrar</button>' in barra
    assert '<a href="/literatura/matriz?mostrar=triados&amp;incluir_excluidos=1&amp;revisor=ana">Só os triados por pessoas</a>' in barra
    assert '<a href="/literatura/matriz?incluir_excluidos=1&amp;revisor=ana" aria-current="page">Todos os artigos</a>' in barra
    assert 'href="/literatura/matriz.xlsx?incluir_excluidos=1&amp;revisor=ana"' in barra


def test_filtro_triados_preservado_no_formulario(grade):
    h = grade["cli"]["Administrador"].get("/literatura/matriz?mostrar=triados").text
    form = h[h.index('<form class="matriz-filtros"'):]
    form = form[:form.index("</form>")]
    assert '<input type="hidden" name="mostrar" value="triados">' in form


def test_navegacao_leva_todos_os_filtros(grade):
    cli = grade["cli"]["Administrador"]
    q = "?mostrar=triados&incluir_excluidos=1&revisor=ana"
    h = cli.get("/literatura/matriz" + q).text
    cid = re.search(r'href="/literatura/matriz/celulas/(\d+)\?', h).group(1)
    assert f'href="/literatura/matriz/celulas/{cid}?mostrar=triados&amp;incluir_excluidos=1&amp;revisor=ana"' in h
    r = _post(cli, f"/literatura/matriz/celulas/{cid}" + q, {"acao": "aceitar", "valor": ""})
    assert r.headers["location"] == f"/literatura/matriz/celulas/{cid}?ok=1&mostrar=triados&incluir_excluidos=1&revisor=ana"


def test_nenhum_resultado_com_filtros(grade):
    h = grade["cli"]["Administrador"].get("/literatura/matriz?revisor=ninguem").text
    assert "Nenhum artigo da matriz corresponde aos filtros escolhidos." in h


def test_planilha_segue_os_filtros(grade):
    ids = grade["ids"]
    for consulta, esperado in (("", [0, 1, 6]), ("?incluir_excluidos=1", [0, 1, 5, 6]), ("?revisor=ana", [1])):
        r = grade["cli"]["Administrador"].get("/literatura/matriz.xlsx" + consulta)
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        assert [row[0].value for row in wb["Matriz"].iter_rows(min_row=2)] == [ids[i] for i in esperado], consulta


# ---------------------------------------------------------------- casos de borda adicionais
def test_seletores_com_ids_e_repetir(repo):
    for i in (1, 2, 3):
        _triar(repo, i, "Artigo científico")
    _humano(repo, 2, "excluir")
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(repetir=True)] == [1, 3]
    assert [a["artigo_id"] for a in repo.artigos_para_buscar_documento(ids=[2, 3])] == [3]
    for i in (1, 2, 3):
        _doc(repo, i, SEM_RESUMO)
    repo.garantir_colunas_fixas([{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "x"}])
    assert repo.artigos_da_matriz(ids=[2, 1]) == [1]


@pytest.mark.parametrize("consulta, esperado", [
    ("?incluir_excluidos=1&incluir_excluidos=0", [0, 1, 6]), ("?incluir_excluidos=0&incluir_excluidos=1", [0, 1, 5, 6]),
    ("?revisor=ana&revisor=bruno", [0]), ("?revisor=bruno&revisor=ana", [1]),
    ("?mostrar=triados&incluir_excluidos=1&revisor=ana", [1, 5]),
])
def test_ultimo_valor_vale_e_tres_filtros_juntos(grade, consulta, esperado):
    ids = grade["ids"]
    h = grade["cli"]["Administrador"].get("/literatura/matriz" + consulta).text
    assert _linhas(h) == [ids[i] for i in esperado]
    r = grade["cli"]["Administrador"].get("/literatura/matriz.xlsx" + consulta)
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert [row[0].value for row in wb["Matriz"].iter_rows(min_row=2)] == [ids[i] for i in esperado]


def test_opcoes_de_revisor_independentes_dos_filtros(grade):
    with sqlite3.connect(grade["banco"]) as c:
        c.execute("UPDATE triagem SET revisor = 'Carla' WHERE artigo_id = ?", (grade["ids"][5],))   # só num excluído
    h = grade["cli"]["Administrador"].get("/literatura/matriz?revisor=bruno").text
    sel = h[h.index('<select id="filtro-revisor"'):]
    sel = sel[:sel.index("</select>")]
    assert re.findall(r"<option(?: selected)?>([^<]+)</option>", sel) == ["ana", "bruno", "Carla"]   # casefold
    assert "<option selected>bruno</option>" in sel


def test_revisor_fora_da_lista_aparece_selecionado_e_escapado(grade):
    h = grade["cli"]["Administrador"].get("/literatura/matriz?revisor=ana%20%26%20%3Cb%3E").text
    assert "<option selected>ana &amp; &lt;b&gt;</option>" in h and "<b>" not in h.split("filtro-revisor")[1].split("</select>")[0]
    assert "Nenhum artigo da matriz corresponde aos filtros escolhidos." in h


def test_propagacao_completa(grade):
    cli = grade["cli"]["Administrador"]
    q = "?mostrar=triados&incluir_excluidos=1&revisor=ana"
    esperado = "mostrar=triados&amp;incluir_excluidos=1&amp;revisor=ana"
    h = cli.get("/literatura/matriz" + q).text
    cid = re.search(r'href="/literatura/matriz/celulas/(\d+)\?', h).group(1)
    assert f'action="/literatura/matriz/colunas?{esperado}"' in h
    c = cli.get(f"/literatura/matriz/celulas/{cid}" + q).text
    assert f'<a href="/literatura/matriz?{esperado}">Matriz de revisão</a>' in c
    assert f'action="/literatura/matriz/celulas/{cid}?{esperado}"' in c
    r = _post(cli, "/literatura/matriz/colunas" + q, {"rotulo": "Lacunas", "instrucao": "Quais?"})
    assert r.headers["location"] == "/literatura/matriz?ok=coluna&mostrar=triados&incluir_excluidos=1&revisor=ana"


def test_vazio_com_triados_e_outro_filtro_usa_a_mensagem_geral(grade):
    t = grade["cli"]["Administrador"].get("/literatura/matriz?mostrar=triados&revisor=ninguem").text
    assert "Nenhum artigo da matriz corresponde aos filtros escolhidos." in t and "foi triado por uma pessoa" not in t
