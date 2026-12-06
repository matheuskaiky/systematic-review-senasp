"""A página Nova execução mora em /nova-execucao: o endereço antigo /execucoes-pagas/nova e /nova-execucao/ (com barra)
redirecionam para ela com 308, guardando o método, o corpo e a consulta; confirmação, pedidos e custos continuam onde estavam."""
import re
from pathlib import Path

import pytest

from dominio import autenticacao as A
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_formulario_triagem_painel import TRIAGEM

RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def cli(demo, tmp_path):  # noqa: F811
    from test_previa_execucao_paga import _estimativa
    c, contas, ids, _ = _montar(demo, tmp_path, triagem=TRIAGEM, estimar=lambda argumentos: _estimativa(chamadas=1, custo=0.5))
    _conceder(contas, ids["maria"])
    _entrar(c, "maria")
    return c


def test_a_pagina_responde_no_endereco_novo(cli):
    r = cli.get("/nova-execucao?aba=triagem")
    assert r.status_code == 200
    assert '<form method="post" action="/nova-execucao">' in r.text
    assert 'href="/nova-execucao?aba=busca"' in r.text and 'href="/nova-execucao?aba=triagem"' in r.text
    assert "/execucoes-pagas/nova" not in r.text


@pytest.mark.parametrize("metodo, origem, destino", [
    ("GET", "/execucoes-pagas/nova", "/nova-execucao"),
    ("GET", "/execucoes-pagas/nova?aba=triagem", "/nova-execucao?aba=triagem"),
    ("GET", "/nova-execucao/", "/nova-execucao"),
    ("GET", "/nova-execucao/?aba=busca", "/nova-execucao?aba=busca"),
    ("POST", "/execucoes-pagas/nova", "/nova-execucao"),
    ("POST", "/nova-execucao/", "/nova-execucao"),
])
def test_enderecos_antigos_redirecionam_com_308(cli, metodo, origem, destino):
    r = cli.request(metodo, origem, data={"x": "1"} if metodo == "POST" else None, follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == destino


def test_o_post_pelo_endereco_antigo_chega_a_previa(cli):
    from test_previa_execucao_paga import _csrf
    r = cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(cli), "comando": "triar-escopo", "fonte": "artigos", "amostra": "5"},
                 follow_redirects=True)
    assert r.status_code == 200 and "Prévia da execução paga" in r.text


def test_quem_nao_entrou_vai_ao_login_com_o_endereco_novo(demo, tmp_path):  # noqa: F811
    c, _, _, _ = _montar(demo, tmp_path)
    r = c.get("/nova-execucao", follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"] == "/entrar?proximo=%2Fnova-execucao"


@pytest.mark.parametrize("metodo, caminho", [
    ("GET", "/nova-execucao"), ("POST", "/nova-execucao"), ("GET", "/nova-execucao/"), ("POST", "/nova-execucao/"),
    ("GET", "/execucoes-pagas/nova"), ("POST", "/execucoes-pagas/nova"),
])
def test_regras_de_acesso_das_rotas(metodo, caminho):
    assert (metodo, caminho, A.LOGADO) in A.REGRAS_ROTAS


def test_menu_e_icone_no_endereco_novo(cli):
    h = cli.get("/").text
    assert '<a href="/nova-execucao"' in h and 'href="/execucoes-pagas/nova"' not in h
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".menu-lista a[href='/nova-execucao'] {" in css and "/execucoes-pagas/nova" not in css


def test_nenhum_link_ao_endereco_antigo_nas_paginas():
    achados = []
    for arq in sorted((RAIZ / "painel" / "templates").glob("*.html")):
        if "/execucoes-pagas/nova" in arq.read_text(encoding="utf-8"):
            achados.append(arq.name)
    for arq in ("painel/navegacao.py", "design/tools/gerar_painel_css.py"):
        if "/execucoes-pagas/nova" in (RAIZ / arq).read_text(encoding="utf-8"):
            achados.append(arq)
    assert achados == []


def test_o_resto_da_execucao_paga_fica_onde_estava():
    regras = {(m, c) for m, c, _ in A.REGRAS_ROTAS}
    for rota in ("/execucoes-pagas/confirmar", "/execucoes-pagas/custos"):
        assert any(c == rota for _, c in regras), rota
