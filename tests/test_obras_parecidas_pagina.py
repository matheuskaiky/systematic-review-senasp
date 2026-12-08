"""Página "Obras parecidas" de um artigo (D200, D203): os artigos do mesmo banco mais parecidos pelo cosseno dos vetores de título e
resumo, numa página própria ligada pela ficha do artigo, para a ficha não esperar a leitura dos vetores."""
import html
import re

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from painel import formatacao as fmt
from test_matriz_painel import _montar
from test_painel import demo  # noqa: F401

MOD = "gemini-embedding-2"
CHAVE = (MOD, 2)
AGORA = "2026-12-04T00:00:00"
T_SUB = ("Artigos deste banco com o resumo (ou, sem resumo, o título) mais parecido com o deste, pela semelhança entre os "
         "vetores do modelo de embeddings.")
T_SEM_CONFIG = "A busca por obras parecidas não está configurada neste painel."
T_SEM_VETOR = "Este artigo ainda não foi indexado para a busca por obras parecidas."
T_SEM_VETOR_TEC = "Indexe-o com python main.py indexar-embeddings."
T_NENHUMA = "Nenhum outro artigo indexado é parecido com este."
LINK = "Ver obras parecidas"


def _t(h):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()


def _corpo(h):
    return h.split("<main", 1)[1]


def _sha(n):
    return f"{n:064x}"


def _indexar(banco, vetores):
    repo = RepositorioSQLite(banco)
    try:
        for aid, v in vetores.items():
            repo.salvar_embedding(aid, MOD, 2, _sha(aid), v, None, AGORA)
    finally:
        repo.conn.close()


@pytest.fixture
def amb(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, embeddings_chave=CHAVE)
    repo = RepositorioSQLite(banco)
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 4")]
    titulos = {i: repo.conn.execute("SELECT titulo FROM artigos WHERE artigo_id=?", (i,)).fetchone()[0] for i in ids}
    repo.conn.close()
    return {"cli": clis, "banco": banco, "ids": ids, "titulos": titulos}


def _dica_parecidas():
    from test_semelhanca_por_campo import LINHAS_PARECIDAS, _dica
    return _dica(LINHAS_PARECIDAS)


def _linhas(h):
    """(artigo, semelhança) de cada linha da tabela de obras, na ordem."""
    return [(int(i), s) for i, s in re.findall(r'<tr>\s*<td class="quebra"><a href="/literatura/artigos/(\d+)">.*?'
                                               r'<td class="num">(-?[0-9]{1,3}%)</td>\s*</tr>', h, re.S)]


def _rota(aid):
    return f"/literatura/artigos/{aid}/parecidas"


# ======================= permissões e ligação =======================

def test_regra_da_rota():
    regras = {(m, c): p for m, c, p in A.REGRAS_ROTAS}
    assert regras[("GET", "/literatura/artigos/{artigo_id}/parecidas")] == regras[("GET", "/literatura/artigos/{artigo_id}")]


@pytest.mark.parametrize("grupo", ["Leitor", "Revisor", "Administrador"])
def test_link_na_ficha(amb, grupo):
    a = amb["ids"][0]
    h = amb["cli"][grupo].get(f"/literatura/artigos/{a}").text
    assert f'<p class="obras-parecidas-link"><a href="/literatura/artigos/{a}/parecidas">{LINK}</a></p>' in h


def test_sem_configuracao_nao_ha_link_e_a_pagina_explica(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)                          # embeddings_chave fica None
    repo = RepositorioSQLite(banco)
    a = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    assert LINK not in clis["Leitor"].get(f"/literatura/artigos/{a}").text
    r = clis["Leitor"].get(_rota(a))
    assert r.status_code == 200 and T_SEM_CONFIG in _t(r.text) and "<ol" not in _corpo(r.text)


def test_visitante_sem_login_e_levado_ao_login(amb):
    r = amb["cli"]["Visitante"].get(_rota(amb["ids"][0]), follow_redirects=False)
    destino = amb["cli"]["Visitante"].get(f"/literatura/artigos/{amb['ids'][0]}", follow_redirects=False)
    assert r.status_code == destino.status_code and "obras-parecidas" not in r.text   # o mesmo tratamento da ficha


# ======================= página =======================

def test_lista_em_ordem_de_semelhanca(amb):
    a, b, c, d = amb["ids"]
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.5], c: [0.0, 1.0], d: [1.0, 0.2]})
    r = amb["cli"]["Leitor"].get(_rota(a))
    h = r.text
    assert r.status_code == 200
    assert "<title>Obras parecidas" in h and "<h1>Obras parecidas</h1>" in h
    assert (f'<p class="trilha"><a href="/literatura/artigos">Literatura</a> › '
            f'<a href="/literatura/artigos/{a}">Artigo nº {a}</a> › Obras parecidas</p>') in h
    assert f'<p class="sub">{T_SUB}</p>' in h
    assert _linhas(h) == [(d, "98%"), (b, "89%"), (c, "0%")]                   # cosseno x 100, sem casas decimais
    assert _dica_parecidas() + '\n<form class="lista-controles" method="get" action="/literatura/artigos/' + str(a) + '/parecidas">' in h
    assert "<ol" not in _corpo(h)


def test_titulo_do_artigo_no_cabecalho(amb):
    a, b = amb["ids"][:2]
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.5]})
    h = amb["cli"]["Leitor"].get(_rota(a)).text
    esperado = fmt.titulo_artigo(amb["titulos"][a].strip()) or f"Artigo nº {a}"
    assert f'<p class="obras-parecidas-alvo">{html.escape(esperado, quote=False)}</p>' in h


def test_no_maximo_dez(amb, monkeypatch):
    pedidos = []
    original = LeituraPainelSQLite.obras_parecidas

    def espiao(self, artigo_id, modelo, dimensao, k):
        pedidos.append((artigo_id, modelo, dimensao, k))
        return original(self, artigo_id, modelo, dimensao, k)
    monkeypatch.setattr(LeituraPainelSQLite, "obras_parecidas", espiao)
    a = amb["ids"][0]
    amb["cli"]["Leitor"].get(_rota(a))
    assert pedidos == [(a, MOD, 2, None)]                                      # todas: a página pagina, não corta


def test_artigo_sem_vetor(amb):
    a = amb["ids"][0]
    t = _t(amb["cli"]["Leitor"].get(_rota(a)).text)
    assert T_SEM_VETOR in t and T_SEM_VETOR_TEC not in t                  # o Leitor não vê detalhes técnicos
    t_adm = _t(amb["cli"]["Administrador"].get(_rota(a)).text)
    assert T_SEM_VETOR in t_adm and T_SEM_VETOR_TEC in t_adm


def test_nenhum_parecido(amb):
    a, b = amb["ids"][:2]
    _indexar(amb["banco"], {a: [0.0, 0.0], b: [1.0, 0.0]})                 # vetor zero: sem semelhança com ninguém
    t = _t(amb["cli"]["Leitor"].get(_rota(a)).text)
    assert T_NENHUMA in t


def test_titulo_vazio_vira_numero_e_titulo_e_escapado(amb):
    a, b, c = amb["ids"][:3]
    repo = RepositorioSQLite(amb["banco"])
    repo.conn.execute("UPDATE artigos SET titulo='' WHERE artigo_id=?", (b,))
    repo.conn.execute("UPDATE artigos SET titulo='<b>x</b>' WHERE artigo_id=?", (c,))
    repo.conn.commit()
    repo.conn.close()
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.1], c: [1.0, 0.5]})
    h = amb["cli"]["Leitor"].get(_rota(a)).text
    assert f'<a href="/literatura/artigos/{b}">Artigo nº {b}</a>' in h
    assert f'<a href="/literatura/artigos/{c}">&lt;b&gt;x&lt;/b&gt;</a>' in h


def test_artigo_inexistente(amb):
    r = amb["cli"]["Leitor"].get(_rota(999999))
    assert r.status_code == 404 and "Não existe o artigo nº 999999 nas buscas do relatório." in _t(r.text)


def test_banco_ausente(amb):
    amb["banco"].unlink()
    assert amb["cli"]["Leitor"].get(_rota(1)).status_code == 503


def test_formatacao_da_semelhanca(amb):
    a, b, c = amb["ids"][:3]
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [-1.0, 0.0], c: [1.0, 0.0]})
    assert [s for _, s in _linhas(amb["cli"]["Leitor"].get(_rota(a)).text)] == ["100%", "0%"]                                              # o negativo aparece como 0%


# ======================= a chave dos vetores vem da configuração, pelo comando do painel =======================

@pytest.mark.parametrize("args", [["painel", "--banco", "vies"], ["painel"], ["painel", "--simulado"], ["painel", "--somente-leitura"],
                                  ["painel", "--banco", "vies", "--somente-leitura"]])  # a demonstração: linha de abrir_painel abaixo
def test_comando_painel_passa_a_chave_dos_vetores(ambiente_cli, monkeypatch, args):
    import sys
    import uvicorn
    import main
    import painel.app as painel_app
    import config.settings as S
    monkeypatch.setitem(S.OPCOES["sqlite"], "caminho", ambiente_cli / "data" / "busca.db")
    monkeypatch.setitem(S.OPCOES["local"], "raiz", ambiente_cli / "data" / "raw")
    monkeypatch.setitem(S.OPCOES, "embeddings_teste", {"modelo": "modelo-x", "dimensao": 384})
    monkeypatch.setitem(S.PROVEDORES, "embeddings", "embeddings_teste")
    capturado = {}
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw: capturado.update(contexto=contexto) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    main.main()
    assert capturado["contexto"].embeddings_chave == ("modelo-x", 384)


def test_contexto_sem_chave_por_padrao():
    from painel.app import Contexto
    import dataclasses
    assert {f.name: f.default for f in dataclasses.fields(Contexto)}["embeddings_chave"] is None


# ======================= respostas à revisão do contrato =======================

def _espiar_leitura(monkeypatch):
    chamadas = []
    original = LeituraPainelSQLite.obras_parecidas
    monkeypatch.setattr(LeituraPainelSQLite, "obras_parecidas",
                        lambda self, *a, **k: chamadas.append(a) or original(self, *a, **k))
    return chamadas


def test_ficha_nao_le_os_vetores(amb, monkeypatch):
    chamadas = _espiar_leitura(monkeypatch)
    a = amb["ids"][0]
    _indexar(amb["banco"], {a: [1.0, 0.0], amb["ids"][1]: [1.0, 0.5]})
    assert amb["cli"]["Leitor"].get(f"/literatura/artigos/{a}").status_code == 200 and chamadas == []


def test_sem_configuracao_nao_le_os_vetores(demo, tmp_path, monkeypatch):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    chamadas = _espiar_leitura(monkeypatch)
    repo = RepositorioSQLite(banco)
    a = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    clis["Leitor"].get(_rota(a))
    assert chamadas == []


def test_artigo_inexistente_nao_le_os_vetores(amb, monkeypatch):
    chamadas = _espiar_leitura(monkeypatch)
    assert amb["cli"]["Leitor"].get(_rota(999999)).status_code == 404 and chamadas == []


@pytest.mark.parametrize("trecho", ["0", "-1", str(2 ** 63), "abc", "1.5"])
def test_numero_invalido_no_endereco_igual_a_ficha(amb, trecho):
    cli = amb["cli"]["Leitor"]
    r, ficha = cli.get(f"/literatura/artigos/{trecho}/parecidas"), cli.get(f"/literatura/artigos/{trecho}")
    assert r.status_code == ficha.status_code == 404 and _t(_corpo(r.text)) == _t(_corpo(ficha.text))


def test_maior_numero_valido_e_artigo_inexistente(amb):
    r = amb["cli"]["Leitor"].get(_rota(2 ** 63 - 1))
    assert r.status_code == 404 and f"Não existe o artigo nº {2 ** 63 - 1} nas buscas do relatório." in _t(r.text)


def _titulo_do_alvo(amb, titulo):
    a = amb["ids"][0]
    repo = RepositorioSQLite(amb["banco"])
    repo.conn.execute("UPDATE artigos SET titulo=? WHERE artigo_id=?", (titulo, a))
    repo.conn.commit()
    repo.conn.close()
    return re.search(r'<p class="obras-parecidas-alvo">(.*?)</p>', amb["cli"]["Leitor"].get(_rota(a)).text).group(1)


@pytest.mark.parametrize("titulo, esperado", [
    ("POLICIAMENTO PREDITIVO NO BRASIL", None),                       # None: o que fmt.titulo_artigo devolve
    ("", "Artigo nº {a}"), ("   ", "Artigo nº {a}"), ("  Título com espaço  ", "Título com espaço"),
    ("<b>x</b> & y", "&lt;b&gt;x&lt;/b&gt; &amp; y"),
])
def test_titulo_do_alvo(amb, titulo, esperado):
    a = amb["ids"][0]
    if esperado is None:
        esperado = fmt.titulo_artigo(titulo)
        assert esperado != titulo                                     # a linha só vale se a formatação muda o título
    assert _titulo_do_alvo(amb, titulo) == esperado.format(a=a)


def test_titulo_so_de_espacos_na_lista_vira_numero(amb):
    a, b = amb["ids"][:2]
    repo = RepositorioSQLite(amb["banco"])
    repo.conn.execute("UPDATE artigos SET titulo='   ' WHERE artigo_id=?", (b,))
    repo.conn.commit()
    repo.conn.close()
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.1]})
    assert f'<a href="/literatura/artigos/{b}">Artigo nº {b}</a>' in amb["cli"]["Leitor"].get(_rota(a)).text


def _estado(h):
    corpo = _corpo(h)
    return (re.findall(r'<p class="explica">(.*?)</p>', corpo, re.S), corpo.count('<table class="tabela-busca-texto">'),
            len(_linhas(corpo)))


def test_cada_estado_e_exclusivo(amb, demo, tmp_path):  # noqa: F811
    a, b, c = amb["ids"][:3]
    cli = amb["cli"]["Leitor"]
    r = cli.get(_rota(a))
    assert r.status_code == 200 and _estado(r.text) == ([T_SEM_VETOR], 0, 0)
    _indexar(amb["banco"], {a: [0.0, 0.0], b: [1.0, 0.0]})
    r = cli.get(_rota(a))
    assert r.status_code == 200 and _estado(r.text) == ([T_NENHUMA], 0, 0)
    _indexar(amb["banco"], {c: [1.0, 0.5]})
    r = cli.get(_rota(b))
    explica, tabelas, linhas = _estado(r.text)
    assert r.status_code == 200 and explica == [] and tabelas == 1 and linhas == 1
    _indexar(amb["banco"], {amb["ids"][3]: [1.0, 0.2]})
    assert len(_linhas(cli.get(_rota(b)).text)) == 2                           # o alvo a tem vetor zero e fica fora


def test_estado_sem_configuracao_e_exclusivo_e_em_ordem(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    a = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    antes = _foto(banco)
    r = clis["Leitor"].get(_rota(a))
    assert r.status_code == 200 and _estado(r.text) == ([T_SEM_CONFIG], 0, 0)
    h = _corpo(r.text)
    pos = [h.index(x) for x in ('class="trilha"', "<h1>Obras parecidas</h1>", 'class="obras-parecidas-alvo"', 'class="sub"',
                                '<p class="explica">')]
    assert pos == sorted(pos) and _foto(banco) == antes


def test_ordem_dos_blocos(amb):
    a, b = amb["ids"][:2]
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.5]})
    h = _corpo(amb["cli"]["Leitor"].get(_rota(a)).text)
    pos = [h.index(x) for x in ('class="trilha"', "<h1>Obras parecidas</h1>", 'class="obras-parecidas-alvo"', 'class="sub"',
                                "O que é a semelhança?", '<form class="lista-controles"', 'id="contagem-obras"',
                                '<table class="tabela-busca-texto">')]
    assert pos == sorted(pos)


def _foto(banco):
    import sqlite3
    c = sqlite3.connect(banco)
    try:
        return list(c.iterdump())
    finally:
        c.close()


def test_pagina_nao_grava(amb):
    a, b = amb["ids"][:2]
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.5]})
    antes = _foto(amb["banco"])
    cli = amb["cli"]["Leitor"]
    for aid in (a, amb["ids"][2], 999999):                        # lista, sem vetor, inexistente
        cli.get(_rota(aid))
    assert _foto(amb["banco"]) == antes


def test_demonstracao_com_login_tambem_recebe_a_chave(ambiente_cli, monkeypatch):
    import types
    import uvicorn
    import main
    import painel.app as painel_app
    import painel_demo
    import config.settings as S
    from composicao import Fabrica
    monkeypatch.setenv("PAINEL_HOSTS", "revisao.exemplo.br")
    monkeypatch.setitem(S.OPCOES, "embeddings_teste", {"modelo": "modelo-x", "dimensao": 384})
    monkeypatch.setitem(S.PROVEDORES, "embeddings", "embeddings_teste")
    capturado = {}
    monkeypatch.setattr(painel_app, "criar_app", lambda leitura, fab, bruto, contexto, **kw: capturado.update(contexto=contexto) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert main.S.DATA_DIR == ambiente_cli / "data"                 # a demonstração é construída na pasta temporária do teste
    painel_demo.construir(main.S.DATA_DIR)
    a = types.SimpleNamespace(host="127.0.0.1", porta=8000, somente_leitura=False, demo=True, simulado=False, servidor=True, banco="vies")
    main.abrir_painel(a, Fabrica(demo=True))
    assert capturado["contexto"].embeddings_chave == ("modelo-x", 384)


def test_todas_em_paginas_com_as_escolhas(amb):
    import sqlite3
    ids = [r[0] for r in sqlite3.connect(amb["banco"]).execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 26")]
    alvo = ids[0]
    _indexar(amb["banco"], {aid: [1.0, k / 10] for k, aid in enumerate(ids)})
    cli = amb["cli"]["Leitor"]
    vistos = []
    for p in (1, 2, 3):
        vistos += [i for i, _ in _linhas(cli.get(_rota(alvo) + f"?por_pagina=10&pagina={p}").text)]
    assert sorted(vistos) == sorted(ids[1:]) and len(vistos) == 25                 # todas as 25, nenhuma repetida
    t = cli.get(_rota(alvo) + "?por_pagina=10&pagina=2&ordem=titulo").text
    nav = re.search(r'<nav class="paginacao" aria-label="Páginas">(.*?)</nav>', t, re.S).group(1)
    base = f"/literatura/artigos/{alvo}/parecidas?ordem=titulo&amp;por_pagina=10&amp;de="
    assert f'<a href="{base}' in nav and "pagina=3" in nav and "<span>Página 2 de 3</span>" in nav
    assert re.search(r'<p class="contagem" id="contagem-obras" role="status">Obras 11 a 20 de 25\.</p>', t)
    assert 'name="aba"' not in t.split('<form class="lista-controles"', 1)[1].split("</form>", 1)[0]


def test_detalhes_lidos_uma_vez(amb, monkeypatch):
    a, b, c = amb["ids"][:3]
    _indexar(amb["banco"], {a: [1.0, 0.0], b: [1.0, 0.5], c: [0.0, 1.0]})
    vistos = []
    original = LeituraPainelSQLite.detalhes_das_obras
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: vistos.append(list(ids)) or original(self, ids))
    amb["cli"]["Leitor"].get(_rota(a))
    assert len(vistos) == 1 and sorted(vistos[0]) == sorted([b, c])
