"""Orcamento de selos nas listas: em cada linha de /estados/{uf}, /achados e /literatura/artigos so o estado e selo (pilula com
fundo); os demais atributos viram texto de apoio (classe `apoio`, sem fundo, colorido so quando a cor diz o estado). O valor padrao
"fornecedor nao informado" nao aparece por linha: o grupo em que nenhum achado tem fornecedor o diz uma vez. O rotulo da triagem e so
a decisao ("Pendente"); a etapa ("titulo e resumo") vai ao lado, como apoio."""
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import jinja2
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_painel_acessibilidade import _hex, _temas, contraste  # noqa: E402
from painel import rotulos, rotulos_escopo  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"
SELO = re.compile(r'class="selo[ "]')

AMB = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)))
AMB.globals.update(rotulos=rotulos, rotulos_escopo=rotulos_escopo, dica_entidade=lambda e: "")


def render(chamada):
    return re.sub(r"\s+", " ", AMB.from_string('{% import "_selos.html" as s %}' + chamada).render()).strip()


EXPL = rotulos.EXPLICACAO_SNIPPET

# ---------------- macros: forma de apoio (apoio=true) ----------------
APOIO = [
    ('{{ s.confianca("baixa", apoio=true) }}', '<span class="apoio">Confiança baixa</span>'),
    ('{{ s.confianca("alta", apoio=true) }}', '<span class="apoio">Confiança alta</span>'),
    ('{{ s.evidencia(true, apoio=true) }}', '<span class="apoio ok">Evidência confere</span>'),
    ('{{ s.evidencia(false, apoio=true) }}', '<span class="apoio atencao">Evidência não localizada</span>'),
    ('{{ s.fonte(true, true, apoio=true) }}', '<span class="apoio ok">Oficial</span>'),
    ('{{ s.fonte(false, true, apoio=true) }}', '<span class="apoio">Não oficial</span>'),
    ('{{ s.fonte(true, apoio=true) }}', '<span class="apoio ok">Fonte oficial (.gov.br)</span>'),
    ('{{ s.fonte(false, apoio=true) }}', '<span class="apoio">Fonte não oficial</span>'),
    ('{{ s.origem("snippet", apoio=true) }}', f'<span class="apoio atencao origem-snippet" title="{EXPL}">Somente snippet</span>'),
    ('{{ s.origem("pagina", apoio=true) }}',
     '<span class="apoio origem-pagina" title="O modelo leu o texto extraído da página inteira.">Texto completo</span>'),
    ('{{ s.origem("pagina", sempre=false, apoio=true) }}', ''),
    ('{{ s.origem(none, apoio=true) }}', ''),
    ('{{ s.verificacao({"verificado": 0}, apoio=true) }}', '<span class="apoio">Não verificado</span>'),
    ('{{ s.verificacao({"verificado": 1, "status_final": "em_uso"}, apoio=true) }}', '<span class="apoio ok">Verificado: Em uso</span>'),
    ('{{ s.verificacao({"verificado": 1, "status_final": "descartado"}, apoio=true) }}', '<span class="apoio perigo">Descartado</span>'),
    ('{{ s.relevancia({"nivel": "alta", "brasil": true}, apoio=true) }}', '<span class="apoio ok">Alta · Brasil + tema</span>'),
    ('{{ s.relevancia({"nivel": "media", "brasil": true}, apoio=true) }}', '<span class="apoio atencao">Média · só Brasil</span>'),
    ('{{ s.relevancia({"nivel": "media", "brasil": false}, apoio=true) }}', '<span class="apoio atencao">Média · só tema</span>'),
    ('{{ s.relevancia({"nivel": "baixa", "brasil": false}, apoio=true) }}', '<span class="apoio">Baixa</span>'),
    ('{{ s.llm("elegivel", none, 1, false, apoio=true) }}', '<span class="apoio ok llm">Elegível</span>'),
    ('{{ s.llm("quarentena", "outro", 0, false, apoio=true) }}', '<span class="apoio atencao llm">Quarentena · outro · conferência falhou</span>'),
    ('{{ s.llm("excluido", "fora_escopo", 1, false, apoio=true) }}', '<span class="apoio perigo llm">Excluído pelo modelo · fora_escopo</span>'),
    ('{{ s.llm("xyz", none, 1, false, apoio=true) }}', '<span class="apoio llm">xyz</span>'),
    ('{{ s.solucao("Gama App", apoio=true) }}',
     '<span class="apoio solucao-nomeada" title="Gama App"><span class="so-leitor">Solução nomeada: </span><span class="solucao-nome">Gama App</span></span>'),
    ('{{ s.solucao("   ", apoio=true) }}', ''),
    ('{{ s.solucao(none, apoio=true) }}', ''),
    ('{{ s.triagem("incluir", "texto completo", apoio=true) }}', '<span class="apoio ok">Incluído</span> <span class="apoio">texto completo</span>'),
    ('{{ s.triagem("excluir", "texto completo", apoio=true) }}', '<span class="apoio perigo">Excluído</span> <span class="apoio">texto completo</span>'),
    ('{{ s.triagem("pendente", "texto completo", apoio=true) }}', '<span class="apoio">Pendente</span> <span class="apoio">texto completo</span>'),
]

# ---------------- macros: forma de selo (padrao), sem mudanca salvo a triagem ----------------
SELO_PADRAO = [
    ('{{ s.confianca("baixa") }}', '<span class="selo cf-baixa">Confiança baixa</span>'),
    ('{{ s.evidencia(false) }}', '<span class="selo alerta">Evidência não localizada</span>'),
    ('{{ s.fonte(true, true) }}', '<span class="selo ok">Oficial</span>'),
    ('{{ s.origem("snippet") }}', f'<span class="selo alerta origem-snippet" title="{EXPL}">Somente snippet</span>'),
    ('{{ s.verificacao({"verificado": 0}) }}', '<span class="selo neutro">Não verificado</span>'),
    ('{{ s.relevancia({"nivel": "alta", "brasil": true}) }}', '<span class="selo rel-alta">Alta · Brasil + tema</span>'),
    ('{{ s.llm("elegivel", none, 1, false) }}', '<span class="selo llm ok">Elegível</span>'),
    ('{{ s.solucao("Gama App") }}',
     '<span class="selo solucao-nomeada" title="Gama App"><span class="so-leitor">Solução nomeada: </span><span class="solucao-nome">Gama App</span></span>'),
    ('{{ s.triagem("incluir") }}', '<span class="selo ok">Incluído</span> <span class="apoio">título e resumo</span>'),
    ('{{ s.triagem("excluir") }}', '<span class="selo st-descartado">Excluído</span> <span class="apoio">título e resumo</span>'),
    ('{{ s.triagem("pendente") }}', '<span class="selo neutro">Pendente</span> <span class="apoio">título e resumo</span>'),
    ('{{ s.triagem(none) }}', '<span class="selo neutro">Pendente</span> <span class="apoio">título e resumo</span>'),
    ('{{ s.triagem("incluir", "texto completo") }}', '<span class="selo ok">Incluído</span> <span class="apoio">texto completo</span>'),
]


@pytest.mark.parametrize("chamada, esperado", APOIO)
def test_macro_na_forma_de_apoio(chamada, esperado):
    assert render(chamada) == esperado


@pytest.mark.parametrize("chamada, esperado", SELO_PADRAO)
def test_macro_na_forma_de_selo(chamada, esperado):
    assert render(chamada) == esperado


def test_nenhum_rotulo_de_triagem_com_parenteses():
    selos = (TEMPLATES / "_selos.html").read_text(encoding="utf-8")
    assert "({{ etapa }})" not in selos


# ---------------- CSS ----------------
REGRAS_APOIO = {
    ".apoio": ["color: var(--texto-mutado)", "font-size: var(--fs-sm)", "font-weight: 400", "white-space: nowrap"],
    ".apoio.ok": ["color: var(--ok)"],
    ".apoio.atencao": ["color: var(--alerta)"],
    ".apoio.perigo": ["color: var(--perigo)"],
    ".apoio.solucao-nomeada": ["color: var(--texto)", "font-weight: 600", "white-space: normal"],
    ".grupo-padrao": ["color: var(--texto-mutado)", "font-size: var(--fs-sm)", "margin: 0 0 var(--esp-2)"],
}


@pytest.mark.parametrize("seletor", list(REGRAS_APOIO))
def test_regra_do_texto_de_apoio(seletor):
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    m = re.search(r"(?:^|\n|\})\s*" + re.escape(seletor) + r" \{([^}]*)\}", css)
    assert m, seletor
    for decl in REGRAS_APOIO[seletor]:
        assert decl in m.group(1), (seletor, decl)
    assert "background" not in m.group(1) and "border" not in m.group(1)


@pytest.mark.parametrize("indice", [0, 1])
@pytest.mark.parametrize("token", ["--texto-mutado", "--ok", "--alerta", "--perigo", "--texto"])
def test_contraste_do_texto_de_apoio(indice, token):
    tema = _temas()[indice]
    for fundo in ("--superficie", "--fundo"):
        assert contraste(_hex(f"var({token})", tema["tokens"]), _hex(f"var({fundo})", tema["tokens"])) >= 4.5, (token, fundo)


# ---------------- paginas ----------------
@pytest.fixture(scope="module")
def cenario(demo, tmp_path_factory):  # noqa: F811
    """Demonstracao com dois grupos de SP preparados: em `leitura_placas` nenhum achado tem fornecedor (nulo, vazio ou so espacos);
    em `analise_preditiva` so o primeiro achado tem fornecedor."""
    banco0, raw0 = demo
    pasta = tmp_path_factory.mktemp("orcamento")
    banco, raw = pasta / "demo.db", pasta / "raw"
    shutil.copy(banco0, banco)
    shutil.copytree(raw0, raw)
    c = sqlite3.connect(banco)
    ids = [r[0] for r in c.execute("SELECT achado_id FROM achados WHERE uf='SP' AND tecnologia='leitura_placas' ORDER BY achado_id")]
    vazios = [None, "", "   "]
    for i, aid in enumerate(ids):
        c.execute("UPDATE achados SET fornecedor=? WHERE achado_id=?", (vazios[i % 3], aid))
    ids2 = [r[0] for r in c.execute("SELECT achado_id FROM achados WHERE uf='SP' AND tecnologia='analise_preditiva' ORDER BY achado_id")]
    c.execute("UPDATE achados SET fornecedor=NULL WHERE achado_id IN (%s)" % ",".join("?" * len(ids2)), ids2)
    c.execute("UPDATE achados SET fornecedor='Fornecedor Único Ltda' WHERE achado_id=?", (ids2[0],))
    c.commit()
    c.close()
    app, _ = _app(banco, raw, pasta)
    return TestClient(app)


def _secao(html, titulo):
    """O grupo de uma tecnologia no detalhe de estado: do titulo (com a contagem) ao fim do details."""
    m = re.search(rf"<h2>{re.escape(titulo)} · \d+ achados?</h2>", html)
    assert m, titulo
    return html[m.start():html.index("</details>", m.start())]


def _linhas_achados(html):
    corpo = html.split("<tbody>")[1].split("</tbody>")[0]
    return re.findall(r"<tr>.*?</tr>", corpo, re.S)


def test_estado_um_selo_por_achado(cenario):
    h = cenario.get("/estados/SP").text
    itens = re.findall(r"<li>.*?</li>", h.split('<ul class="lista-achados">', 1)[1], re.S)
    assert len(itens) >= 40
    assert [len(SELO.findall(li)) for li in itens] == [1] * len(itens)
    assert all('class="selo st-' in li for li in itens)


def test_estado_grupo_sem_fornecedor_diz_uma_vez(cenario):
    h = cenario.get("/estados/SP").text
    sem = _secao(h, rotulos.rotulo(rotulos.TECNOLOGIAS, "leitura_placas"))
    assert sem.count('<p class="grupo-padrao">Fornecedor não informado</p>') == 1
    assert sem.index('<p class="grupo-padrao">') < sem.index('<ul class="lista-achados">')
    misto = _secao(h, rotulos.rotulo(rotulos.TECNOLOGIAS, "analise_preditiva"))
    assert "grupo-padrao" not in misto and misto.count("Fornecedor Único Ltda") == 1
    assert "fornecedor não informado" not in h.lower().replace('<p class="grupo-padrao">fornecedor não informado</p>', "")


def test_estado_linha_sem_cidade_nem_fornecedor_nao_tem_span_vazio(cenario):
    h = cenario.get("/estados/SP").text
    assert '<span class="fornecedor"></span>' not in h and '<span class="fornecedor"> · ' not in h and ' · </span>' not in h


@pytest.mark.parametrize("consulta", ["", "?p=2", "?origem=snippet", "?solucao=nomeada", "?uf=SP&tecnologia=leitura_placas"])
def test_achados_um_selo_por_linha(cenario, consulta):
    linhas = _linhas_achados(cenario.get("/achados" + consulta).text)
    assert linhas
    assert [len(SELO.findall(tr)) for tr in linhas] == [1] * len(linhas)
    assert all('class="selo st-' in tr for tr in linhas)


def test_achados_pagina_sem_fornecedor_diz_uma_vez(cenario):
    h = cenario.get("/achados?uf=SP&tecnologia=leitura_placas").text
    assert h.count('<p class="grupo-padrao">Fornecedor não informado</p>') == 1
    assert h.index('<p class="grupo-padrao">') < h.index('<div class="tabela-rolavel">')
    assert "fornecedor não informado" not in h.lower().replace('<p class="grupo-padrao">fornecedor não informado</p>', "")
    misto = cenario.get("/achados?uf=SP&tecnologia=analise_preditiva").text
    assert "grupo-padrao" not in misto and misto.count("Fornecedor Único Ltda") == 1


def test_achados_legenda_no_mesmo_formato_das_linhas(cenario):
    h = cenario.get("/achados").text
    assert ('<p class="legenda-origem"><span class="apoio origem-pagina">Texto completo</span> o modelo leu a página extraída.\n'
            f'  <span class="apoio atencao origem-snippet">Somente snippet</span> {EXPL}\n'
            '  <span class="apoio solucao-nomeada">Solução nomeada</span> o modelo citou o nome próprio do sistema.</p>') in h


@pytest.mark.parametrize("consulta", ["", "?decisao=incluir", "?decisao=excluir", "?llm=todos", "?ordem=relevancia"])
def test_artigos_um_selo_por_linha(cenario, consulta):
    h = cenario.get("/literatura/artigos" + consulta).text
    linhas = re.findall(r"<tr><td><a class=\"titulo-linha\" href=\"/literatura/artigos/\d+\" title=\"[^\"]*\">.*?</tr>", h, re.S)
    assert linhas
    assert [len(SELO.findall(tr)) for tr in linhas] == [1] * len(linhas)


def test_artigos_triagem_em_duas_etapas_sem_segundo_selo(cenario):
    h = cenario.get("/literatura/artigos?decisao=incluir").text
    assert '<th>Triagem (título e resumo)</th>' in h and re.search(r'<span class="selo ok">Incluído</span>\s*<br>', h)   # a etapa vai no cabeçalho
    assert re.search(r'<br><span class="apoio (ok|perigo)">(Incluído|Excluído)</span> <span class="apoio">texto completo</span>', h)
    assert "(título e resumo)</span>" not in h and "(texto completo)" not in h       # nenhum selo com a etapa entre parênteses
