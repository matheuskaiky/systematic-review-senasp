"""Resultado da busca por sentido em tabela, como a da busca por palavras: cada obra com autores, ano e o texto onde a busca
correspondeu (o resumo ou o trecho do resultado de busca), para ler sem abrir obra por obra."""
import html as H
import math
import re
import sqlite3

import pytest

from adaptadores import repositorio_sqlite as RS
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from painel.rotas_extras import busca_literatura as BL
from test_busca_sentido_pagina import _montar, _postar
from test_painel import demo  # noqa: F401
from test_semelhanca_por_campo import AGORA, LINHAS_BUSCA, _dica, _ortogonal

CABECALHO = ('<thead><tr><th scope="col">Obra</th><th scope="col">Resumo</th><th scope="col">Ano</th>'
             '<th scope="col" class="num">Citações</th><th scope="col" class="num">Semelhança</th></tr></thead>')


# ---------------------------------------------------------------- regra do resumo preferido (uma só, nos dois lugares)
@pytest.mark.parametrize("linhas, esperado", [
    ([(1, "openalex", "do openalex"), (1, "crossref", "do crossref")], {1: "do crossref"}),
    ([(1, "crossref", "   "), (1, "openalex", "do openalex")], {1: "do openalex"}),
    ([(1, "crossref", None), (1, "openalex", None)], {}),
    ([(1, "outra", "da outra"), (1, "openalex", "do openalex")], {1: "do openalex"}),
    ([(1, "zeta", "z"), (1, "alfa", "a")], {1: "a"}),                                      # fontes desconhecidas: ordem alfabética
    ([(1, "crossref", "  com espaços  ")], {1: "  com espaços  "}),                       # o texto fica como foi gravado
    ([(2, "crossref", "dois"), (1, "crossref", "um")], {2: "dois", 1: "um"}),
    ([(1, "crossref", 5), (1, "openalex", "texto")], {1: "texto"}),                       # tipo errado: ignorado
    ([], {}),
])
def test_resumo_por_artigo(linhas, esperado):
    assert RS.resumo_por_artigo(linhas) == esperado
    assert RS.resumo_por_artigo(iter(linhas)) == esperado


def test_repositorio_usa_a_regra(tmp_path, monkeypatch):
    repo = RepositorioSQLite(tmp_path / "r.db")
    try:
        repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Um")
        repo.conn.commit()
        monkeypatch.setattr(RS, "resumo_por_artigo", lambda linhas: {1: "pela regra"})
        (a,) = repo.artigos_para_embeddings()
    finally:
        repo.fechar()
    assert a["resumo"] == "pela regra"


# ---------------------------------------------------------------- leitura: detalhes das obras
@pytest.fixture
def banco(tmp_path):
    repo = RepositorioSQLite(tmp_path / "d.db")
    try:
        repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Um", autores_publicacao="A Silva - Revista, 2020",
                      ano=2020, snippet="trecho um")
        repo._inserir("artigos", artigo_id=2, chave_dedup="k2", titulo="Dois", autores_publicacao=None, ano=None, snippet=None)
        repo.conn.execute("INSERT INTO artigo_metadados (artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, criado_em) "
                          "VALUES (1, 'openalex', '10.1/x', 'resumo openalex', 'Um', 2020, ?), "
                          "(1, 'crossref', '10.1/x', 'resumo crossref', 'Um', 2020, ?)", (AGORA, AGORA))
        repo.conn.commit()
    finally:
        repo.fechar()
    return LeituraPainelSQLite(tmp_path / "d.db")


def test_detalhes_das_obras(banco):
    assert banco.detalhes_das_obras([2, 1, 99]) == {
        1: {"autores": "A Silva - Revista, 2020", "ano": 2020, "trecho": "trecho um", "resumo": "resumo crossref",
            "encontrada_em": None, "citacoes": None},
        2: {"autores": None, "ano": None, "trecho": None, "resumo": None, "encontrada_em": None, "citacoes": None},
    }
    assert banco.detalhes_das_obras([]) == {}


def test_detalhes_em_duas_consultas_e_pela_regra(banco, monkeypatch):
    contagem = []
    original = LeituraPainelSQLite._consulta
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", lambda self, sql, args=(): contagem.append(sql) or original(self, sql, args))
    monkeypatch.setattr(RS, "resumo_por_artigo", lambda linhas: {2: "pela regra"})
    d = banco.detalhes_das_obras(list(range(1, 300)))
    assert len(contagem) == 2 and d[2]["resumo"] == "pela regra" and d[1]["resumo"] is None


def test_detalhes_sem_a_tabela_de_metadados(tmp_path):
    con = sqlite3.connect(tmp_path / "v.db")
    con.execute("CREATE TABLE artigos (artigo_id INTEGER PRIMARY KEY, titulo TEXT, autores_publicacao TEXT, ano INTEGER, snippet TEXT, "
                "citacoes INTEGER, primeira_vez_em TEXT)")
    con.execute("INSERT INTO artigos VALUES (1, 'Um', NULL, NULL, 'tr', NULL, NULL)")
    con.commit()
    con.close()
    assert LeituraPainelSQLite(tmp_path / "v.db").detalhes_das_obras([1]) == {
        1: {"autores": None, "ano": None, "trecho": "tr", "resumo": None, "encontrada_em": None, "citacoes": None}}


# ---------------------------------------------------------------- o texto mostrado e o que fica marcado
@pytest.mark.parametrize("campo, det, esperado", [
    ("resumo", {"resumo": "R", "trecho": "T"}, ("R", False, True)),
    ("trecho", {"resumo": None, "trecho": "T"}, ("T", False, True)),
    ("trecho", {"resumo": "R", "trecho": "T"}, ("T", False, True)),          # mostra o texto que correspondeu
    ("titulo", {"resumo": "R", "trecho": "T"}, ("R", True, False)),          # correspondeu o título: o resumo sem marca
    ("titulo", {"resumo": None, "trecho": "T"}, ("T", True, False)),
    ("titulo", {"resumo": "  ", "trecho": "  "}, (None, True, False)),
    ("ficha", {"resumo": "R", "trecho": "T"}, ("R", True, True)),            # vetor antigo: título e resumo juntos
    ("ficha", {"resumo": None, "trecho": None}, (None, True, False)),
    ("resumo", {"resumo": None, "trecho": "T"}, ("T", False, False)),        # o resumo sumiu depois: o trecho, sem marca
    (None, {"resumo": "R", "trecho": "T"}, ("R", False, False)),
    ("resumo", {}, (None, False, False)),                                      # sem detalhes
    ("resumo", {"resumo": "  R  ", "trecho": None}, ("R", False, True)),
    ("resumo", {"resumo": "x" * 600, "trecho": None}, ("x" * 600, False, True)),
    ("resumo", {"resumo": "x" * 601, "trecho": None}, ("x" * 600 + "…", False, True)),
    ("resumo", {"resumo": "a" * 599 + " b", "trecho": None}, ("a" * 599 + "…", False, True)),
])
def test_texto_e_marcas(campo, det, esperado):
    assert BL.texto_e_marcas(campo, det) == esperado


def test_itens_da_busca():
    brutos = [{"artigo_id": 1, "titulo": "Um", "similaridade": 0.8, "campo": "resumo", "notas": {"resumo": 0.8, "titulo": 0.5}},
              {"artigo_id": 2, "titulo": "  ", "similaridade": -0.1, "campo": "titulo", "notas": {"titulo": -0.1}},
              {"artigo_id": 3, "titulo": "Três", "similaridade": 0.5, "campo": "trecho", "notas": {"trecho": 0.5}}]
    detalhes = {1: {"autores": "A Silva", "ano": 2020, "trecho": None, "resumo": "R", "encontrada_em": "2026-12-01T10:00:00+00:00",
                    "citacoes": 3},
                2: {"autores": "  ", "ano": None, "trecho": "T", "resumo": None, "encontrada_em": None, "citacoes": None}}
    assert BL.itens_busca_sentido(brutos, detalhes) == [
        {"artigo_id": 1, "titulo": "Um", "similaridade": "80%", "pct": 80, "autores": "A Silva", "ano": 2020, "citacoes": 3,
         "encontrada_em": "2026-12-01T10:00:00+00:00", "texto": "R", "marcar_titulo": False, "marcar_texto": True},
        {"artigo_id": 2, "titulo": "Artigo nº 2", "similaridade": "0%", "pct": 0, "autores": None, "ano": None, "citacoes": None,
         "encontrada_em": None, "texto": "T", "marcar_titulo": True, "marcar_texto": False},
        {"artigo_id": 3, "titulo": "Três", "similaridade": "50%", "pct": 50, "autores": None, "ano": None, "citacoes": None,
         "encontrada_em": None, "texto": None, "marcar_titulo": False, "marcar_texto": False},   # sem detalhes: nada inventado
    ]


def test_itens_reaproveitam_os_da_lista(monkeypatch):
    monkeypatch.setattr(BL, "itens_obras_parecidas", lambda brutos: [{"artigo_id": 9, "titulo": "X", "similaridade": "1%",
                                                                     "correspondeu": None, "outras": None}])
    monkeypatch.setattr(BL, "texto_e_marcas", lambda campo, det: ("txt", True, True))
    (i,) = BL.itens_busca_sentido([{"artigo_id": 9, "titulo": "Y", "similaridade": 0.5}], {})
    assert (i["titulo"], i["similaridade"], i["pct"], i["texto"], i["marcar_titulo"]) == ("X", "1%", 1, "txt", True)


# ---------------------------------------------------------------- página
def test_pagina_em_tabela(demo, tmp_path):  # noqa: F811
    cli, copia = _montar(demo, tmp_path, indexar=False)
    con = sqlite3.connect(copia)
    a, b, c = [x[0] for x in con.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 3")]
    with con:
        con.execute("UPDATE artigos SET autores_publicacao = 'M Souza, J Lima - Revista X, 2021', ano = 2021, "
                    "snippet = 'um trecho <curto>', citacoes = NULL WHERE artigo_id = ?", (a,))
        con.execute("UPDATE artigos SET autores_publicacao = NULL, ano = NULL, snippet = NULL, citacoes = NULL WHERE artigo_id IN (?, ?)", (b, c))
        con.execute("DELETE FROM artigo_metadados WHERE artigo_id IN (?, ?, ?)", (a, b, c))
        con.execute("INSERT INTO artigo_metadados (artigo_id, fonte, doi, resumo, titulo_fonte, ano_fonte, criado_em) "
                    "VALUES (?, 'crossref', '10.1/a', 'O resumo do artigo & mais.', 't', 2021, ?)", (a, AGORA))
    titulos = {i: t for i, t in con.execute("SELECT artigo_id, titulo FROM artigos WHERE artigo_id IN (?, ?, ?)", (a, b, c))}
    con.close()
    repo = RepositorioSQLite(copia)
    sha = iter(range(1, 1000))

    def gravar(aid, campo, v):
        repo.salvar_embedding(aid, "simulado", 8, f"{next(sha):064x}", v, None, AGORA, campo=campo)
    try:
        gravar(c, "ficha", [1.0] + [0.0] * 7)
        r = _postar(cli, frase="viés algorítmico")
        from dominio import busca_sentido as DB
        chave = DB.chave_consulta(DB.limpar_frase("viés algorítmico"), "simulado", "simulado", 8)
        q = repo.vetor_em_cache(chave, "simulado", "simulado", 8)
        n = math.sqrt(sum(x * x for x in q))
        q = [x / n for x in q]
        u = _ortogonal(q, 1.7)
        mix = lambda p: [p * x + math.sqrt(1 - p * p) * y for x, y in zip(q, u)]  # noqa: E731
        gravar(a, "titulo", mix(0.5))
        gravar(a, "resumo", mix(0.9))
        gravar(b, "titulo", mix(0.7))
        gravar(c, "ficha", mix(0.3))
    finally:
        repo.fechar()
    t = cli.get(r.headers["location"]).text
    assert "<h2>Obras mais próximas</h2>\n" + _dica(LINHAS_BUSCA) + "\n" in t
    corpo = t[t.index('<div class="tabela-rolavel"><table class="tabela-busca-texto">'):]
    esperado = (
        '<div class="tabela-rolavel"><table class="tabela-busca-texto">\n'
        f"  {CABECALHO}\n"
        "  <tbody>\n"
        f'    <tr>\n      <td class="quebra"><a href="/literatura/artigos/{a}">{H.escape(titulos[a], quote=False)}</a>'
        '<br><small class="fornecedor">M Souza, J Lima - Revista X, 2021</small></td>\n'
        '      <td class="resumo-obra"><p class="trecho"><mark>O resumo do artigo &amp; mais.</mark></p></td>\n'
        '      <td>2021</td>\n      <td class="num"></td>\n      <td class="num">90%</td>\n    </tr>\n'
        f'    <tr>\n      <td class="quebra"><a href="/literatura/artigos/{b}"><mark>{H.escape(titulos[b], quote=False)}</mark></a></td>\n'
        '      <td class="resumo-obra"></td>\n'
        '      <td></td>\n      <td class="num"></td>\n      <td class="num">70%</td>\n    </tr>\n'
        f'    <tr>\n      <td class="quebra"><a href="/literatura/artigos/{c}"><mark>{H.escape(titulos[c], quote=False)}</mark></a></td>\n'
        '      <td class="resumo-obra"></td>\n'
        '      <td></td>\n      <td class="num"></td>\n      <td class="num">30%</td>\n    </tr>\n'
        "  </tbody></table></div>\n"
    )
    assert corpo.startswith(esperado), corpo[:3000]
    assert "<ol" not in corpo.split("</main>")[0]


def test_trecho_com_marcacao_e_escapado(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor",
                        lambda self, *a: [{"artigo_id": 1, "titulo": "T", "similaridade": 0.5, "campo": "trecho",
                                           "notas": {"trecho": 0.5}}])
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras",
                        lambda self, ids: {1: {"autores": "<i>A</i>", "ano": 1999, "trecho": "<script>x</script>", "resumo": None}})
    t = cli.get(r.headers["location"]).text
    assert "<script>x</script>" not in t and "&lt;script&gt;x&lt;/script&gt;" in t and "&lt;i&gt;A&lt;/i&gt;" in t
    assert "<td>1999</td>" in t and '<p class="trecho"><mark>&lt;script&gt;x&lt;/script&gt;</mark></p>' in t
    assert "Correspondeu" not in t.split("</main>")[0]                       # onde correspondeu é marcado, não dito


def test_detalhes_lidos_uma_vez_so_dos_resultados(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor",
                        lambda self, *a: [{"artigo_id": i, "titulo": "T", "similaridade": 0.5, "campo": "titulo",
                                           "notas": {"titulo": 0.5}} for i in (5, 3)])
    vistos = []
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: vistos.append(list(ids)) or {})
    cli.get(r.headers["location"])
    assert vistos == [[5, 3]]


def test_sem_resultado_nao_le_detalhes(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, *a: [])
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: (_ for _ in ()).throw(AssertionError("leu")))
    t = cli.get(r.headers["location"]).text
    assert '<p class="vazio">Nenhuma obra próxima encontrada.</p>' in t and "tabela-busca-texto" not in t.split("</main>")[0]
