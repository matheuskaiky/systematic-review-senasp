"""Salto pelo DOI: quando a página do artigo não leva a nenhum PDF e mostra um único DOI (link doi.org ou meta), o crawler
segue esse DOI uma vez e procura o PDF na página de destino, em outro site, com as mesmas regras (robots.txt, recusas,
desafio, login, meta citation_pdf_url, links da página). Um salto só."""
import pytest

import aplicacao.matriz as AM
from dominio.documentos_crawler import doi_para_seguir
from dominio.servicos import hash_chave
from test_documentos_core import TITULO, CoreFalsa, _item, _obra
from test_documentos_core import _obter as _obter_com_core
from test_documentos_crawler import B, OK_PDF, PDF, _chamadas, _html, _obter, amb  # noqa: F401

P = f"{B}/artigo/1"
DOI = "10.11606/t.2.2025.tde-1"
D = f"https://doi.org/{DOI}"
T = "https://teses.exemplo.br/tde-1/"
TP = "https://teses.exemplo.br/tde-1.pdf"
TB = "https://teses.exemplo.br/b.pdf"
LINK_DOI = '<a href="https://doi.org/10.11606/T.2.2025.tde-1">10.11606/T.2.2025.tde-1</a>'
META_TP = f'<meta name="citation_pdf_url" content="{TP}">'


def _destino(corpo, url_final=T):
    return (200, "text/html", f"<html><head>{corpo}</head><body></body></html>".encode(), False, None, url_final)


def _erro(status, erro):
    return (status, "text/html", b"", False, erro)


def _a(href):
    return f'<a href="{href}">x</a>'


# ---------------------------------------------------------------- escolha do DOI (pura)

D1, D2 = "https://doi.org/10.1234/abc", "https://doi.org/10.1234/zzz"


@pytest.mark.parametrize("html, meta_doi, doi", [
    (_a(D1), None, "10.1234/abc"),
    (_a("https://doi.org/10.1234/ABC"), None, "10.1234/abc"),                       # normalizado
    (_a("http://dx.doi.org/10.1234/abc"), None, "10.1234/abc"),
    (_a("https://www.doi.org/10.1234/abc"), None, "10.1234/abc"),
    (_a("HTTPS://DOI.ORG/10.1234/abc"), None, "10.1234/abc"),
    (_a("https://doi.org/10.1234/abc?x=1#y"), None, "10.1234/abc"),                 # só o caminho
    (_a(D1) + _a("http://dx.doi.org/10.1234/ABC"), None, "10.1234/abc"),            # o mesmo DOI duas vezes
    (_a(D1) + _a(D2), None, None),                                                   # dois DOIs: não segue
    ("<p>x</p>", "10.1234/abc", "10.1234/abc"),                                      # só a meta
    (_a(D1), "10.1234/abc", "10.1234/abc"),
    (_a(D1), "10.1234/ABC", "10.1234/abc"),
    (_a(D2), "10.1234/abc", None),                                                   # meta e link diferentes
    (_a("https://doi.org/"), None, None),
    (_a("https://doi.org/nao-e-doi"), None, None),
    (_a("https://doi.org/10.1234%2Fabc"), None, None),
    (_a("https://outro.br/10.1234/abc"), None, None),
    (_a("https://doi.org.outro.br/10.1234/abc"), None, None),
    (_a("/10.1234/abc"), None, None),                                                # relativo
    (_a("ftp://doi.org/10.1234/abc"), None, None),
    (_a("https://user@doi.org/10.1234/abc"), None, None),
    (_a("https://doi.org:8443/10.1234/abc"), None, None),
    (_a("https://doi.org:99999/10.1234/abc"), None, None),                           # porta inválida: ignora, não quebra
    (_a("https://doi.org:/10.1234/abc"), None, None),
    (_a("https://doi.org:443/10.1234/abc"), None, None),                             # porta explícita, mesmo a padrão
    (_a("http://doi.org:80/10.1234/abc"), None, None),
    (_a("https://[doi.org/10.1234/abc"), None, None),                                # urlsplit levanta: ignora, não quebra
    ('<a href="" href="https://doi.org/10.1234/abc">x</a>', None, None),              # vale o primeiro, mesmo vazio
    ('<a href="https://outro.br/x" href="https://doi.org/10.1234/abc">x</a>', None, None),
    ('<!-- <a href="https://doi.org/10.1234/abc">x</a> -->', None, None),           # comentário
    ("<script>var a = '<a href=\"https://doi.org/10.1234/abc\">x</a>';</script>", None, None),   # texto de script
    ('<a href="https://doi.org/10.1234/abc" href="https://doi.org/10.1234/zzz">x</a>', None, "10.1234/abc"),
    ('<A HREF="https://doi.org/10.1234/abc">x</A>', None, "10.1234/abc"),
    ('<link rel="x" href="https://doi.org/10.1234/abc">', None, None),               # só <a>
    ("<p>https://doi.org/10.1234/abc</p>", None, None),                              # texto não é link
    ("<a>sem href</a>", None, None),
    ("<a href>vazio</a>", None, None),
    ("", None, None),
    (None, "10.1234/abc", "10.1234/abc"),
    (None, None, None),
    (b"<a href='https://doi.org/10.1234/abc'>x</a>", None, None),
    (_a(D1), 7, "10.1234/abc"),                                                      # meta que não é texto: ignorada
    (_a(D1), "", "10.1234/abc"),
    (_a(D1), "nao-e-doi", "10.1234/abc"),
    ("", "10.1234/a?b", None),                                                       # ? ou # quebrariam o endereço
    ("", "10.1234/a#b", None),
    (_a(D1), "10.1234/a?b", None),
])
def test_doi_para_seguir(html, meta_doi, doi):
    assert doi_para_seguir(html, meta_doi) == doi


# ---------------------------------------------------------------- o salto encontra o PDF

def test_salto_pelo_doi_ate_a_meta_do_destino(amb):  # noqa: F811
    r, f = _obter(amb, {P: _html(LINK_DOI), D: _destino(META_TP), TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, D, TP]
    assert amb[0].documento_do_artigo(1)["url"] == TP and _chamadas(amb) == 3
    chaves = [x[0] for x in amb[0].conn.execute("SELECT chave_idempotencia FROM chamadas ORDER BY chamada_id")]
    assert chaves == [hash_chave(AM.ETAPA_DOCUMENTO, "falso", 1, u) for u in f.pedidos]     # a chave de sempre


def test_salto_pelo_doi_ate_um_link_do_destino(amb):  # noqa: F811
    r, f = _obter(amb, {P: _html(LINK_DOI), D: _destino('<a href="/tde-1.pdf">PDF</a>'), TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, D, TP]


def test_destino_que_ja_e_o_pdf(amb):  # noqa: F811
    r, f = _obter(amb, {P: _html(LINK_DOI), D: (200, "application/pdf", PDF, False, None, TP)})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, D]
    assert amb[0].documento_do_artigo(1)["url"] == TP


def test_doi_da_meta_da_pagina(amb):  # noqa: F811
    pagina = _html('<meta name="citation_doi" content="10.11606/T.2.2025.tde-1"><p>resumo</p>')
    r, f = _obter(amb, {P: pagina, D: _destino(META_TP), TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, D, TP]


def test_meta_da_pagina_que_falha_e_depois_o_salto(amb):  # noqa: F811
    pagina = _html(f'<meta name="citation_pdf_url" content="/m.pdf">{LINK_DOI}')
    r, f = _obter(amb, {P: pagina, f"{B}/m.pdf": _erro(404, "HTTP 404"), D: _destino(META_TP), TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, f"{B}/m.pdf", D, TP]


def test_candidatos_da_pagina_sem_pdf_e_depois_o_salto(amb):  # noqa: F811
    pagina = _html(f'<a href="/a.pdf">PDF</a>{LINK_DOI}')
    r, f = _obter(amb, {P: pagina, f"{B}/a.pdf": _erro(404, "HTTP 404"), D: _destino(META_TP), TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, f"{B}/a.pdf", D, TP]


# ---------------------------------------------------------------- o salto não acha nada: fica a situação da página

@pytest.mark.parametrize("resposta_doi", [
    _erro(404, "HTTP 404"), _erro(500, "HTTP 500"), _erro(None, "tempo_excedido"),
    _destino(META_TP, url_final=f"{B}/outra"),                     # o DOI volta ao mesmo site: nada de novo, nem a meta
    _destino(_a("https://doi.org/10.1234/outro")),                 # o destino mostra outro DOI: um salto só
    _destino("<p>sem nada</p>"),
])
def test_salto_sem_resultado_mantem_a_situacao_da_pagina(amb, resposta_doi):  # noqa: F811
    r, f = _obter(amb, {P: _html(LINK_DOI), D: resposta_doi, TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [P, D]


def test_salto_sem_resultado_depois_dos_candidatos(amb):  # noqa: F811
    pagina = _html(f'<a href="/a.pdf">PDF</a>{LINK_DOI}')
    r, f = _obter(amb, {P: pagina, f"{B}/a.pdf": _erro(404, "HTTP 404"), D: _erro(404, "HTTP 404")})
    assert r == [{"artigo_id": 1, "situacao": "sem_pdf_na_pagina"}] and f.pedidos == [P, f"{B}/a.pdf", D]


# ---------------------------------------------------------------- recusas e bloqueios no salto (decisão 67)

@pytest.mark.parametrize("resposta_doi, situacao", [
    (_erro(401, "HTTP 401"), "falha: HTTP 401"),
    (_erro(402, "HTTP 402"), "falha: HTTP 402"),
    (_erro(403, "HTTP 403"), "falha: HTTP 403"),
    (_erro(None, "bloqueado_por_robots_apos_redirecionamento: https://x/y"),
     "falha: bloqueado_por_robots_apos_redirecionamento: https://x/y"),
    (_erro(None, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
    (_erro(None, "robots_inacessivel_apos_redirecionamento: https://x/y"),
     "falha: robots_inacessivel_apos_redirecionamento: https://x/y"),
    ((200, "text/html", b"<html>x</html>", True, None, T), "truncado"),
    (_destino("<title>Just a moment...</title>" + META_TP), "bloqueado_desafio"),
    (_destino('<form><input type="password"></form>'), "bloqueado_login"),
    (_destino("<noscript>Ative o JavaScript para continuar.</noscript>"), "bloqueado_desafio"),
])
def test_bloqueio_no_salto(amb, resposta_doi, situacao):  # noqa: F811
    r, f = _obter(amb, {P: _html(LINK_DOI), D: resposta_doi, TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == [P, D]


@pytest.mark.parametrize("resposta_meta, situacao, pedidos", [
    (_erro(403, "HTTP 403"), "falha: HTTP 403", [P, D, TP]),                         # recusa: nem os links do destino
    (_erro(None, "bloqueado_por_robots"), "falha: bloqueado_por_robots", [P, D, TP]),
    ((200, "application/pdf", b"%PDF-1.4 ...", True, None), "truncado", [P, D, TP]),
    (_erro(404, "HTTP 404"), "pdf", [P, D, TP, TB]),                                  # falha comum: tenta os links
])
def test_meta_do_destino(amb, resposta_meta, situacao, pedidos):  # noqa: F811
    destino = _destino(META_TP + '<a href="/b.pdf">PDF</a>')
    r, f = _obter(amb, {P: _html(LINK_DOI), D: destino, TP: resposta_meta, TB: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == pedidos


def test_candidato_do_destino_recusado_para(amb):  # noqa: F811
    destino = _destino('<a href="/b.pdf">PDF</a><a href="/c.pdf">PDF</a>')
    r, f = _obter(amb, {P: _html(LINK_DOI), D: destino, TB: _erro(403, "HTTP 403"),
                        "https://teses.exemplo.br/c.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "falha: HTTP 403"}] and f.pedidos == [P, D, TB]


def test_meta_local_do_destino_e_ignorada(amb):  # noqa: F811
    destino = _destino('<meta name="citation_pdf_url" content="http://localhost:4000/x.pdf"><a href="/b.pdf">PDF</a>')
    r, f = _obter(amb, {P: _html(LINK_DOI), D: destino, TB: OK_PDF, "http://localhost:4000/x.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [P, D, TB]


# ---------------------------------------------------------------- quando não há salto

@pytest.mark.parametrize("respostas, situacao, pedidos", [
    ({P: _html(_a("https://doi.org/10.1234/aaa") + _a("https://doi.org/10.1234/bbb"))}, "sem_texto_completo", [P]),
    ({P: _html("<title>Just a moment...</title>" + LINK_DOI)}, "bloqueado_desafio", [P]),
    ({P: _html('<form><input type="password"></form>' + LINK_DOI)}, "bloqueado_login", [P]),
    ({P: _html('<a href="/a.pdf">PDF</a>' + LINK_DOI), f"{B}/a.pdf": OK_PDF}, "pdf", [P, f"{B}/a.pdf"]),
    ({P: _html('<a href="/a.pdf">PDF</a>' + LINK_DOI), f"{B}/a.pdf": _erro(403, "HTTP 403")}, "falha: HTTP 403",
     [P, f"{B}/a.pdf"]),
    ({P: _html(f'<meta name="citation_pdf_url" content="/m.pdf">{LINK_DOI}'), f"{B}/m.pdf": _erro(403, "HTTP 403")},
     "falha: HTTP 403", [P, f"{B}/m.pdf"]),
    ({P: _html(f'<meta name="citation_pdf_url" content="/m.pdf">{LINK_DOI}'), f"{B}/m.pdf": OK_PDF}, "pdf",
     [P, f"{B}/m.pdf"]),
    ({P: _erro(404, "HTTP 404")}, "falha: HTTP 404", [P]),
])
def test_sem_salto(amb, respostas, situacao, pedidos):  # noqa: F811
    respostas = {**respostas, D: _destino(META_TP), TP: OK_PDF}
    r, f = _obter(amb, respostas)
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == pedidos


def test_link_do_artigo_ja_e_o_mesmo_doi(amb):  # noqa: F811
    r, f = _obter(amb, {D: (200, "text/html", f"<html><body>{LINK_DOI}</body></html>".encode(), False, None, P),
                        TP: OK_PDF}, link=D)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [D]


@pytest.mark.parametrize("sufixo", ["?origem=x", "#topo"])
def test_link_do_artigo_e_o_mesmo_doi_com_consulta_ou_fragmento(amb, sufixo):  # noqa: F811
    r, f = _obter(amb, {D + sufixo: (200, "text/html", f"<html><body>{LINK_DOI}</body></html>".encode(), False, None, P),
                        D: _destino(META_TP), TP: OK_PDF}, link=D + sufixo)
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [D + sufixo]


def test_link_do_artigo_e_outro_doi(amb):  # noqa: F811
    outro = "https://doi.org/10.1234/registro"
    r, f = _obter(amb, {outro: (200, "text/html", f"<html><body>{LINK_DOI}</body></html>".encode(), False, None, P),
                        D: _destino(META_TP), TP: OK_PDF}, link=outro)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [outro, D, TP]


# ---------------------------------------------------------------- reuso, não cópia

def test_a_escolha_do_doi_e_a_funcao_pura(monkeypatch, amb):  # noqa: F811
    vistos = []
    monkeypatch.setattr(AM, "doi_para_seguir", lambda html, meta: vistos.append(meta) or None)
    r, f = _obter(amb, {P: _html(LINK_DOI), D: _destino(META_TP), TP: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [P] and vistos == [None]


def test_um_so_baixador_da_meta(monkeypatch, amb):  # noqa: F811
    """A meta da página e a do destino passam pelo mesmo AM._baixar_pdf_da_meta."""
    vistos = []
    monkeypatch.setattr(AM, "_baixar_pdf_da_meta", lambda *a, **k: vistos.append(a) or ("sem_texto_completo", None))
    pagina = _html(f'<meta name="citation_pdf_url" content="/m.pdf">{LINK_DOI}')
    r, f = _obter(amb, {P: pagina, D: _destino(META_TP), TP: OK_PDF, f"{B}/m.pdf": OK_PDF})
    assert f.pedidos == [P, D] and len(vistos) == 2
    assert f"{B}/m.pdf" in vistos[0] and TP in vistos[1]
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}]


def test_candidatos_do_destino_pelo_mesmo_rastreador(monkeypatch, amb):  # noqa: F811
    vistos = []
    monkeypatch.setattr(AM, "_rastrear_pdf_pagina", lambda *a, **k: vistos.append(a[5]) or ("marcado", None))
    r, f = _obter(amb, {P: _html(LINK_DOI), D: _destino('<a href="/b.pdf">PDF</a>'), TB: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "marcado"}] and f.pedidos == [P, D] and vistos == [[TB]]


def test_recusa_do_salto_pelo_mesmo_criterio(monkeypatch, amb):  # noqa: F811
    monkeypatch.setattr(AM, "_e_recusa", lambda chamada: True)
    r, f = _obter(amb, {P: _html(LINK_DOI), D: _erro(404, "HTTP 404")})
    assert r == [{"artigo_id": 1, "situacao": "falha: HTTP 404"}] and f.pedidos == [P, D]


def test_recusa_no_salto_ainda_tenta_a_core(amb):  # noqa: F811
    """Parar vale para a página e o destino; a CORE, que vem depois, continua como hoje."""
    r, f = _obter_com_core(amb, {P: _html(LINK_DOI), D: _erro(403, "HTTP 403"), _obra()["download_url"]: OK_PDF},
                           [_item(link=P)], core=CoreFalsa({TITULO: [_obra()]}))
    assert r == [{"artigo_id": 1, "situacao": "core_pdf"}] and f.pedidos[:2] == [P, D]
