"""PDF da meta citation_pdf_url: quando ele falha por um motivo comum (404, 5xx, rede, não é PDF), o crawler tenta os
links da página (sem repetir o da meta); uma recusa do servidor (401/402/403) ou do robots.txt para tudo, como sempre
(decisão 67). Uma meta que aponta para um endereço local (localhost, rede privada) é ignorada."""
import pytest

import aplicacao.matriz as AM
from dominio.documentos_crawler import e_endereco_local
from test_documentos_crawler import B, OK_PDF, _html, _obter, amb  # noqa: F401


def _pagina(meta="/m.pdf", links=('/m.pdf', '/b.pdf')):
    corpo = f'<meta name="citation_pdf_url" content="{meta}">' if meta else ""
    corpo += "".join(f'<a href="{x}">PDF</a>' for x in links)
    return _html(corpo)


def _erro(status, erro):
    return (status, "text/html", b"", False, erro)


# ---------------------------------------------------------------- falha comum: tenta os links da página

@pytest.mark.parametrize("resposta_meta", [
    _erro(404, "HTTP 404"),
    _erro(500, "HTTP 500"),
    _erro(None, "tempo_excedido"),
    _erro(None, "erro_de_leitura: x"),
    _html("<p>visualizador</p>"),                                               # não é PDF
])
def test_meta_que_falha_tenta_os_links_sem_repetir_a_meta(amb, resposta_meta):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(), f"{B}/m.pdf": resposta_meta, f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}]
    assert f.pedidos == [f"{B}/artigo/1", f"{B}/m.pdf", f"{B}/b.pdf"]


def test_meta_que_falha_sem_outros_links_fica_sem_texto(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(links=("/m.pdf",)), f"{B}/m.pdf": _erro(404, "HTTP 404")})
    assert r == [{"artigo_id": 1, "situacao": "sem_texto_completo"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/m.pdf"]


def test_meta_que_falha_e_pagina_com_desafio_para(amb):  # noqa: F811
    pagina = _html('<meta name="citation_pdf_url" content="/m.pdf"><title>Just a moment...</title><a href="/b.pdf">PDF</a>')
    r, f = _obter(amb, {f"{B}/artigo/1": pagina, f"{B}/m.pdf": _erro(404, "HTTP 404"), f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [f"{B}/artigo/1"]   # nem a meta é pedida


# ---------------------------------------------------------------- recusa: para tudo (decisão 67)

@pytest.mark.parametrize("resposta_meta, situacao", [
    (_erro(401, "HTTP 401"), "falha: HTTP 401"),
    (_erro(402, "HTTP 402"), "falha: HTTP 402"),
    (_erro(403, "HTTP 403"), "falha: HTTP 403"),
    (_erro(None, "bloqueado_por_robots"), "falha: bloqueado_por_robots"),
    (_erro(None, "robots_inacessivel"), "falha: robots_inacessivel"),
    (_erro(None, "bloqueado_por_robots_apos_redirecionamento: https://x/y"),
     "falha: bloqueado_por_robots_apos_redirecionamento: https://x/y"),
    (_erro(None, "robots_inacessivel_apos_redirecionamento: https://x/y"),
     "falha: robots_inacessivel_apos_redirecionamento: https://x/y"),
])
def test_meta_recusada_para_tudo(amb, resposta_meta, situacao):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(), f"{B}/m.pdf": resposta_meta, f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": situacao}] and f.pedidos == [f"{B}/artigo/1", f"{B}/m.pdf"]


def test_meta_truncada_nao_tenta_os_links(amb):  # noqa: F811
    grande = (200, "application/pdf", b"%PDF-1.4 ...", True, None)
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(), f"{B}/m.pdf": grande, f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "truncado"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/m.pdf"]


def test_meta_que_da_certo_nao_tenta_os_links(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(), f"{B}/m.pdf": OK_PDF, f"{B}/b.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/m.pdf"]


@pytest.mark.parametrize("erro", ["bloqueado_por_robots_apos_redirecionamento: https://x/y",
                                  "robots_inacessivel_apos_redirecionamento: https://x/y"])
def test_candidato_recusado_pelo_robots_apos_redirecionamento_para(amb, erro):  # noqa: F811
    """A mesma regra de recusa vale para os candidatos da página (um só critério nos dois caminhos)."""
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(meta=None, links=("/a.pdf", "/b.pdf")), f"{B}/a.pdf": _erro(None, erro),
                        f"{B}/b.pdf": OK_PDF})
    assert f.pedidos == [f"{B}/artigo/1", f"{B}/a.pdf"] and r[0]["situacao"] != "pdf"


def test_um_so_criterio_de_recusa(monkeypatch, amb):  # noqa: F811
    """Reuso, não cópia: a meta e os candidatos consultam o mesmo AM._e_recusa."""
    vistos = []
    monkeypatch.setattr(AM, "_e_recusa", lambda chamada: vistos.append(chamada.erro) or True)
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(), f"{B}/m.pdf": _erro(404, "HTTP 404"), f"{B}/b.pdf": OK_PDF})
    assert vistos == ["HTTP 404"] and f.pedidos == [f"{B}/artigo/1", f"{B}/m.pdf"]


# ---------------------------------------------------------------- meta para endereço local

@pytest.mark.parametrize("url, local", [
    ("http://localhost:4000/x.pdf", True), ("http://LOCALHOST/x.pdf", True), ("http://repo.localhost/x.pdf", True),
    ("http://127.0.0.1/x.pdf", True), ("http://127.9.9.9/x.pdf", True), ("http://[::1]/x.pdf", True),
    ("http://0.0.0.0/x.pdf", True), ("http://10.1.2.3/x.pdf", True), ("http://172.16.0.1/x.pdf", True),
    ("http://192.168.0.10:8080/x.pdf", True), ("http://169.254.1.1/x.pdf", True), ("http://[fc00::1]/x.pdf", True),
    ("https://repositorio.uniube.br/x.pdf", False), ("https://8.8.8.8/x.pdf", False), ("https://172.32.0.1/x.pdf", False),
    ("http://localhost.exemplo.br/x.pdf", False), ("nao-e-url", False), ("", False), (None, False),
    ("http://user@127.0.0.1/x.pdf", True),                                    # dados de usuário não escondem o host
    ("http://user:senha@localhost:4000/x.pdf", True),
    ("http://localhost./x.pdf", True),                                        # ponto final do nome
    ("http://[::1]:8080/x.pdf", True),
    ("http://[::ffff:127.0.0.1]/x.pdf", True),                                # IPv4 mapeado em IPv6
    ("http://exemplo.br:99999/x.pdf", False),                                 # porta inválida: não é local, nem quebra
    ("http://localhost:99999/x.pdf", False),                                  # porta inválida: ValueError → False (o fetcher a recusa como inválida)
    ("ftp://localhost/x.pdf", True),
])
def test_endereco_local(url, local):
    assert e_endereco_local(url) is local


def test_pagina_desafio_com_meta_que_daria_certo_para_antes_da_meta(amb):  # noqa: F811
    """Decisão 67: a página de desafio para tudo, mesmo trazendo um citation_pdf_url que funcionaria."""
    pagina = _html('<meta name="citation_pdf_url" content="/m.pdf"><title>Just a moment...</title>')
    r, f = _obter(amb, {f"{B}/artigo/1": pagina, f"{B}/m.pdf": OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "bloqueado_desafio"}] and f.pedidos == [f"{B}/artigo/1"]


def test_meta_com_dados_de_usuario_para_endereco_local_e_ignorada(amb):  # noqa: F811
    meta = "http://user@127.0.0.1/x.pdf"
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(meta=meta, links=("/b.pdf",)), f"{B}/b.pdf": OK_PDF, meta: OK_PDF})
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/b.pdf"]


def test_meta_local_e_ignorada_e_os_links_sao_tentados(amb):  # noqa: F811
    r, f = _obter(amb, {f"{B}/artigo/1": _pagina(meta="http://localhost:4000/x.pdf", links=("/b.pdf",)), f"{B}/b.pdf": OK_PDF,
                        "http://localhost:4000/x.pdf": OK_PDF})       # se fosse pedida, a meta local daria certo: não pode ser
    assert r == [{"artigo_id": 1, "situacao": "pdf"}] and f.pedidos == [f"{B}/artigo/1", f"{B}/b.pdf"]
