"""Crawler educado do texto completo: quando a pagina do artigo nao traz texto nem `citation_pdf_url`, procura o PDF em
links da propria pagina, no mesmo site, e para em qualquer bloqueio (desafio anti-robo, login, 401/402/403)."""
import pytest

from adaptadores.bruto_local import BrutoLocal
from adaptadores.extrator_html_secoes import ExtratorHtmlSecoes
from adaptadores.extrator_paginas import ExtratorPaginas
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import matriz as AM
from apoio_pdf import pdf_com_paginas
from dominio.documentos_crawler import e_pagina_de_desafio, e_pagina_de_login, links_de_pdf, origem
from dominio.servicos import hash_chave
from test_documentos_dspace import FetcherComRedirecionamento

PDF = pdf_com_paginas(["Texto completo do artigo sobre policiamento."])
B = "https://revista.exemplo.br"


# ====================== e_pagina_de_desafio ======================

@pytest.mark.parametrize("html", [
    '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>',
    "<title>Just a moment...</title>", "<title>JUST A MOMENT...</title>",
    "<title>Making sure you're not a bot!</title>", "<title>Making sure you&#39;re not a bot!</title>",
    '<form id="challenge-form" action="/?__cf_chl_f_tk=abc">', "<title>Attention Required! | Cloudflare</title>",
    '<div class="g-recaptcha" data-sitekey="x"></div>', '<div class="h-captcha" data-sitekey="x"></div>',
    "<title>DDoS-Guard</title>",
])
def test_reconhece_desafio(html):
    assert e_pagina_de_desafio(html) is True


@pytest.mark.parametrize("html", [
    "", "<html><body><p>Artigo sobre captura de dados.</p></body></html>",
    "<p>Este artigo discute o reconhecimento facial.</p>", "<p>Cloudflare e um provedor citado no texto.</p>",
    None, 5, b"Just a moment...",
])
def test_nao_confunde_conteudo_com_desafio(html):
    assert e_pagina_de_desafio(html) is False


# ====================== e_pagina_de_login ======================

@pytest.mark.parametrize("html, esperado", [
    ('<form><input type="password" name="senha"></form>', True),
    ("<form><input TYPE='PASSWORD' name='p'></form>", True),
    ('<input name="password" type=password>', True),
    ('<input type="text" name="password">', False),
    ("<p>Esqueceu a password?</p>", False), ("", False), (None, False), (b'<input type="password">', False),
])
def test_reconhece_login(html, esperado):
    assert e_pagina_de_login(html) is esperado


# ====================== links_de_pdf ======================

@pytest.mark.parametrize("html, base, esperado", [
    # OJS: a pagina /article/view/<artigo>/<arquivo> vira /article/download/<artigo>/<arquivo>, em primeiro lugar
    ("<p>x</p>", f"{B}/index.php/r/article/view/10/20", [f"{B}/index.php/r/article/download/10/20"]),
    ("<p>x</p>", f"{B}/index.php/r/article/view/10", []),                    # so o artigo, sem arquivo: nada
    ('<link rel="alternate" type="application/pdf" href="/a.pdf">', f"{B}/x", [f"{B}/a.pdf"]),
    ("<link type='application/pdf' rel='alternate' href='a.pdf'>", f"{B}/p/x", [f"{B}/p/a.pdf"]),
    ('<iframe src="/files/a.pdf"></iframe>', f"{B}/x", [f"{B}/files/a.pdf"]),
    ('<embed src="/viewer/download/7/8">', f"{B}/x", [f"{B}/viewer/download/7/8"]),
    ('<object data="/bitstream/1/2/t.pdf"></object>', f"{B}/x", [f"{B}/bitstream/1/2/t.pdf"]),
    ('<a href="/arquivos/Artigo.PDF">texto</a>', f"{B}/x", [f"{B}/arquivos/Artigo.PDF"]),
    ('<a href="/a.pdf?v=2#p1">x</a>', f"{B}/x", [f"{B}/a.pdf?v=2"]),         # fragmento removido, consulta mantida
    ('<a href="/baixar/77">  PDF </a>', f"{B}/x", [f"{B}/baixar/77"]),
    ('<a href="/g/1">Download</a><a href="/g/2">Baixar</a><a href="/g/3">baixar pdf</a><a href="/g/4">Download PDF</a>',
     f"{B}/x", [f"{B}/g/1", f"{B}/g/2", f"{B}/g/3", f"{B}/g/4"]),
    ('<a href="/g/1">Leia o PDF completo aqui</a>', f"{B}/x", []),           # texto precisa ser exatamente um dos rotulos
    ('<a href="https://outro.br/a.pdf">x</a>', f"{B}/x", []),                  # outro site
    ('<a href="http://revista.exemplo.br/a.pdf">x</a>', f"{B}/x", []),        # outro esquema = outro site
    ('<a href="https://revista.exemplo.br:8443/a.pdf">x</a>', f"{B}/x", []),  # outra porta
    ('<a href="mailto:a@b.pdf">x</a><a href="javascript:void(\'a.pdf\')">x</a>', f"{B}/x", []),
    ('<a href="/a.pdf">x</a><a href="/a.pdf#2">y</a><a href="/a.pdf">z</a>', f"{B}/x", [f"{B}/a.pdf"]),   # sem repeticao
    ('<a href="/1.pdf">1</a><a href="/2.pdf">2</a><a href="/3.pdf">3</a><a href="/4.pdf">4</a><a href="/5.pdf">5</a>'
     '<a href="/6.pdf">6</a>', f"{B}/x", [f"{B}/{i}.pdf" for i in range(1, 6)]),   # no maximo 5
    ('<a href="/b.pdf">b</a><link rel="alternate" type="application/pdf" href="/a.pdf">', f"{B}/x",
     [f"{B}/a.pdf", f"{B}/b.pdf"]),                                           # link alternate antes de <a>
    ('<a href="/a.pdf">x</a>', f"{B}/index.php/r/article/view/10/20",
     [f"{B}/index.php/r/article/download/10/20", f"{B}/a.pdf"]),
    ('<a href="">x</a><a>sem href</a><a href="   ">y</a>', f"{B}/x", []),
    ("", f"{B}/x", []), (None, f"{B}/x", []), ("<a href='/a.pdf'>x</a>", None, []), ("<a href='/a.pdf'>x</a>", "ftp://x/y", []),
    # pre-revisao: autoridade malformada ou com usuario na base ou no candidato
    ("<a href='/a.pdf'>x</a>", "https://[quebrado/x", []), ("<a href='/a.pdf'>x</a>", "https://u:s@revista.exemplo.br/x", []),
    ("<a href='/a.pdf'>x</a>", "https://revista.exemplo.br:99999/x", []),
    ('<a href="https://u:s@revista.exemplo.br/a.pdf">x</a><a href="https://[x/b.pdf">y</a><a href="/c.pdf">z</a>',
     f"{B}/x", [f"{B}/c.pdf"]),
    # esquema e host em outra caixa: mesmo site, devolvido em minusculas
    ('<a href="HTTPS://Revista.Exemplo.BR/a.pdf">x</a>', f"{B}/x", [f"{B}/a.pdf"]),
    ("<a href='/a.pdf'>x</a>", "HTTPS://REVISTA.exemplo.br/x", [f"{B}/a.pdf"]),
    # repeticoes saem antes do limite de 5
    ('<a href="/1.pdf">1</a><a href="/1.pdf#b">1</a><a href="/2.pdf">2</a><a href="/3.pdf">3</a><a href="/4.pdf">4</a>'
     '<a href="/5.pdf">5</a>', f"{B}/x", [f"{B}/{i}.pdf" for i in range(1, 6)]),
    # rel por palavra e type antes do ";"
    ('<link rel="Alternate Stylesheet" type="Application/PDF; charset=x" href="/a.pdf">', f"{B}/x", [f"{B}/a.pdf"]),
    ('<link rel="alternates" type="application/pdf" href="/a.pdf">', f"{B}/x", []),
    ('<link rel="alternate" type="application/pdfx" href="/a.pdf">', f"{B}/x", []),
    # iframe, embed e object: um grupo, na ordem do documento
    ('<object data="/c.pdf"></object><iframe src="/a.pdf"></iframe><embed src="/b.pdf">', f"{B}/x",
     [f"{B}/c.pdf", f"{B}/a.pdf", f"{B}/b.pdf"]),
    # texto do <a>: entidades, espacos internos e elementos aninhados
    ('<a href="/g/1">&nbsp;P&#68;F&nbsp;</a>', f"{B}/x", [f"{B}/g/1"]),
    ('<a href="/g/2"><span>Baixar</span>\n   <b>PDF</b></a>', f"{B}/x", [f"{B}/g/2"]),
    ('<a href="/g/3">Down\u2003load</a>', f"{B}/x", []),                      # espaco no meio da palavra: nao e o rotulo
    # OJS: barra final, consulta e fragmento da base, e repeticao com outro grupo
    ("<p>x</p>", f"{B}/index.php/r/article/view/10/20/", [f"{B}/index.php/r/article/download/10/20"]),
    ("<p>x</p>", f"{B}/index.php/r/article/view/10/20?lang=pt#top", [f"{B}/index.php/r/article/download/10/20"]),
    ('<a href="/index.php/r/article/download/10/20">PDF</a>', f"{B}/index.php/r/article/view/10/20",
     [f"{B}/index.php/r/article/download/10/20"]),
    ("<p>x</p>", f"{B}/index.php/r/article/view/10/20/extra", []),
    # IPv6 reconstruido com colchetes; porta 443 explicita e diferente de porta omitida
    ("<a href='/a.pdf'>x</a>", "http://[2001:DB8::1]:8080/p/x", ["http://[2001:db8::1]:8080/a.pdf"]),
    ('<a href="https://revista.exemplo.br:443/a.pdf">x</a><a href="/b.pdf">y</a>', f"{B}/x", [f"{B}/b.pdf"]),
    ('<a href="https://revista.exemplo.br/a.pdf">x</a><a href="/b.pdf">y</a>', "https://revista.exemplo.br:443/x",
     ["https://revista.exemplo.br:443/b.pdf"]),
    # retrabalho R1: digitos so ASCII no padrao OJS; atributo repetido: vale o primeiro (regra do HTML)
    ("<p>x</p>", f"{B}/index.php/r/article/view/\u0661/\u0662", []),
    ('<a href="/a.pdf" href="/b.pdf">x</a>', f"{B}/x", [f"{B}/a.pdf"]),
    ('<a href="https://outro.br/a.pdf" href="/b.pdf">x</a>', f"{B}/x", []),
    ('<link rel="alternate" rel="stylesheet" type="application/pdf" href="/a.pdf">', f"{B}/x", [f"{B}/a.pdf"]),
    ('<link rel="stylesheet" rel="alternate" type="application/pdf" href="/a.pdf">', f"{B}/x", []),
    ('<link rel="alternate" type="text/html" type="application/pdf" href="/a.pdf">', f"{B}/x", []),
    ('<iframe src="/a.pdf" src="/b.pdf"></iframe>', f"{B}/x", [f"{B}/a.pdf"]),
])
def test_links_de_pdf(html, base, esperado):
    assert links_de_pdf(html, base) == esperado


# ====================== pipeline ======================

@pytest.fixture
def amb(tmp_path):
    repo = RepositorioSQLite(tmp_path / "b.db")
    repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="A", link=f"{B}/artigo/1")
    repo.conn.commit()
    yield repo, BrutoLocal(tmp_path / "raw")
    repo.conn.close()


def _obter(amb, respostas, link=f"{B}/artigo/1", **k):
    repo, bruto = amb
    f = FetcherComRedirecionamento(respostas)
    run = repo.iniciar_execucao("matriz-buscar-documentos", "h", "{}", None)
    r = AM.obter_documentos(repo, bruto, f, ExtratorPaginas(), ExtratorHtmlSecoes(), run,
                            [{"artigo_id": 1, "link": link}], dormir=lambda s: None, **k)
    return r, f


def _html(corpo):
    return (200, "text/html", f"<html><body>{corpo}</body></html>".encode(), False, None)


OK_PDF = (200, "application/pdf", PDF, False, None)


def _chamadas(amb):
    return amb[0].conn.execute("SELECT count(*) FROM chamadas").fetchone()[0]


def test_acha_o_pdf_por_um_link_da_pagina(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/files/1.pdf">PDF</a>'), f"{B}/files/1.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/files/1.pdf"]
    d = amb[0].documento_do_artigo(1)
    assert d["url"] == f"{B}/files/1.pdf"
    chaves = [x[0] for x in amb[0].conn.execute("SELECT chave_idempotencia FROM chamadas ORDER BY chamada_id")]
    assert chaves == [hash_chave(AM.ETAPA_DOCUMENTO, "falso", 1, u) for u in f.pedidos]


def test_ojs_view_vira_download(amb):
    link = f"{B}/index.php/r/article/view/10/20"
    r, f = _obter(amb, {link: _html("<p>resumo</p>"), f"{B}/index.php/r/article/download/10/20": OK_PDF}, link=link)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}]


def test_tenta_o_proximo_quando_o_link_nao_e_pdf(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": _html("<p>visualizador</p>"), f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos[1:] == [f"{B}/a.pdf", f"{B}/b.pdf"]


def test_no_maximo_tres_downloads(amb):
    links = "".join(f'<a href="/{i}.pdf">x</a>' for i in range(1, 6))
    respostas = {f"{B}/artigo/1": _html(links), **{f"{B}/{i}.pdf": _html("<p>nao e pdf</p>") for i in range(1, 6)}}
    r, f = _obter(amb, respostas)
    assert r == [{"artigo_id": 1, "situacao": "sem_pdf_na_pagina"}] and len(f.pedidos) == 4 and _chamadas(amb) == 4


def test_pagina_sem_links_mantem_sem_texto_completo(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html("<p>resumo curto</p>")})
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/artigo/1"]


@pytest.mark.parametrize("pagina, situacao", [
    ("<title>Just a moment...</title>", "bloqueado_desafio"),
    ('<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script><a href="/a.pdf">PDF</a>',
     "bloqueado_desafio"),
    ('<form><input type="password"></form><a href="/a.pdf">PDF</a>', "bloqueado_login"),
])
def test_bloqueio_na_pagina_para_tudo(amb, pagina, situacao):
    r, f = _obter(amb, {f"{B}/artigo/1": _html(pagina)})
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == [f"{B}/artigo/1"] and _chamadas(amb) == 1


def test_desafio_em_dspace_tenta_a_api_e_sem_documento_continua_bloqueado(amb):
    """Decisão do pesquisador (02/12/2026): o DSpace com desafio vai pela API pública; sem documento, fica o desafio."""
    link = "https://repo.exemplo.br/handle/123456789/9"
    pid = "https://repo.exemplo.br/server/api/pid/find?id=123456789/9"
    r, f = _obter(amb, {link: _html("<title>Making sure you're not a bot!</title>"),
                        pid: (404, "application/json", b"", False, "HTTP 404")}, link=link)
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [link, pid]


@pytest.mark.parametrize("resposta, situacao", [
    ((401, "text/html", b"", False, "HTTP 401"), "falha: HTTP 401"),
    ((402, "text/html", b"", False, "HTTP 402"), "falha: HTTP 402"),
    ((403, "text/html", b"", False, "HTTP 403"), "falha: HTTP 403"),
    ((None, "", b"", False, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
])
def test_recusa_no_link_para_o_crawler(amb, resposta, situacao):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'), f"{B}/a.pdf": resposta})
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == [f"{B}/artigo/1", f"{B}/a.pdf"]


@pytest.mark.parametrize("resposta", [
    (404, "text/html", b"", False, "HTTP 404"), (500, "", b"", False, "HTTP 500"),
    (200, "application/pdf", PDF[:30], True, None),
])
def test_outros_erros_seguem_para_o_proximo_link(amb, resposta):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": resposta, f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}]


def test_link_que_vira_desafio_para_o_crawler(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": _html("<title>Just a moment...</title>")})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and len(f.pedidos) == 2


def test_redirecionamento_para_outro_site_nao_e_aceito(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a>'),
                        f"{B}/a.pdf": (200, "application/pdf", PDF, False, None, "https://outro.br/a.pdf")})
    assert r == [{"artigo_id": 1, "situacao": "sem_pdf_na_pagina"}] and amb[0].documento_do_artigo(1) is None


def test_pdf_sem_texto_vai_para_a_leitura_paga_quando_dada(amb):
    from test_matriz_documentos import LeitorApiFalso
    vazio = pdf_com_paginas(["", ""])
    leitor = LeitorApiFalso(paginas=[(1, "Texto lido.")])
    r, _ = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a>'),
                        f"{B}/a.pdf": (200, "application/pdf", vazio, False, None)}, leitor_api=leitor)
    assert r == [{"artigo_id": 1, "situacao": "pdf_api"}]


def test_a_rota_dspace_e_o_crawler_usam_o_mesmo_baixador(monkeypatch, amb):
    chamadas = []
    original = AM._baixar_registrado

    def espiao(*a, **k):
        chamadas.append(k.get("url", a[5] if len(a) > 5 else None))
        return original(*a, **k)

    monkeypatch.setattr(AM, "_baixar_registrado", espiao)
    _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a>'), f"{B}/a.pdf": OK_PDF})
    assert chamadas == [f"{B}/a.pdf"]


# ====================== origem (regra unica de autoridade, tambem usada pela rota DSpace) ======================

@pytest.mark.parametrize("url, esperado", [
    (f"{B}/x", ("https", "revista.exemplo.br", None)), ("HTTP://Revista.Exemplo.BR:8080/x", ("http", "revista.exemplo.br", 8080)),
    ("https://[2001:DB8::1]:443/x", ("https", "2001:db8::1", 443)),
    ("https://u@revista.exemplo.br/x", None), ("https://:443/x", None), ("https://@/x", None), ("https://revista.exemplo.br:/x", None),
    ("https://revista.exemplo.br:99999/x", None), ("https://revista.exemplo.br:abc/x", None), ("https://[quebrado/x", None),
    ("ftp://revista.exemplo.br/x", None), ("revista.exemplo.br/x", None), ("", None), (None, None), (5, None),
])
def test_origem(url, esperado):
    assert origem(url) == esperado


def test_rota_dspace_usa_a_regra_de_origem(monkeypatch):
    from dominio import documentos_dspace as DD
    monkeypatch.setattr(DD, "origem", lambda url: None)
    assert DD.rota_dspace("https://repo.exemplo.br/items/f78f0865-438c-4bbe-9f4d-637619ee5d0c") is None


# ====================== pipeline: linhas da pre-revisao ======================

def test_robots_inacessivel_no_link_para_o_crawler(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": (None, "", b"", False, "robots_inacessivel")})
    assert r == [{"artigo_id": 1, "situacao": "falha: robots_inacessivel"}] and len(f.pedidos) == 2


def test_link_que_vira_login_para_o_crawler(amb):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": _html('<form><input type="password"></form>')})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_login"}] and len(f.pedidos) == 2


def test_login_vem_antes_da_rota_dspace(amb):
    link = "https://repo.exemplo.br/handle/123456789/9"
    r, f = _obter(amb, {link: _html('<form><input type="password"></form>')}, link=link)
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_login"}] and f.pedidos == [link]


@pytest.mark.parametrize("destino", ["https://outro.br/a.pdf", "http://revista.exemplo.br/a.pdf",
                                     "https://revista.exemplo.br:8443/a.pdf"])
def test_redirecionamento_para_outro_site_tenta_o_proximo(amb, destino):
    r, f = _obter(amb, {f"{B}/artigo/1": _html('<a href="/a.pdf">PDF</a><a href="/b.pdf">PDF</a>'),
                        f"{B}/a.pdf": (200, "application/pdf", PDF, False, None, destino), f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos[1:] == [f"{B}/a.pdf", f"{B}/b.pdf"]
    assert amb[0].documento_do_artigo(1)["url"] == f"{B}/b.pdf"


def test_a_rota_dspace_usa_o_baixador_compartilhado(monkeypatch, amb):
    chamadas = []
    original = AM._baixar_registrado

    def espiao(*a, **k):
        chamadas.append(k.get("url", a[5] if len(a) > 5 else None))
        return original(*a, **k)

    monkeypatch.setattr(AM, "_baixar_registrado", espiao)
    u = "f78f0865-438c-4bbe-9f4d-637619ee5d0c"
    link = f"https://repo.exemplo.br/items/{u}"
    bundles = f"https://repo.exemplo.br/server/api/core/items/{u}/bundles"
    _obter(amb, {link: _html("<ds-app></ds-app>"), bundles: (404, "application/json", b"", False, "HTTP 404")}, link=link)
    assert chamadas == [bundles]
