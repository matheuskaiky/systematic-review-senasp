"""A página Nova execução do `vies` lê o cadastro de termos vigente a cada pedido (D207): termos e conjuntos ativos
do cadastro aparecem nos cartões, na prévia e na legenda, e o contrato da prévia valida contra eles; termos e conjuntos
arquivados somem. Com o cadastro vazio (ainda não carregado), vale a configuração, como antes. A conversão do cadastro em
opções é uma regra só do domínio (`cadastro_termos.opcoes_do_cadastro`)."""
import re
from types import SimpleNamespace

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import cadastro_termos as CT
from dominio import parametros_coleta as PC
from dominio.modelos import Termo
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-05T03:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "consulta um", "pt", "conjunto_A"), Termo("LA2", "consulta dois", "pt", "conjunto_A")),
            "B": (Termo("LB1", "consulta tres", "pt", "conjunto_B"),)}


@pytest.fixture
def p(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=lambda a, **kw: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                                       custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: "ABCD2345")
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, copia=copia)


def _repo(copia):
    return RepositorioSQLite(copia)


def _carregar(copia):
    r = _repo(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
    finally:
        r.fechar()


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _termos_do_cartao(t):
    return re.findall(r'<input type="checkbox" name="termos" value="([^"]+)"', t)


def _conjuntos_do_cartao(t):
    return re.findall(r'<input type="checkbox" name="conjunto" value="([^"]+)"', t)


# ---------------------------------------------------------------- a regra do domínio
def test_opcoes_do_cadastro():
    termos = [CT.TermoCadastro("LA1", "um", "pt", "conjunto_A", "A"), CT.TermoCadastro("LA2", "dois", "pt", "conjunto_A", "A", arquivado=True),
              CT.TermoCadastro("LB1", "tres", "pt", "conjunto_B", "B"), CT.TermoCadastro("LC1", "quatro", "pt", "conjunto_C", "C")]
    conjuntos = [CT.ConjuntoCadastro("A", "d"), CT.ConjuntoCadastro("B", "d"), CT.ConjuntoCadastro("C", "d", arquivado=True)]
    o = CT.opcoes_do_cadastro(termos, conjuntos)
    assert o == {"termos": {"LA1": "um", "LB1": "tres"},                     # só termos ativos de conjuntos ativos
                 "conjunto_da_consulta": {"LA1": "A", "LB1": "B"},
                 "conjuntos": ("A", "B")}


def test_opcoes_do_cadastro_vazio_e_none():
    assert CT.opcoes_do_cadastro([], []) is None
    assert CT.opcoes_do_cadastro([], [CT.ConjuntoCadastro("A", "d")]) is None


def test_opcoes_seguem_a_ordem_da_leitura():
    termos = [CT.TermoCadastro("LB1", "b", "pt", "g", "B"), CT.TermoCadastro("LA2", "a2", "pt", "g", "A"),
              CT.TermoCadastro("LA1", "a1", "pt", "g", "A")]
    o = CT.opcoes_do_cadastro(termos, [CT.ConjuntoCadastro("B", "d"), CT.ConjuntoCadastro("A", "d")])
    assert list(o["termos"]) == ["LB1", "LA2", "LA1"] and list(o["conjunto_da_consulta"]) == ["LB1", "LA2", "LA1"]
    assert o["conjuntos"] == ("B", "A")


def test_tudo_arquivado_nao_volta_para_a_configuracao():
    o = CT.opcoes_do_cadastro([CT.TermoCadastro("LA1", "a", "pt", "g", "A", arquivado=True)], [CT.ConjuntoCadastro("A", "d")])
    assert o == {"termos": {}, "conjunto_da_consulta": {}, "conjuntos": ("A",)}


# ---------------------------------------------------------------- a página
def _academica_e_literatura(cli):
    """A aba Busca com a busca acadêmica escolhida e, depois, com a busca de literatura, juntas num texto só."""
    return cli.get("/nova-execucao").text + cli.get("/nova-execucao?aba=busca&tipo=buscar-literatura").text


def test_cadastro_vazio_vale_a_configuracao(p):
    t = _academica_e_literatura(p.cli)
    assert _termos_do_cartao(t) == ["LA1", "LA2", "LB1"] and _conjuntos_do_cartao(t) == ["A", "B"]


def test_termo_novo_do_cadastro_aparece_e_e_aceito_na_previa(p):
    _carregar(p.copia)
    r = _repo(p.copia)
    try:
        novo = r.criar_termo("A", "consulta nova do cadastro", "ana", AGORA)
    finally:
        r.fechar()
    t = p.cli.get("/nova-execucao").text
    assert novo in _termos_do_cartao(t) and "consulta nova do cadastro" in t
    resp = p.cli.post("/nova-execucao", data={"csrf": _csrf(p.cli), "comando": "academico", "termos": novo},
                      follow_redirects=False)
    assert resp.status_code == 200, resp.text[:300]
    assert f"--termos {novo}" in resp.text and f'<dt class="ep-termo">{novo}</dt><dd>consulta nova do cadastro</dd>' in resp.text


def test_termo_arquivado_some_e_e_recusado(p):
    _carregar(p.copia)
    r = _repo(p.copia)
    try:
        r.arquivar_termo("LA2", "ana", AGORA)
    finally:
        r.fechar()
    t = p.cli.get("/nova-execucao").text
    assert "LA2" not in _termos_do_cartao(t)
    resp = p.cli.post("/nova-execucao", data={"csrf": _csrf(p.cli), "comando": "academico", "termos": "LA2"},
                      follow_redirects=False)
    assert resp.status_code == 400


def test_conjunto_arquivado_some(p):
    _carregar(p.copia)
    import sqlite3
    c = sqlite3.connect(p.copia)
    c.execute("UPDATE conjuntos_termos SET arquivado = 1 WHERE nome = 'B'")
    c.commit()
    c.close()
    t = _academica_e_literatura(p.cli)
    assert _conjuntos_do_cartao(t) == ["A"] and "LB1" not in _termos_do_cartao(t)
    resp = p.cli.post("/nova-execucao", data={"csrf": _csrf(p.cli), "comando": "academico", "termos": "LB1"},
                      follow_redirects=False)
    assert resp.status_code == 400


def test_a_pagina_le_o_cadastro_a_cada_pedido(p, monkeypatch):
    _carregar(p.copia)
    vistos = []
    real = CT.opcoes_do_cadastro
    monkeypatch.setattr(CT, "opcoes_do_cadastro", lambda t, c: vistos.append(1) or real(t, c))
    assert "LA3" not in _termos_do_cartao(p.cli.get("/nova-execucao").text)
    r = _repo(p.copia)
    try:
        r.criar_termo("A", "criado entre dois pedidos", "ana", AGORA)
    finally:
        r.fechar()
    assert "LA3" in _termos_do_cartao(p.cli.get("/nova-execucao").text)      # nada guardado entre pedidos
    assert vistos == [1, 1]


def test_o_contrato_recebe_as_opcoes_do_cadastro(p, monkeypatch):
    _carregar(p.copia)
    r = _repo(p.copia)
    try:
        r.arquivar_termo("LA2", "ana", AGORA)
    finally:
        r.fechar()
    vistos = []
    real = PC.comando_equivalente
    monkeypatch.setattr(PC, "comando_equivalente", lambda cmd, v, o: vistos.append(o) or real(cmd, v, o))
    p.cli.post("/nova-execucao", data={"csrf": _csrf(p.cli), "comando": "academico"}, follow_redirects=False)
    assert vistos and vistos[0].termos_por_banco == {"vies": ("LA1", "LB1")} and vistos[0].conjuntos == ("A", "B")
    from test_pagina_execucao_paga_nova import OPCOES
    assert (vistos[0].bancos, vistos[0].max_paginas, vistos[0].idiomas) == (OPCOES.bancos, OPCOES.max_paginas, OPCOES.idiomas)


# ---------------------------------------------------------------- vigente_do_cadastro (usada pelas buscas e pela estimativa)
def test_vigente_do_cadastro():
    termos = [CT.TermoCadastro("LB1", "b", "pt", "conjunto_B", "B"),
              CT.TermoCadastro("LA2", "a2", "en", "conjunto_A", "A", pai="LA1", variante="A"),
              CT.TermoCadastro("LA1", "a1", "pt", "conjunto_A", "A"),
              CT.TermoCadastro("LA3", "a3", "pt", "conjunto_A", "A", arquivado=True),
              CT.TermoCadastro("LC1", "c1", "pt", "conjunto_C", "C")]
    conjuntos = [CT.ConjuntoCadastro("B", "d"), CT.ConjuntoCadastro("A", "d"), CT.ConjuntoCadastro("C", "d", arquivado=True),
                 CT.ConjuntoCadastro("D", "d")]
    lista, por_conjunto, versao = CT.vigente_do_cadastro(termos, conjuntos)
    assert lista == [Termo("LB1", "b", "pt", "conjunto_B", ""), Termo("LA2", "a2", "en", "conjunto_A", "LA1"),
                     Termo("LA1", "a1", "pt", "conjunto_A", "")]
    assert list(por_conjunto) == ["B", "A"]                       # ordem dos conjuntos; D sem termo ativo fica fora
    assert por_conjunto["A"] == (Termo("LA2", "a2", "en", "conjunto_A", "LA1"), Termo("LA1", "a1", "pt", "conjunto_A", ""))
    assert versao == CT.versao_cadastro(termos, conjuntos)        # a versão vale para as linhas inteiras, arquivados incluídos


def test_vigente_do_cadastro_vazio():
    lista, por_conjunto, versao = CT.vigente_do_cadastro([], [])
    assert (lista, por_conjunto) == ([], {}) and versao == CT.versao_cadastro([], [])


def test_vigente_le_a_versao_do_dominio(monkeypatch):
    monkeypatch.setattr(CT, "versao_cadastro", lambda t, c: "v-falsa")
    assert CT.vigente_do_cadastro([], [])[2] == "v-falsa"
