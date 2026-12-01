"""Titulo de artigo todo em caixa alta aparece em caixa de frase nas telas: so quando o titulo inteiro esta em caixa alta; siglas e
nomes proprios de uma lista fechada (tirada dos titulos reais da base) mantem a forma; titulo misto nunca muda; o original fica no
banco, nas exportacoes e no atributo title."""
import re
import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient
from markupsafe import Markup

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from painel import formatacao as fmt
from test_painel import _app, demo  # noqa: F401
from test_painel_triagem_escopo import semear
from test_painel_literatura import ctx  # noqa: F401
from test_matriz_painel import mat, vies, banco, painel  # noqa: F401
from test_apresentacao_publica import _nunca_abre_o_data_real  # noqa: F401

FORMAS = ("AI", "AI Act", "AGC", "AGI", "BTS", "CFTV", "ENDIF", "IA", "IDP", "IFMA", "INSS", "IoT", "LGPD", "LPR", "MJSP", "MRT",
          "OCR", "PL", "PMAM", "PMDF", "PMPR", "RJ", "RN", "SENASP", "SP", "TICs", "UAV", "UFPI", "UFU", "USV",
          "Açailândia", "Amazonas", "Barueri", "Brasil", "Ceará", "Distrito Federal", "Europa", "European", "Janus", "Manaus",
          "Muralha Digital", "Nigerian", "Niterói", "Pará", "Paraná", "Paredão", "Phoenix", "Polícia Civil", "Polícia Militar",
          "Polícias Militares", "Republic of Kazakhstan", "Rio de Janeiro", "Rio Grande do Norte", "Santa Catarina", "São Gonçalo",
          "Scott", "Shoshana Zuboff", "Smart Sampa", "Tracker", "União Europeia", "Universidade Federal de Uberlândia")


# ---------------- a funcao ----------------
@pytest.mark.parametrize("bruto, esperado", [
    (None, None), ("", ""),
    ("Reconhecimento Facial no BRASIL", "Reconhecimento Facial no BRASIL"),            # misto: nunca muda
    ("reconhecimento facial", "reconhecimento facial"),
    ("2338/2023", "2338/2023"),                                                          # sem letra com caixa
    ("بررسی و امکان", "بررسی و امکان"),
    ("TECNOLOGIAS DE RECONHECIMENTO FACIAL", "Tecnologias de reconhecimento facial"),
    ("RACISMO ALGORÍTMICO: UMA ANÁLISE À LUZ DA LGPD", "Racismo algorítmico: uma análise à luz da LGPD"),
    ("SEGURANÇA PÚBLICA NO ESTADO DO RIO GRANDE DO NORTE–RN", "Segurança pública no estado do Rio Grande do Norte–RN"),
    ("OPACIDADE DAS TICS E IOT NETWORKS", "Opacidade das TICs e IoT networks"),           # forma com caixa mista
    ("IA NA SEGURANÇA", "IA na segurança"), ("IOT E CIDADES", "IoT e cidades"),            # forma no inicio
    ("SEGURANÇA PÚBLICA BRASILEIRA", "Segurança pública brasileira"),                    # so palavra inteira
    ("SPARK", "Spark"), ("PARANAENSE", "Paranaense"),
    ("O AI ACT E A IA", "O AI Act e a IA"),                                              # a forma mais longa primeiro
    ("POLÍCIAS MILITARES E A POLÍCIA MILITAR", "Polícias Militares e a Polícia Militar"),
    ("P337 BUILDING A MODEL", "P337 building a model"),                                  # codigo com algarismo: como veio
    ("EDITAL MED_COI_004 DE 2025", "Edital MED_COI_004 de 2025"),
    ("II ENCONTRO NACIONAL-II ENDIF", "II encontro nacional-II ENDIF"),                  # romano
    ("ANEXO I-TERMO DE REFERÊNCIA", "Anexo I-termo de referência"),
    ("CAPÍTULO XIV", "Capítulo XIV"),
    ("DIREITO CIVIL", "Direito civil"), ("MIL CÂMERAS", "Mil câmeras"),                  # nao e romano
    ("… À PREVENÇÃO DE CRIMES", "… À prevenção de crimes"),                              # primeira letra depois de pontuacao
    ("''VIDEOANALISANDO\": UM APLICATIVO", "''Videoanalisando\": um aplicativo"),
    ("ÖNGÖRÜCÜ POLİSLİK", "ÖNGÖRÜCÜ POLİSLİK"),                                          # letra que muda de tamanho: como veio
    ("การ ศึกษา ระบบ BTS และ MRT", "การ ศึกษา ระบบ BTS และ MRT"),                         # primeira letra sem caixa
    ("ALGORÍTMICO", "Algorítmico"),                                          # acento combinado (NFD)
    ("  TÍTULO  COM   ESPAÇOS ", "  Título  com   espaços "),                            # espacos como vieram
    ("A", "A"), ("IA E IA", "IA e IA"), ("AI-DRIVEN", "AI-driven"),
    ("SISTEMA XPTO DA PM", "Sistema xpto da pm"),                                        # sigla fora da lista: falha segura
])
def test_titulo_artigo(bruto, esperado):
    assert fmt.titulo_artigo(bruto) == esperado


def test_lista_fechada_de_formas():
    assert fmt.FORMAS_TITULO == FORMAS


@pytest.mark.parametrize("bruto, esperado", [
    (None, ""), ("", ""),
    ("A <b> & C", "A &lt;b&gt; &amp; C"),                                                # misto: so escapado, sem span
    ("AI & <Y>", '<span title="AI &amp; &lt;Y&gt;">AI &amp; &lt;y&gt;</span>'),
    ('O "IA"', 'O &#34;IA&#34;'),                                                    # em caixa alta, mas a forma exibida e a mesma: sem span
    ('A "B"', '<span title="A &#34;B&#34;">A &#34;b&#34;</span>'),
])
def test_titulo_artigo_html(bruto, esperado):
    r = fmt.titulo_artigo_html(bruto)
    assert isinstance(r, Markup) and str(r) == esperado


def test_html_segue_a_funcao(monkeypatch):
    monkeypatch.setattr(fmt, "titulo_artigo", lambda t: "outro")
    assert str(fmt.titulo_artigo_html("X")) == '<span title="X">outro</span>'
    assert str(fmt.titulo_artigo_html("outro")) == "outro"


# ---------------- as telas ----------------
@pytest.fixture
def marcado(monkeypatch):
    monkeypatch.setattr(fmt, "titulo_artigo_html", lambda t: Markup("<i>«{}»</i>").format(t))
    monkeypatch.setattr(fmt, "titulo_artigo", lambda t: f"‹{t}›")


def _pendente(copia):
    """Primeiro artigo pendente: esta na fila da triagem, entao a pagina com ?fila=1 mostra a coluna da fila."""
    return sqlite3.connect(copia).execute("""SELECT a.artigo_id FROM r_artigos a LEFT JOIN triagem t ON t.artigo_id=a.artigo_id
                                             WHERE COALESCE(t.decisao,'pendente')='pendente' ORDER BY a.artigo_id""").fetchone()[0]


def _titulo(copia, aid):
    return sqlite3.connect(copia).execute("SELECT titulo FROM artigos WHERE artigo_id=?", (aid,)).fetchone()[0]


def test_lista_de_artigos_e_mais_citados(ctx, marcado):  # noqa: F811
    cli, copia, _ = ctx
    aid = sqlite3.connect(copia).execute("SELECT MIN(artigo_id) FROM r_artigos").fetchone()[0]
    h = cli.get("/literatura/artigos").text
    assert re.search(rf'<a class="titulo-linha" href="/literatura/artigos/{aid}" title="[^"]*"><i>«{re.escape(_titulo(copia, aid))}»</i></a>', h)
    h = cli.get("/literatura").text
    ol = h[h.index('<ol class="lista-simples numerada">'):]
    assert ol.index("<li><a href=\"/literatura/artigos/") == ol.index("<li>") and '"><i>«' in ol[:ol.index("</li>")]


def test_pagina_do_artigo_e_fila(ctx, marcado):  # noqa: F811
    cli, copia, _ = ctx
    aid = _pendente(copia)
    h = cli.get(f"/literatura/artigos/{aid}?fila=1").text
    from markupsafe import escape
    assert f'<h1 class="titulo-leitura titulo-artigo" title="{escape(_titulo(copia, aid))}"><i>«{_titulo(copia, aid)}»</i></h1>' in h
    assert f'<span class="fila-titulo">‹{_titulo(copia, aid)}›</span>' in h


def test_matriz_e_celula(mat, marcado):  # noqa: F811
    cli = mat["cli"]["Leitor"]
    alvo = f'<a href="/literatura/artigos/{mat["aid"]}#matriz"><i>«{mat["titulo"]}»</i></a>'
    assert f'<th scope="row">{alvo}' in cli.get("/literatura/matriz").text
    assert f"Artigo: {alvo}" in cli.get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text


def test_triagem_de_escopo(demo, tmp_path, marcado):  # noqa: F811
    banco_, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco_, copia)
    semear(copia)
    h = TestClient(_app(copia, raw, tmp_path)[0]).get("/triagem-escopo?fonte=artigo&status=todos").text
    lista = h[h.index('<table class="itens-escopo">'):]
    assert '"><i>«Reconhecimento facial na polícia do Brasil»</i></a>' in lista
    col = h[h.index('<ul class="lista-colateral">'):]
    col = col[:col.index("</ul>")]
    assert re.search(r'<a href="/literatura/artigos/\d+" title="([^"]+)">‹\1›</a>', col), col


def test_relatorio_estatico(ctx, marcado):  # noqa: F811
    _, copia, _ = ctx
    from painel import relatorio
    leitura = LeituraPainelSQLite(copia)
    lit = leitura.literatura()
    html = relatorio._literatura({"literatura": lit, "triagem": leitura.contagem_triagem(), "termos": {}})
    trecho = html.split("Artigos mais citados")[1].split("<h3>")[0]
    assert f'‹{lit["mais_citados"][0]["titulo"]}›' in trecho


def test_render_real_com_o_original_no_title(ctx):  # noqa: F811
    cli, copia, _ = ctx
    aid = _pendente(copia)
    c = sqlite3.connect(copia)
    c.execute("UPDATE artigos SET titulo=? WHERE artigo_id=?", ("RACISMO ALGORÍTMICO E A LGPD", aid))
    c.commit()
    c.close()
    span = '<span title="RACISMO ALGORÍTMICO E A LGPD">Racismo algorítmico e a LGPD</span>'
    h = cli.get(f"/literatura/artigos/{aid}?fila=1").text
    assert f'<h1 class="titulo-leitura titulo-artigo" title="RACISMO ALGORÍTMICO E A LGPD">{span}</h1>' in h
    assert '<span class="fila-titulo">Racismo algorítmico e a LGPD</span>' in h
    assert _titulo(copia, aid) == "RACISMO ALGORÍTMICO E A LGPD"                       # o banco nao muda
