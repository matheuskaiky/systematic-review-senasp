"""Entrada da página "Nova execução paga": um link na página Execuções do painel do `vies`, só quando a página existe
(autenticação ligada, banco `vies` e configuração das execuções pagas) e a pessoa pode segui-la. A existência das páginas
de execução paga é uma regra só (`Contexto.tem_execucao_paga`), usada pelas rotas e pelo link."""
import re
from pathlib import Path

import pytest

from painel.app import Contexto
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real, demo  # noqa: F401

LINK = '<p><a href="/execucoes-pagas/nova">Nova execução paga</a></p>'
TITULO = "<h1>Execuções</h1>"
RAIZ = Path(__file__).resolve().parents[1]


def _ctx(**k):
    base = dict(banco="vies", nome_banco="x.db", somente_leitura=False, pasta_backup=Path("b"), ufs={},
                status_permitidos=set(), status_definicoes={}, autenticacao=True, execucao_paga=object())
    base.update(k)
    return Contexto(**base)


# ---------------------------------------------------------------- a regra

@pytest.mark.parametrize("k, esperado", [
    ({}, True),
    ({"autenticacao": False}, False),
    ({"execucao_paga": None}, False),
    ({"banco": "real"}, False), ({"banco": "demo"}, False), ({"banco": "simulado"}, False), ({"banco": "VIES"}, False),
])
def test_regra_da_existencia(k, esperado):
    assert _ctx(**k).tem_execucao_paga() is esperado


def test_as_rotas_usam_a_regra_unica():
    """As quatro verificações antigas viram a regra única; nenhuma cópia da condição sobra no painel."""
    fontes = {p: p.read_text(encoding="utf-8") for p in (RAIZ / "painel").rglob("*.py")}
    assert not [p for p, s in fontes.items() if 'banco != "vies" or c.contexto.execucao_paga is None' in s]
    assert sum(s.count("c.contexto.tem_execucao_paga()") for s in fontes.values()) == 4


# ---------------------------------------------------------------- o link

def _pagina(cli, login, caminho="/execucoes"):
    if login:
        _entrar(cli, login)
    else:
        cli.cookies.clear()
    return cli.get(caminho, follow_redirects=False)


def test_quem_ve_as_execucoes_ve_o_link_e_ele_abre_a_pagina(demo, tmp_path):  # noqa: F811
    cli, *_ = _montar(demo, tmp_path)
    r = _pagina(cli, "chefe")
    assert r.status_code == 200
    assert r.text.count(LINK) == 1
    assert r.text.index(TITULO) < r.text.index(LINK) < r.text.index('<form class="filtros"')   # entre o título e os filtros
    assert cli.get("/execucoes-pagas/nova").status_code == 200       # o link leva a uma página que existe


@pytest.mark.parametrize("caso, kw", [
    ("sem_configuracao", {"config": None}),
    ("banco_real", {"banco": "real"}), ("banco_demo", {"banco": "demo"}), ("banco_simulado", {"banco": "simulado"}),
])
def test_sem_a_pagina_nao_ha_link(demo, tmp_path, caso, kw):  # noqa: F811
    cli, *_ = _montar(demo, tmp_path, **kw)
    r = _pagina(cli, "chefe")
    assert r.status_code == 200 and TITULO in r.text                 # a página Execuções existe e foi renderizada
    assert 'href="/execucoes-pagas/nova"' not in r.text
    assert cli.get("/execucoes-pagas/nova").status_code == 404


def test_sem_autenticacao_nao_ha_link(demo, tmp_path):  # noqa: F811
    cli, *_ = _montar(demo, tmp_path, autenticacao=False)
    r = cli.get("/execucoes")
    assert r.status_code == 200 and TITULO in r.text
    assert 'href="/execucoes-pagas/nova"' not in r.text
    assert cli.get("/execucoes-pagas/nova").status_code == 404


def test_visitante_sem_sessao_nao_ve_o_link(demo, tmp_path):  # noqa: F811
    """Sem sessão, /execucoes manda para a entrada ou mostra a página pública; em nenhum caso com o link."""
    cli, *_ = _montar(demo, tmp_path)
    r = _pagina(cli, None)
    assert 'href="/execucoes-pagas/nova"' not in r.text


# ---------------------------------------------------------------- âncora

def test_rotas_e_link_seguem_a_regra(demo, tmp_path, monkeypatch):  # noqa: F811
    """Trocada a regra por uma que nega, as quatro rotas respondem 404 e o link some, mesmo com tudo configurado."""
    cli, *_ = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    assert LINK in cli.get("/execucoes").text and cli.get("/execucoes-pagas/nova").status_code == 200
    monkeypatch.setattr(Contexto, "tem_execucao_paga", lambda self: False)
    assert 'href="/execucoes-pagas/nova"' not in cli.get("/execucoes").text
    csrf = re.search(r'name="csrf" value="([^"]+)"', cli.get("/execucoes").text)
    dados = {"csrf": csrf.group(1) if csrf else ""}
    for metodo, rota in (("GET", "/execucoes-pagas/nova"), ("POST", "/execucoes-pagas/nova"),
                         ("POST", "/execucoes-pagas/confirmar"), ("GET", "/execucoes-pagas/pedidos/1")):
        r = cli.request(metodo, rota, data=dados if metodo == "POST" else None, follow_redirects=False)
        assert r.status_code == 404, (metodo, rota)
        assert "O endereço não existe neste painel." in r.text
