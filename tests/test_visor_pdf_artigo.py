"""Visor do PDF na página do artigo: no fim da página, uma seção com o PDF registrado do artigo, só quando o documento mais
recente do artigo é um PDF e a pessoa pode abrir o arquivo; o arquivo vem por uma rota própria, que o navegador mostra na
própria página."""
import hashlib
import re

import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from apoio_pdf import pdf_com_paginas
from dominio import autenticacao as A
from test_matriz_painel import FIXAS, PAGS, _montar
from test_painel import demo  # noqa: F401

PDF = pdf_com_paginas(["Pagina um do artigo", "Pagina dois"])
CSP_PAGINA = "frame-ancestors 'none'"
CSP_PDF = "frame-ancestors 'self'"


def _registrar(banco, raiz, aid, formato="pdf", conteudo=PDF, gravar=True):
    """Registra um documento do artigo como o envio faz: o arquivo no armazenamento bruto e a linha no banco."""
    if gravar:
        raw_path, _ = BrutoLocal(raiz).salvar("matriz_documento", "envios", f"artigo-{aid}", conteudo, formato)
    else:
        raw_path = f"matriz_documento/envios/artigo-{aid}_sumiu.{formato}"
    repo = RepositorioSQLite(banco)
    repo.garantir_colunas_fixas(FIXAS)
    did, _ = repo.salvar_documento_artigo(aid, formato, "envio", raw_path, hashlib.sha256(conteudo).hexdigest(), PAGS, "pypdf",
                                          enviado_por="ana")
    repo.conn.close()
    return did


@pytest.fixture
def pdf(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 4").fetchall()]
    repo.conn.close()
    com, sem, html, sumiu = ids
    _registrar(banco, tmp_path / "raw", com)
    _registrar(banco, tmp_path / "raw", html, formato="html", conteudo=b"<html><body>x</body></html>")
    _registrar(banco, tmp_path / "raw", sumiu, gravar=False)
    return {"cli": clis, "banco": banco, "raiz": tmp_path / "raw", "com": com, "sem": sem, "html": html, "sumiu": sumiu}


def _url(aid):
    return f"/literatura/artigos/{aid}/artigo-{aid}.pdf"


def _antigo(aid):
    return f"/literatura/artigos/{aid}/documento.pdf"


def _secao(h):
    m = re.search(r'<section class="cartao pdf-artigo" id="pdf">.*?</section>', h, re.S)
    return m.group(0) if m else None


# ---------------------------------------------------------------- a leitura
def test_pdf_do_artigo_devolve_o_caminho_do_documento_mais_recente_se_for_pdf(pdf):
    leitura = LeituraPainelSQLite(pdf["banco"])
    caminho = leitura.pdf_do_artigo(pdf["com"])
    assert isinstance(caminho, str) and caminho.startswith("matriz_documento/envios/artigo-") and caminho.endswith(".pdf")
    assert leitura.pdf_do_artigo(pdf["sem"]) is None
    assert leitura.pdf_do_artigo(pdf["html"]) is None
    assert leitura.pdf_do_artigo(999999999) is None


def test_o_mais_recente_decide(pdf):
    """Um HTML registrado depois do PDF tira o visor; um PDF depois do HTML o põe."""
    _registrar(pdf["banco"], pdf["raiz"], pdf["com"], formato="html", conteudo=b"<html>nova</html>")
    _registrar(pdf["banco"], pdf["raiz"], pdf["html"], conteudo=pdf_com_paginas(["Outro"]))
    leitura = LeituraPainelSQLite(pdf["banco"])
    assert leitura.pdf_do_artigo(pdf["com"]) is None
    assert leitura.pdf_do_artigo(pdf["html"]).endswith(".pdf")
    cli = pdf["cli"]["Revisor"]
    assert _secao(cli.get(f"/literatura/artigos/{pdf['com']}").text) is None
    assert _secao(cli.get(f"/literatura/artigos/{pdf['html']}").text) is not None
    assert cli.get(_url(pdf["com"])).status_code == 404


def test_banco_sem_a_tabela_de_documentos(tmp_path):
    import sqlite3
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).pdf_do_artigo(1) is None


def test_outra_falha_do_banco_nao_vira_sem_pdf(pdf, monkeypatch):
    """Só a tabela ausente vale como "sem PDF"; banco travado ou fora do ar sobe como erro."""
    import sqlite3
    leitura = LeituraPainelSQLite(pdf["banco"])

    def falha(*a, **k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(leitura, "_um", falha)
    with pytest.raises(sqlite3.OperationalError):
        leitura.pdf_do_artigo(pdf["com"])


def test_a_leitura_le_uma_linha_so(pdf):
    """Uma consulta por chamada, filtrada pelo artigo (nada de varrer a tabela)."""
    leitura = LeituraPainelSQLite(pdf["banco"])
    vistas = []
    original = leitura._um

    def espiao(sql, params=()):
        vistas.append((sql, params))
        return original(sql, params)

    leitura._um = espiao
    leitura.pdf_do_artigo(pdf["com"])
    assert len(vistas) == 1 and "artigo_documentos" in vistas[0][0] and vistas[0][1] == (pdf["com"],)


# ---------------------------------------------------------------- a rota
def test_a_rota_entrega_o_pdf_para_ver_na_pagina(pdf):
    r = pdf["cli"]["Revisor"].get(_url(pdf["com"]))
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'inline; filename="artigo-{pdf["com"]}.pdf"'
    csp = r.headers["content-security-policy"]
    assert CSP_PDF in csp and CSP_PAGINA not in csp
    assert csp.replace(CSP_PDF, CSP_PAGINA) == pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['com']}").headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, no-store"


@pytest.mark.parametrize("chave, mensagem", [
    ("sem", "Este artigo não tem PDF registrado."),
    ("html", "Este artigo não tem PDF registrado."),
    ("sumiu", "O arquivo do PDF não está disponível neste painel."),
])
def test_rota_sem_pdf(pdf, chave, mensagem):
    r = pdf["cli"]["Revisor"].get(_url(pdf[chave]))
    assert r.status_code == 404 and "PDF não encontrado" in r.text and mensagem in r.text
    assert r.headers["content-type"].startswith("text/html")
    assert CSP_PDF in r.headers["content-security-policy"] and CSP_PAGINA not in r.headers["content-security-policy"]   # o erro aparece no visor


def test_rota_artigo_inexistente(pdf):
    r = pdf["cli"]["Revisor"].get(_url(999999999))
    assert r.status_code == 404 and "Este artigo não tem PDF registrado." in r.text


def test_caminho_fora_do_armazenamento_nao_e_servido(pdf):
    """Um raw_path que sai da raiz do armazenamento é recusado pelo próprio armazenamento: 404, nada lido."""
    import sqlite3
    con = sqlite3.connect(pdf["banco"])
    con.execute("UPDATE artigo_documentos SET raw_path = '../../etc/passwd' WHERE artigo_id = ?", (pdf["com"],))
    con.commit()
    con.close()
    r = pdf["cli"]["Revisor"].get(_url(pdf["com"]))
    assert r.status_code == 404 and "O arquivo do PDF não está disponível neste painel." in r.text


@pytest.mark.parametrize("valor", [b"matriz_documento/x.pdf", "", "   ", 7])
def test_caminho_que_nao_e_texto(pdf, valor):
    """raw_path gravado com outro tipo (o SQLite aceita) ou vazio: arquivo indisponível, sem erro do servidor."""
    import sqlite3
    con = sqlite3.connect(pdf["banco"])
    con.execute("UPDATE artigo_documentos SET raw_path = ? WHERE artigo_id = ?", (valor, pdf["com"]))
    con.commit()
    con.close()
    r = pdf["cli"]["Revisor"].get(_url(pdf["com"]))
    assert r.status_code == 404 and "O arquivo do PDF não está disponível neste painel." in r.text
    assert _secao(pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['com']}").text) is not None


@pytest.mark.parametrize("caminho", ["/literatura/artigos/abc/documento.pdf", "/literatura/artigos/-1/documento.pdf",
                                     "/literatura/artigos/99999999999999999999/documento.pdf",
                                     "/literatura/artigos/abc/artigo-abc.pdf", "/literatura/artigos/-1/artigo--1.pdf"])
def test_id_invalido(pdf, caminho):
    assert pdf["cli"]["Revisor"].get(caminho).status_code in (404, 422)


def test_regra_da_rota():
    regras = {(m, p): perm for m, p, perm in A.REGRAS_ROTAS}
    assert regras[("GET", "/literatura/artigos/{artigo_id}/documento.pdf")] == "triar_artigos"
    assert regras[("GET", "/literatura/artigos/{artigo_id}/artigo-{nome_id}.pdf")] == "triar_artigos"
    ordem = [(m, p) for m, p, _ in A.REGRAS_ROTAS]
    assert ordem.index(("GET", "/literatura/artigos/{artigo_id}/documento.pdf")) == \
        ordem.index(("POST", "/literatura/artigos/{artigo_id}/doi")) + 1          # pdf, doi (D226), documento.pdf
    assert ordem.index(("GET", "/literatura/artigos/{artigo_id}/artigo-{nome_id}.pdf")) == \
        ordem.index(("GET", "/literatura/artigos/{artigo_id}/documento.pdf")) + 1


def test_quem_nao_pode_abrir_o_pdf(pdf):
    r = pdf["cli"]["Leitor"].get(_url(pdf["com"]), follow_redirects=False)
    assert r.status_code == 403 and r.content != PDF
    r = pdf["cli"]["Visitante"].get(_url(pdf["com"]), follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].startswith("/entrar")


# ---------------------------------------------------------------- a página do artigo
def test_secao_no_fim_da_pagina(pdf):
    h = pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['com']}").text
    s = _secao(h)
    u = _url(pdf["com"])
    assert s == ('<section class="cartao pdf-artigo" id="pdf">\n'
                 '  <h2>PDF do artigo</h2>\n'
                 f'  <iframe class="pdf-visor" src="{u}" title="PDF do artigo nº {pdf["com"]}" loading="lazy"></iframe>\n'
                 f'  <p class="explica"><a href="{u}" target="_blank" rel="noopener">Abrir o PDF em outra aba</a></p>\n'
                 '</section>')
    # depois de toda a ficha (a coluna lateral fecha antes) e antes do fim do conteúdo
    assert h.index("</aside>") < h.index(s)
    assert h.index('id="matriz"') < h.index(s)
    assert h.count('class="cartao pdf-artigo"') == 1


@pytest.mark.parametrize("chave", ["sem", "html"])
def test_sem_pdf_sem_secao(pdf, chave):
    assert _secao(pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['com']}").text) is not None   # a seção existe para quem tem
    h = pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf[chave]}").text
    assert _secao(h) is None and ".pdf" not in h.split("</main>")[0].split("<main", 1)[1] and "<iframe" not in h


def test_arquivo_sumido_ainda_mostra_a_secao(pdf):
    """A página não lê o arquivo (seria lento na nuvem): com o registro de PDF, a seção aparece; o visor mostra o aviso."""
    assert _secao(pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['sumiu']}").text) is not None


def test_sem_permissao_sem_secao(pdf):
    assert _secao(pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['com']}").text) is not None
    h = pdf["cli"]["Leitor"].get(f"/literatura/artigos/{pdf['com']}").text
    assert _secao(h) is None and ".pdf" not in h.split("</main>")[0].split("<main", 1)[1] and "<iframe" not in h


def test_na_fila_de_triagem_tambem(pdf):
    h = pdf["cli"]["Revisor"].get(f"/literatura/artigos/{pdf['com']}?fila=1").text
    assert _secao(h) is not None


def test_estilo_publicado():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".pdf-artigo { margin-top: var(--esp-4); }" in css
    assert (".pdf-visor { display: block; width: 100%; height: 80vh; min-height: 24rem; border: 1px solid var(--borda); "
            "border-radius: var(--raio-sm); background: var(--superficie); }") in css


# ---------------------------------------------------------------- no navegador
def test_no_navegador_o_visor_ocupa_a_largura_e_nao_e_bloqueado(pdf):
    from playwright.sync_api import sync_playwright
    cli = pdf["cli"]["Revisor"]

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            avisos = []
            pg.on("console", lambda m: avisos.append(m.text))
            pg.route("**/*", rota)
            pg.goto(f"http://testserver/literatura/artigos/{pdf['com']}")
            visor = pg.locator("iframe.pdf-visor")
            visor.scroll_into_view_if_needed()
            pg.wait_for_timeout(500)
            caixa = visor.bounding_box()
            secao = pg.locator("section.pdf-artigo").bounding_box()
            assert caixa["height"] >= 0.8 * 900 - 1
            assert abs((secao["x"] + secao["width"]) - (caixa["x"] + caixa["width"])) < 40 and caixa["width"] > 900
            assert not [a for a in avisos if "frame" in a.lower() or "content security policy" in a.lower()], avisos
            largura = pg.evaluate("document.documentElement.scrollWidth")
            assert largura <= 1280
            pm = b.new_page(viewport={"width": 390, "height": 800})
            pm.route("**/*", rota)
            pm.goto(f"http://testserver/literatura/artigos/{pdf['com']}")
            assert pm.evaluate("document.documentElement.scrollWidth") <= 390
            assert pm.locator("iframe.pdf-visor").bounding_box()["height"] >= 24 * 16 - 1
        finally:
            b.close()
