"""Busca por palavras na propria base da literatura: titulo, autores e trecho das obras e o texto integral das paginas dos
documentos, pela mesma regra de casamento da busca no texto das secretarias (sem acento, sem diferenca de maiusculas e de
pontuacao, palavra inteira ou trecho qualquer). Os resultados sao os mesmos no SQLite e no PostgreSQL."""
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import busca_base as B
from dominio import solucoes as S
from test_apresentacao_publica import _nunca_abre_o_data_real  # noqa: F401
from test_painel_literatura import _veredito_escopo

VAZIO = {"obras": [], "paginas": []}


def _obra(i, titulo="", autores=None, snippet=None, ano=2020):
    return {"artigo_id": i, "titulo": titulo, "ano": ano, "autores_publicacao": autores, "snippet": snippet}


def _pag(i, numero, texto, doc=None):
    return {"artigo_id": i, "documento_id": doc if doc is not None else 100 + i, "numero": numero, "norm": S.normalizar(texto)}


def _buscar(q, obras=(), paginas=(), inteira=True):
    return B.buscar_palavras(q, list(obras), list(paginas), inteira)


# ---------------------------------------------------------------- regra de casamento
@pytest.mark.parametrize("q, inteira, titulo, casa", [
    ("Reconhecimento", True, "RECONHECIMENTO facial", True),
    ("policia", True, "A Polícia Militar", True),
    ("POLÍCIA", True, "policia militar", True),
    ("BO-Fácil", True, "o bo facil foi usado", True),
    ("bo facil", True, "o BO-Fácil foi usado", True),
    ("reconhecimento facial", True, "Reconhecimento   facial!", True),
    ("spia", True, "espiando", False),
    ("spia", False, "espiando", True),
    ("facial reconhecimento", True, "reconhecimento facial", False),
    ("ia", True, "IA na segurança", True),
    ("ia", True, "polícia", False),
    ("ia", False, "polícia", True),
])
def test_regra_de_casamento_igual_a_da_busca_no_texto(q, inteira, titulo, casa):
    r = _buscar(q, [_obra(1, titulo)], inteira=inteira)
    assert [o["artigo_id"] for o in r["obras"]] == ([1] if casa else [])


@pytest.mark.parametrize("q", ["", "   ", "!!!", "—", "\t\n", "_"])
def test_busca_sem_letras_nem_numeros_nao_acha_nada(q):
    assert _buscar(q, [_obra(1, "qualquer _ coisa !!!")], [_pag(1, 1, "texto !!! _")]) == VAZIO


def test_campos_vazios_ou_nulos_nao_quebram():
    obras = [_obra(1, "", None, None, None), _obra(2, "Drones", None, None, None)]
    r = _buscar("drones", obras, [_pag(1, 1, ""), _pag(1, 2, None)])
    assert [o["artigo_id"] for o in r["obras"]] == [2] and r["paginas"] == []
    assert r["obras"][0]["ano"] is None


# ---------------------------------------------------------------- obras
def test_obra_traz_campos_contagem_e_marcas():
    obras = [_obra(7, "Drones e policia", "Silva; Drones, A.", "Drones no uso de drones.", 2019)]
    r = _buscar("drones", obras)
    assert r["obras"] == [{
        "artigo_id": 7, "titulo": "Drones e policia", "ano": 2019, "n_ocorrencias": 4,
        "campos": ["titulo", "autores_publicacao", "snippet"],
        "titulo_marcado": [("Drones", True), (" e policia", False)],
        "autores_marcado": [("Silva; ", False), ("Drones", True), (", A.", False)],
        "snippet_marcado": [("Drones", True), (" no uso de ", False), ("drones", True), (".", False)],
    }]
    assert r["paginas"] == []


@pytest.mark.parametrize("obra, campos", [
    (_obra(1, "x", "y", "drones"), ["snippet"]),
    (_obra(1, "x", "drones", "z"), ["autores_publicacao"]),
    (_obra(1, "drones", None, "drones"), ["titulo", "snippet"]),
])
def test_campos_na_ordem_fixa(obra, campos):
    r = _buscar("drones", [obra])
    assert r["obras"][0]["campos"] == campos
    assert r["obras"][0]["autores_marcado"] == S.marcar_ocorrencias(obra["autores_publicacao"] or "", "drones", True)
    assert r["obras"][0]["snippet_marcado"] == S.marcar_ocorrencias(obra["snippet"] or "", "drones", True)


def test_obras_por_ocorrencias_e_empate_pelo_menor_id():
    obras = [_obra(9, "drones"), _obra(5, "drones e drones"), _obra(3, "drones e drones"), _obra(1, "nada"), _obra(2, "drones")]
    r = _buscar("drones", obras)
    assert [(o["artigo_id"], o["n_ocorrencias"]) for o in r["obras"]] == [(3, 2), (5, 2), (2, 1), (9, 1)]


def test_contagem_soma_os_tres_campos():
    r = _buscar("drones", [_obra(4, "drones", "drones", "drones e drones"), _obra(2, "drones e drones e drones")])
    assert [(o["artigo_id"], o["n_ocorrencias"]) for o in r["obras"]] == [(4, 4), (2, 3)]


# ---------------------------------------------------------------- paginas dos documentos
def test_pagina_traz_titulo_da_obra_e_contagem_sem_trechos():
    texto = "Introdução. O reconhecimento facial é usado. Reconhecimento outra vez."
    r = _buscar("reconhecimento", [_obra(3, "Um estudo")], [_pag(3, 5, texto, doc=42)])
    assert r["obras"] == []
    assert r["paginas"] == [{"artigo_id": 3, "titulo": "Um estudo", "documento_id": 42, "numero": 5, "n_ocorrencias": 2}]


def test_paginas_por_ocorrencias_depois_obra_depois_numero():
    paginas = [_pag(2, 9, "drones"), _pag(2, 1, "drones"), _pag(1, 7, "drones"), _pag(3, 2, "drones e drones"), _pag(1, 3, "nada")]
    obras = [_obra(i, f"T{i}") for i in (1, 2, 3)]
    r = _buscar("drones", obras, paginas)
    assert [(p["artigo_id"], p["numero"]) for p in r["paginas"]] == [(3, 2), (1, 7), (2, 1), (2, 9)]


def test_pagina_de_obra_que_nao_esta_na_lista_fica_de_fora():
    r = _buscar("drones", [_obra(1, "T1")], [_pag(1, 1, "drones"), _pag(8, 1, "drones")])
    assert [p["artigo_id"] for p in r["paginas"]] == [1]


def test_trecho_qualquer_tambem_nas_paginas():
    assert _buscar("spia", [_obra(1, "T")], [_pag(1, 1, "estava espiando")], inteira=False)["paginas"][0]["n_ocorrencias"] == 1
    assert _buscar("spia", [_obra(1, "T")], [_pag(1, 1, "estava espiando")])["paginas"] == []


# ---------------------------------------------------------------- trechos marcados (so das paginas mostradas)
@pytest.mark.parametrize("texto, q, inteira, largura, maximo", [
    ("Introdução. " + "x " * 40 + "O reconhecimento facial é usado. " + "y " * 40 + "Reconhecimento outra vez.", "reconhecimento", True, 40, 2),
    ("Introdução. " + "x " * 40 + "O reconhecimento facial é usado. " + "y " * 40 + "Reconhecimento outra vez.", "reconhecimento", True, 40, 1),
    ("estava espiando", "spia", False, 160, 2),
    ("estava espiando", "spia", True, 160, 2),
    ("A Polícia; a POLICIA.", "policia", True, 5, 3),
    ("", "policia", True, 160, 2),
    (None, "policia", True, 160, 2),
    ("texto", "!!!", True, 160, 2),
])
def test_trechos_marcados_iguais_aos_da_busca_no_texto(texto, q, inteira, largura, maximo):
    esperado = [S.marcar_ocorrencias(a + b + c, q, inteira) for a, b, c in S.trechos_ao_redor(texto, q, largura, inteira, maximo)]
    assert S.trechos_marcados(texto, q, inteira, largura, maximo) == esperado
    assert S.trechos_marcados(texto, q, inteira, largura, maximo, S.normalizar(texto)) == esperado


def test_trechos_marcados_reais():
    t = S.trechos_marcados("Um drone. " + "z " * 30 + "Outro DRONE aqui.", "drone", True, 10, 2)
    assert len(t) == 2 and [p for p, m in t[0] if m] == ["drone"] and [p for p, m in t[1] if m] == ["DRONE"]


def test_trechos_marcados_usa_o_texto_normalizado_dado(monkeypatch):
    original, chamadas = S.normalizar, []
    monkeypatch.setattr(S, "normalizar", lambda t: chamadas.append(t) or original(t))
    texto = "o drone " + "z " * 200                   # longo: o trecho marcado e menor que o texto inteiro
    S.trechos_marcados(texto, "drone", True, 10, 2, original(texto))
    assert texto not in chamadas and chamadas


def test_entradas_nao_sao_alteradas():
    obras, paginas = [_obra(1, "drones")], [_pag(1, 1, "drones")]
    copia = ([dict(o) for o in obras], [dict(p) for p in paginas])
    _buscar("drones", obras, paginas)
    assert (obras, paginas) == copia


# ---------------------------------------------------------------- uma regra so (ancoras)
def test_usa_as_funcoes_da_busca_no_texto(monkeypatch):
    chamadas = {"normalizar": 0, "marcar": 0, "contar": 0}
    for nome, chave in (("normalizar", "normalizar"), ("marcar_ocorrencias", "marcar"), ("contar_ocorrencias", "contar")):
        original = getattr(S, nome)

        def espia(*a, _o=original, _c=chave, **k):
            chamadas[_c] += 1
            return _o(*a, **k)
        monkeypatch.setattr(S, nome, espia)
    _buscar("drones", [_obra(1, "drones")], [_pag(1, 1, "drones")])
    assert all(n > 0 for n in chamadas.values()), chamadas


def test_contagem_e_a_da_busca_no_texto(monkeypatch):
    monkeypatch.setattr(S, "contar_ocorrencias", lambda norm, termo: 7)
    r = _buscar("drones", [_obra(1, "drones")], [_pag(1, 1, "drones")])
    assert r["obras"][0]["n_ocorrencias"] == 21 and r["paginas"][0]["n_ocorrencias"] == 7


def test_contar_ocorrencias_sem_sobreposicao():
    # mesma conta de antes na busca no texto: com palavra inteira, duas ocorrencias coladas dividem o espaco e contam uma vez
    assert S.contar_ocorrencias(S.normalizar("ab ab ab"), " ab ") == 2
    assert S.contar_ocorrencias(S.normalizar("ab ab ab"), "ab") == 3


def test_rota_da_busca_no_texto_usa_a_mesma_contagem_e_os_mesmos_trechos():
    import inspect
    from painel.rotas_extras import solucoes as R
    fonte = inspect.getsource(R)
    assert not hasattr(R, "_ocorrencias")
    assert "dom.contar_ocorrencias(" in fonte and "dom.trechos_marcados(" in fonte
    assert "trechos_ao_redor(" not in fonte


# ---------------------------------------------------------------- leitura do banco
@pytest.fixture
def banco(tmp_path):
    caminho = tmp_path / "b.db"
    repo = RepositorioSQLite(caminho)
    for i in range(1, 7):
        repo._inserir("artigos", artigo_id=i, chave_dedup=f"k{i}", titulo=f"Artigo {i}", ano=2000 + i,
                      autores_publicacao=f"Autor {i}", snippet=f"Trecho {i}")
    for i in range(1, 6):                       # o artigo 6 nao esta no relatorio (nenhuma ocorrencia)
        repo._inserir("ocorrencias_manuais", artigo_id=i, base="ieee", termo_id="t1")
    repo.conn.commit()
    repo.salvar_documento_artigo(1, "pdf", "envio", "a1", "s1a", [(1, "velho")], "pypdf")
    repo.salvar_documento_artigo(1, "pdf", "envio", "a1b", "s1b", [(2, "dois"), (1, "um"), (3, "   ")], "pypdf")
    repo.salvar_documento_artigo(2, "pdf", "envio", "a2", "s2", [(1, "pagina do oculto")], "pypdf")
    repo.salvar_documento_artigo(3, "pdf", "envio", "a3", "s3", [(4, "quatro"), (2, "")], "pypdf")
    repo.salvar_documento_artigo(6, "pdf", "envio", "a6", "s6", [(1, "fora do relatorio")], "pypdf")
    repo.conn.close()
    _veredito_escopo(caminho, 2)                # excluido pelo modelo e ninguem decidiu: oculto
    _veredito_escopo(caminho, 4)                # excluido pelo modelo, mas uma pessoa decidiu: visivel (D116)
    c = sqlite3.connect(caminho)
    c.execute("INSERT INTO triagem (artigo_id, decisao, revisor) VALUES (4, 'excluir', 'ana')")
    c.commit()
    c.close()
    return caminho


def _doc_atual(banco, artigo_id):
    c = sqlite3.connect(banco)
    try:
        return c.execute("SELECT MAX(documento_id) FROM artigo_documentos WHERE artigo_id = ?", (artigo_id,)).fetchone()[0]
    finally:
        c.close()


def test_leitura_traz_obras_visiveis_e_o_documento_atual_de_cada_uma(banco):
    t = LeituraPainelSQLite(banco).obras_busca_literatura()
    assert t["obras"] == [{"artigo_id": i, "titulo": f"Artigo {i}", "ano": 2000 + i, "autores_publicacao": f"Autor {i}",
                           "snippet": f"Trecho {i}"} for i in (1, 3, 4, 5)]
    assert t["documentos"] == [{"artigo_id": 1, "documento_id": _doc_atual(banco, 1)},
                               {"artigo_id": 3, "documento_id": _doc_atual(banco, 3)}]
    assert set(t) == {"obras", "documentos"}


def test_leitura_das_paginas_so_dos_documentos_pedidos_e_com_texto(banco):
    l = LeituraPainelSQLite(banco)
    d1, d3, d2 = _doc_atual(banco, 1), _doc_atual(banco, 3), _doc_atual(banco, 2)
    assert l.paginas_busca_literatura([d3, d1]) == [
        {"documento_id": d1, "numero": 1, "texto": "um"}, {"documento_id": d1, "numero": 2, "texto": "dois"},
        {"documento_id": d3, "numero": 4, "texto": "quatro"}]
    assert l.paginas_busca_literatura([d2]) == [{"documento_id": d2, "numero": 1, "texto": "pagina do oculto"}]
    assert l.paginas_busca_literatura([]) == []
    assert l.paginas_busca_literatura([999999]) == []


def test_leitura_das_paginas_em_lotes(banco):
    l = LeituraPainelSQLite(banco)
    d1 = _doc_atual(banco, 1)
    ids = list(range(100000, 101200)) + [d1]
    assert [p["numero"] for p in l.paginas_busca_literatura(ids)] == [1, 2]


def test_leitura_sem_banco(tmp_path):
    l = LeituraPainelSQLite(tmp_path / "nao_existe.db")
    assert l.obras_busca_literatura() == {"obras": [], "documentos": []}
    assert l.paginas_busca_literatura([1]) == []
    assert not (tmp_path / "nao_existe.db").exists()


def _tudo(l):
    t = l.obras_busca_literatura()
    docs = {d["documento_id"]: d["artigo_id"] for d in t["documentos"]}
    paginas = [{"artigo_id": docs[p["documento_id"]], "documento_id": p["documento_id"], "numero": p["numero"],
                "norm": S.normalizar(p["texto"])} for p in l.paginas_busca_literatura(list(docs))]
    return t["obras"], paginas


def test_leitura_e_busca_juntas(banco):
    obras, paginas = _tudo(LeituraPainelSQLite(banco))
    assert [o["artigo_id"] for o in B.buscar_palavras("Artigo", obras, paginas, True)["obras"]] == [1, 3, 4, 5]
    assert [p["numero"] for p in B.buscar_palavras("dois", obras, paginas, True)["paginas"]] == [2]
    assert B.buscar_palavras("oculto", obras, paginas, True) == VAZIO
    assert B.buscar_palavras("velho", obras, paginas, True) == VAZIO
    assert B.buscar_palavras("relatorio", obras, paginas, True) == VAZIO


def test_leitura_no_postgres_igual_ao_sqlite(pg_url, banco):
    from adaptadores import migrador_postgres as M
    from adaptadores.leitura_postgres import LeituraPainelPostgres
    from adaptadores.postgres import conexao as CX, importador as I
    M.aplicar(pg_url)
    I.importar(banco, pg_url)
    pool = CX.criar_pool(pg_url)
    try:
        pg = LeituraPainelPostgres(pool, CX.chaves_do_banco(pool))
        obras_pg, paginas_pg = _tudo(pg)
        ids_pg = [d["documento_id"] for d in pg.obras_busca_literatura()["documentos"]]
        lotes_pg = pg.paginas_busca_literatura(list(range(100000, 101200)) + ids_pg)
        vazio_pg = pg.paginas_busca_literatura([])
    finally:
        pool.close()
    obras_sq, paginas_sq = _tudo(LeituraPainelSQLite(banco))
    sem_doc = lambda ps: [{k: v for k, v in p.items() if k != "documento_id"} for p in ps]
    assert obras_pg == obras_sq and sem_doc(paginas_pg) == sem_doc(paginas_sq)
    assert [p["numero"] for p in lotes_pg] == [1, 2, 4] and vazio_pg == []
