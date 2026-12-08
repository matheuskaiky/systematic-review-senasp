"""PDF do artigo na nuvem: os caminhos relativos gravados pelo armazenamento local (o computador do pesquisador) são lidos da
pasta `rsl/` do bucket, para onde os arquivos locais foram copiados; quando o arquivo não pode ser lido, a página de erro
aparece dentro do visor (nunca um quadro bloqueado) e o motivo vai para o log; e o arquivo tem nome do artigo."""
import logging

import pytest

from adaptadores import bruto_gcs as M
from adaptadores.bruto_gcs import BrutoGCS
from adaptadores.bruto_local import BrutoLocal
from dominio.erros import ErroArmazenamento
from test_bruto_gcs import DOWN, TOKEN, Rede
from test_visor_pdf_artigo import CSP_PAGINA, CSP_PDF, PDF, _antigo, _url, pdf  # noqa: F401
from test_painel import demo  # noqa: F401

T_INDISP = "O arquivo do PDF não está disponível neste painel."


def _b(relativos="rsl/", prefixo="vies/"):
    return BrutoGCS("meu-bucket", prefixo=prefixo, prefixo_relativos=relativos, obter_token=lambda: TOKEN)


# ---------------------------------------------------------------- leitor do Cloud Storage
def test_caminho_relativo_lido_da_pasta_rsl(monkeypatch):
    rede = Rede(monkeypatch, conteudo=b"pdf")
    assert _b().ler("matriz_documento/20261204_201604_2c54a8/artigo-651_20cf32.pdf") == b"pdf"
    (metodo, url, kw), = rede.pedidos
    assert (metodo, url) == ("GET", DOWN + "rsl%2Fmatriz_documento%2F20261204_201604_2c54a8%2Fartigo-651_20cf32.pdf")
    assert kw["params"] == {"alt": "media"}


def test_caminho_do_bucket_continua_igual(monkeypatch):
    rede = Rede(monkeypatch, conteudo=b"x")
    assert _b().ler("gs://meu-bucket/vies/embeddings_artigos/r/a.json") == b"x"
    assert rede.pedidos[0][1] == DOWN + "vies%2Fembeddings_artigos%2Fr%2Fa.json"


@pytest.mark.parametrize("caminho", ["", " ", "/etc/passwd", "../x.pdf", "a/../b.pdf", "a//b.pdf", "a/", "./a.pdf",
                                     "a\\b.pdf", "C:/x.pdf", "gs:/x", "x.pdf\n", "rsl/../vies/x"])
def test_caminho_relativo_invalido(monkeypatch, caminho):
    rede = Rede(monkeypatch)
    vistos = []
    b = BrutoGCS("meu-bucket", prefixo="vies/", prefixo_relativos="rsl/", obter_token=lambda: vistos.append(1) or TOKEN)
    with pytest.raises(ValueError) as e:
        b.ler(caminho)
    assert str(e.value) == f"Caminho fora do bucket de arquivos brutos: {caminho!r}" and rede.pedidos == [] and vistos == []


def test_sem_pasta_de_relativos_recusa_como_antes(monkeypatch):
    rede = Rede(monkeypatch)
    with pytest.raises(ValueError):
        _b(relativos=None).ler("matriz_documento/r/a.pdf")
    with pytest.raises(ValueError):
        BrutoGCS("meu-bucket", obter_token=lambda: TOKEN).ler("matriz_documento/r/a.pdf")    # o padrão é None
    assert rede.pedidos == []


@pytest.mark.parametrize("valor", ["rsl", "/rsl/", "RSL/", "", 5, "rsl//"])
def test_pasta_de_relativos_invalida(valor):
    with pytest.raises(ValueError) as e:
        BrutoGCS("meu-bucket", prefixo_relativos=valor)
    assert str(e.value) == "prefixo dos caminhos relativos do Cloud Storage inválido"


def test_gravar_nao_usa_a_pasta_de_relativos(monkeypatch):
    rede = Rede(monkeypatch, dados={"name": "x"})
    _b().salvar("busca_sentido", "r1", "k" * 16, b"d", "json")
    assert rede.pedidos[0][2]["params"]["name"].startswith("vies/busca_sentido/r1/")


def test_falha_do_bucket_e_erro_tipado(monkeypatch):
    Rede(monkeypatch, status=404, erro="HTTP 404")
    with pytest.raises(ErroArmazenamento):
        _b().ler("matriz_documento/r/a.pdf")


# ---------------------------------------------------------------- rota: nome, endereço antigo, erro visível
def test_endereco_antigo_redireciona(pdf):
    r = pdf["cli"]["Revisor"].get(_antigo(pdf["com"]), follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == _url(pdf["com"])
    assert CSP_PDF in r.headers["content-security-policy"]


def test_endereco_antigo_mantem_a_permissao(pdf):
    r = pdf["cli"]["Leitor"].get(_antigo(pdf["com"]), follow_redirects=False)
    assert r.status_code == 403


@pytest.mark.parametrize("outro", [1, 0])
def test_numero_do_nome_diferente_do_artigo(pdf, outro):
    aid = pdf["com"]
    r = pdf["cli"]["Revisor"].get(f"/literatura/artigos/{aid}/artigo-{aid + outro if outro else 'x'}.pdf")
    assert r.status_code == 404 and r.content != PDF


def test_erro_do_armazenamento_vira_aviso_e_log(pdf, monkeypatch, caplog):
    def falha(self, caminho):
        raise ErroArmazenamento("Falha ao ler do Cloud Storage: HTTP 403")
    monkeypatch.setattr(BrutoLocal, "ler", falha)
    with caplog.at_level(logging.WARNING):
        r = pdf["cli"]["Revisor"].get(_url(pdf["com"]))
    assert r.status_code == 404 and T_INDISP in r.text
    assert CSP_PDF in r.headers["content-security-policy"] and CSP_PAGINA not in r.headers["content-security-policy"]
    assert f"PDF do artigo {pdf['com']} não lido: ErroArmazenamento: Falha ao ler do Cloud Storage: HTTP 403" in caplog.text


def test_arquivo_sumido_tambem_vai_para_o_log(pdf, caplog):
    with caplog.at_level(logging.WARNING):
        r = pdf["cli"]["Revisor"].get(_url(pdf["sumiu"]))
    assert r.status_code == 404 and T_INDISP in r.text
    assert f"PDF do artigo {pdf['sumiu']} não lido: " in caplog.text


def test_outras_paginas_continuam_sem_quadro(pdf):
    for u in (f"/literatura/artigos/{pdf['com']}", "/literatura/artigos/1/artigo-x.html", "/literatura/artigos"):
        r = pdf["cli"]["Revisor"].get(u)
        assert CSP_PAGINA in r.headers["content-security-policy"], u
