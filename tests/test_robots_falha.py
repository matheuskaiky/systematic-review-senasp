"""A falha de leitura do robots.txt guarda a sua causa: a classe da exceção (SSLError, ConnectTimeout...) ou "HTTP 5xx",
para separar servidor fora do ar de certificado incompleto. Nunca o texto da exceção."""
import json

import pytest
import requests

from test_robots_ttl import OUTRA, R, ROBOTS, URL, Redireciona, mundo  # noqa: F401


@pytest.mark.parametrize("roteiro, falha", [
    ([requests.exceptions.SSLError("certificado")], "SSLError"),
    ([requests.ConnectTimeout("lento")], "ConnectTimeout"),
    ([requests.ConnectionError("sem rede")], "ConnectionError"),
    ([requests.ReadTimeout("lento")], "ReadTimeout"),
    ([R("fora", 503)], "HTTP 503"),
    ([R("fora", 500)], "HTTP 500"),
    ([requests.ConnectTimeout("x"), R("fora", 502), R("fora", 503)], "HTTP 503"),      # vale a última tentativa
    ([R("fora", 503), R("fora", 503), requests.exceptions.SSLError("x")], "SSLError"),
])
def test_falha_registra_a_causa_da_ultima_tentativa(mundo, roteiro, falha):  # noqa: F811
    mundo.roteiro[ROBOTS] = roteiro
    a = mundo.fetcher(robots_se_inacessivel="bloquear").baixar(URL)
    assert a.chamada.erro == "robots_inacessivel"
    assert a.chamada.extras.get("robots_falha", "AUSENTE") == falha


@pytest.mark.parametrize("roteiro", [[R("User-agent: *\nAllow: /")], [R("", 404)], [R("", 403)],
                                     [requests.ConnectTimeout("x"), R("", 200)]])
def test_leitura_que_deu_certo_tem_falha_nula(mundo, roteiro):  # noqa: F811
    mundo.roteiro[ROBOTS] = roteiro
    a = mundo.fetcher(robots_se_inacessivel="bloquear").baixar(URL)
    assert a.chamada.extras.get("robots_falha", "AUSENTE") is None


def test_politica_permitir_tambem_registra_a_causa(mundo):  # noqa: F811
    mundo.roteiro[ROBOTS] = [requests.exceptions.SSLError("x")]
    a = mundo.fetcher(robots_se_inacessivel="permitir").baixar(URL)
    assert a.chamada.sucesso and a.chamada.extras.get("robots_falha", "AUSENTE") == "SSLError"


def test_texto_da_excecao_nunca_e_guardado(mundo):  # noqa: F811
    mundo.roteiro[ROBOTS] = [requests.ConnectionError("segredo https://a.gov.br/?chave=abc123")]
    a = mundo.fetcher(robots_se_inacessivel="bloquear").baixar(URL)
    texto = json.dumps(a.chamada.extras)
    assert a.chamada.extras.get("robots_falha", "AUSENTE") == "ConnectionError" and "segredo" not in texto and "abc123" not in texto


def test_cache_da_falha_guarda_a_mesma_causa(mundo):  # noqa: F811
    mundo.roteiro[ROBOTS] = [requests.exceptions.SSLError("x")]
    f = mundo.fetcher(robots_se_inacessivel="bloquear")
    f.baixar(URL)
    assert f.baixar("https://a.gov.br/outra").chamada.extras.get("robots_falha", "AUSENTE") == "SSLError"     # dentro do TTL, sem nova leitura


def test_falha_no_destino_do_redirecionamento(monkeypatch):
    m = Redireciona(monkeypatch)
    m.roteiro["https://b.example/robots.txt"] = [requests.exceptions.SSLError("x")]
    a = m.fetcher(robots_se_inacessivel="bloquear").baixar(URL)
    e = a.chamada.extras
    assert e.get("robots_falha", "AUSENTE") is None and e.get("robots_salto_1_falha", "AUSENTE") == "SSLError"
    assert a.chamada.erro == f"robots_inacessivel_apos_redirecionamento: {OUTRA}"


def test_salto_lido_com_sucesso_tem_falha_nula(monkeypatch):
    m = Redireciona(monkeypatch)
    m.roteiro["https://b.example/robots.txt"] = [R("User-agent: *\nAllow: /")]
    e = m.fetcher(robots_se_inacessivel="bloquear").baixar(URL).chamada.extras
    assert e.get("robots_falha", "AUSENTE") is None and e.get("robots_salto_1_falha", "AUSENTE") is None


def test_politica_permitir_registra_o_status_5xx(mundo):  # noqa: F811
    mundo.roteiro[ROBOTS] = [R("fora", 503)]
    a = mundo.fetcher(robots_se_inacessivel="permitir").baixar(URL)
    assert a.chamada.sucesso and a.chamada.extras.get("robots_falha", "AUSENTE") == "HTTP 503"
