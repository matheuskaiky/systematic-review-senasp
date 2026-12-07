"""Item de menu "Nova execução" e as duas abas da página (pedido do pesquisador, 05/12/2026): o item fica no grupo
Literatura, logo depois de Termos, só quando as páginas de execução paga existem e a pessoa pode abri-las; a página tem as
abas "Busca de artigos" (buscas acadêmica, de literatura e, quando houver, estadual) e "Triagem" (triagem de escopo)."""
import re

import pytest

from dominio import parametros_coleta as PC
from painel import navegacao as N
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

NAV = '<nav class="abas vistas" aria-label="Tipo de execução">'
H2_BUSCAS = ("<h2>Busca acadêmica (Google Scholar)</h2>", "<h2>Busca de literatura na web</h2>")
H2_TRIAGEM = "<h2>Triagem de escopo</h2>"
TRIAGEM = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)


def _literatura(gs):
    return next(g for g in gs if g["id"] == "literatura")["itens"]


# ---------------------------------------------------------------- menu
def test_item_depois_de_termos_quando_ha_execucao_paga():
    itens = _literatura(N.grupos("/", banco="vies", execucao_paga=True))
    hrefs = [i["href"] for i in itens]
    assert hrefs[hrefs.index("/termos") + 1] == "/nova-execucao"
    assert [i["texto"] for i in itens if i["href"] == "/nova-execucao"] == ["Nova execução"]


def test_sem_execucao_paga_nao_ha_item():
    for gs in (N.grupos("/", banco="vies"), N.grupos("/", banco="vies", execucao_paga=False), N.grupos("/", banco="real")):
        assert "/nova-execucao" not in [i["href"] for g in gs for i in g["itens"]]


def test_sem_permissao_nao_ha_item():
    gs = N.grupos("/", banco="vies", execucao_paga=True, pode=lambda m, c: c != "/nova-execucao")
    assert "/nova-execucao" not in [i["href"] for g in gs for i in g["itens"]]


def test_item_atual_na_propria_pagina():
    gs = N.grupos("/nova-execucao", banco="vies", execucao_paga=True)
    assert [i["href"] for g in gs for i in g["itens"] if i["atual"]] == ["/nova-execucao"]
    assert [g["id"] for g in gs if g["aberto"] and g["id"] != "inicio"] == ["literatura"]


def test_enderecos_fixos_nao_mudam():
    assert "/nova-execucao" not in N.enderecos()                       # item condicional, fora da lista fixa


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return cli


def test_menu_da_pagina_mostra_o_item(p):
    t = p.get("/termos").text
    assert re.search(r'<a[^>]*href="/nova-execucao"[^>]*>[^<]*Nova execução', t)


def test_menu_sem_execucao_paga_no_banco_real(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    assert 'href="/nova-execucao"' not in cli.get("/execucoes").text


# ---------------------------------------------------------------- nome e abas
def test_nome_da_pagina(p):
    t = p.get("/nova-execucao").text
    assert "<title>Nova execução" in t and "<h1>Nova execução</h1>" in t and "Nova execução paga" not in t


def test_link_na_pagina_execucoes(p):
    t = p.get("/execucoes").text
    assert '<a href="/nova-execucao">Nova execução</a>' in t and "Nova execução paga" not in t


def _abas(t):
    assert NAV in t
    bloco = t.split(NAV)[1].split("</nav>")[0]
    return re.findall(r'<a href="([^"]+)"( aria-current="true")?>([^<]+)</a>', bloco)


def _com_literatura(get, caminho):
    """A página pedida (a busca acadêmica escolhida) seguida da mesma página com a busca de literatura escolhida."""
    return get(caminho).text + get(caminho + ("&" if "?" in caminho else "?") + "tipo=buscar-literatura").text


def test_aba_busca_por_padrao(p):
    t = _com_literatura(p.get, "/nova-execucao")
    assert _abas(t) == [("/nova-execucao?aba=busca", ' aria-current="true"', "Busca de artigos"),
                        ("/nova-execucao?aba=triagem", "", "Triagem")]
    assert all(h in t for h in H2_BUSCAS) and H2_TRIAGEM not in t


def test_aba_triagem(p):
    t = p.get("/nova-execucao?aba=triagem").text
    assert _abas(t) == [("/nova-execucao?aba=busca", "", "Busca de artigos"),
                        ("/nova-execucao?aba=triagem", ' aria-current="true"', "Triagem")]
    assert H2_TRIAGEM in t and not any(h in t for h in H2_BUSCAS)


@pytest.mark.parametrize("q", ["?aba=outra", "?aba=", "?aba=TRIAGEM", "?aba=triagem&aba=busca", "?aba=triagem&aba=triagem", "?aba=busca"])
def test_aba_invalida_vale_busca(p, q):
    t = _com_literatura(p.get, "/nova-execucao" + q)
    assert all(h in t for h in H2_BUSCAS) and H2_TRIAGEM not in t
    assert _abas(t)[0][1] == ' aria-current="true"'


def test_abas_antes_dos_cartoes(p):
    t = p.get("/nova-execucao").text
    assert NAV in t and "<h1>Nova execução</h1>" in t
    assert t.index("<h1>Nova execução</h1>") < t.index(NAV) < t.index(H2_BUSCAS[0])
    assert t.index('<div class="kpis ep-tetos">') < t.index(NAV)                      # tetos (e aviso) antes da barra
    depois = t.split(NAV)[1].split("</nav>", 1)[1]
    assert depois.lstrip().startswith('<section class="ep-situacao"')                  # a barra de situação, depois os de busca


def test_sem_triagem_nao_ha_abas(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=None)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    t = _com_literatura(cli.get, "/nova-execucao?aba=triagem")
    assert NAV not in t and all(h in t for h in H2_BUSCAS) and H2_TRIAGEM not in t


def test_estadual_na_aba_busca_e_fora_da_triagem(demo, tmp_path):  # noqa: F811
    from test_formulario_estadual_painel import ESTADUAL
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM, estadual=ESTADUAL)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    assert "<h2>Busca estadual na web</h2>" in cli.get("/nova-execucao?aba=busca&tipo=busca-web").text
    t = cli.get("/nova-execucao?aba=triagem").text
    assert re.findall(r"<h2>([^<]+)</h2>", t.split(NAV)[1]) == ["Triagem de escopo"]                  # só a triagem
    assert '<section class="ep-situacao" aria-label="Execuções de triagem">' in t.split(NAV)[1]


def test_vies_sem_execucao_paga_nao_mostra_o_item(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, config=None)
    _entrar(cli, "chefe")
    assert 'href="/nova-execucao"' not in cli.get("/termos").text


def test_prefixo_parecido_nao_marca_o_item():
    gs = N.grupos("/nova-execucaoX", banco="vies", execucao_paga=True)
    assert "/nova-execucao" not in [i["href"] for g in gs for i in g["itens"] if i["atual"]]


def test_sem_concessao_o_aviso_vem_antes_da_barra(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM)
    _entrar(cli, "maria")                                                            # sem concessão: há o aviso
    t = cli.get("/nova-execucao").text
    assert '<p class="aviso" id="execucao-bloqueada">' in t and NAV in t
    assert t.index('<p class="aviso" id="execucao-bloqueada">') < t.index('<div class="kpis ep-tetos">') < t.index(NAV)


def test_a_bandeira_decide_o_item_em_qualquer_banco():
    gs = N.grupos("/", banco="real", execucao_paga=True)                           # só o vies chega aqui com True (tem_execucao_paga)
    assert "/nova-execucao" in [i["href"] for g in gs for i in g["itens"]]


def test_caminho_filho_marca_o_item():
    gs = N.grupos("/nova-execucao/qualquer", banco="vies", execucao_paga=True)
    assert [i["href"] for g in gs for i in g["itens"] if i["atual"]] == ["/nova-execucao"]


def test_item_tem_icone_no_css():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert '.menu-lista a[href=\'/nova-execucao\'] { --mi: "\\e167"; --mi-f: "\\e168"; --mt-fundo: var(--menu-rosa-fundo);' in css
