"""Página "Nova execução", topo e formulário da triagem (pedido do pesquisador, 07/12/2026): o subtítulo acompanha a aba; os
valores dos tetos ficam numa linha só, dentro do cartão; a barra de abas tem a largura das caixas; a situação das execuções
vira uma barra baixa de uma linha; sem concessão, todo formulário fica visivelmente travado; os quatro campos curtos da
triagem ficam numa grade de duas colunas, cada um com um rótulo curto e a regra em texto de ajuda abaixo."""
import dataclasses
import html
import re
import sqlite3
from pathlib import Path

import pytest

from aplicacao.execucao_paga_painel import ConfigExecucaoPaga
from config import triagem_escopo as TE
from config.eixos_tematicos import EIXOS_EXPLORACAO
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import _csrf, _estimativa, _postar, _texto
from test_formulario_triagem_painel import TRIAGEM
from test_formulario_estadual_painel import ESTADUAL
from test_nova_execucao_situacao import _exec, _limpar

URL = "/nova-execucao"
CSS = Path("painel/static/painel.css")
TRIAGEM_P = dataclasses.replace(TRIAGEM, config_prompt=TE.config_vies(EIXOS_EXPLORACAO))
OUTRA = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=7, lote_padrao=3, max_custo_padrao_usd=1.25)

SUB_BUSCA = ("Monte a busca, confira o comando equivalente da linha de comando e o custo máximo antes de qualquer gasto; "
             "nada é executado sem o código de confirmação.")
SUB_TRIAGEM = ("Escolha a fonte e o tamanho da amostra, ajuste o custo máximo e, se quiser, o prompt; a prévia mostra o "
               "comando equivalente e o custo máximo, e nada é executado sem o código de confirmação.")


TIPOS_BUSCA = ("academico", "buscar-literatura", "busca-web", "pipeline-uf", "baixar", "classificar")


def _busca_toda(cli, estadual):
    """A aba Busca de cada tipo disponível, uma página por tipo, na ordem dos cartões, juntas num texto só."""
    tipos = TIPOS_BUSCA if estadual is not None else TIPOS_BUSCA[:2]
    return "".join(cli.get(f"{URL}?aba=busca&tipo={t}").text for t in tipos)


def _pagina(demo, tmp_path, triagem=TRIAGEM, conceder=True, login="maria", config=None, estadual=None, limite=4.0):
    extra = {"config": config} if config is not None else {}
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=triagem, estadual=estadual, estimar=lambda a: _estimativa(1, 0.5),
                                      **extra)
    if conceder:
        _conceder(contas, ids["maria"], limite=limite)
    _entrar(cli, login)
    return cli, copia


# ---------------------------------------------------------------- 1. subtítulo por aba

@pytest.mark.parametrize("triagem, consulta, esperado", [
    (TRIAGEM, "", SUB_BUSCA),
    (TRIAGEM, "?aba=busca", SUB_BUSCA),
    (TRIAGEM, "?aba=triagem", SUB_TRIAGEM),
    (TRIAGEM, "?aba=outra", SUB_BUSCA),
    (None, "?aba=triagem", SUB_BUSCA),                     # sem opções de triagem não há aba Triagem
])
def test_subtitulo_por_aba(demo, tmp_path, triagem, consulta, esperado):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=triagem)
    t = cli.get(URL + consulta).text
    assert f'<h1>Nova execução</h1>\n<p class="sub">{esperado}</p>\n' in t
    assert t.count('<p class="sub">') == 1


@pytest.mark.parametrize("consulta, esperado", [("", SUB_BUSCA), ("?aba=triagem", SUB_TRIAGEM)])
def test_aviso_sem_concessao_continua_logo_depois_do_subtitulo(demo, tmp_path, consulta, esperado):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, conceder=False)
    t = cli.get(URL + consulta).text
    assert (f'<p class="sub">{esperado}</p>\n\n<p class="aviso" id="execucao-bloqueada">{html.escape(EP.M_AUSENTE)}</p>\n\n'
            '<div class="kpis ep-tetos">') in t


# ---------------------------------------------------------------- 3. barra de abas

NAV_BUSCA = ('<nav class="abas vistas" aria-label="Tipo de execução"><a href="/nova-execucao?aba=busca" aria-current="true">'
             'Busca de artigos</a><a href="/nova-execucao?aba=triagem">Triagem</a></nav>')
NAV_TRIAGEM = ('<nav class="abas vistas" aria-label="Tipo de execução"><a href="/nova-execucao?aba=busca">Busca de artigos</a>'
               '<a href="/nova-execucao?aba=triagem" aria-current="true">Triagem</a></nav>')


@pytest.mark.parametrize("consulta, nav", [("", NAV_BUSCA), ("?aba=triagem", NAV_TRIAGEM)])
def test_barra_de_abas_larga(demo, tmp_path, consulta, nav):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path)
    t = cli.get(URL + consulta).text
    assert nav in t and t.count("<nav class=\"abas") == 1
    assert '<nav class="abas" ' not in t


def test_sem_triagem_continua_sem_barra(demo, tmp_path):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=None)
    assert 'aria-label="Tipo de execução"' not in cli.get(URL).text


# ---------------------------------------------------------------- 4. situação numa barra

LINK = '<a href="/execucoes/{0}"><code>{0}</code></a>'


def _barra(tipo, andamento, ultima):
    return (f'<section class="ep-situacao" aria-label="Execuções de {tipo}">\n'
            f'  <p><strong>Em andamento:</strong> {andamento}</p>\n'
            f'  <p><strong>Última concluída:</strong> {ultima}</p>\n'
            '</section>\n')


BUSCA_RODANDO = LINK.format("b-rodando") + " · academico · iniciada em 05/12/2026 13:00"
BUSCA_RODANDO_2 = LINK.format("b-rodando-2") + " · busca-web · iniciada em 05/12/2026 13:30"
BUSCA_ULTIMA = LINK.format("b-nova") + " · buscar-literatura · terminada em 02/12/2026 09:45"
TRIAGEM_RODANDO = LINK.format("t-rodando") + " · triar-escopo · iniciada em 05/12/2026 14:00"
TRIAGEM_ULTIMA = LINK.format("t-feita") + " · triar-escopo · terminada em 03/12/2026 11:10"


def _povoar(copia):
    """As mesmas execuções da página de situação: busca, triagem e uma de outro tipo."""
    _limpar(copia)
    _exec(copia, "b-velha", "academico", "concluida", "2026-12-01T10:00:00+00:00", "2026-12-01T10:30:00+00:00")
    _exec(copia, "b-nova", "buscar-literatura", "concluida", "2026-12-02T09:00:00+00:00", "2026-12-02T09:45:00+00:00")
    _exec(copia, "b-rodando", "academico", "em_andamento", "2026-12-05T13:00:00+00:00")
    _exec(copia, "t-feita", "triar-escopo", "concluida", "2026-12-03T11:00:00+00:00", "2026-12-03T11:10:00+00:00")
    _exec(copia, "t-rodando", "triar-escopo", "em_andamento", "2026-12-05T14:00:00+00:00")
    _exec(copia, "outro", "matriz-preencher", "em_andamento", "2026-12-05T15:00:00+00:00")


@pytest.mark.parametrize("estado, consulta, esperado", [
    ("vazio", "", _barra("busca", "nenhuma", "nenhuma ainda")),
    ("vazio", "?aba=triagem", _barra("triagem", "nenhuma", "nenhuma ainda")),
    ("uma", "", _barra("busca", BUSCA_RODANDO, BUSCA_ULTIMA)),
    ("uma", "?aba=triagem", _barra("triagem", TRIAGEM_RODANDO, TRIAGEM_ULTIMA)),
    ("duas", "", _barra("busca", BUSCA_RODANDO_2 + "; " + BUSCA_RODANDO, BUSCA_ULTIMA)),   # a mais nova primeiro (rota)
    ("so_andamento", "", _barra("busca", BUSCA_RODANDO, "nenhuma ainda")),
    ("so_ultima", "", _barra("busca", "nenhuma", BUSCA_ULTIMA)),
])
def test_barra_da_situacao(demo, tmp_path, estado, consulta, esperado):  # noqa: F811
    cli, copia = _pagina(demo, tmp_path, login="chefe")                     # o administrador abre /execucoes/{run}: há link
    if estado == "vazio":
        _limpar(copia)
    else:
        _povoar(copia)
    if estado == "duas":
        _exec(copia, "b-rodando-2", "busca-web", "em_andamento", "2026-12-05T13:30:00+00:00")
    if estado == "so_andamento":
        c = sqlite3.connect(copia)
        c.execute("UPDATE execucoes SET status = 'falhou' WHERE run_id IN ('b-velha', 'b-nova')")
        c.commit()
        c.close()
    if estado == "so_ultima":
        c = sqlite3.connect(copia)
        c.execute("UPDATE execucoes SET status = 'interrompida' WHERE run_id = 'b-rodando'")
        c.commit()
        c.close()
    t = cli.get(URL + consulta).text
    assert esperado in t
    assert t.count('class="ep-situacao"') == 1


def test_barra_sem_permissao_de_seguir_mostra_o_codigo_sem_link(demo, tmp_path, monkeypatch):  # noqa: F811
    from painel import navegacao
    cli, copia = _pagina(demo, tmp_path, login="chefe")
    _povoar(copia)
    _exec(copia, "b-rodando-2", "busca-web", "em_andamento", "2026-12-05T13:30:00+00:00")
    real = navegacao.pode_seguir
    monkeypatch.setattr(navegacao, "pode_seguir",
                        lambda href, pode: False if str(href).startswith("/execucoes/") else real(href, pode))
    t = cli.get(URL).text
    assert _barra("busca", "<code>b-rodando-2</code> · busca-web · iniciada em 05/12/2026 13:30; "
                           "<code>b-rodando</code> · academico · iniciada em 05/12/2026 13:00",
                  "<code>b-nova</code> · buscar-literatura · terminada em 02/12/2026 09:45") in t
    assert 'href="/execucoes/' not in t.split('class="ep-situacao"')[1].split("</section>")[0]


@pytest.mark.parametrize("consulta", ["", "?aba=triagem"])
def test_barra_sem_cartao_nem_titulo_antigo(demo, tmp_path, consulta):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path)
    t = cli.get(URL + consulta).text
    assert '<section class="cartao ep-situacao"' not in t and 'aria-label="Situação das execuções"' not in t
    assert "<h2>Execuções de" not in t and "Nenhuma execução de" not in t
    nav = NAV_TRIAGEM if consulta else NAV_BUSCA
    barra = '<section class="ep-situacao"'
    assert t.index(nav) < t.index(barra) < t.index('<section class="cartao ep-cartao')
    assert t.split(nav)[1].lstrip().startswith(barra)                         # a barra vem logo depois das abas


CINCO = [("20261205_130000_a1b2c3", "academico", "2026-12-05T13:00:00+00:00", "05/12/2026 13:00"),
         ("20261205_131000_d4e5f6", "busca-web", "2026-12-05T13:10:00+00:00", "05/12/2026 13:10"),
         ("20261205_132000_0a0b0c", "buscar-literatura", "2026-12-05T13:20:00+00:00", "05/12/2026 13:20"),
         ("20261205_133000_1f2e3d", "pipeline-uf", "2026-12-05T13:30:00+00:00", "05/12/2026 13:30"),
         ("20261205_134000_9c8b7a", "academico", "2026-12-05T13:40:00+00:00", "05/12/2026 13:40")]


def _cinco(copia):
    """Cinco execuções de busca em andamento ao mesmo tempo, com códigos no formato do sistema."""
    _limpar(copia)
    for run_id, comando, inicio, _ in CINCO:
        _exec(copia, run_id, comando, "em_andamento", inicio)


def test_barra_com_cinco_em_andamento(demo, tmp_path):  # noqa: F811
    cli, copia = _pagina(demo, tmp_path, login="chefe")
    _cinco(copia)
    andamento = "; ".join(f"{LINK.format(r)} · {c} · iniciada em {d}" for r, c, _, d in reversed(CINCO))   # a mais nova primeiro
    assert _barra("busca", andamento, "nenhuma ainda") in cli.get(URL).text


def test_sem_triagem_a_barra_vem_depois_dos_tetos(demo, tmp_path):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=None)
    t = cli.get(URL).text
    barra = '<section class="ep-situacao" aria-label="Execuções de busca">'
    assert t.count(barra) == 1 and '<nav class="abas' not in t.split("</h1>")[1].split("</main>")[0]
    assert t.index('<div class="kpis ep-tetos">') < t.index(barra) < t.index('<section class="cartao ep-cartao')
    entre = t[t.index('<div class="kpis ep-tetos">'):t.index(barra)]
    assert "<section" not in entre and "<form" not in entre                     # nada entre os tetos e a barra


# ---------------------------------------------------------------- 5. formulários travados

@pytest.mark.parametrize("triagem, estadual, consulta, n", [
    (TRIAGEM, None, "", 2),
    (TRIAGEM, ESTADUAL, "", 6),
    (TRIAGEM, ESTADUAL, "?aba=triagem", 2),                # a triagem e o índice semântico
    (TRIAGEM_P, None, "?aba=triagem", 2),
    (None, ESTADUAL, "", 6),
])
@pytest.mark.parametrize("conceder", [False, True], ids=["sem-concessao", "com-concessao"])
def test_cartoes_travados_so_sem_concessao(demo, tmp_path, triagem, estadual, consulta, n, conceder):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=triagem, estadual=estadual, conceder=conceder)
    t = cli.get(URL + consulta).text if consulta else _busca_toda(cli, estadual)
    secoes = re.findall(r'<section class="cartao ep-cartao[^"]*">', t)
    assert len(secoes) == n
    if conceder:
        assert "ep-bloqueado" not in t and 'id="execucao-bloqueada"' not in t
        assert secoes == ['<section class="cartao ep-cartao">'] * n
    else:
        assert 'id="execucao-bloqueada"' in t
        assert secoes == ['<section class="cartao ep-cartao ep-bloqueado">'] * n
        assert t.count("ep-bloqueado") == n


def test_chave_geral_desligada_tambem_trava(demo, tmp_path):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, config=ConfigExecucaoPaga(False, 5.0, 50.0, 10.0))
    t = _busca_toda(cli, None)
    assert 'id="execucao-bloqueada"' in t
    assert re.findall(r'<section class="cartao ep-cartao[^"]*">', t) == ['<section class="cartao ep-cartao ep-bloqueado">'] * 2


# ---------------------------------------------------------------- 6. grade da triagem

def _grade(lote_maximo, lote_padrao, teto, desativado):
    d = " disabled" if desativado else ""
    return ('    <div class="ep-grade">\n'
            '      <div class="ep-entrada"><label for="tr-amostra">Tamanho da amostra</label> <input type="number" name="amostra" '
            f'min="1" required id="tr-amostra" aria-describedby="tr-amostra-ajuda"{d}> <p class="ep-ajuda" id="tr-amostra-ajuda">'
            'Obrigatório. Quantos itens a triagem sorteia e avalia.</p></div>\n'
            '      <div class="ep-entrada"><label for="tr-semente">Semente da amostra</label> <input type="text" name="semente" '
            f'maxlength="64" id="tr-semente" aria-describedby="tr-semente-ajuda"{d}> <p class="ep-ajuda" id="tr-semente-ajuda">'
            'Vazio usa a semente padrão. A mesma semente repete a mesma amostra.</p></div>\n'
            '      <div class="ep-entrada"><label for="tr-lote">Itens por chamada</label> <input type="number" name="lote" min="1" '
            f'max="{lote_maximo}" id="tr-lote" aria-describedby="tr-lote-ajuda"{d}> <p class="ep-ajuda" id="tr-lote-ajuda">'
            f'De 1 a {lote_maximo}. Vazio vale {lote_padrao}.</p></div>\n'
            '      <div class="ep-entrada"><label for="tr-custo">Custo máximo (US$)</label> <input type="text" name="max_custo" '
            f'inputmode="decimal" id="tr-custo" aria-describedby="tr-custo-ajuda"{d}> <p class="ep-ajuda" id="tr-custo-ajuda">'
            f'Vazio vale {teto}.</p></div>\n'
            '    </div>\n')


FONTE_FIM = '<span>Referências da busca na web</span></label>\n    </fieldset>\n'
OPCOES_INICIO = '    <fieldset class="ep-opcoes">\n      <legend>Opções</legend>\n'


@pytest.mark.parametrize("triagem, lote_maximo, lote_padrao, teto", [
    (TRIAGEM, 25, 10, "US$ 0,5000"),
    (OUTRA, 7, 3, "US$ 1,2500"),
])
@pytest.mark.parametrize("conceder", [True, False], ids=["com-concessao", "sem-concessao"])
def test_grade_da_triagem(demo, tmp_path, triagem, lote_maximo, lote_padrao, teto, conceder):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=triagem, conceder=conceder)
    t = cli.get(URL + "?aba=triagem").text
    grade = _grade(lote_maximo, lote_padrao, teto, not conceder)
    assert FONTE_FIM + grade + OPCOES_INICIO in t                                   # entre a Fonte e as Opções
    assert 'class="ep-campo-curto"' not in t
    assert t.count('class="ep-entrada"') == 7                                      # 4 da triagem e 3 do índice semântico


def test_rotulo_e_ajuda_apontam_para_o_campo(demo, tmp_path):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path)
    t = cli.get(URL + "?aba=triagem").text
    blocos = re.findall(r'<div class="ep-entrada">(.*?)</div>', t)
    assert len(blocos) == 7
    vistos = []
    for b in blocos:
        rot = re.search(r'<label for="([^"]+)">', b).group(1)
        campo = re.search(r'<input [^>]*\bid="([^"]+)" aria-describedby="([^"]+)"', b)
        ajuda = re.search(r'<p class="ep-ajuda" id="([^"]+)">', b).group(1)
        assert rot == campo.group(1) and campo.group(2) == ajuda == rot + "-ajuda"
        assert t.count(f'id="{rot}"') == 1 and t.count(f'id="{ajuda}"') == 1
        vistos.append(rot)
    assert vistos == ["tr-amostra", "tr-semente", "tr-lote", "tr-custo", "ix-limite", "ix-lote", "ix-custo"]


def test_aba_busca_com_grade(demo, tmp_path):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, estadual=ESTADUAL)
    t = _busca_toda(cli, ESTADUAL)
    assert t.count('<div class="ep-grade">') == 6 and t.count('class="ep-entrada"') == 8 and t.count('class="ep-ajuda"') == 8
    assert "ep-campo-curto" not in t                                            # um campo por linha de grade, como a triagem


def test_formulario_da_grade_ainda_chega_a_previa(demo, tmp_path):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path)
    t = cli.get(URL + "?aba=triagem").text
    form = re.search(r'<form method="post" action="/nova-execucao">((?:(?!</form>).)*triar-escopo(?:(?!</form>).)*)</form>',
                     t, re.S).group(1)
    nomes = re.findall(r'<(?:input|textarea)[^>]*\bname="([^"]+)"', form)
    assert nomes == ["csrf", "comando", "fonte", "fonte", "amostra", "semente", "lote", "max_custo", "estratificar", "refazer"]
    r = _postar(cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5"), ("semente", "s1"), ("lote", "3"),
                      ("max_custo", "0,3")])
    assert r.status_code == 200
    assert ("python main.py triar-escopo --banco vies --fonte artigos --amostra 5 --semente s1 --lote 3 --max-custo 0.3"
            in _texto(r))


# ---------------------------------------------------------------- no navegador

def _html(cli, caminho):
    """A página com o painel.css embutido no lugar dos links de folha de estilo."""
    r = cli.get(caminho)
    assert r.status_code == 200
    corpo = re.sub(r'<link[^>]+rel="stylesheet"[^>]*>', "", r.text)
    return corpo.replace("</head>", "<style>" + CSS.read_text(encoding="utf-8") + "</style></head>", 1)


def _medir(pagina, largura, tema, script):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        nav = p.chromium.launch()
        try:
            pg = nav.new_page(viewport={"width": largura, "height": 900 if largura > 500 else 844}, color_scheme=tema)
            pg.set_content(pagina)
            return pg.evaluate(script)
        finally:
            nav.close()


TELAS = [(1366, "light"), (1366, "dark"), (390, "light"), (390, "dark")]
ROLAGEM = "document.documentElement.scrollWidth - document.documentElement.clientWidth"

MEDIR_TETOS = """() => [...document.querySelectorAll('.ep-tetos .kpi')].map(k => {
  const v = k.querySelector('.kpi-valor'), e = getComputedStyle(v), ek = getComputedStyle(k);
  const r = document.createRange(); r.selectNodeContents(v);
  const linhas = [...r.getClientRects()].filter(x => x.width > 0);
  const t = r.getBoundingClientRect(), c = k.getBoundingClientRect();
  return {texto: v.textContent, linhas: linhas.length, altura: t.height, lh: parseFloat(e.lineHeight),
          sw: v.scrollWidth, cw: v.clientWidth, base: t.bottom, topo: Math.round(c.top),
          dentro: t.left >= c.left + parseFloat(ek.paddingLeft) - 0.5 && t.right <= c.right - parseFloat(ek.paddingRight) + 0.5
                  && t.top >= c.top && t.bottom <= c.bottom};
})"""


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("teto, texto", [(5.0, "US$ 5,0000"), (50000.0, "US$ 50000,0000"), (99999.9999, "US$ 99999,9999"),
                                         (None, "não configurado")])
def test_valores_dos_tetos_numa_linha(demo, tmp_path, largura, tema, teto, texto):  # noqa: F811
    """Os três cartões (teto por execução, teto mensal e o limite da pessoa) com o maior valor que a rota mostra."""
    limite = teto if teto is not None else 4.0
    cli, _ = _pagina(demo, tmp_path, config=ConfigExecucaoPaga(True, teto, teto, teto), limite=limite)
    m = _medir(_html(cli, URL), largura, tema, MEDIR_TETOS)
    assert [k["texto"] for k in m] == [texto] * (3 if teto is not None else 2)   # sem teto por pessoa, sem o limite
    for k in m:
        assert k["linhas"] == 1 and k["altura"] < 1.5 * k["lh"], k               # uma linha só
        assert k["sw"] <= k["cw"] and k["dentro"], k                                 # nada sai do cartão nem fica cortado
    linhas = {}
    for k in m:
        linhas.setdefault(k["topo"], []).append(k["base"])
    for bases in linhas.values():
        assert max(bases) - min(bases) <= 1, m                                       # mesma linha de base na fileira


MEDIR_ABAS = """() => { const n = document.querySelector('nav.abas'), s = n.nextElementSibling;
  const a = n.getBoundingClientRect(), b = s.getBoundingClientRect();
  return {nav: a.width, prox: b.width, classe: s.className, folga: b.top - a.bottom, esq: a.left - b.left}; }"""


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("consulta", ["", "?aba=triagem"])
def test_abas_com_a_largura_das_caixas(demo, tmp_path, largura, tema, consulta):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path)
    m = _medir(_html(cli, URL + consulta), largura, tema, MEDIR_ABAS)
    assert m["classe"] == "ep-situacao"
    assert abs(m["nav"] - m["prox"]) <= 1 and abs(m["esq"]) <= 1, m
    assert m["folga"] >= 16 - 0.5, m


MEDIR_BARRA = """() => { const s = document.querySelector('.ep-situacao'), e = getComputedStyle(s);
  const ps = [...s.querySelectorAll(':scope > p')].map(p => p.getBoundingClientRect());
  const k = getComputedStyle(document.querySelector('.ep-tetos .kpi'));
  return {topos: ps.map(r => Math.round(r.top)), alturas: ps.map(r => r.height), pt: parseFloat(e.paddingTop),
          pb: parseFloat(e.paddingBottom), sw: s.scrollWidth, cw: s.clientWidth, fundo: e.backgroundColor,
          borda: e.borderTopColor, bordaL: e.borderTopWidth, fundoK: k.backgroundColor, bordaK: k.borderTopColor,
          rolagem: """ + ROLAGEM + """}; }"""


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("estado", ["vazio", "duas", "cinco"])
def test_barra_da_situacao_no_navegador(demo, tmp_path, largura, tema, estado):  # noqa: F811
    cli, copia = _pagina(demo, tmp_path, login="chefe")
    _limpar(copia)
    if estado == "duas":                                                             # códigos no formato real, longos
        _exec(copia, "20261205_130000_a1b2c3", "academico", "em_andamento", "2026-12-05T13:00:00+00:00")
        _exec(copia, "20261205_133000_d4e5f6", "busca-web", "em_andamento", "2026-12-05T13:30:00+00:00")
        _exec(copia, "20261202_090000_0a0b0c", "buscar-literatura", "concluida", "2026-12-02T09:00:00+00:00",
              "2026-12-02T09:45:00+00:00")
    if estado == "cinco":                                                            # cinco em andamento e a última concluída
        _cinco(copia)
        _exec(copia, "20261204_090000_abcdef", "buscar-literatura", "concluida", "2026-12-04T09:00:00+00:00",
              "2026-12-04T09:45:00+00:00")
    m = _medir(_html(cli, URL), largura, tema, MEDIR_BARRA)
    assert len(m["topos"]) == 2
    assert m["pt"] <= 12 and m["pb"] <= 12, m                                        # barra baixa
    assert m["sw"] <= m["cw"] and m["rolagem"] <= 0, m                               # nunca rola para o lado
    assert m["fundo"] == m["fundoK"] and m["borda"] == m["bordaK"] and m["bordaL"] == "1px", m   # caixa como as outras
    if largura == 1366 and estado == "vazio":
        assert m["topos"][0] == m["topos"][1], m                                     # curtas: lado a lado numa linha


MEDIR_TRAVADO = """() => { const ef = el => { let o = 1; for (let x = el; x && x.nodeType === 1; x = x.parentElement) o *= parseFloat(getComputedStyle(x).opacity); return o; };
  const cor = v => { const s = document.createElement('span'); s.style.color = 'var(' + v + ')'; document.body.appendChild(s);
    const c = getComputedStyle(s).color; s.remove(); return c; };
  const alvos = [...document.querySelectorAll('.ep-cartao input[type=text], .ep-cartao input[type=number], .ep-cartao textarea, '
    + '.ep-cartao label.ep-opcao, .ep-cartao summary, .ep-cartao button')];
  return {acento: cor('--acento'), dentro: alvos.every(a => a.closest('.ep-bloqueado') !== null),
    alvos: alvos.map(a => ({tag: a.tagName + (a.name ? ':' + a.name : ''), op: ef(a), cursor: getComputedStyle(a).cursor,
      cursorTile: a.closest('.ep-opcao') ? getComputedStyle(a.closest('.ep-opcao')).cursor : null})),
    marcados: [...document.querySelectorAll('.ep-cartao label.ep-opcao')].filter(l => l.querySelector('input:checked'))
      .map(l => ({texto: l.textContent.trim(), borda: getComputedStyle(l).borderTopColor}))}; }"""


CONSULTAS_FORMULARIOS = [f"?aba=busca&tipo={t}" for t in TIPOS_BUSCA] + ["?aba=triagem"]


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("consulta", CONSULTAS_FORMULARIOS)
def test_formularios_travados_parecem_desativados(demo, tmp_path, largura, tema, consulta):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=TRIAGEM_P, estadual=ESTADUAL, conceder=False)
    m = _medir(_html(cli, URL + consulta), largura, tema, MEDIR_TRAVADO)
    tags = {a["tag"].split(":")[0] for a in m["alvos"]}
    assert {"INPUT", "LABEL", "BUTTON"} <= tags and m["dentro"]
    if consulta == "?aba=triagem":
        assert {"SUMMARY", "TEXTAREA"} <= tags                                       # o prompt da triagem
    for a in m["alvos"]:
        assert a["op"] <= 0.6, a
        assert a["cursor"] == "not-allowed" or a["cursorTile"] == "not-allowed", a
    if consulta.endswith(("busca-web", "pipeline-uf")) or consulta == "?aba=triagem":
        assert m["marcados"], m                                                       # Artigos, Os dois perfis
    if consulta == "?aba=triagem":
        assert [x["texto"] for x in m["marcados"]] == ["Artigos"]
    for x in m["marcados"]:
        assert x["borda"] == m["acento"], x                                          # a opção marcada segue escolhida


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("consulta", CONSULTAS_FORMULARIOS)
def test_com_concessao_nada_fica_apagado(demo, tmp_path, largura, tema, consulta):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=TRIAGEM_P, estadual=ESTADUAL)
    m = _medir(_html(cli, URL + consulta), largura, tema, MEDIR_TRAVADO)
    assert m["alvos"]
    for a in m["alvos"]:
        assert a["op"] >= 0.99 and a["cursor"] != "not-allowed", a


MEDIR_GRADE = """() => { const cor = v => { const s = document.createElement('span'); s.style.color = 'var(' + v + ')';
    document.body.appendChild(s); const c = getComputedStyle(s).color; s.remove(); return c; };
  const tri = [...document.querySelectorAll('section.ep-cartao')].find(s => s.querySelector('input[value="triar-escopo"]'));
  const es = [...tri.querySelectorAll('.ep-grade > .ep-entrada')];
  return {suave: cor('--texto-suave'), rolagem: """ + ROLAGEM + """, entradas: es.map(e => {
    const r = e.getBoundingClientRect(), l = e.querySelector('label'), i = e.querySelector('input'), a = e.querySelector('.ep-ajuda');
    const ri = i.getBoundingClientRect(), ra = a.getBoundingClientRect(), rl = l.getBoundingClientRect();
    return {top: Math.round(r.top), bottom: r.bottom, left: Math.round(r.left), largura: r.width, campo: ri.width,
            ordem: rl.bottom <= ri.top + 0.5 && ri.bottom <= ra.top + 0.5,
            fonteRot: parseFloat(getComputedStyle(l).fontSize), fonteAjuda: parseFloat(getComputedStyle(a).fontSize),
            corAjuda: getComputedStyle(a).color};
  })}; }"""


@pytest.mark.parametrize("largura, tema", TELAS)
def test_grade_da_triagem_no_navegador(demo, tmp_path, largura, tema):  # noqa: F811
    cli, _ = _pagina(demo, tmp_path, triagem=TRIAGEM_P)
    m = _medir(_html(cli, URL + "?aba=triagem"), largura, tema, MEDIR_GRADE)
    assert len(m["entradas"]) == 4, m                                               # a grade com os quatro campos
    am, se, lo, cu = m["entradas"]
    if largura == 1366:                                                             # duas colunas
        assert am["top"] == se["top"] and lo["top"] == cu["top"] and am["left"] < se["left"], m
        assert lo["top"] >= am["bottom"] - 0.5 and am["left"] == lo["left"] and se["left"] == cu["left"], m
    else:                                                                           # uma coluna
        assert am["left"] == se["left"] == lo["left"] == cu["left"], m
        assert am["top"] < se["top"] < lo["top"] < cu["top"], m
    for e in m["entradas"]:
        assert e["ordem"], e                                                        # rótulo, campo e ajuda abaixo
        assert e["fonteAjuda"] < e["fonteRot"] and e["corAjuda"] == m["suave"], e
        assert e["campo"] >= 0.9 * e["largura"], e
    assert m["rolagem"] <= 0
