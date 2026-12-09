"""Pagina "Buscar na literatura" (GET /literatura/buscar): procura uma palavra ou frase no titulo, nos autores e no trecho das obras
e no texto integral do documento atual de cada obra, pela regra da busca no texto. So para quem entrou no painel; o texto
normalizado das paginas fica em memoria por documento e os trechos so sao montados para as paginas mostradas."""
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from adaptadores.leitura_sqlite import LeituraPainelSQLite  # noqa: E402
from adaptadores.repositorio_sqlite import RepositorioSQLite  # noqa: E402
from dominio import autenticacao as A  # noqa: E402
from dominio import solucoes as S  # noqa: E402
from painel.rotas_extras import busca_literatura as BL  # noqa: E402
from painel.rotas_extras import solucoes as SOL  # noqa: E402
from test_painel import _app, demo  # noqa: E402,F401
from test_painel_literatura import _veredito_escopo  # noqa: E402
from test_divulgacao_acesso import _painel  # noqa: E402
from test_autenticacao import _criar, _entrar  # noqa: E402
from apoio_divulgacao import gravar_politica  # noqa: E402
from test_apresentacao_publica import _nunca_abre_o_data_real  # noqa: E402,F401

COMO_LER = [
    "Maiúsculas, acentos e pontuação não importam (“reconhecimento-facial” acha “Reconhecimento facial”).",
    "Com <strong>só palavra inteira</strong>, “ia” acha “IA” mas não “polícia”. Sem a opção, qualquer trecho serve.",
    ('Operadores: <code>"frase exata"</code>; <code>-palavra</code> ou <code>-"frase"</code> excluem; '
     '<code>câmeras OR drones</code> aceita qualquer uma. Sem aspas, as palavras seguidas formam um trecho.'),
    "Entram as obras da lista de artigos; as que o modelo excluiu e ninguém decidiu ficam de fora, como lá.",
    "No texto integral entra só o documento mais recente de cada obra. Obras sem documento são pesquisadas só pelo título, pelos autores e pelo trecho.",
]
SUB = ('<p class="sub">Procura uma palavra ou frase no <strong>título, nos autores e no trecho</strong> de cada obra e no '
       '<strong>texto integral</strong> dos documentos enviados. Nada aqui grava dados e nenhuma busca na internet é feita.</p>')


def _ids_do_relatorio(banco, n):
    c = sqlite3.connect(banco)
    try:
        return [r[0] for r in c.execute("SELECT artigo_id FROM r_artigos ORDER BY artigo_id LIMIT ?", (n,))]
    finally:
        c.close()


def _preparar(banco):
    """Cinco obras do relatorio com textos controlados: A cita no titulo, B nos autores e no trecho, C so no documento (o atual;
    o antigo cita outra palavra), D foi excluida pelo modelo e nao aparece, E nao cita nada."""
    a, b, c_, d, e = _ids_do_relatorio(banco, 5)
    con = sqlite3.connect(banco)
    con.execute("UPDATE artigos SET titulo = 'Zebraquântica na polícia', autores_publicacao = 'Silva', snippet = 'nada' WHERE artigo_id = ?", (a,))
    con.execute("UPDATE artigos SET titulo = 'Outro estudo', autores_publicacao = 'Zebraquantica, J.', snippet = 'A zebraquântica e a zebraquantica.' WHERE artigo_id = ?", (b,))
    con.execute("UPDATE artigos SET titulo = 'Estudo com documento', autores_publicacao = 'Souza', snippet = 'nada' WHERE artigo_id = ?", (c_,))
    con.execute("UPDATE artigos SET titulo = 'Zebraquântica oculta', autores_publicacao = 'X', snippet = 'nada' WHERE artigo_id = ?", (d,))
    con.execute("UPDATE artigos SET titulo = 'Sem relação', autores_publicacao = 'Y', snippet = 'nada' WHERE artigo_id = ?", (e,))
    con.execute("DELETE FROM triagem WHERE artigo_id = ?", (d,))      # ninguem decidiu D: a exclusao do modelo vale
    con.commit()
    con.close()
    repo = RepositorioSQLite(banco)
    repo.salvar_documento_artigo(c_, "pdf", "envio", "v1", "sha-v1", [(1, "palavraantiga apenas")], "pypdf")
    repo.salvar_documento_artigo(c_, "pdf", "envio", "v2", "sha-v2",
                                 [(1, "Introdução sem o termo."), (3, "Aqui a ZEBRAQUÂNTICA aparece. " + "x " * 120 + "E zebraquântica de novo.")], "pypdf")
    repo.salvar_documento_artigo(d, "pdf", "envio", "vd", "sha-vd", [(1, "zebraquântica no oculto")], "pypdf")
    repo.conn.close()
    _veredito_escopo(banco, d)
    return {"a": a, "b": b, "c": c_, "d": d, "e": e}


@pytest.fixture
def amb(demo, tmp_path):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    ids = _preparar(copia)
    app, _ = _app(copia, raw, tmp_path, nome="real")
    return TestClient(app), ids, copia, app


def _texto(html):
    import re
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


# ---------------------------------------------------------------- pagina sem busca
def test_pagina_sem_busca_mostra_o_formulario_e_como_ler(amb):
    cli, *_ = amb
    r = cli.get("/literatura/buscar")
    assert r.status_code == 200
    h = r.text
    assert '<link rel="stylesheet" href="/static/solucoes.css">' in h
    assert "<title>Buscar na literatura" in h and "<h1>Buscar na literatura</h1>" in h and SUB in h
    assert '<form class="form-busca" method="get" action="/literatura/buscar" role="search">' in h
    assert (f'<input type="search" id="q" name="q" value="" minlength="{SOL.Q_MIN}" maxlength="{SOL.Q_MAX}" required '
            'placeholder="Por exemplo: reconhecimento facial">') in h
    assert f"Palavra ou frase ({SOL.Q_MIN} a {SOL.Q_MAX} caracteres)" in h
    assert '<input type="checkbox" id="inteira" name="inteira" value="1"> Só palavra inteira' in h
    assert '<button class="botao" type="submit">Buscar</button>' in h
    assert '<h2 id="h-como">Como pesquisar</h2>' in h
    assert all(f"<li>{t}</li>" in h for t in COMO_LER)
    assert 'id="h-obras"' not in h and 'id="h-paginas"' not in h


# ---------------------------------------------------------------- validacao (a mesma da busca no texto)
@pytest.mark.parametrize("q, aviso", [
    ("ab", f"A busca precisa ter de {SOL.Q_MIN} a {SOL.Q_MAX} caracteres (a sua tem 2)."),
    ("  ab  ", f"A busca precisa ter de {SOL.Q_MIN} a {SOL.Q_MAX} caracteres (a sua tem 2)."),
    ("z" * (SOL.Q_MAX + 1), f"A busca precisa ter de {SOL.Q_MIN} a {SOL.Q_MAX} caracteres (a sua tem {SOL.Q_MAX + 1})."),
    ("!!!", "A busca precisa ter letras ou números."),
    ("— — —", "A busca precisa ter letras ou números."),
])
def test_busca_invalida_400_com_o_aviso(amb, q, aviso):
    cli, *_ = amb
    r = cli.get("/literatura/buscar", params={"q": q})
    assert r.status_code == 400
    assert f'<div class="aviso aviso-forte" role="alert">{aviso}</div>' in r.text
    assert 'id="h-obras"' not in r.text and 'id="h-como"' not in r.text


@pytest.mark.parametrize("q, esperado", [
    ("", None), ("   ", None), ("ab", f"A busca precisa ter de {SOL.Q_MIN} a {SOL.Q_MAX} caracteres (a sua tem 2)."),
    ("abc", None), ("z" * SOL.Q_MAX, None), ("!!!", "A busca precisa ter letras ou números."), ("a_b", None),
    ("!!", f"A busca precisa ter de {SOL.Q_MIN} a {SOL.Q_MAX} caracteres (a sua tem 2)."),               # tamanho antes de letras
    ("!" * (SOL.Q_MAX + 1), f"A busca precisa ter de {SOL.Q_MIN} a {SOL.Q_MAX} caracteres (a sua tem {SOL.Q_MAX + 1})."),
])
def test_aviso_da_busca(q, esperado):
    assert SOL.aviso_da_busca(q.strip()) == esperado


def test_as_duas_buscas_usam_o_mesmo_aviso(amb, monkeypatch):
    cli, *_ = amb
    monkeypatch.setattr(SOL, "aviso_da_busca", lambda q: "AVISO-UNICO" if q == "zebraquantica" else None)
    for rota in ("/literatura/buscar", "/buscar-texto"):
        r = cli.get(rota, params={"q": "zebraquantica"})
        assert r.status_code == 400 and "AVISO-UNICO" in r.text, rota


# ---------------------------------------------------------------- resultados
def test_resultados_de_obras_e_de_paginas(amb):
    cli, ids, *_ = amb
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    t = _texto(h)
    assert '<h2 id="h-obras">Obras</h2>' in h and '<h2 id="h-paginas">Texto integral dos documentos</h2>' in h
    assert h.index('id="h-obras"') < h.index('id="h-paginas"')
    # obras: B (3 ocorrencias: autores 1, trecho 2) antes de A (1); D oculta, C e E sem citacao fora do documento
    linhas = h[h.index('id="h-obras"'):h.index('id="h-paginas"')]
    assert linhas.index(f'href="/literatura/artigos/{ids["b"]}"') < linhas.index(f'href="/literatura/artigos/{ids["a"]}"')
    assert f'/literatura/artigos/{ids["d"]}"' not in h and f'/literatura/artigos/{ids["e"]}"' not in h
    assert f'<a href="/literatura/artigos/{ids["a"]}"><mark>Zebraquântica</mark> na polícia</a>' in linhas
    assert "<td>autores, trecho</td>" in linhas and "<td>título</td>" in linhas
    assert '<small class="fornecedor"><mark>Zebraquantica</mark>, J.</small>' in linhas
    assert '<p class="trecho">A <mark>zebraquântica</mark> e a <mark>zebraquantica</mark>.</p>' in linhas
    assert linhas.count('<p class="trecho">') == 1                      # o trecho so aparece quando cita a busca
    # paginas: so a pagina 3 do documento atual de C, com os dois trechos
    paginas = h[h.index('id="h-paginas"'):]
    assert paginas.count('href="/literatura/artigos/') == 1 and f'href="/literatura/artigos/{ids["c"]}"' in paginas
    assert "<td>p. 3</td>" in paginas and "<mark>ZEBRAQUÂNTICA</mark>" in paginas and "<mark>zebraquântica</mark>" in paginas
    assert "palavraantiga" not in paginas
    assert "2 obras citam “zebraquantica” no título, nos autores ou no trecho." in t
    assert "1 página de documento cita “zebraquantica”." in t


def test_contagem_do_que_foi_pesquisado(amb):
    cli, ids, copia, _ = amb
    l = LeituraPainelSQLite(copia)
    o = l.obras_busca_literatura()
    n_obras = len(o["obras"])
    n_pags = len(l.paginas_busca_literatura([d["documento_id"] for d in o["documentos"]]))
    t = _texto(cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text)
    assert f"Foram pesquisadas {n_obras} obras e {n_pags} páginas de documentos." in t


def test_nada_encontrado(amb):
    cli, *_ = amb
    t = _texto(cli.get("/literatura/buscar", params={"q": "inexistentexyz"}).text)
    assert "Nenhuma obra cita “inexistentexyz” no título, nos autores ou no trecho." in t
    assert "Nenhuma página de documento cita “inexistentexyz”." in t


def test_palavra_inteira(amb):
    cli, ids, *_ = amb
    com = cli.get("/literatura/buscar", params={"q": "zebraquant", "inteira": "1"}).text
    sem = cli.get("/literatura/buscar", params={"q": "zebraquant"}).text
    assert "Nenhuma obra cita “zebraquant”" in _texto(com)
    assert f'href="/literatura/artigos/{ids["a"]}"' in sem
    assert '<input type="checkbox" id="inteira" name="inteira" value="1" checked>' in com


def test_busca_e_escapada(amb):
    cli, *_ = amb
    h = cli.get("/literatura/buscar", params={"q": "<b>zebraquantica</b>"}).text
    assert "<b>zebraquantica</b>" not in h and "&lt;b&gt;zebraquantica&lt;/b&gt;" in h


def test_limites_de_obras_e_de_paginas_mostradas(amb, monkeypatch):
    cli, ids, *_ = amb
    monkeypatch.setattr(BL, "MAX_OBRAS", 1)
    monkeypatch.setattr(BL, "MAX_PAGINAS", 1)
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    assert 'id="h-obras"' in h and 'id="h-paginas"' in h
    obras = h[h.index('id="h-obras"'):h.index('id="h-paginas"')]
    assert obras.count('href="/literatura/artigos/') == 1 and f'href="/literatura/artigos/{ids["b"]}"' in obras
    assert "mostrando a 1 com mais ocorrências" in _texto(obras)
    assert "mostrando" not in _texto(h[h.index('id="h-paginas"'):])


def test_trechos_so_das_paginas_mostradas(amb, monkeypatch):
    cli, ids, copia, _ = amb
    repo = RepositorioSQLite(copia)
    repo.salvar_documento_artigo(ids["a"], "pdf", "envio", "va", "sha-va", [(n, "zebraquântica") for n in range(1, 6)], "pypdf")
    repo.conn.close()
    chamadas = []
    original = S.trechos_marcados
    monkeypatch.setattr(S, "trechos_marcados", lambda *a, **k: chamadas.append(a) or original(*a, **k))
    monkeypatch.setattr(BL, "MAX_PAGINAS", 2)
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    assert len(chamadas) == 2
    assert "mostrando as 2 com mais ocorrências" in _texto(h[h.index('id="h-paginas"'):])


# ---------------------------------------------------------------- cache das paginas
def test_cache_le_cada_documento_uma_vez(amb, monkeypatch):
    cli, ids, copia, _ = amb
    pedidos = []
    original = LeituraPainelSQLite.paginas_busca_literatura
    monkeypatch.setattr(LeituraPainelSQLite, "paginas_busca_literatura",
                        lambda self, docs: pedidos.append(sorted(docs)) or original(self, docs))
    cli.get("/literatura/buscar", params={"q": "zebraquantica"})
    assert len(pedidos) == 1 and pedidos[0]
    cli.get("/literatura/buscar", params={"q": "estudo"})
    assert len(pedidos) == 1                                   # nada novo: nenhuma leitura de paginas
    repo = RepositorioSQLite(copia)
    repo.salvar_documento_artigo(ids["e"], "pdf", "envio", "ve", "sha-ve", [(2, "zebraquântica nova")], "pypdf")
    novo = repo.conn.execute("SELECT MAX(documento_id) FROM artigo_documentos").fetchone()[0]
    repo.conn.close()
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    assert pedidos[1:] == [[novo]]                             # so o documento novo
    assert f'href="/literatura/artigos/{ids["e"]}"' in h[h.index('id="h-paginas"'):]


def test_cache_recomeca_quando_passa_do_orcamento(amb, monkeypatch):
    cli, ids, copia, _ = amb
    pedidos = []
    original = LeituraPainelSQLite.paginas_busca_literatura
    monkeypatch.setattr(LeituraPainelSQLite, "paginas_busca_literatura",
                        lambda self, docs: pedidos.append(sorted(docs)) or original(self, docs))
    monkeypatch.setattr(BL, "ORCAMENTO_CACHE", 1)
    cli.get("/literatura/buscar", params={"q": "zebraquantica"})
    cli.get("/literatura/buscar", params={"q": "zebraquantica"})
    assert len(pedidos) == 2 and pedidos[0] == pedidos[1]


def test_aquecimento_enche_o_cache_ao_subir(demo, tmp_path, monkeypatch):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    _preparar(copia)
    app, _ = _app(copia, raw, tmp_path, nome="real")
    pedidos = []
    original = LeituraPainelSQLite.paginas_busca_literatura
    monkeypatch.setattr(LeituraPainelSQLite, "paginas_busca_literatura",
                        lambda self, docs: pedidos.append(sorted(docs)) or original(self, docs))
    with TestClient(app) as cli:
        t = getattr(app.state, "aquecimento_busca_literatura", None)
        assert t is not None
        t.join(30)
        assert len(pedidos) == 1
        cli.get("/literatura/buscar", params={"q": "zebraquantica"})
        assert len(pedidos) == 1


def test_aquecimento_que_falha_nao_derruba_o_painel(demo, tmp_path, monkeypatch):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    app, _ = _app(copia, raw, tmp_path, nome="real")

    def quebra(self):
        raise RuntimeError("falhou")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_busca_literatura", quebra)
    with TestClient(app) as cli:
        t = getattr(app.state, "aquecimento_busca_literatura", None)
        assert t is not None
        t.join(30)
        assert not t.is_alive() and cli.get("/").status_code == 200


# ---------------------------------------------------------------- acesso e ligacoes
def test_regra_da_rota_e_fora_da_divulgacao_publica():
    assert ("GET", "/literatura/buscar", "ver_painel") in A.REGRAS_ROTAS
    from dominio import divulgacao
    assert "/literatura/buscar" not in divulgacao.ROTAS_PUBLICAS


def test_visitante_anonimo_vai_para_a_entrada_e_o_leitor_busca(demo, tmp_path):  # noqa: F811
    app, contas, contas_db, copia = _painel(demo, tmp_path, banco="real")
    _preparar(copia)
    gravar_politica(contas, "real")
    visitante = TestClient(app)
    r = visitante.get("/literatura/buscar", params={"q": "zebraquantica"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/entrar")
    _criar((visitante, contas, None, contas_db), "leo", "Leitor")
    leitor = TestClient(app)
    assert _entrar(leitor, "leo").status_code == 303
    h = leitor.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    assert '<h2 id="h-paginas">Texto integral dos documentos</h2>' in h and "<mark>ZEBRAQUÂNTICA</mark>" in h


def test_lista_de_artigos_leva_a_busca(amb):
    cli, *_ = amb
    h = cli.get("/literatura/artigos", params={"q": "polícia facial"}).text
    assert ('<p class="ir-busca"><a href="/literatura/buscar?q=pol%C3%ADcia+facial">'
            "Buscar também no texto integral dos documentos</a></p>") in h
    h0 = cli.get("/literatura/artigos").text
    assert ('<p class="ir-busca"><a href="/literatura/buscar">'
            "Buscar também no texto integral dos documentos</a></p>") in h0


# ---------------------------------------------------------------- parametros da requisicao
@pytest.mark.parametrize("params", [{"q": "   "}, {"q": ""}, {}, {"q": "   ", "inteira": "1"}, {"outro": "x"}])
def test_busca_vazia_mostra_so_o_formulario(amb, params):
    cli, *_ = amb
    r = cli.get("/literatura/buscar", params=params)
    assert r.status_code == 200 and 'id="h-como"' in r.text and 'id="h-obras"' not in r.text and 'role="alert"' not in r.text


@pytest.mark.parametrize("valor, marcada", [("1", True), ("on", True), ("true", True), ("TRUE", False), ("On", False),
                                             ("0", False), ("sim", False), ("", False)])
def test_so_palavra_inteira_pelos_tres_valores(amb, valor, marcada):
    cli, ids, *_ = amb
    h = cli.get("/literatura/buscar", params={"q": "zebraquant", "inteira": valor, "outro": "ignorado"}).text
    assert ('<input type="checkbox" id="inteira" name="inteira" value="1" checked>' in h) is marcada
    assert (f'href="/literatura/artigos/{ids["a"]}"' in h) is (not marcada)


# ---------------------------------------------------------------- textos, plurais e escape
def test_singular_plural_e_ano_vazio(amb):
    cli, ids, copia, _ = amb
    con = sqlite3.connect(copia)
    con.execute("UPDATE artigos SET ano = NULL WHERE artigo_id = ?", (ids["a"],))
    con.commit()
    con.close()
    t = _texto(cli.get("/literatura/buscar", params={"q": "zebraquantica na"}).text)   # so o titulo de A tem a frase
    assert "1 obra cita “zebraquantica na” no título, nos autores ou no trecho." in t
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica na"}).text
    linha = h[h.index(f'href="/literatura/artigos/{ids["a"]}"'):]
    assert linha.split("</tr>")[0].count("<td></td>") == 1                          # o ano vazio
    repo = RepositorioSQLite(copia)
    repo.salvar_documento_artigo(ids["a"], "pdf", "envio", "va", "sha-va", [(1, "zebraquântica"), (2, "zebraquântica")], "pypdf")
    repo.conn.close()
    t2 = _texto(cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text)
    assert "3 páginas de documentos citam “zebraquantica”." in t2


def test_truncamento_no_plural(amb, monkeypatch):
    cli, ids, copia, _ = amb
    con = sqlite3.connect(copia)
    con.execute("UPDATE artigos SET titulo = 'zebraquântica três' WHERE artigo_id = ?", (ids["e"],))
    con.commit()
    con.close()
    monkeypatch.setattr(BL, "MAX_OBRAS", 2)
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    obras = h[h.index('id="h-obras"'):h.index('id="h-paginas"')]
    assert "3 obras citam “zebraquantica” no título, nos autores ou no trecho; mostrando as 2 com mais ocorrências." in _texto(obras)
    assert obras.count('href="/literatura/artigos/') == 2


def test_valores_do_banco_sao_escapados(amb):
    cli, ids, copia, _ = amb
    con = sqlite3.connect(copia)
    con.execute("UPDATE artigos SET titulo = '<i>Zebraquântica</i> & cia', autores_publicacao = '<b>Zebraquantica</b>', "
                "snippet = '<script>zebraquantica</script>' WHERE artigo_id = ?", (ids["a"],))
    con.execute("UPDATE artigos SET titulo = '<u>Estudo</u>' WHERE artigo_id = ?", (ids["c"],))
    con.commit()
    con.close()
    repo = RepositorioSQLite(copia)
    repo.salvar_documento_artigo(ids["c"], "pdf", "envio", "v3", "sha-v3", [(7, "<em>zebraquântica</em> fim")], "pypdf")
    repo.conn.close()
    h = cli.get("/literatura/buscar", params={"q": "zebraquantica"}).text
    for cru in ("<i>", "<b>Zebraquantica", "<script>", "<u>Estudo", "<em>"):
        assert cru not in h, cru
    assert "&lt;i&gt;<mark>Zebraquântica</mark>&lt;/i&gt; &amp; cia" in h
    assert "&lt;script&gt;<mark>zebraquantica</mark>&lt;/script&gt;" in h
    assert "&lt;u&gt;Estudo&lt;/u&gt;" in h and "&lt;em&gt;<mark>zebraquântica</mark>&lt;/em&gt; fim" in h


# ---------------------------------------------------------------- cache: documento sem pagina, orcamento exato, aquecimento
def test_documento_sem_pagina_com_texto_fica_no_cache_vazio(amb, monkeypatch):
    cli, ids, copia, _ = amb
    con = sqlite3.connect(copia)                 # gravado direto: o repositorio recusa um documento sem texto
    vazio = con.execute("INSERT INTO artigo_documentos (artigo_id, formato, origem, extrator, raw_path, raw_sha256, n_paginas, "
                        "criado_em) VALUES (?, 'pdf', 'envio', 'pypdf', 'vb', 'sha-vb', 2, '2026-12-02T00:00:00+00:00')",
                        (ids["e"],)).lastrowid
    con.executemany("INSERT INTO documento_paginas (documento_id, numero, texto) VALUES (?, ?, ?)", [(vazio, 1, "   "), (vazio, 2, "")])
    con.commit()
    con.close()
    pedidos = []
    original = LeituraPainelSQLite.paginas_busca_literatura
    monkeypatch.setattr(LeituraPainelSQLite, "paginas_busca_literatura",
                        lambda self, docs: pedidos.append(sorted(docs)) or original(self, docs))
    cli.get("/literatura/buscar", params={"q": "zebraquantica"})
    cli.get("/literatura/buscar", params={"q": "estudo"})
    assert len(pedidos) == 1 and vazio in pedidos[0]


def _tamanho_esperado(copia):
    l = LeituraPainelSQLite(copia)
    docs = [d["documento_id"] for d in l.obras_busca_literatura()["documentos"]]
    return sum(2 * len(p["texto"]) for p in l.paginas_busca_literatura(docs))


@pytest.mark.parametrize("folga, relidas", [(0, 1), (-1, 2)])
def test_orcamento_conta_duas_vezes_o_texto(amb, monkeypatch, folga, relidas):
    cli, ids, copia, _ = amb
    monkeypatch.setattr(BL, "ORCAMENTO_CACHE", _tamanho_esperado(copia) + folga)
    pedidos = []
    original = LeituraPainelSQLite.paginas_busca_literatura
    monkeypatch.setattr(LeituraPainelSQLite, "paginas_busca_literatura",
                        lambda self, docs: pedidos.append(sorted(docs)) or original(self, docs))
    cli.get("/literatura/buscar", params={"q": "zebraquantica"})
    cli.get("/literatura/buscar", params={"q": "zebraquantica"})
    assert len(pedidos) == relidas                               # igual ao orcamento: guarda; acima: recomeca


def test_aquecimento_sem_banco_nao_le_nada(tmp_path, monkeypatch, demo):  # noqa: F811
    _, raw = demo
    app, _ = _app(tmp_path / "nao_existe.db", raw, tmp_path, nome="real")
    chamadas = []
    monkeypatch.setattr(LeituraPainelSQLite, "obras_busca_literatura", lambda self: chamadas.append(1) or {"obras": [], "documentos": []})
    with TestClient(app) as cli:
        t = getattr(app.state, "aquecimento_busca_literatura", None)
        assert t is not None and t.daemon
        t.join(30)
        assert chamadas == []
        r = cli.get("/literatura/buscar", params={"q": "zebraquantica"})
        assert r.status_code == cli.get("/literatura/artigos").status_code == 503
        assert not (tmp_path / "nao_existe.db").exists()


def test_aquecimento_que_falha_avisa_no_log(demo, tmp_path, monkeypatch, caplog):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    app, _ = _app(copia, raw, tmp_path, nome="real")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_busca_literatura", lambda self: (_ for _ in ()).throw(RuntimeError("falhou")))
    with caplog.at_level("WARNING"), TestClient(app):
        app.state.aquecimento_busca_literatura.join(30)
    regs = [r for r in caplog.records if "busca na literatura" in r.getMessage()]
    assert [r.getMessage() for r in regs] == [
        "[painel] aquecimento do cache da busca na literatura falhou; a primeira busca sera mais lenta"]
    assert regs[0].exc_info is not None and regs[0].levelname == "WARNING"
