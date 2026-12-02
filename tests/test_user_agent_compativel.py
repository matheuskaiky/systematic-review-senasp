"""User-Agent e robots.txt do crawler (decisão do pesquisador, 02/12/2026): o crawler se apresenta como um navegador
comum; o robots.txt continua sendo obedecido quando proíbe explicitamente, e um robots.txt que não pode ser lido passa
a permitir. Desafio, login e recusas 401/402/403 continuam parando (regras do próprio crawler, inalteradas)."""
import pytest

import composicao
import config.settings as S
from adaptadores.fetcher_requests import FetcherRequests
from composicao import Fabrica
from test_robots_ttl import R, ROBOTS, URL, mundo  # noqa: F401

NAVEGADOR = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
             "Chrome/131.0.0.0 Safari/537.36")


def test_configuracao():
    req = S.OPCOES["requests"]
    assert req["user_agent"] == NAVEGADOR
    assert req["robots_se_inacessivel"] == "permitir" and req["respeitar_robots"] is True
    assert "{email}" not in req["user_agent"] and "@" not in req["user_agent"]


@pytest.mark.parametrize("robots, proibido", [
    ("User-agent: *\nDisallow: /\n", True),                                          # proibição explícita: vale
    ("User-agent: *\nDisallow: /pagina\n", True),
    ("User-agent: *\nDisallow:\n", False),
    ("User-agent: Mozilla\nDisallow: /\n\nUser-agent: *\nDisallow:\n", True),       # regra para o agente enviado: vale
    ("User-agent: AcademicResearch-AIPublicSecurity\nDisallow: /\n\nUser-agent: *\nDisallow:\n", False),
])
def test_robots_com_o_user_agent_de_navegador(mundo, robots, proibido):  # noqa: F811
    mundo.roteiro[ROBOTS] = [R(robots)]
    arq = FetcherRequests(NAVEGADOR, relogio=lambda: mundo.t, dormir=mundo.esperas.append,
                          robots_se_inacessivel="permitir").baixar(URL)
    assert (arq.chamada.erro == "bloqueado_por_robots") is proibido and mundo.paginas == ([] if proibido else [URL])


def test_robots_inacessivel_permite_com_a_politica_da_configuracao(mundo):  # noqa: F811
    mundo.roteiro[ROBOTS] = [R("", 503)]
    pol = S.OPCOES["requests"]["robots_se_inacessivel"]
    arq = FetcherRequests(NAVEGADOR, relogio=lambda: mundo.t, dormir=mundo.esperas.append,
                          robots_se_inacessivel=pol).baixar(URL)
    assert arq.chamada.erro is None and mundo.paginas == [URL]
    assert arq.chamada.extras["robots_inacessivel"] is True and arq.chamada.extras["robots_falha"] == "HTTP 503"


class _FetcherFalso:
    def __init__(self, **kw):
        self.kw = kw


@pytest.fixture
def fetcher_falso(monkeypatch):
    monkeypatch.setitem(composicao.REGISTROS, "fetcher", {"requests": _FetcherFalso})


def test_fabrica_nao_exige_email_sem_marcador(fetcher_falso, monkeypatch):
    monkeypatch.delenv(S.EMAIL_PESQUISADOR_ENV, raising=False)
    assert Fabrica().fetcher.kw["user_agent"] == NAVEGADOR


def test_fabrica_com_marcador_ainda_troca_e_exige_o_email(fetcher_falso, monkeypatch):
    """O marcador {email} continua funcionando para quem o puser na configuração."""
    monkeypatch.setitem(S.OPCOES["requests"], "user_agent", "Robo/1.0 (contact: {email})")
    monkeypatch.delenv(S.EMAIL_PESQUISADOR_ENV, raising=False)
    with pytest.raises(SystemExit) as e:
        Fabrica().fetcher
    assert "RESEARCHER_EMAIL" in str(e.value)
    monkeypatch.setenv(S.EMAIL_PESQUISADOR_ENV, "pesquisador@exemplo.org")
    assert Fabrica().fetcher.kw["user_agent"] == "Robo/1.0 (contact: pesquisador@exemplo.org)"


def test_fabrica_monta_o_fetcher_real_com_a_politica_nova(monkeypatch):
    monkeypatch.delenv(S.EMAIL_PESQUISADOR_ENV, raising=False)
    f = Fabrica().fetcher
    assert isinstance(f, FetcherRequests) and f._ua == NAVEGADOR and f._politica == "permitir"
