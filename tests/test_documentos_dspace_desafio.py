"""Decisão do pesquisador (02/12/2026): um repositório DSpace cuja página tem desafio anti-robô é consultado pela API
REST pública do DSpace, sempre pelo mesmo crawler (robots.txt e recusas valem). O resultado da API só substitui
`bloqueado_desafio` quando traz o documento; qualquer outra saída mantém `bloqueado_desafio` (a pendência continua na
lista para baixar à mão)."""
import pytest

import aplicacao.matriz as AM
from apoio_pdf import pdf_com_paginas
from test_documentos_dspace import (API, BITS, BUNDLES, C1, OK_BITS, OK_BUNDLES, OK_PDF, U, _bit, _bits, _json,  # noqa: F401
                                    _obter, amb)

ITEM = f"https://repo.exemplo.br/items/{U}"
HANDLE = "https://repo.exemplo.br/handle/123456789/9"
BIT = f"https://repo.exemplo.br/bitstreams/{U}/download"
CONTEUDO = f"{API}/core/bitstreams/{U}/content"
PID = f"{API}/pid/find?id=123456789/9"
DESAFIO = (200, "text/html", b"<html><head><title>Just a moment...</title></head><body></body></html>", False, None)
ANUBIS = (200, "text/html", b"<html><body><noscript>Ative o JavaScript para continuar.</noscript></body></html>", False, None)
COMPLETO = {BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF}


# ---------------------------------------------------------------- o desafio na página não impede a API

@pytest.mark.parametrize("pagina", [DESAFIO, ANUBIS], ids=["cloudflare", "porta-js"])
def test_item_com_desafio_vai_pela_api(amb, pagina):  # noqa: F811
    r, f = _obter(amb, {ITEM: pagina, **COMPLETO}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [ITEM, BUNDLES, BITS, C1]
    assert amb[0].documento_do_artigo(1)["url"] == C1


def test_handle_com_desafio_vai_pela_api(amb):  # noqa: F811
    r, f = _obter(amb, {HANDLE: DESAFIO, PID: (200, "application/json", b"{}", False, None, f"{API}/core/items/{U}"),
                        **COMPLETO}, HANDLE, artigo_id=2)
    assert r == [{"artigo_id": 2, "situacao": "pdf"}] and f.pedidos == [HANDLE, PID, BUNDLES, BITS, C1]


def test_bitstream_com_desafio_vai_pela_api(amb):  # noqa: F811
    r, f = _obter(amb, {BIT: DESAFIO, CONTEUDO: OK_PDF}, BIT)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [BIT, CONTEUDO]


def test_pagina_com_desafio_e_meta_vai_pela_api_sem_pedir_a_meta(amb):  # noqa: F811
    pagina = (200, "text/html", b'<html><head><title>Just a moment...</title>'
              b'<meta name="citation_pdf_url" content="/m.pdf"></head></html>', False, None)
    r, f = _obter(amb, {ITEM: pagina, **COMPLETO, "https://repo.exemplo.br/m.pdf": OK_PDF}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [ITEM, BUNDLES, BITS, C1]


def test_desafio_com_redirecionamento_usa_o_link_do_artigo(amb):  # noqa: F811
    """O desafio pode redirecionar para um endereço próprio; a rota sai do endereço final ou, se não houver, do link."""
    desafio_em_outro_endereco = DESAFIO + ("https://repo.exemplo.br/.within.website/?redir=/items",)
    r, f = _obter(amb, {ITEM: desafio_em_outro_endereco, **COMPLETO}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [ITEM, BUNDLES, BITS, C1]


def test_reaproveitado_pelo_conteudo_tambem_substitui(amb):  # noqa: F811
    _obter(amb, {HANDLE: (200, "text/html", b"<html><body></body></html>", False, None),
                 PID: (200, "application/json", b"{}", False, None, f"{API}/core/items/{U}"), **COMPLETO}, HANDLE, artigo_id=2)
    r, _ = _obter(amb, {ITEM: DESAFIO, **COMPLETO}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "reaproveitado_conteudo"}]


def test_pdf_para_leitura_paga_tambem_substitui(amb):  # noqa: F811
    from test_matriz_documentos import LeitorApiFalso
    vazio = pdf_com_paginas(["", ""])
    leitor = LeitorApiFalso(paginas=[(1, "Lido pela API.")])
    r, _ = _obter(amb, {ITEM: DESAFIO, BUNDLES: OK_BUNDLES, BITS: _json(_bits(_bit("artigo.pdf", len(vazio), C1))),
        C1: (200, "application/pdf", vazio, False, None)}, ITEM, leitor_api=leitor)
    assert r[0]["situacao"] == "pdf_api" and leitor.pedidos == [len(vazio)]


# ---------------------------------------------------------------- a API não traz o documento: fica bloqueado_desafio

@pytest.mark.parametrize("extra, n_pedidos", [
    ({BUNDLES: (404, "application/json", b"", False, "HTTP 404")}, 2),
    ({BUNDLES: (403, "text/html", b"", False, "HTTP 403")}, 2),
    ({BUNDLES: (401, "text/html", b"", False, "HTTP 401")}, 2),
    ({BUNDLES: (402, "text/html", b"", False, "HTTP 402")}, 2),
    ({BUNDLES: (None, "", b"", False, "robots_inacessivel")}, 2),
    ({BUNDLES: (None, "", b"", False, "bloqueado_por_robots")}, 2),
    ({BUNDLES: DESAFIO}, 2),                                                     # a API também tem desafio
    ({BUNDLES: (200, "application/json", b"{}", True, None)}, 2),               # truncado
    ({BUNDLES: _json({"_embedded": {"bundles": []}})}, 2),                       # sem ORIGINAL
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (200, "text/html", b"<p>x</p>", False, None)}, 4),   # não é PDF
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (200, "application/pdf", b"%PDF-1.4 quebrado", False, None)}, 4),
    ({BUNDLES: OK_BUNDLES, BITS: OK_BITS, C1: (200, "application/pdf", b"%PDF-1.4 ...", True, None)}, 4),
])
def test_api_sem_documento_mantem_o_desafio(amb, extra, n_pedidos):  # noqa: F811
    r, f = _obter(amb, {ITEM: DESAFIO, **extra}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and len(f.pedidos) == n_pedidos


@pytest.mark.parametrize("conteudo", [(403, "text/html", b"", False, "HTTP 403"), DESAFIO], ids=["403", "desafio"])
def test_bitstream_com_desafio_e_conteudo_que_falha(amb, conteudo):  # noqa: F811
    r, f = _obter(amb, {BIT: DESAFIO, CONTEUDO: conteudo}, BIT)
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [BIT, CONTEUDO]


# ---------------------------------------------------------------- o que não muda

@pytest.mark.parametrize("link, pagina, situacao", [
    ("https://repo.exemplo.br/artigo/1", DESAFIO, "bloqueado_desafio"),            # não é DSpace: para como sempre
    ("https://repo.exemplo.br/jspui/handle/123456789/9", DESAFIO, "bloqueado_desafio"),
    (ITEM, (200, "text/html", b'<html><body><form><input type="password"></form></body></html>', False, None),
     "bloqueado_login"),                                                           # login não é desafio: não vai pela API
])
def test_sem_rota_ou_sem_desafio_nada_muda(amb, link, pagina, situacao):  # noqa: F811
    r, f = _obter(amb, {link: pagina, **COMPLETO}, link)
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == [link]


def test_desafio_usa_os_mesmos_baixadores_da_rota(monkeypatch, amb):  # noqa: F811
    vistos = []
    monkeypatch.setattr(AM, "_buscar_pdf_dspace", lambda *a, **k: vistos.append(("item", a[5], a[6])) or ("pdf", None))
    monkeypatch.setattr(AM, "_baixar_conteudo_dspace", lambda *a, **k: vistos.append(("bit", a[5], a[6])) or ("pdf", None))
    _obter(amb, {ITEM: DESAFIO}, ITEM)
    _obter(amb, {BIT: DESAFIO}, BIT, artigo_id=2)
    assert vistos == [("item", {"api": API, "uuid": U, "handle": None}, None), ("bit", CONTEUDO, None)]


META_DESAFIO = (200, "text/html", b'<html><head><title>Just a moment...</title>'
                b'<meta name="citation_pdf_url" content="/m.pdf"></head></html>', False, None)


def test_uma_so_regra_nos_dois_pontos_do_desafio(monkeypatch, amb):  # noqa: F811
    """O desafio com meta (bloco do PDF da meta) e o sem meta (ramo sem texto) passam pelo mesmo AM._dspace_em_desafio."""
    vistos = []
    monkeypatch.setattr(AM, "_dspace_em_desafio", lambda *a, **k: vistos.append(1) or ("marcado", None))
    r1, _ = _obter(amb, {ITEM: DESAFIO}, ITEM)
    r2, _ = _obter(amb, {ITEM: META_DESAFIO}, ITEM, artigo_id=2)
    assert vistos == [1, 1] and r1[0]["situacao"] == r2[0]["situacao"] == "marcado"


def test_desafio_com_login_nao_vai_pela_api(amb):  # noqa: F811
    pagina = (200, "text/html", b'<html><head><title>Just a moment...</title></head>'
              b'<body><form><input type="password"></form></body></html>', False, None)
    r, f = _obter(amb, {ITEM: pagina, **COMPLETO}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [ITEM]


def test_endereco_final_vence_o_link(amb):  # noqa: F811
    u2 = "0a0a0a0a-1111-2222-3333-444444444444"
    final = f"https://repo.exemplo.br/items/{u2}"
    b2 = f"{API}/core/items/{u2}/bundles"
    r, f = _obter(amb, {ITEM: DESAFIO + (final,), b2: OK_BUNDLES, BITS: OK_BITS, C1: OK_PDF, **COMPLETO}, ITEM)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [ITEM, b2, BITS, C1]


def test_bitstream_pelo_link_quando_o_endereco_final_nao_tem_rota(amb):  # noqa: F811
    r, f = _obter(amb, {BIT: DESAFIO + ("https://repo.exemplo.br/.within.website/?redir=/b",), CONTEUDO: OK_PDF}, BIT)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [BIT, CONTEUDO]


def test_meta_para_dspace_nao_aciona_a_api(amb):  # noqa: F811
    """A rota sai do endereço da página ou do link do artigo, nunca da meta citation_pdf_url."""
    link = "https://repo.exemplo.br/artigo/1"
    pagina = (200, "text/html", b'<html><head><title>Just a moment...</title>'
              b'<meta name="citation_pdf_url" content="/items/' + U.encode() + b'"></head></html>', False, None)
    r, f = _obter(amb, {link: pagina, **COMPLETO}, link)
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [link]
