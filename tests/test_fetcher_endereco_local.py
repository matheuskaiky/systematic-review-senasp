"""O download nunca pede um endereco local (localhost, rede privada, link-local, nao especificado), nem no endereco de
partida nem num redirecionamento: a regra pura `e_endereco_local` decide antes de qualquer pedido, antes ate do robots.txt.
Um host so de numeros fora da forma canonica (2130706433, 0177.0.0.1, 127.1) vira 127.0.0.1 no resolvedor e conta
como local. Nenhum teste abre conexao: `chamar` e `requests.get` sao substituidos."""
import pytest

from adaptadores import fetcher_requests
from adaptadores.fetcher_requests import FetcherRequests
from dominio import documentos_crawler as DC
from dominio.documentos_crawler import e_endereco_local
from test_robustez_coleta import A, B, UA, Rede, Resp, _redir, robots  # noqa: F401

LOCAIS = ["http://localhost/x", "http://127.0.0.1:8080/x", "http://10.0.0.5/x", "http://192.168.1.1/x",
          "http://169.254.169.254/latest/meta-data/", "http://[::1]/x", "http://[::ffff:127.0.0.1]/x", "http://0.0.0.0/x",
          "http://repo.localhost/x", "http://localhost./x", "http://2130706433/x", "http://0177.0.0.1/x",
          "http://0x7f.0.0.1/x", "http://127.1/x", "http://017700000001/x", "http://0x7f000001/x", "http://8.8.8.010/x",
          "http://user@127.0.0.1/x"]


# ---------------------------------------------------------------- a regra pura: hosts so de numeros
@pytest.mark.parametrize("url, local", [
    ("http://2130706433/x", True), ("http://0177.0.0.1/x", True), ("http://0x7f.0.0.1/x", True), ("http://127.1/x", True),
    ("http://017700000001/x", True), ("http://0x7f000001/x", True), ("http://0X7F.0.0.1/x", True),
    ("http://8.8.8.010/x", True),                      # zero a esquerda: forma nao canonica, recusada
    ("http://1.2.3/x", True), ("http://134744072/x", True),          # 134744072 = 8.8.8.8: nao canonica, recusada mesmo publica
    ("http://2130706433./x", True),                    # ponto final
    ("http://8.8.8.8/x", False), ("http://8.8.8.8./x", False), ("http://0.1.2.3/x", True),   # canonica: 0.0.0.0/8 e privada
    ("http://cafe.de/x", False), ("http://0x.example.br/x", False), ("http://1e3.example.br/x", False),
    ("http://123.example.br/x", False), ("http://1..2/x", False), ("http://256.1.1.1/x", True),
    ("http://172.32.0.1/x", False), ("http://100.64.0.1/x", False),
])
def test_host_numerico(url, local):
    assert e_endereco_local(url) is local


# ---------------------------------------------------------------- o download
def _robots_lidos(monkeypatch):
    lidos = []
    original = fetcher_requests.requests.get
    monkeypatch.setattr(fetcher_requests.requests, "get", lambda url, **kw: lidos.append(url) or original(url, **kw))
    return lidos


@pytest.mark.parametrize("url", LOCAIS)
def test_endereco_de_partida_local_nao_e_pedido(robots, monkeypatch, url):
    lidos = _robots_lidos(monkeypatch)
    rede = Rede(monkeypatch, {url: Resp(url=url, blocos=(b"SEGREDO",))})     # se fosse pedido, responderia
    a = FetcherRequests(UA).baixar(url)
    assert a.chamada.erro == "endereco_local" and not a.chamada.sucesso
    assert rede.pedidos == [] and lidos == [] and a.conteudo == b"" and a.chamada.raw is None
    assert "redirecionamentos" not in a.chamada.extras


@pytest.mark.parametrize("destino", LOCAIS)
def test_redirecionamento_para_endereco_local_para_antes_do_pedido(robots, monkeypatch, destino):
    lidos = _robots_lidos(monkeypatch)
    rede = Rede(monkeypatch, {A: _redir(destino), destino: Resp(url=destino, blocos=(b"SEGREDO",))})
    a = FetcherRequests(UA).baixar(A)
    assert a.chamada.erro == f"endereco_local_apos_redirecionamento: {destino}"
    assert [p[0] for p in rede.pedidos] == [A] and a.conteudo == b"" and a.chamada.raw is None
    assert a.chamada.extras["redirecionamentos"] == [A, destino]
    assert lidos == ["https://a.gov.br/robots.txt"]                   # o robots.txt do destino local nem e lido
    assert "robots_salto_1_permitido" not in a.chamada.extras


def test_segundo_salto_local(robots, monkeypatch):
    rede = Rede(monkeypatch, {A: _redir(B), B: _redir("http://10.0.0.5/admin", url=B), "http://10.0.0.5/admin": Resp(url="http://10.0.0.5/admin")})
    a = FetcherRequests(UA).baixar(A)
    assert a.chamada.erro == "endereco_local_apos_redirecionamento: http://10.0.0.5/admin"
    assert [p[0] for p in rede.pedidos] == [A, B]
    assert a.chamada.extras["redirecionamentos"] == [A, B, "http://10.0.0.5/admin"]


def test_robots_desligado_tambem_recusa(robots, monkeypatch):
    rede = Rede(monkeypatch, {A: _redir("http://localhost/x"), "http://localhost/x": Resp(url="http://localhost/x"),
                              "http://localhost/y": Resp(url="http://localhost/y")})
    a = FetcherRequests(UA, respeitar_robots=False).baixar(A)
    assert a.chamada.erro == "endereco_local_apos_redirecionamento: http://localhost/x"
    assert [p[0] for p in rede.pedidos] == [A]
    b = FetcherRequests(UA, respeitar_robots=False).baixar("http://localhost/y")
    assert b.chamada.erro == "endereco_local" and [p[0] for p in rede.pedidos] == [A]


@pytest.mark.parametrize("destino", ["https://8.8.8.8/x", "https://b.example/final", "https://172.32.0.1/x"])
def test_destino_publico_continua(robots, monkeypatch, destino):
    rede = Rede(monkeypatch, {A: _redir(destino), destino: Resp(url=destino)})
    a = FetcherRequests(UA).baixar(A)
    assert a.chamada.sucesso and [p[0] for p in rede.pedidos] == [A, destino]


def test_url_invalida_continua_antes_da_regra_local(robots, monkeypatch):
    rede = Rede(monkeypatch, {})
    assert FetcherRequests(UA).baixar("nao-e-url").chamada.erro == "url_invalida" and rede.pedidos == []


def test_usa_a_regra_do_dominio(robots, monkeypatch):
    chamadas = []
    monkeypatch.setattr(DC, "e_endereco_local", lambda u: chamadas.append(u) or u == B)
    rede = Rede(monkeypatch, {A: _redir(B), B: Resp(url=B)})
    a = FetcherRequests(UA).baixar(A)
    assert a.chamada.erro == f"endereco_local_apos_redirecionamento: {B}" and chamadas == [A, B]
    assert [p[0] for p in rede.pedidos] == [A]
