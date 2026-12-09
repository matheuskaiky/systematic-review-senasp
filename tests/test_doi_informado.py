"""DOI informado pelo pesquisador (D226): na página do artigo, quem tria pode guardar o DOI que as buscas não acharam; ele fica
no artigo, marcado como informado pelo pesquisador (quem e quando), aparece na matriz e passa à frente na busca do PDF."""
import re
import sqlite3
from pathlib import Path

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from dominio import autenticacao as A
from dominio import documentos as D
from test_matriz_painel import _montar
from test_painel import demo  # noqa: F401

AGORA = "2026-12-08T20:00:00+00:00"
T_INVALIDO = "DOI inválido: use o formato 10.xxxx/…, como 10.1234/exemplo."
T_EXPLICA = ("Se as buscas não acharam o DOI, informe-o aqui; ele fica guardado como informado por você e a busca do PDF "
             "passa a usá-lo.")
RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def repo(tmp_path):
    r = RepositorioSQLite(tmp_path / "d.db")
    r._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Um")
    r._inserir("artigos", artigo_id=2, chave_dedup="k2", titulo="Dois")
    r.conn.commit()
    yield r
    r.fechar()


# ---------------------------------------------------------------- regra e repositório
def test_mensagem():
    assert D.M_DOI_INVALIDO == T_INVALIDO


@pytest.mark.parametrize("entrada, esperado", [
    ("10.1234/abc", "10.1234/abc"),
    ("  https://doi.org/10.1234/ABC  ", "10.1234/abc"),
    ("doi:10.1234/x.y", "10.1234/x.y"),
    ("10.1234/" + "a" * 192, "10.1234/" + "a" * 192),                        # 200 caracteres: aceito
])
def test_salvar_normaliza(repo, entrada, esperado):
    r = repo.salvar_doi_informado(1, entrada, "maria", AGORA)
    assert r == {"doi": esperado, "mudou": True}
    assert repo.doi_informado(1) == {"doi": esperado, "informado_por": "maria", "informado_em": AGORA}


@pytest.mark.parametrize("entrada", ["", "   ", "abc", "10.1/x", "10.12345/a?b", "10.1234/a b", "10.1234/../x",
                                     "10.1234/" + "a" * 193, None, 5, ["10.1234/x"], "10.1234/\nx"])
def test_doi_invalido_nao_grava(repo, entrada):
    with pytest.raises(ValueError, match=f"^{re.escape(T_INVALIDO)}$"):
        repo.salvar_doi_informado(1, entrada, "maria", AGORA)
    assert repo.doi_informado(1) is None


@pytest.mark.parametrize("quem", ["", "  ", None, 3, "x" * 201])
def test_quem_informou_obrigatorio(repo, quem):
    with pytest.raises(ValueError, match="^quem informou é obrigatório$"):
        repo.salvar_doi_informado(1, "10.1234/abc", quem, AGORA)
    assert repo.doi_informado(1) is None


@pytest.mark.parametrize("aid", [0, -1, True, "1", None, 99])
def test_artigo_invalido_ou_inexistente(repo, aid):
    with pytest.raises(ValueError, match="^artigo inválido$"):
        repo.salvar_doi_informado(aid, "10.1234/abc", "maria", AGORA)


def test_mesmo_doi_nao_regrava_e_outro_substitui(repo):
    repo.salvar_doi_informado(1, "10.1234/abc", "maria", AGORA)
    assert repo.salvar_doi_informado(1, "https://doi.org/10.1234/ABC", "rui", "2026-12-09T00:00:00+00:00") == \
        {"doi": "10.1234/abc", "mudou": False}
    assert repo.doi_informado(1) == {"doi": "10.1234/abc", "informado_por": "maria", "informado_em": AGORA}   # nada mudou
    assert repo.salvar_doi_informado(1, "10.5555/novo", "rui", "2026-12-09T00:00:00+00:00") == {"doi": "10.5555/novo", "mudou": True}
    assert repo.doi_informado(1) == {"doi": "10.5555/novo", "informado_por": "rui", "informado_em": "2026-12-09T00:00:00+00:00"}
    assert repo.conn.execute("SELECT COUNT(*) FROM artigo_doi_informado").fetchone()[0] == 1
    assert repo.doi_informado(2) is None


def test_tabela_no_esquema_e_na_migracao():
    sql = (RAIZ / "adaptadores" / "schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS artigo_doi_informado" in sql
    mig = (RAIZ / "adaptadores" / "postgres" / "migracoes" / "V0024_doi_informado.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS artigo_doi_informado" in mig


def test_leitura_do_painel(repo, tmp_path):
    repo.salvar_doi_informado(2, "10.1234/abc", "maria", AGORA)
    lei = LeituraPainelSQLite(tmp_path / "d.db")
    assert lei.doi_informado(2) == {"doi": "10.1234/abc", "informado_por": "maria", "informado_em": AGORA}
    assert lei.doi_informado(1) is None


def test_leitura_sem_a_tabela(tmp_path):
    con = sqlite3.connect(tmp_path / "v.db")
    con.execute("CREATE TABLE artigos (artigo_id INTEGER PRIMARY KEY, titulo TEXT)")
    con.commit()
    con.close()
    assert LeituraPainelSQLite(tmp_path / "v.db").doi_informado(1) is None


@pytest.mark.postgres
def test_no_postgres(pg_url, tmp_path):
    from adaptadores import migrador_postgres as M
    from adaptadores.postgres import conexao as CX, importador as I
    from adaptadores.repositorio_postgres import RepositorioPostgres
    caminho = tmp_path / "vies.db"
    r0 = RepositorioSQLite(caminho)
    r0._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Um", link=None)
    r0.conn.commit()
    r0.salvar_doi_informado(1, "10.1234/abc", "maria", AGORA)
    r0.fechar()
    M.aplicar(pg_url)
    I.importar(caminho, pg_url)                                                # o importador leva a tabela nova
    pool = CX.criar_pool(pg_url)
    try:
        r = RepositorioPostgres(pool, CX.chaves_do_banco(pool))
        assert r.doi_informado(1) == {"doi": "10.1234/abc", "informado_por": "maria", "informado_em": AGORA}
        assert r.salvar_doi_informado(1, "10.5555/x", "rui", AGORA) == {"doi": "10.5555/x", "mudou": True}
        assert r.doi_informado(1)["doi"] == "10.5555/x"
    finally:
        pool.close()


# ---------------------------------------------------------------- busca do PDF
def test_doi_informado_passa_a_frente(repo):
    repo.salvar_doi_informado(1, "10.9999/informado", "maria", AGORA)
    assert AM._escolher_doi_rotas(repo, 1, "10.1234/da-pagina", "10.1234/do-link") == "10.9999/informado"
    assert AM._escolher_doi_rotas(repo, 2, "10.1234/da-pagina", None) == "10.1234/da-pagina"   # sem informado: como antes


# ---------------------------------------------------------------- rota e página
@pytest.fixture
def pag(demo, tmp_path):  # noqa: F811
    """Banco da demonstração com o Revisor (tem triar_artigos) e o Leitor (não tem)."""
    from types import SimpleNamespace
    clis, banco = _montar(demo, tmp_path)
    return SimpleNamespace(cli=clis["Revisor"], leitor=clis["Leitor"], copia=banco)


def _sem_documento(copia):
    return sqlite3.connect(copia).execute(
        "SELECT MIN(artigo_id) FROM artigos WHERE artigo_id NOT IN (SELECT artigo_id FROM artigo_documentos)").fetchone()[0]


def test_regra_da_rota():
    assert A.regra_explicita("POST", "/literatura/artigos/7/doi") == ("POST", "/literatura/artigos/{artigo_id}/doi", "triar_artigos")


def _csrf(h):
    return re.search(r'name="csrf" value="([^"]+)"', h).group(1)


def test_formulario_e_guardar(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}").text
    m = re.search(r'<form method="post" action="/literatura/artigos/(\d+)/doi" class="doi-informado">(.*?)</form>', h, re.S)
    assert m and int(m.group(1)) == aid
    f = re.sub(r'name="csrf" value="[^"]*"', 'name="csrf" value="X"', m.group(2))
    assert f == ('\n      <input type="hidden" name="csrf" value="X">\n'
                 '      <div class="campo campo-espaco">\n'
                 '        <label for="doi-informado">DOI do artigo</label>\n'
                 '        <input id="doi-informado" type="text" name="doi" maxlength="200" value="" placeholder="10.1234/exemplo">\n'
                 '      </div>\n'
                 f'      <p class="explica">{T_EXPLICA}</p>\n'
                 '      <button class="botao secundario" type="submit">Guardar o DOI</button>\n    ')
    s = h[h.index('id="matriz"'):]
    assert s.index('class="doi-informado"') < s.index("</section>")
    r = pag.cli.post(f"/literatura/artigos/{aid}/doi", data={"csrf": _csrf(h), "doi": " https://doi.org/10.1234/ABC "},
                     follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/literatura/artigos/{aid}?doi=salvo#matriz"
    h2 = pag.cli.get(r.headers["location"]).text
    assert '<p class="aviso" role="status">DOI guardado.</p>' in h2
    linha = sqlite3.connect(pag.copia).execute("SELECT doi, informado_por FROM artigo_doi_informado WHERE artigo_id = ?", (aid,)).fetchone()
    assert linha[0] == "10.1234/abc" and linha[1].strip()
    assert re.search(r'<p class="doi-informado-atual">DOI informado pelo pesquisador: <code>10\.1234/abc</code> · '
                     + re.escape(linha[1]) + r' · \d\d/\d\d/\d\d\d\d \d\d:\d\d</p>', h2)
    assert 'value="10.1234/abc"' in h2


def test_doi_invalido_na_rota(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}").text
    r = pag.cli.post(f"/literatura/artigos/{aid}/doi", data={"csrf": _csrf(h), "doi": "abc"}, follow_redirects=False)
    assert r.status_code == 400 and "DOI não registrado" in r.text and T_INVALIDO in r.text
    assert sqlite3.connect(pag.copia).execute("SELECT COUNT(*) FROM artigo_doi_informado").fetchone()[0] == 0


def test_sem_token_ou_artigo_inexistente(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}").text
    assert pag.cli.post(f"/literatura/artigos/{aid}/doi", data={"doi": "10.1234/abc"}, follow_redirects=False).status_code == 403
    r = pag.cli.post("/literatura/artigos/999999999/doi", data={"csrf": _csrf(h), "doi": "10.1234/abc"}, follow_redirects=False)
    assert r.status_code == 404
    assert sqlite3.connect(pag.copia).execute("SELECT COUNT(*) FROM artigo_doi_informado").fetchone()[0] == 0


def test_quem_nao_tria_nao_ve_nem_grava(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.leitor.get(f"/literatura/artigos/{aid}").text
    assert "doi-informado" not in h
    r = pag.leitor.post(f"/literatura/artigos/{aid}/doi", data={"csrf": _csrf(pag.leitor.get("/conta").text), "doi": "10.1234/abc"},
                        follow_redirects=False)
    assert r.status_code == 403
    assert sqlite3.connect(pag.copia).execute("SELECT COUNT(*) FROM artigo_doi_informado").fetchone()[0] == 0


def test_mantem_os_filtros_da_fila(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}?fila=1").text
    m = re.search(r'<form method="post" action="(/literatura/artigos/\d+/doi[^"]*)" class="doi-informado">', h)
    assert m and "?" in m.group(1)
    r = pag.cli.post(m.group(1).replace("&amp;", "&"), data={"csrf": _csrf(h), "doi": "10.1234/abc"}, follow_redirects=False)
    assert r.status_code == 303 and "doi=salvo" in r.headers["location"] and "fila=1" in r.headers["location"]


@pytest.mark.parametrize("largura", [390, 1366])
def test_doi_longo_nao_estoura_a_pagina(pag, largura):  # noqa: F811
    """Um DOI de 200 caracteres sem espaço quebra dentro da linha do DOI informado; a página não rola de lado."""
    from playwright.sync_api import sync_playwright
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}").text
    doi = "10.1234/" + "a" * 192
    assert pag.cli.post(f"/literatura/artigos/{aid}/doi", data={"csrf": _csrf(h), "doi": doi}, follow_redirects=False).status_code == 303

    def rota(route):
        r = pag.cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers={k: v for k, v in r.headers.items()
                                                                     if k.lower() not in ("content-length", "content-encoding")})
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": largura, "height": 900})
            pg.route("http://testserver/**", rota)
            pg.goto(f"http://testserver/literatura/artigos/{aid}")
            assert pg.locator("p.doi-informado-atual code").count() == 1
            assert pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            caixa = pg.evaluate("(() => { const r = document.querySelector('p.doi-informado-atual').getBoundingClientRect(); "
                                "return [r.right, document.documentElement.clientWidth]; })()")
            assert caixa[0] <= caixa[1]
        finally:
            b.close()
