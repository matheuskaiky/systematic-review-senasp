"""Arquivos brutos no Cloud Storage (execução na nuvem): mesmo contrato do armazenamento local (salvar devolve o
caminho e o sha256; ler devolve os bytes), pela API JSON do Cloud Storage, com o token do servidor de metadados do
Cloud Run. Nenhum teste usa a rede: `chamar` é trocado."""
import hashlib
import re

import pytest

from adaptadores import REGISTROS
from adaptadores import bruto_gcs as M
from adaptadores.bruto_gcs import BrutoGCS
from dominio.erros import ErroArmazenamento

TOKEN = "tok-secreto-1234567890"
UP = "https://storage.googleapis.com/upload/storage/v1/b/meu-bucket/o"
DOWN = "https://storage.googleapis.com/storage/v1/b/meu-bucket/o/"


class Resp:
    def __init__(self, conteudo=b"", dados=None):
        self.content, self._dados = conteudo, dados

    def json(self):
        if self._dados is None:
            raise ValueError("não é json")
        return self._dados


class Rede:
    def __init__(self, monkeypatch, status=200, erro=None, conteudo=b"", dados=None):
        self.pedidos = []
        self.status, self.erro, self.conteudo, self.dados = status, erro, conteudo, dados
        monkeypatch.setattr(M, "chamar", self.chamar)

    def chamar(self, metodo, url, **kw):
        self.pedidos.append((metodo, url, kw))
        resp = Resp(self.conteudo, self.dados) if self.erro is None and 200 <= (self.status or 0) < 300 else None
        return {"resp": resp, "http_status": self.status, "erro": self.erro, "latencia_ms": 1, "tentativas": 1,
                "latencia_total_ms": 1, "historico": []}


def _bruto(prefixo=""):
    return BrutoGCS("meu-bucket", prefixo=prefixo, obter_token=lambda: TOKEN)


# ---------------------------------------------------------------- salvar

def test_salvar_envia_os_bytes_sem_sobrescrever(monkeypatch):
    rede = Rede(monkeypatch)
    caminho, sha = _bruto().salvar("matriz_documento", "20261202_101500_a1b2c3", "0123456789abcdefXYZ", b"%PDF-1.4", "pdf")
    assert sha == hashlib.sha256(b"%PDF-1.4").hexdigest()
    assert re.fullmatch(r"gs://meu-bucket/matriz_documento/20261202_101500_a1b2c3/0123456789abcdef_[0-9a-f]{6}\.pdf", caminho)
    (metodo, url, kw), = rede.pedidos
    nome = caminho[len("gs://meu-bucket/"):]
    assert (metodo, url) == ("POST", UP)
    assert kw["params"] == {"uploadType": "media", "name": nome, "ifGenerationMatch": "0"}
    assert kw["headers"] == {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/octet-stream"}
    assert kw["corpo"] == b"%PDF-1.4" and kw["timeout"] == 60 and kw["max_tentativas"] == 1    # sem repetição automática


def test_dois_salvamentos_iguais_nao_colidem(monkeypatch):
    Rede(monkeypatch)
    b = _bruto()
    assert b.salvar("c", "r", "k" * 20, b"x", "json")[0] != b.salvar("c", "r", "k" * 20, b"x", "json")[0]


def test_prefixo_entra_no_nome(monkeypatch):
    Rede(monkeypatch)
    caminho, _ = _bruto(prefixo="vies/").salvar("c", "r", "abc", b"x", "json")
    assert caminho.startswith("gs://meu-bucket/vies/c/r/abc_")


@pytest.mark.parametrize("status, erro", [(201, None), (200, None), (204, None)])
def test_qualquer_2xx_e_sucesso(monkeypatch, status, erro):
    Rede(monkeypatch, status=status, erro=erro)
    assert _bruto().salvar("c", "r", "k", b"x", "json")[0].startswith("gs://meu-bucket/c/r/k_")


@pytest.mark.parametrize("status, erro, msg", [
    (412, "HTTP 412", "Falha ao gravar no Cloud Storage: o objeto já existe"),
    (403, "HTTP 403", "Falha ao gravar no Cloud Storage: HTTP 403"),
    (302, None, "Falha ao gravar no Cloud Storage: HTTP 302"),                    # só 2xx é sucesso
    (500, "HTTP 500", "Falha ao gravar no Cloud Storage: HTTP 500"),
    (None, "tempo_excedido", "Falha ao gravar no Cloud Storage: tempo_excedido"),
    (None, f"ConnectionError com {TOKEN}", "Falha ao gravar no Cloud Storage: ConnectionError com ***"),
])
def test_falha_ao_gravar_e_erro_tipado(monkeypatch, status, erro, msg):
    Rede(monkeypatch, status=status, erro=erro)
    with pytest.raises(ErroArmazenamento) as e:
        _bruto().salvar("c", "r", "k", b"x", "json")
    assert str(e.value) == msg and TOKEN not in str(e.value)


def test_sem_token_nenhum_envio(monkeypatch):
    rede = Rede(monkeypatch)

    def falha():
        raise ErroArmazenamento("Token do Cloud Run indisponível.")
    with pytest.raises(ErroArmazenamento) as e:
        BrutoGCS("meu-bucket", obter_token=falha).salvar("c", "r", "k", b"x", "json")
    assert str(e.value) == "Token do Cloud Run indisponível." and rede.pedidos == []


# ---------------------------------------------------------------- ler

def test_ler_baixa_pelo_nome_codificado(monkeypatch):
    rede = Rede(monkeypatch, conteudo=b"bytes")
    assert _bruto().ler("gs://meu-bucket/matriz_documento/r1/ab_123456.pdf") == b"bytes"
    (metodo, url, kw), = rede.pedidos
    assert (metodo, url) == ("GET", DOWN + "matriz_documento%2Fr1%2Fab_123456.pdf")
    assert kw["params"] == {"alt": "media"} and kw["headers"] == {"Authorization": f"Bearer {TOKEN}"}


@pytest.mark.parametrize("caminho", [
    "gs://outro-bucket/c/r/x.pdf", "matriz/r/x.pdf", "/etc/passwd", "gs://meu-bucket/", "gs://meu-bucket/c/../x.pdf",
    "gs://meu-bucket/../x", "gs://meu-bucketX/c/r/x", "gs://meu-bucket//c/r/x", "", None, 1,
])
def test_ler_recusa_caminho_fora_do_bucket(monkeypatch, caminho):
    rede = Rede(monkeypatch)
    with pytest.raises(ValueError) as e:
        _bruto().ler(caminho)
    assert str(e.value) == f"Caminho fora do bucket de arquivos brutos: {caminho!r}" and rede.pedidos == []


def test_ler_recusa_fora_do_prefixo(monkeypatch):
    Rede(monkeypatch)
    with pytest.raises(ValueError):
        _bruto(prefixo="vies/").ler("gs://meu-bucket/real/c/r/x.pdf")


@pytest.mark.parametrize("status, erro, msg", [
    (404, "HTTP 404", "Falha ao ler do Cloud Storage: HTTP 404"),
    (None, "tempo_excedido", "Falha ao ler do Cloud Storage: tempo_excedido"),
])
def test_falha_ao_ler_e_erro_tipado(monkeypatch, status, erro, msg):
    Rede(monkeypatch, status=status, erro=erro)
    with pytest.raises(ErroArmazenamento) as e:
        _bruto().ler("gs://meu-bucket/c/r/x.pdf")
    assert str(e.value) == msg


# ---------------------------------------------------------------- token do servidor de metadados

def test_token_do_servidor_de_metadados(monkeypatch):
    rede = Rede(monkeypatch, dados={"access_token": "abc4567890123456", "expires_in": 3599, "token_type": "Bearer"})
    assert M.token_do_cloud_run() == "abc4567890123456"                           # 16 caracteres: o limite vale
    (metodo, url, kw), = rede.pedidos
    assert (metodo, url) == ("GET", "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token")
    assert kw["headers"] == {"Metadata-Flavor": "Google"}


@pytest.mark.parametrize("kw", [
    dict(status=500, erro="HTTP 500"), dict(status=None, erro="ConnectionError"), dict(dados=None),
    dict(dados={}), dict(dados={"access_token": ""}), dict(dados={"access_token": 1}), dict(dados=[1]),
])
def test_token_indisponivel(monkeypatch, kw):
    Rede(monkeypatch, **kw)
    with pytest.raises(ErroArmazenamento) as e:
        M.token_do_cloud_run()
    assert str(e.value) == "Token do Cloud Run indisponível."


def test_padrao_usa_o_servidor_de_metadados(monkeypatch):
    monkeypatch.setattr(M, "token_do_cloud_run", lambda: "do-servidor-1234567890")
    rede = Rede(monkeypatch)
    BrutoGCS("meu-bucket").salvar("c", "r", "k", b"x", "json")
    assert rede.pedidos[0][2]["headers"]["Authorization"] == "Bearer do-servidor-1234567890"


# ---------------------------------------------------------------- registro e configuração

def test_registrado_na_porta_bruto():
    import config.settings as S
    assert REGISTROS["bruto"].get("gcs") is BrutoGCS and S.PROVEDORES["bruto"] == "local"
    assert S.OPCOES["gcs"] == {"bucket": "", "prefixo": ""}


@pytest.mark.parametrize("bucket", ["", "  ", None, 1, "Maiusculo", "a", "aa", "a" * 64, "com espaço", "gs://x", "-abc", "abc-"])
def test_bucket_invalido(bucket):
    with pytest.raises(ValueError) as e:
        BrutoGCS(bucket, obter_token=lambda: TOKEN)
    assert str(e.value) == "bucket do Cloud Storage inválido"


# ---------------------------------------------------------------- respostas à pré-revisão

class RedeRedirecionada(Rede):
    def chamar(self, metodo, url, **kw):
        self.pedidos.append((metodo, url, kw))
        return {"resp": Resp(b"x", {"access_token": TOKEN}), "http_status": 302, "erro": None, "latencia_ms": 1,
                "tentativas": 1, "latencia_total_ms": 1, "historico": []}


def test_3xx_sem_erro_nao_e_sucesso_na_leitura_nem_no_token(monkeypatch):
    RedeRedirecionada(monkeypatch)
    with pytest.raises(ErroArmazenamento) as e:
        _bruto().ler("gs://meu-bucket/c/r/x.pdf")
    assert str(e.value) == "Falha ao ler do Cloud Storage: HTTP 302"
    with pytest.raises(ErroArmazenamento):
        M.token_do_cloud_run()


def test_leitura_sem_token_nenhum_pedido(monkeypatch):
    rede = Rede(monkeypatch)

    def falha():
        raise ErroArmazenamento("Token do Cloud Run indisponível.")
    with pytest.raises(ErroArmazenamento):
        BrutoGCS("meu-bucket", obter_token=falha).ler("gs://meu-bucket/c/r/x.pdf")
    assert rede.pedidos == []


@pytest.mark.parametrize("caminho", ["gs://outro/c/r/x", "gs://meu-bucket/c/../x", "gs://meu-bucket//c/x",
                                     "gs://meu-bucket/", "gs://meu-bucket/real/c/x", None])
def test_caminho_invalido_nem_pede_o_token(monkeypatch, caminho):
    Rede(monkeypatch)
    vistos = []
    b = BrutoGCS("meu-bucket", prefixo="vies/", obter_token=lambda: vistos.append(1) or TOKEN)
    with pytest.raises(ValueError):
        b.ler(caminho)
    assert vistos == []


def test_padrao_e_lido_na_hora_da_chamada_em_salvar_e_ler(monkeypatch):
    b = BrutoGCS("meu-bucket")                                                     # criado antes da troca
    monkeypatch.setattr(M, "token_do_cloud_run", lambda: "trocado-depois-1234567890")
    rede = Rede(monkeypatch, conteudo=b"x")
    b.salvar("c", "r", "k", b"x", "json")
    b.ler("gs://meu-bucket/c/r/x.pdf")
    assert [p[2]["headers"]["Authorization"] for p in rede.pedidos] == ["Bearer trocado-depois-1234567890"] * 2


def test_mascara_o_token_tambem_na_leitura(monkeypatch):
    Rede(monkeypatch, status=None, erro=f"ConnectionError com {TOKEN}")
    with pytest.raises(ErroArmazenamento) as e:
        _bruto().ler("gs://meu-bucket/c/r/x.pdf")
    assert str(e.value) == "Falha ao ler do Cloud Storage: ConnectionError com ***"


@pytest.mark.parametrize("token", ["", "   ", "curto", "a" * 15, " " * 20, None, 123])
def test_token_curto_ou_invalido_e_indisponivel(monkeypatch, token):
    rede = Rede(monkeypatch)
    with pytest.raises(ErroArmazenamento) as e:
        BrutoGCS("meu-bucket", obter_token=lambda: token).salvar("c", "r", "k", b"x", "json")
    assert str(e.value) == "Token do Cloud Run indisponível." and rede.pedidos == []


@pytest.mark.parametrize("dados", [{"access_token": "   "}, {"access_token": "a" * 15}])
def test_servidor_com_token_curto_e_indisponivel(monkeypatch, dados):
    Rede(monkeypatch, dados=dados)
    with pytest.raises(ErroArmazenamento):
        M.token_do_cloud_run()


def test_timeouts(monkeypatch):
    rede = Rede(monkeypatch, dados={"access_token": TOKEN}, conteudo=b"x")
    M.token_do_cloud_run()
    b = BrutoGCS("meu-bucket", obter_token=lambda: TOKEN, timeout=7)
    b.salvar("c", "r", "k", b"x", "json")
    b.ler("gs://meu-bucket/c/r/x.pdf")
    assert [p[2]["timeout"] for p in rede.pedidos] == [10, 7, 7]


@pytest.mark.parametrize("timeout", [0, -1, True, "60", None, float("inf"), float("nan")])
def test_timeout_invalido(timeout):
    with pytest.raises(ValueError) as e:
        BrutoGCS("meu-bucket", obter_token=lambda: TOKEN, timeout=timeout)
    assert str(e.value) == "timeout inválido"


@pytest.mark.parametrize("bucket", ["abc", "a" * 63, "a.b_c-d", "0bucket9"])
def test_bucket_valido(bucket):
    assert BrutoGCS(bucket, obter_token=lambda: TOKEN)


@pytest.mark.parametrize("prefixo", ["/vies/", "../", "vies", "vies//", "Vies/", "vi es/", "vies/../", 1, None])
def test_prefixo_invalido(prefixo):
    with pytest.raises(ValueError) as e:
        BrutoGCS("meu-bucket", prefixo=prefixo, obter_token=lambda: TOKEN)
    assert str(e.value) == "prefixo do Cloud Storage inválido"


@pytest.mark.parametrize("prefixo", ["", "vies/", "vies/raw_1/", "a-b/c/"])
def test_prefixo_valido(prefixo):
    assert BrutoGCS("meu-bucket", prefixo=prefixo, obter_token=lambda: TOKEN)


def test_prefixo_e_pasta_e_nao_comeco_de_nome(monkeypatch):
    Rede(monkeypatch)
    with pytest.raises(ValueError):
        _bruto(prefixo="vies/").ler("gs://meu-bucket/vies-outro/c/r/x.pdf")


def test_leitura_204_devolve_o_conteudo_vazio(monkeypatch):
    Rede(monkeypatch, status=204, conteudo=b"")
    assert _bruto().ler("gs://meu-bucket/c/r/x.pdf") == b""


def test_um_token_novo_a_cada_operacao_e_repeticao_padrao_fora_do_upload(monkeypatch):
    rede = Rede(monkeypatch, conteudo=b"x", dados={"access_token": TOKEN})
    tokens = iter(["primeiro-token-123456", "segundo-token-1234567", "terceiro-token-123456"])
    b = BrutoGCS("meu-bucket", obter_token=lambda: next(tokens))
    b.ler("gs://meu-bucket/c/r/x.pdf")
    b.salvar("c", "r", "k", b"x", "json")
    b.ler("gs://meu-bucket/c/r/y.pdf")
    assert [p[2]["headers"]["Authorization"] for p in rede.pedidos] == [
        "Bearer primeiro-token-123456", "Bearer segundo-token-1234567", "Bearer terceiro-token-123456"]
    assert "max_tentativas" not in rede.pedidos[0][2] and "max_tentativas" not in rede.pedidos[2][2]
    M.token_do_cloud_run()
    assert "max_tentativas" not in rede.pedidos[3][2]
