"""Página Documentos pendentes da matriz (/literatura/matriz/pendentes) e sua planilha: os artigos admitidos na matriz
ainda sem documento, com o link da fonte, a última tentativa em texto legível e o nome com que salvar o PDF baixado à
mão; a mesma regra da linha de comando (aplicacao.matriz.pendentes_de_documento)."""

import io
import re

import pytest
from openpyxl import load_workbook

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import exportacao, matriz as matriz_app
from dominio import autenticacao as A
from painel import rotulos
from test_matriz_painel import _montar
from test_painel import demo  # noqa: F401

ROTA = "/literatura/matriz/pendentes"
XLSX = "/literatura/matriz/pendentes.xlsx"
T_SUB_1 = "1 artigo da matriz ainda sem documento. Baixe o PDF pelo link da fonte, salve com o nome indicado e envie em lote."
T_SUB_N = "{n} artigos da matriz ainda sem documento. Baixe o PDF pelo link da fonte, salve com o nome indicado e envie em lote."
T_VAZIO = "Nenhum artigo da matriz está sem documento."
CABECALHO = "<thead><tr><th>Artigo</th><th>Fonte</th><th>Última tentativa</th><th>Resultado</th><th>Salvar como</th></tr></thead>"


# ---------------------------------------------------------------- motivo legível da última tentativa
@pytest.mark.parametrize("tentativa, esperado", [
    (None, "Ainda não tentado"),
    ({"requisitado_em": "x", "http_status": 200, "erro": None}, "A página abriu, mas não levou ao documento"),
    ({"requisitado_em": "x", "http_status": 200, "erro": ""}, "A página abriu, mas não levou ao documento"),
    ({"requisitado_em": "x", "http_status": 200, "erro": "   "}, "A página abriu, mas não levou ao documento"),
    ({"erro": "bloqueado_por_robots"}, "Proibido pelo site (diretiva Disallow do robots.txt)"),
    ({"erro": "robots_inacessivel"}, "Bloqueio preventivo (RFC 9309): robots.txt do site indisponível"),
    ({"erro": "bloqueado_por_robots_apos_redirecionamento: https://y/z"},
     "Proibido pelo site (diretiva Disallow do robots.txt), após redirecionamento"),
    ({"erro": "HTTP 403"}, "O site respondeu com erro HTTP 403"),
    ({"erro": "HTTP 468"}, "O site respondeu com erro HTTP 468"),
    ({"erro": "HTTP 429: "}, "O site respondeu com erro HTTP 429"),
    ({"erro": "HTTP 500: corpo\nlongo"}, "O site respondeu com erro HTTP 500"),
    ({"erro": "HTTP 4031"}, "Falha de conexão ou de leitura do site"),
    ({"erro": "http 403"}, "Falha de conexão ou de leitura do site"),
    ({"erro": "tempo_excedido"}, "O site demorou demais para responder"),
    ({"erro": "ReadTimeout(ReadTimeoutError(\"HTTPSConnectionPool(host='a.b', port=443): Read timed out.\"))"},
     "O site demorou demais para responder"),
    ({"erro": "redirecionamentos_demais"}, "O site redirecionou demais"),
    ({"erro": "SSLError(MaxRetryError(\"HTTPSConnectionPool(host='repositorio.esg.br', port=443)\"))"},
     "Falha de conexão ou de leitura do site"),
    ({"erro": "erro_de_leitura: ChunkedEncodingError(ProtocolError('Response ended prematurely'))"},
     "Falha de conexão ou de leitura do site"),
    ({"erro": 123}, "Falha de conexão ou de leitura do site"),
    ({"erro": b"HTTP 403"}, "Falha de conexão ou de leitura do site"),
    ({}, "A página abriu, mas não levou ao documento"),
])
def test_motivo_da_tentativa(tentativa, esperado):
    assert rotulos.motivo_pendente(tentativa) == esperado


def test_motivo_reusa_o_rotulo_do_robots(monkeypatch):
    monkeypatch.setattr(rotulos, "motivo_robots", lambda erro: {"rotulo": "ROTULO-TROCADO"} if erro == "zzz" else None)
    assert rotulos.motivo_pendente({"erro": "zzz"}) == "ROTULO-TROCADO"


# ---------------------------------------------------------------- permissões
def test_regras_das_rotas():
    assert ("GET", ROTA, "triar_artigos") in A.REGRAS_ROTAS
    assert ("GET", XLSX, "triar_artigos") in A.REGRAS_ROTAS
    assert XLSX not in A.EXIGENCIAS_EXPORTACOES


def _semear(banco):
    repo = RepositorioSQLite(banco)
    run = repo.iniciar_execucao("triagem-escopo", "h", "{}", None)
    base = repo.conn.execute("SELECT COALESCE(MAX(artigo_id), 0) FROM artigos").fetchone()[0]
    ids = [base + 1, base + 2, base + 3, base + 4]
    dados = [("Título <b>quente</b>", "https://fonte.org/a?x=1&y=2"), ("", "javascript:alert(1)"), ("Terceiro", None),
             ("Quarto", "HTTP://maiusculo.org/p"), ("\t", 'https://h.org/?x="><img src=x onerror=alert(1)>'), ("   ", 42),
             (123, "ftp://arquivo.org/a")]                     # 123 vira o texto '123' na coluna TEXT do banco
    ids = ids + [base + 5, base + 6, base + 7]
    for aid, (titulo, link) in zip(ids, dados):
        repo._inserir("artigos", artigo_id=aid, chave_dedup=f"pend{aid}", titulo=titulo, link=link)
        repo._inserir("triagem_escopo", run_id=run, fonte="artigo", item_id=aid, uf="", status="elegivel", valido=1,
                      criado_em="2026-10-01T00:00:00+00:00", tipo_fonte="Artigo científico")
    for n, (aid, erro, status, quando) in enumerate([
            (ids[0], "HTTP 403", 403, "2026-11-27T10:00:00+00:00"),
            (ids[1], "SSLError(MaxRetryError(\"HTTPSConnectionPool(host='segredo.interno', port=443)\"))", None,
             "2026-11-28T11:30:00+00:00"),
            (ids[3], None, 200, "2026-11-29T09:05:00+00:00")]):
        repo._inserir("chamadas", run_id=run, etapa="matriz_documento", provedor="falso", operacao="baixar", alvo_tipo="artigo",
                      alvo_id=str(aid), parametros_json="{}", chave_idempotencia=f"pend-{n}", requisitado_em=quando,
                      http_status=status, sucesso=0 if erro else 1, tentativas=1, erro=erro)
    repo._inserir("chamadas", run_id=run, etapa="matriz_documento", provedor="falso", operacao="baixar", alvo_tipo="artigo",
                  alvo_id=str(ids[4]), parametros_json="{}", chave_idempotencia="pend-data-ruim", requisitado_em="ontem",
                  http_status=None, sucesso=0, tentativas=1, erro="HTTP 404")
    repo._inserir("chamadas", run_id=run, etapa="matriz_documento", provedor="falso", operacao="baixar", alvo_tipo="artigo",
                  alvo_id=str(ids[5]), parametros_json="{}", chave_idempotencia="pend-data-num", requisitado_em=12.5,
                  http_status=None, sucesso=0, tentativas=1, erro="HTTP 404")
    repo.conn.commit()
    repo.conn.close()
    return ids


@pytest.fixture
def amb(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    return {"cli": clis, "banco": banco, "ids": _semear(banco)}


@pytest.mark.parametrize("quem, esperado", [("Visitante", 303), ("Leitor", 403), ("Revisor", 200), ("Administrador", 200)])
@pytest.mark.parametrize("rota", [ROTA, XLSX])
def test_quem_ve(amb, quem, esperado, rota):
    assert amb["cli"][quem].get(rota, follow_redirects=False).status_code == esperado


# ---------------------------------------------------------------- a página
def _linhas(h):
    corpo = h.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    return re.findall(r"<tr>(.*?)</tr>", corpo, re.S)


def test_pagina_em_ordem_com_os_textos(amb):
    h = amb["cli"]["Revisor"].get(ROTA).text
    esperado = matriz_app.pendentes_de_documento(LeituraPainelSQLite(amb["banco"]))
    n = len(esperado)
    assert n >= 4
    i = [h.index(x) for x in (
        '<p class="trilha"><a href="/literatura/artigos">Literatura</a> › <a href="/literatura/matriz">Matriz de revisão</a> › Documentos pendentes</p>',
        "<h1>Documentos pendentes</h1>",
        f'<p class="sub">{T_SUB_N.format(n=n)}</p>',
        '<p class="barra-acoes"><a class="botao" href="/literatura/matriz/pendentes.xlsx">Baixar a planilha</a>'
        '<a class="botao secundario" href="/literatura/matriz/pdfs">Enviar PDFs em lote</a></p>',
        '<div class="tabela-rolavel"><table class="pendentes">',
        CABECALHO)]
    assert i == sorted(i)
    assert T_VAZIO not in h
    linhas = _linhas(h)
    assert len(linhas) == n
    ids_pagina = [int(re.search(r'<a href="/literatura/artigos/(\d+)">', l).group(1)) for l in linhas]
    assert ids_pagina == [x["artigo_id"] for x in esperado]


def test_celulas_das_linhas(amb):
    h = amb["cli"]["Revisor"].get(ROTA).text
    linhas = {int(re.search(r'<a href="/literatura/artigos/(\d+)">', l).group(1)): l for l in _linhas(h)}
    a, b, c, d = amb["ids"][:4]
    assert linhas[a] == (f'<td><a href="/literatura/artigos/{a}">Título &lt;b&gt;quente&lt;/b&gt;</a></td>'
                         '<td><a href="https://fonte.org/a?x=1&amp;y=2" target="_blank" rel="noopener noreferrer">Abrir a fonte</a></td>'
                         '<td>27/11/2026 10:00</td><td>O site respondeu com erro HTTP 403</td>'
                         f'<td><code>{a}.pdf</code></td>')
    assert linhas[b] == (f'<td><a href="/literatura/artigos/{b}">Artigo nº {b}</a></td><td>—</td>'
                         '<td>28/11/2026 11:30</td><td>Falha de conexão ou de leitura do site</td>'
                         f'<td><code>{b}.pdf</code></td>')
    assert linhas[c] == (f'<td><a href="/literatura/artigos/{c}">Terceiro</a></td><td>—</td><td>—</td>'
                         f'<td>Ainda não tentado</td><td><code>{c}.pdf</code></td>')
    assert linhas[d] == (f'<td><a href="/literatura/artigos/{d}">Quarto</a></td>'
                         '<td><a href="HTTP://maiusculo.org/p" target="_blank" rel="noopener noreferrer">Abrir a fonte</a></td>'
                         '<td>29/11/2026 09:05</td><td>A página abriu, mas não levou ao documento</td>'
                         f'<td><code>{d}.pdf</code></td>')


def test_titulos_datas_e_links_sujos(amb):
    h = amb["cli"]["Revisor"].get(ROTA).text
    linhas = {int(re.search(r'<a href="/literatura/artigos/(\d+)">', l).group(1)): l for l in _linhas(h)}
    e, f, g = amb["ids"][4:7]
    assert linhas[e] == (f'<td><a href="/literatura/artigos/{e}">Artigo nº {e}</a></td>'
                         '<td><a href="https://h.org/?x=&#34;&gt;&lt;img src=x onerror=alert(1)&gt;" target="_blank" '
                         'rel="noopener noreferrer">Abrir a fonte</a></td>'
                         '<td>—</td><td>O site respondeu com erro HTTP 404</td>'
                         f'<td><code>{e}.pdf</code></td>')
    assert linhas[f] == (f'<td><a href="/literatura/artigos/{f}">Artigo nº {f}</a></td><td>—</td>'
                         f'<td>—</td><td>O site respondeu com erro HTTP 404</td><td><code>{f}.pdf</code></td>')
    assert linhas[g] == (f'<td><a href="/literatura/artigos/{g}">123</a></td><td>—</td>'
                         f'<td>—</td><td>Ainda não tentado</td><td><code>{g}.pdf</code></td>')
    assert "<img" not in h


@pytest.mark.parametrize("titulo", [b"bytes", 42, 4.5, ["lista"]])
def test_titulo_que_nao_e_texto(amb, monkeypatch, titulo):
    monkeypatch.setattr(matriz_app, "pendentes_de_documento", lambda fonte: [
        {"artigo_id": 8, "titulo": titulo, "link": None, "tentativa": None}])
    linha = _linhas(amb["cli"]["Revisor"].get(ROTA).text)[0]
    assert linha.startswith('<td><a href="/literatura/artigos/8">Artigo nº 8</a></td>')


def test_tentativa_sem_data(amb, monkeypatch):
    monkeypatch.setattr(matriz_app, "pendentes_de_documento", lambda fonte: [
        {"artigo_id": 7, "titulo": None, "link": None, "tentativa": {"erro": "HTTP 403"}}])
    linha = _linhas(amb["cli"]["Revisor"].get(ROTA).text)[0]
    assert linha == ('<td><a href="/literatura/artigos/7">Artigo nº 7</a></td><td>—</td>'
                     '<td>—</td><td>O site respondeu com erro HTTP 403</td><td><code>7.pdf</code></td>')


def test_nada_de_texto_tecnico_nem_link_perigoso(amb):
    h = amb["cli"]["Administrador"].get(ROTA).text
    assert "segredo.interno" not in h and "SSLError" not in h and "javascript:" not in h


def test_sem_permissao_de_envio_a_barra_so_tem_a_planilha(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, brutos_aqui=False)
    _semear(banco)
    h = clis["Revisor"].get(ROTA).text
    assert '<p class="barra-acoes"><a class="botao" href="/literatura/matriz/pendentes.xlsx">Baixar a planilha</a></p>' in h
    assert 'href="/literatura/matriz/pdfs"' not in h


def test_barra_segue_a_regra_do_envio_em_lote(amb, monkeypatch):
    from painel.rotas_extras import matriz as rotas_matriz
    monkeypatch.setattr(rotas_matriz, "_motivo_sem_envio_lote", lambda c: "indisponível")
    h = amb["cli"]["Revisor"].get(ROTA).text
    assert '<p class="barra-acoes"><a class="botao" href="/literatura/matriz/pendentes.xlsx">Baixar a planilha</a></p>' in h


def test_um_pendente_no_singular(amb, monkeypatch):
    monkeypatch.setattr(matriz_app, "pendentes_de_documento",
                        lambda fonte: [{"artigo_id": 7, "titulo": "Sete", "link": None, "tentativa": None}])
    h = amb["cli"]["Revisor"].get(ROTA).text
    assert f'<p class="sub">{T_SUB_1}</p>' in h and len(_linhas(h)) == 1


def test_vazio(amb, monkeypatch):
    vistos = []
    monkeypatch.setattr(matriz_app, "pendentes_de_documento", lambda fonte: vistos.append(1) or [])
    h = amb["cli"]["Revisor"].get(ROTA).text
    assert len(vistos) == 1
    i = [h.index(x) for x in (
        '<p class="trilha"><a href="/literatura/artigos">Literatura</a> › <a href="/literatura/matriz">Matriz de revisão</a> › Documentos pendentes</p>',
        "<h1>Documentos pendentes</h1>", f'<p class="explica">{T_VAZIO}</p>')]
    assert i == sorted(i)
    for ausente in ('<table class="pendentes">', 'class="barra-acoes"', "pendentes.xlsx", '<p class="sub">'):
        assert ausente not in h


def test_pagina_usa_a_regra_da_aplicacao_uma_vez(amb, monkeypatch):
    vistos = []
    monkeypatch.setattr(matriz_app, "pendentes_de_documento",
                        lambda fonte: vistos.append(fonte) or [{"artigo_id": 3, "titulo": "Marca única", "link": None, "tentativa": None}])
    h = amb["cli"]["Revisor"].get(ROTA).text
    assert len(vistos) == 1 and isinstance(vistos[0], LeituraPainelSQLite)
    assert "Marca única" in h


# ---------------------------------------------------------------- a planilha
def test_planilha_igual_a_da_linha_de_comando(amb):
    r = amb["cli"]["Revisor"].get(XLSX)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert r.headers["content-disposition"] == 'attachment; filename="matriz_pendentes.xlsx"'
    assert r.headers["cache-control"] == "no-store"
    esperado = exportacao.planilha_pendentes(matriz_app.pendentes_de_documento(LeituraPainelSQLite(amb["banco"])))
    ler = lambda b: [[c.value for c in l] for l in load_workbook(io.BytesIO(b))["Pendentes"].iter_rows()]
    assert ler(r.content) == ler(esperado)


def test_planilha_usa_a_regra_da_aplicacao_uma_vez(amb, monkeypatch):
    vistos = []
    monkeypatch.setattr(matriz_app, "pendentes_de_documento", lambda fonte: vistos.append(fonte) or [])
    r = amb["cli"]["Revisor"].get(XLSX)
    assert r.status_code == 200 and len(vistos) == 1 and isinstance(vistos[0], LeituraPainelSQLite)


def test_planilha_usa_a_funcao_da_exportacao(amb, monkeypatch):
    vistos = []
    monkeypatch.setattr(exportacao, "planilha_pendentes", lambda linhas: vistos.append(linhas) or b"PLANILHA-MARCA")
    r = amb["cli"]["Revisor"].get(XLSX)
    assert r.content == b"PLANILHA-MARCA" and len(vistos) == 1
    assert vistos[0] == matriz_app.pendentes_de_documento(LeituraPainelSQLite(amb["banco"]))


def test_nome_da_planilha_em_outro_banco(demo, tmp_path):  # noqa: F811
    clis, _ = _montar(demo, tmp_path, banco="vies")
    r = clis["Revisor"].get(XLSX)
    assert r.headers["content-disposition"] == 'attachment; filename="vies_matriz_pendentes.xlsx"'


# ---------------------------------------------------------------- link na matriz
def test_link_na_matriz(amb):
    link = '<a class="botao secundario" href="/literatura/matriz/pendentes">Documentos pendentes</a>'
    h = amb["cli"]["Revisor"].get("/literatura/matriz").text
    i = [h.index(x) for x in ('<a class="botao secundario" href="/literatura/matriz/pdfs">Enviar PDFs em lote</a>', link,
                              '<a class="botao secundario matriz-baixar" href="/literatura/matriz.xlsx')]
    assert i == sorted(i)
    assert 'href="/literatura/matriz/pendentes"' not in amb["cli"]["Leitor"].get("/literatura/matriz").text


def test_sem_banco(demo, tmp_path, monkeypatch):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    banco.unlink()
    vistos = []
    monkeypatch.setattr(matriz_app, "pendentes_de_documento", lambda fonte: vistos.append(1) or [])
    for rota in (ROTA, XLSX):
        r = clis["Revisor"].get(rota)
        assert r.status_code == 503 and "<table" not in r.text and r.headers["content-type"].startswith("text/html")
    assert vistos == []
