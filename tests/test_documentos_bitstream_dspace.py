"""DSpace 7: um link `/bitstreams/<uuid>/download` abre a interface em JavaScript (sem o PDF no HTML); o arquivo sai pela
API REST pública `/server/api/core/bitstreams/<uuid>/content`, sempre pelo mesmo crawler (robots.txt, recusas e
desafios valem como em qualquer download)."""
import pytest

import aplicacao.matriz as AM
from dominio.documentos_dspace import rota_bitstream_dspace
from test_documentos_crawler import B, OK_PDF, _html, _obter, amb  # noqa: F401

U = "62398e21-3e84-4330-a39a-b9621636c256"
API = f"{B}/server/api"
CONTEUDO = f"{API}/core/bitstreams/{U}/content"
LINK = f"{B}/bitstreams/{U}/download"


@pytest.mark.parametrize("url, rota", [
    (LINK, {"api": API, "bitstream": U}),
    (f"{B}/bitstreams/{U.upper()}/download", {"api": API, "bitstream": U}),           # uuid em minúsculas
    (f"{B}/bitstreams/{U}/download/", {"api": API, "bitstream": U}),
    (f"{B}/bitstreams/{U}/download#page=15", {"api": API, "bitstream": U}),           # fragmento ignorado
    (f"{B}/bitstreams/{U}/download?x=1", {"api": API, "bitstream": U}),               # consulta ignorada
    (f"http://repo.exemplo.br:8080/bitstreams/{U}/download",
     {"api": "http://repo.exemplo.br:8080/server/api", "bitstream": U}),
    (f"{B}/bitstreams/{U}", None),                                                     # sem /download
    (f"{B}/bitstreams/{U}/download/extra", None),
    (f"{B}/bitstreams/nao-e-uuid/download", None),
    (f"{B}/items/{U}", None),                                                          # item: é a rota DSpace de sempre
    (f"{API}/core/bitstreams/{U}/content", None),                                      # já é o conteúdo
    (f"{B}/jspui/bitstream/{U}/download", None),
    ("ftp://repo.exemplo.br/bitstreams/" + U + "/download", None),
    ("https://user@repo.exemplo.br/bitstreams/" + U + "/download", None),             # como em origem(): recusado
    ("", None), (None, None), (b"x", None),
])
def test_rota_bitstream(url, rota):
    assert rota_bitstream_dspace(url) == rota


def test_link_de_bitstream_baixa_pela_api(amb):  # noqa: F811
    r, f = _obter(amb, {LINK: _html("<div id=app>Carregando</div>"), CONTEUDO: OK_PDF}, link=LINK)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [LINK, CONTEUDO]
    assert amb[0].documento_do_artigo(1)["url"] == CONTEUDO


@pytest.mark.parametrize("resposta, situacao", [
    (_html("<p>visualizador</p>"), "nao_e_pdf"),
    ((403, "text/html", b"", False, "HTTP 403"), "falha: HTTP 403"),
    ((404, "text/html", b"", False, "HTTP 404"), "falha: HTTP 404"),
    ((None, "", b"", False, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
    ((200, "application/pdf", b"%PDF-1.4 ...", True, None), "truncado"),
])
def test_conteudo_que_nao_vem(amb, resposta, situacao):  # noqa: F811
    r, f = _obter(amb, {LINK: _html("<div id=app>Carregando</div>"), CONTEUDO: resposta}, link=LINK)
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == [LINK, CONTEUDO]


def test_login_vem_antes_da_rota_de_bitstream_e_o_desafio_vai_pela_api(amb):  # noqa: F811
    """Decisão do pesquisador (02/12/2026): com desafio anti-robô, o DSpace é consultado pela API pública."""
    r, f = _obter(amb, {LINK: _html("<title>Just a moment...</title>"), CONTEUDO: OK_PDF}, link=LINK)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [LINK, CONTEUDO]
    r, f = _obter(amb, {LINK: _html('<form><input type="password"></form>'), CONTEUDO: OK_PDF}, link=LINK)
    assert r[0]["situacao"] == "bloqueado_login" and f.pedidos == [LINK]


def test_link_que_ja_traz_o_pdf_nao_usa_a_rota(amb):  # noqa: F811
    r, f = _obter(amb, {LINK: OK_PDF, CONTEUDO: OK_PDF}, link=LINK)
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [LINK]


def test_um_so_baixador_de_conteudo_dspace(monkeypatch, amb):  # noqa: F811
    """Reuso, não cópia: o conteúdo da rota de bitstream e o da rota de item passam pelo mesmo AM._baixar_conteudo_dspace."""
    vistos = []
    monkeypatch.setattr(AM, "_baixar_conteudo_dspace", lambda *a, **k: vistos.append(a) or ("marcado", None))
    r, f = _obter(amb, {LINK: _html("<div id=app>Carregando</div>"), CONTEUDO: OK_PDF}, link=LINK)
    assert r == [{"artigo_id": 1, "situacao": "marcado"}] and len(vistos) == 1 and CONTEUDO in vistos[0]
