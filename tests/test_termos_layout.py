"""Página Termos arrumada (UX-59): os dois cadastros em cartões lado a lado, cada conjunto com a descrição e os totais
distintos, a situação em selo, a ação de cada linha discreta; e a marca da faixa do topo com o ícone no meio do texto."""
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from dominio.modelos import Termo
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401
from test_pagina_termos import INICIAIS, _carregar, _linhas, _sql

QUATRO = {**INICIAIS, "C": (Termo("LC1", "um termo", "pt", "conjunto_C"),)}


@pytest.fixture
def adm(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")                                   # pode editar: vê os dois cadastros e as ações
    return cli, copia


def _oraculo(copia):
    """Obras e referências distintas por conjunto, pelos códigos do cadastro."""
    con = sqlite3.connect(copia)
    cod = dict(con.execute("SELECT codigo, conjunto FROM termos_cadastro").fetchall())
    art, ref = {}, {}
    for t, a in con.execute("SELECT termo_id, artigo_id FROM ocorrencias").fetchall():
        if t in cod:
            art.setdefault(cod[t], set()).add(a)
    for t, r in con.execute("SELECT consulta_id, referencia_id FROM ocorrencias_web").fetchall():
        if t in cod:
            ref.setdefault(cod[t], set()).add(r)
    con.close()
    return {c: (len(art.get(c, ())), len(ref.get(c, ()))) for c in set(cod.values())}


# ---------------------------------------------------------------- leitura dos totais
def test_totais_por_conjunto_distintos(adm):
    cli, copia = adm
    _carregar(copia)
    esperado = _oraculo(copia)
    r = LeituraPainelSQLite(copia).totais_por_conjunto()
    assert {k: v for k, v in r.items() if k in esperado} == esperado


def test_obra_achada_por_dois_termos_conta_uma_vez(adm):
    cli, copia = adm
    _carregar(copia)
    aid = _sql(copia, "SELECT MIN(artigo_id) FROM artigos")[0][0]
    ch = _sql(copia, "SELECT MIN(chamada_id) FROM chamadas")[0][0]
    run = _sql(copia, "SELECT run_id FROM chamadas WHERE chamada_id = ?", (ch,))[0][0]
    _sql(copia, "DELETE FROM ocorrencias")
    for termo in ("LA1", "LA2"):
        _sql(copia, "INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, ?)", (ch, aid, termo, run))
    assert LeituraPainelSQLite(copia).totais_por_conjunto()["A"][0] == 1


def test_sem_tabelas_totais_vazios(tmp_path):
    caminho = tmp_path / "v.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).totais_por_conjunto() == {}


# ---------------------------------------------------------------- página
def _cabecalho(t, nome):
    m = re.search(rf'<section class="conjunto-termos" id="conjunto-{nome}"><header class="conjunto-cabecalho">(.*?)</header>', t, re.S)
    assert m, nome
    return m.group(1)


def test_cadastros_em_dois_cartoes_antes_dos_conjuntos(adm):
    cli, copia = adm
    _carregar(copia)
    t = cli.get("/termos").text
    m = re.search(r'<div class="termos-cadastrar">(.*?)</div>\n', t, re.S)
    assert m, "cadastros ausentes"
    bloco = m.group(1)
    assert bloco.index('<section class="cartao" id="novo-termo"><h2>Novo termo</h2>') < \
        bloco.index('<form method="post" action="/termos/novo" class="termos-novo">') < \
        bloco.index('<section class="cartao" id="novo-conjunto"><h2>Novo conjunto</h2>') < \
        bloco.index('<form method="post" action="/termos/novo-conjunto" class="termos-novo-conjunto">')
    assert t.index('class="termos-cadastrar"') < t.index('id="conjunto-A"')


def test_leitor_nao_ve_os_cadastros(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    _carregar(copia)
    assert 'class="termos-cadastrar"' in cli.get("/termos").text
    cli2, _c, _i, copia2 = _montar(demo, tmp_path / "l")
    _entrar(cli2, "maria")
    _carregar(copia2)
    assert 'class="termos-cadastrar"' not in cli2.get("/termos").text


def test_cabecalho_do_conjunto_com_descricao_e_totais(adm):
    cli, copia = adm
    _carregar(copia)
    desc = _sql(copia, "SELECT descricao FROM conjuntos_termos WHERE nome = 'A'")[0][0]
    a, r = _oraculo(copia)["A"]
    from painel import formatacao as fmt
    esperado = (f'<h2>Conjunto A</h2><p class="conjunto-descricao">{desc}</p>'
                f'<p class="conjunto-totais">2 termos · {fmt.numero(a)} {fmt.pl(a, "obra distinta", "obras distintas")} · '
                f'{fmt.numero(r)} {fmt.pl(r, "referência distinta", "referências distintas")}</p>')
    assert _cabecalho(cli.get("/termos").text, "A").startswith(esperado + '<div class="conjunto-acoes">')   # quem edita: as ações vêm depois


def test_singular_um_termo(adm):
    cli, copia = adm
    _carregar(copia)
    assert '<p class="conjunto-totais">1 termo · ' in _cabecalho(cli.get("/termos").text, "B")


def test_conjunto_sem_descricao_nao_mostra_paragrafo_vazio(adm):
    cli, copia = adm
    _carregar(copia)
    assert '<p class="conjunto-descricao">' in _cabecalho(cli.get("/termos").text, "A")
    _sql(copia, "UPDATE conjuntos_termos SET descricao = '   ' WHERE nome = 'A'")
    assert '<p class="conjunto-descricao">' not in _cabecalho(cli.get("/termos").text, "A")


def test_situacao_em_selo_e_acao_discreta(adm):
    cli, copia = adm
    _carregar(copia)
    _sql(copia, "UPDATE termos_cadastro SET arquivado = 1 WHERE codigo = 'LA2'")
    t = cli.get("/termos").text
    tabela = re.search(r'<table id="termos-A">(.*?)</table>', t, re.S).group(1)
    assert '<td><span class="selo ok">Ativo</span></td>' in tabela
    assert '<td><span class="selo neutro">Arquivado</span></td>' in tabela
    assert '<button type="submit" class="acao-linha">Arquivar</button>' in tabela
    assert '<button type="submit" class="acao-linha">Reativar</button>' in tabela
    assert 'class="botao secundario"' not in tabela
    assert _linhas(t, "termos-A")[1][0][4] == "Ativo" and _linhas(t, "termos-A")[1][1][4] == "Arquivado"


def test_estilo_publicado():
    from pathlib import Path
    css = (Path(__file__).resolve().parent.parent / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert "/* página Termos (UX-59): cadastros em cartões, cabeçalho de cada conjunto e ação discreta da linha */" in css
    for regra in (
        ".termos-cadastrar { display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); gap: var(--esp-4); "
        "align-items: start; margin: 0 0 var(--esp-6); }",
        ".termos-cadastrar > .cartao { margin: 0; }",
        ".conjunto-termos { margin: 0 0 var(--esp-6); }",
        ".conjunto-cabecalho { margin: 0 0 var(--esp-3); }",
        ".conjunto-cabecalho h2 { margin: 0; }",
        ".conjunto-descricao { margin: var(--esp-1) 0 0; color: var(--texto-suave); }",
        ".conjunto-totais { margin: var(--esp-1) 0 0; font-size: var(--fs-sm); color: var(--texto-suave); }",
        ".acao-linha { min-height: 1.5rem; padding: 0 var(--esp-1); border: 0; background: none; color: var(--texto-suave); "
        "font: inherit; font-size: var(--fs-sm); text-decoration: underline; cursor: pointer; }",
        ".acao-linha:hover, .acao-linha:focus-visible { color: var(--acento); }",
        "@media (max-width: 760px) {\n  .termos-cadastrar { grid-template-columns: minmax(0, 1fr); }\n}",
    ):
        assert regra in css, regra
    assert "transform: translateY(calc(-50% - 1px));" in css


# ---------------------------------------------------------------- no navegador
TINTA = """() => {
  const ctx = document.createElement('canvas').getContext('2d');
  const marca = document.querySelector('.banner .marca');
  const no = [...marca.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
  const rng = document.createRange(); rng.setStart(no, 0); rng.setEnd(no, 2); const rt = rng.getBoundingClientRect();
  const cs = getComputedStyle(marca); ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const m = ctx.measureText('IA');
  const base = rt.top + (rt.height - (m.fontBoundingBoxAscent + m.fontBoundingBoxDescent)) / 2 + m.fontBoundingBoxAscent;
  const texto = base - (m.actualBoundingBoxAscent - m.actualBoundingBoxDescent) / 2;
  const ci = getComputedStyle(marca, '::before');
  const glifo = ci.content.split(' / ')[0].replace(/^"|"$/g, '');
  ctx.font = `${ci.fontWeight} ${ci.fontSize} ${ci.fontFamily}`;
  const mi = ctx.measureText(glifo);
  const mr = marca.getBoundingClientRect();
  const caixaTop = mr.top + parseFloat(ci.top) + new DOMMatrix(ci.transform).m42;
  const lh = parseFloat(ci.lineHeight); const linha = caixaTop + (parseFloat(ci.height) - lh) / 2;
  const baseI = linha + (lh - (mi.fontBoundingBoxAscent + mi.fontBoundingBoxDescent)) / 2 + mi.fontBoundingBoxAscent;
  return (baseI - (mi.actualBoundingBoxAscent - mi.actualBoundingBoxDescent) / 2) - texto;
}"""


def test_no_navegador(adm):
    from playwright.sync_api import sync_playwright
    cli, copia = adm
    _carregar(copia, QUATRO)

    def rota(route):
        r = cli.get(route.request.url.replace("http://testserver", ""))
        route.fulfill(status=r.status_code, body=r.content, headers=dict(r.headers))

    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            pg = b.new_page(viewport={"width": 1280, "height": 900})
            pg.route("**/*", rota)
            pg.goto("http://testserver/termos")
            pg.wait_for_function("document.documentElement.classList.contains('icones-ok')", timeout=5000)
            pg.evaluate("document.fonts.ready")
            assert abs(pg.evaluate(TINTA)) <= 0.5                     # o ícone da marca no meio das maiúsculas do texto
            t, c = pg.locator("#novo-termo").bounding_box(), pg.locator("#novo-conjunto").bounding_box()
            assert abs(t["y"] - c["y"]) < 1 and t["width"] > c["width"] * 1.6          # lado a lado, o do termo maior
            fim = pg.locator(".termos-cadastrar").bounding_box()
            h2 = pg.locator("#conjunto-A h2").bounding_box()
            assert h2["y"] - (fim["y"] + fim["height"]) >= 24                         # respiro antes do primeiro conjunto
            th = pg.locator("#termos-A th.num").first.bounding_box()
            td = pg.locator("#termos-A td.num").first.bounding_box()
            assert abs((th["x"] + th["width"]) - (td["x"] + td["width"])) < 2           # cabeçalho numérico alinhado
            assert pg.locator(".acao-linha").first.bounding_box()["height"] >= 24       # alvo mínimo
            pm = b.new_page(viewport={"width": 390, "height": 800})
            pm.route("**/*", rota)
            pm.goto("http://testserver/termos")
            t, c = pm.locator("#novo-termo").bounding_box(), pm.locator("#novo-conjunto").bounding_box()
            assert c["y"] > t["y"] + t["height"] - 1                                    # empilhados no celular
            assert pm.evaluate("document.documentElement.scrollWidth") <= 390
        finally:
            b.close()
