"""Página "Nova execução", aba Busca: as listas longas de opções (as UFs dos quatro formulários estaduais e os termos da busca
acadêmica) ganham, com JavaScript, um campo para filtrar acima das opções, a área das opções com altura fixa e rolagem
própria, as fichas do que está marcado (cada uma com um botão para desmarcar) e a contagem na legenda. Sem JavaScript a
página é a de antes, e o formulário envia exatamente os mesmos campos."""
import dataclasses
import re
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

from config import consultas as C
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import _csrf, _estimativa, _texto
from test_cartoes_baixar_classificar import _pagina as _pagina_estadual
from test_formulario_estadual_painel import ESTADUAL
from test_nova_execucao_tipos import ANTES, _digital, _secoes
from test_nova_execucao_ux56 import ROLAGEM, TELAS
from test_andamento_atualizacao import PROIBIDOS

URL = "/nova-execucao"
SCRIPT = Path("painel/static/nova_execucao.js")
FONTE_CSS = Path("design/src/painel/38_execucao_paga.css")
TAG = '<script src="/static/nova_execucao.js" defer></script>'
ESTADUAL27 = dataclasses.replace(ESTADUAL, ufs=tuple(C.UFS))                  # as 27 UFs, na ordem do cadastro
SIGLAS = list(C.UFS)
L_UFS = "UFs (marque ao menos uma; enquanto não houver protocolo final de busca, poucas por vez)"
L_TERMOS = "Termos (sem nenhum marcado, valem todos os termos do banco)"
TERMOS = ["LA1", "LA2", "LB1"]                                                  # os termos do banco de demonstração
# tipo -> (legenda da lista com filtro, nome do campo, códigos na ordem da página)
LISTA = {"academico": (L_TERMOS, "termos", TERMOS), "busca-web": (L_UFS, "ufs", SIGLAS),
         "pipeline-uf": (L_UFS, "ufs", SIGLAS), "baixar": (L_UFS, "ufs", SIGLAS), "classificar": (L_UFS, "ufs", SIGLAS)}
TIPOS = ("academico", "buscar-literatura", "busca-web", "pipeline-uf", "baixar", "classificar")
CONTAGEM = {0: "(nenhum marcado)", 1: "(1 marcado)", 2: "(2 marcados)", 3: "(3 marcados)", 27: "(27 marcados)"}


def _cliente(demo, tmp_path, concessao=True):  # noqa: F811
    cli, *_ = _pagina_estadual(demo, tmp_path, concessao=concessao, estadual=ESTADUAL27,
                               estimar=lambda a: _estimativa(1, 0.01))
    return cli


# ---------------------------------------------------------------- 1. a marcação do servidor

@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", TIPOS)
def test_data_escolha_so_nas_listas_longas(demo, tmp_path, tipo, concessao):  # noqa: F811
    cli = _cliente(demo, tmp_path, concessao)
    t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
    if tipo == "buscar-literatura":
        assert "data-escolha" not in t
        return
    legenda = LISTA[tipo][0]
    abertura = f'<fieldset class="ep-opcoes" data-escolha>\n      <legend>{legenda}</legend>\n'
    assert t.count("data-escolha") == 1 and t.count(abertura) == 1, t.count("data-escolha")
    [s] = _secoes(t)
    assert abertura in s


@pytest.mark.parametrize("execucoes", [None, ()], ids=["com-entradas", "sem-entradas"])
@pytest.mark.parametrize("tipo", ["baixar", "classificar"])
def test_execucoes_de_entrada_sem_filtro(demo, tmp_path, tipo, execucoes):  # noqa: F811
    extra = {} if execucoes is None else {"execucoes": execucoes}
    cli, *_ = _pagina_estadual(demo, tmp_path, estadual=ESTADUAL27, **extra)
    t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
    assert t.count("data-escolha") == 1
    if execucoes is None:
        assert re.search(r'<fieldset class="ep-opcoes"><legend>Execuções de entrada', t)


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_aba_triagem_sem_data_escolha(demo, tmp_path, concessao):  # noqa: F811
    cli = _cliente(demo, tmp_path, concessao)
    assert "data-escolha" not in cli.get(f"{URL}?aba=triagem").text


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", TIPOS)
def test_resto_da_secao_igual(demo, tmp_path, tipo, concessao):  # noqa: F811
    """Sem o atributo novo, cada seção é a de antes, byte a byte (a impressão digital guardada)."""
    cli, *_ = _pagina_estadual(demo, tmp_path, concessao=concessao)
    [s] = _secoes(cli.get(f"{URL}?aba=busca&tipo={tipo}").text)
    assert _digital(s.replace(" data-escolha>", ">"), _csrf(cli)) == ANTES[(tipo, concessao)]


@pytest.mark.parametrize("consulta", [f"?aba=busca&tipo={t}" for t in TIPOS] + ["", "?aba=triagem"])
@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_script_na_ultima_linha_do_conteudo(demo, tmp_path, consulta, concessao):  # noqa: F811
    cli = _cliente(demo, tmp_path, concessao)
    t = cli.get(URL + consulta).text
    assert t.count("nova_execucao.js") == 1 and t.count(TAG) == 1
    assert "\n" + TAG + "\n</main>" in t                                        # a última linha do bloco de conteúdo


@pytest.mark.parametrize("triagem, estadual", [(None, ESTADUAL27), (None, None)], ids=["sem-triagem", "sem-nada"])
def test_script_tambem_sem_triagem_nem_busca_estadual(demo, tmp_path, triagem, estadual):  # noqa: F811
    cli, *_ = _pagina_estadual(demo, tmp_path, triagem=triagem, estadual=estadual)
    t = cli.get(URL).text
    assert t.count(TAG) == 1 and "\n" + TAG + "\n</main>" in t


def test_script_so_na_nova_execucao():
    for arq in sorted(Path("painel/templates").glob("*.html")):
        texto = arq.read_text(encoding="utf-8")
        assert ("nova_execucao.js" in texto) == (arq.name == "execucao_paga_nova.html"), arq.name


def test_arquivo_do_script_servido(demo, tmp_path):  # noqa: F811
    cli = _cliente(demo, tmp_path)
    r = cli.get("/static/nova_execucao.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert r.headers["cache-control"] == "no-cache" and SCRIPT.is_file() and r.content == SCRIPT.read_bytes()


def test_script_sem_dependencias_e_sem_html_montado():
    assert SCRIPT.is_file(), SCRIPT
    js = SCRIPT.read_text(encoding="utf-8")
    for proibido in PROIBIDOS + ("fetch(", "XMLHttpRequest", ".submit(", "requestSubmit", "setAttribute(\"style\"",
                                 "setAttribute('style'", ".style."):
        assert proibido not in js, proibido
    assert js.startswith("// ")                                                  # comentário em português no alto


# ---------------------------------------------------------------- 2. a folha de estilo

def _regras(fonte):
    fonte = re.sub(r"/\*.*?\*/", "", fonte, flags=re.S)
    return [(sel.strip(), re.sub(r"\s+", " ", corpo).strip()) for sel, corpo in re.findall(r"([^{}]+)\{([^{}]*)\}", fonte)]


@pytest.mark.parametrize("classe", ["ep-com-filtro", "ep-filtro", "ep-fichas", "ep-ficha", "ep-contagem", "ep-opcoes-lista"])
def test_classe_tem_regra_propria(classe):
    regras = _regras(FONTE_CSS.read_text(encoding="utf-8"))
    assert any(re.search(rf"\.{classe}(?![a-z-])", sel) for sel, _ in regras), classe


def test_regras_novas_sem_media_e_presas_as_classes_ep():
    fonte = FONTE_CSS.read_text(encoding="utf-8")
    assert "@media" not in fonte
    for sel, _ in _regras(fonte):
        for parte in sel.split(","):
            assert ".ep-" in parte, parte


def test_regras_da_area_do_filtro_na_fonte():
    regras = _regras(FONTE_CSS.read_text(encoding="utf-8"))
    com = [c for s, c in regras if ".ep-com-filtro" in s]
    assert any("max-height: 18rem" in c and re.search(r"overflow-y: (auto|scroll)", c) for c in com), com
    lista = [c for s, c in regras if re.search(r"\.ep-opcoes-lista(?![a-z-])", s)]
    assert any("max-height: 18rem" in c and "overflow-y: auto" in c and "grid-auto-rows: max-content" in c for c in lista), lista
    assert any("max-width: 24rem" in c for s, c in regras if re.search(r"\.ep-filtro(?![a-z-])", s))
    ficha = " ".join(c for s, c in regras if re.search(r"\.ep-ficha(?![a-z-])", s))
    assert "var(--acento)" in ficha and "var(--acento-fundo)" in ficha
    assert any("var(--texto-suave)" in c for s, c in regras if ".ep-contagem" in s)


# ---------------------------------------------------------------- no navegador

BASE = "http://painel.teste"
TIPOS_JS = {"js": "text/javascript", "css": "text/css", "woff2": "font/woff2", "svg": "image/svg+xml"}

ESTADO = """() => { const ler = (prop, v) => { const s = document.createElement('span'); s.style[prop] = 'var(' + v + ')';
    document.body.appendChild(s); const c = getComputedStyle(s)[prop]; s.remove(); return c; };
  const rem18 = (() => { const d = document.createElement('div'); d.style.height = '18rem'; document.body.appendChild(d);
    const h = d.getBoundingClientRect().height; d.remove(); return h; })();
  const rem24 = rem18 * 24 / 18;
  const caixa = el => { if (!el) return null; const r = el.getBoundingClientRect();
    return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height}; };
  const rolavel = el => { for (let x = el.parentElement; x; x = x.parentElement) { const o = getComputedStyle(x).overflowY;
    if (o === 'auto' || o === 'scroll') return x; if (x === document.body) return null; } return null; };
  const fs = [...document.querySelectorAll('fieldset')].filter(f => f.querySelector('input[name="ufs"], input[name="termos"]'));
  const f = fs[0];
  const leg = f.querySelector(':scope > legend');
  const filtro = f.querySelector('input.ep-filtro'), fichas = f.querySelector('ul.ep-fichas');
  const opcoes = [...f.querySelectorAll('label.ep-opcao')];
  const sc = opcoes.length ? rolavel(opcoes[0]) : null;
  const est = f.getBoundingClientRect(), ef = getComputedStyle(f);
  const larguraF = est.width - parseFloat(ef.paddingLeft) - parseFloat(ef.paddingRight) - parseFloat(ef.borderLeftWidth)
    - parseFloat(ef.borderRightWidth);
  const cont = leg ? leg.querySelector('.ep-contagem') : null;
  return {
    n: fs.length, classes: [...f.classList], filtros: document.querySelectorAll('.ep-filtro').length,
    listas: document.querySelectorAll('.ep-fichas').length, contagens: document.querySelectorAll('.ep-contagem').length,
    legenda: leg ? leg.textContent : null, ultimoDaLegenda: leg && leg.lastElementChild ? leg.lastElementChild.outerHTML : null,
    contagem: cont ? cont.textContent : null, corContagem: cont ? getComputedStyle(cont).color : null,
    pesoContagem: cont ? getComputedStyle(cont).fontWeight : null,
    linhasContagem: cont ? new Set([...cont.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top))).size : null, suave: ler('color', '--texto-suave'),
    acento: ler('borderTopColor', '--acento'), acentoFundo: ler('backgroundColor', '--acento-fundo'),
    fonteCorpo: parseFloat(getComputedStyle(document.body).fontSize),
    depoisDaLegenda: leg && leg.nextElementSibling ? leg.nextElementSibling.tagName + '.' + leg.nextElementSibling.className : null,
    depoisDoFiltro: filtro && filtro.nextElementSibling ? filtro.nextElementSibling.tagName + '.' + filtro.nextElementSibling.className : null,
    filtro: filtro ? {type: filtro.getAttribute('type'), classe: filtro.getAttribute('class'), ph: filtro.getAttribute('placeholder'),
      aria: filtro.getAttribute('aria-label'), nome: filtro.getAttribute('name'), disabled: filtro.disabled, valor: filtro.value,
      caixa: caixa(filtro)} : null,
    fichasAttr: fichas ? {classe: fichas.getAttribute('class'), aria: fichas.getAttribute('aria-label'), tag: fichas.tagName,
      caixa: caixa(fichas), sw: fichas.scrollWidth, cw: fichas.clientWidth} : null,
    fichas: fichas ? [...fichas.children].map(li => { const b = li.querySelector('button'), e = getComputedStyle(li);
      return {tag: li.tagName, classe: li.getAttribute('class'), texto: li.textContent, primeiro: li.firstChild.nodeType === 3 ? li.firstChild.textContent : null,
        filhos: li.children.length, botao: b ? {type: b.getAttribute('type'), classe: b.getAttribute('class'),
          aria: b.getAttribute('aria-label'), texto: b.textContent, disabled: b.disabled, caixa: caixa(b)} : null,
        caixa: caixa(li), borda: e.borderTopColor, fundo: e.backgroundColor, raio: parseFloat(e.borderTopLeftRadius),
        fonte: parseFloat(e.fontSize)}; }) : [],
    opcoes: opcoes.map(o => { const i = o.querySelector('input'); return {codigo: o.querySelector('.ep-termo').textContent,
      hidden: o.hidden, rects: o.getClientRects().length, checked: i.checked, emSc: sc ? sc.contains(o) : false,
      sh: o.scrollHeight, ch: o.clientHeight}; }),
    rolagem: sc ? {dentro: f.contains(sc), ch: sc.clientHeight, sh: sc.scrollHeight, contemFiltro: filtro ? sc.contains(filtro) : null,
      contemFichas: fichas ? sc.contains(fichas) : null, sw: sc.scrollWidth, cw: sc.clientWidth} : null,
    rem18, rem24, larguraF, fsw: f.scrollWidth, fcw: f.clientWidth, pagina: """ + ROLAGEM + """,
    foco: document.activeElement ? (document.activeElement.className || document.activeElement.tagName) : null,
  }; }"""

CAMPOS = """() => [...document.querySelectorAll('section.ep-cartao form input, section.ep-cartao form textarea')]
  .filter(i => i.name).map(i => [i.name, i.value, i.checked, i.disabled])"""


@pytest.fixture(scope="module")
def chromium():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        nav = p.chromium.launch()
        try:
            yield nav
        finally:
            nav.close()


class Aberta:
    """A página servida pelo próprio teste: o HTML e os cabeçalhos (CSP incluída) vêm do painel (TestClient), os arquivos de
    /static vêm do disco e o envio do formulário volta ao painel, guardado em `envios`. `trocar` altera o HTML antes de
    entregá-lo (uma opção já marcada, como quando o navegador devolve o estado do formulário)."""

    def __init__(self, nav, cli, caminho, largura=1366, tema="light", js=True, trocar=None):
        self.cli = cli
        self.envios = []
        self.erros = []
        r = cli.get(caminho)
        assert r.status_code == 200
        cab = {k: v for k, v in r.headers.items() if k.lower() not in ("content-length", "content-encoding")}
        corpo = r.text if trocar is None else trocar(r.text)
        self.ctx = nav.new_context(viewport={"width": largura, "height": 900 if largura > 500 else 844}, color_scheme=tema,
                                   java_script_enabled=js)
        self.ctx.set_default_timeout(5000)                                      # um elemento que falta falha logo
        self.pg = self.ctx.new_page()
        self.pg.on("pageerror", lambda e: self.erros.append(str(e)))
        self.pg.on("console", lambda m: self.erros.append(m.text) if m.type == "error" else None)
        self.pg.route(BASE + "/static/**", self._estatico)
        self.pg.route(BASE + "/nova-execucao", self._envio)
        self.pg.route(BASE + caminho, lambda rota: rota.fulfill(status=200, headers=cab, body=corpo))
        self.pg.goto(BASE + caminho)
        self.pg.wait_for_load_state("load")

    def _estatico(self, rota):
        nome = rota.request.url.split("/static/", 1)[1].split("?")[0]
        caminho = Path("painel/static") / nome
        if not caminho.is_file():
            rota.fulfill(status=404, body="")
            return
        rota.fulfill(status=200, content_type=TIPOS_JS.get(caminho.suffix[1:], "application/octet-stream"),
                     body=caminho.read_bytes())

    def _envio(self, rota):
        req = rota.request
        if req.method != "POST":
            rota.fulfill(status=404, body="")
            return
        self.envios.append(parse_qsl(req.post_data or "", keep_blank_values=True))
        r = self.cli.post(URL, content=req.post_data_buffer, headers={"content-type": req.headers["content-type"]})
        self.resposta = r
        rota.fulfill(status=r.status_code, headers={"content-type": "text/html; charset=utf-8"}, body=r.text)

    def estado(self):
        return self.pg.evaluate(ESTADO)

    def fechar(self):
        self.ctx.close()


@pytest.fixture
def abrir(chromium):
    abertas = []

    def _abrir(cli, caminho, **k):
        a = Aberta(chromium, cli, caminho, **k)
        abertas.append(a)
        return a
    yield _abrir
    for a in abertas:
        a.fechar()


def _filtrar(a, texto):
    assert a.pg.locator("input.ep-filtro").count() == 1, "sem o campo de filtro"
    a.pg.fill("input.ep-filtro", texto)


def _desmarcar(a, codigo, **k):
    botao = f'button[aria-label="Desmarcar {codigo}"]'
    assert a.pg.locator(botao).count() == 1, f"sem a ficha de {codigo}"
    a.pg.click(botao, **k)


def _visiveis(m):
    return [o["codigo"] for o in m["opcoes"] if not o["hidden"] and o["rects"] > 0]


# ---------------------------------------------------------------- 3. o que o script insere

@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", list(LISTA))
def test_filtro_fichas_e_contagem_inseridos(demo, tmp_path, abrir, tipo, concessao):  # noqa: F811
    cli = _cliente(demo, tmp_path, concessao)
    caminho = f"{URL}?aba=busca&tipo={tipo}"
    sem_js = abrir(cli, caminho, js=False)
    antes = sem_js.pg.evaluate(CAMPOS)
    a = abrir(cli, caminho)
    m = a.estado()
    legenda, _, codigos = LISTA[tipo]
    assert m["n"] == 1 and "ep-com-filtro" in m["classes"] and "ep-opcoes" in m["classes"], m["classes"]
    assert m["filtros"] == m["listas"] == m["contagens"] == 1                    # só a lista longa ganha o filtro
    assert m["depoisDaLegenda"] == "INPUT.ep-filtro" and m["depoisDoFiltro"] == "UL.ep-fichas"
    assert {k: m["filtro"][k] for k in ("type", "classe", "ph", "aria", "nome", "disabled", "valor")} == {
        "type": "search", "classe": "ep-filtro", "ph": "Filtrar", "aria": "Filtrar: " + legenda, "nome": None,
        "disabled": not concessao, "valor": ""}
    assert (m["fichasAttr"]["classe"], m["fichasAttr"]["aria"]) == ("ep-fichas", "Marcados: " + legenda)
    assert m["fichas"] == []
    assert m["legenda"] == legenda + " (nenhum marcado)"
    assert m["ultimoDaLegenda"] == '<span class="ep-contagem">(nenhum marcado)</span>'
    assert [o["codigo"] for o in m["opcoes"]] == codigos and _visiveis(m) == codigos
    assert a.pg.evaluate(CAMPOS) == antes                                        # nomes, valores e marcas não mudam
    assert a.envios == [] and a.erros == [], (a.envios, a.erros)


@pytest.mark.parametrize("consulta", ["?aba=busca&tipo=buscar-literatura", "?aba=triagem"])
def test_sem_lista_longa_nada_e_inserido(demo, tmp_path, abrir, consulta):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), URL + consulta)
    r = a.pg.evaluate("""() => [document.querySelectorAll('.ep-filtro, .ep-fichas, .ep-contagem, .ep-com-filtro').length,
      document.querySelectorAll('[hidden]').length]""")
    assert r == [0, 0] and a.erros == [], (r, a.erros)


ARRANJO = """() => { const f = [...document.querySelectorAll('fieldset')].find(x => x.querySelector('input[name="ufs"], input[name="termos"]'));
  const lista = f.querySelector(':scope > div.ep-opcoes-lista');
  const rolavel = el => { for (let x = el.parentElement; x && x !== document.body; x = x.parentElement) {
    const o = getComputedStyle(x).overflowY; if (o === 'auto' || o === 'scroll') return x; } return null; };
  const labels = [...f.querySelectorAll('label.ep-opcao')];
  const sc = labels.length ? rolavel(labels[0]) : null;
  return {filhos: [...f.children].map(c => c.tagName + (c.className ? '.' + c.className : '')),
    naLista: lista ? [...lista.children].map(c => c.tagName === 'LABEL' && c.classList.contains('ep-opcao')
      ? c.querySelector('input').value : c.tagName + '.' + c.className) : null,
    todas: labels.map(l => l.querySelector('input').value), fora: labels.filter(l => l.parentElement !== lista).length,
    scELista: !!sc && sc === lista, scDeTodas: labels.every(l => rolavel(l) === sc),
    maxAltura: sc ? getComputedStyle(sc).maxHeight : null}; }"""


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", list(LISTA))
def test_opcoes_movidas_para_a_lista_que_rola(demo, tmp_path, abrir, tipo, concessao):  # noqa: F811
    """Os filhos do conjunto, na ordem, são a legenda, o filtro, a lista das fichas e a área das opções (nada mais); toda opção
    fica nessa área, filha direta dela, na ordem em que o servidor a mandou; e é essa área que rola, com no máximo 18rem."""
    cli = _cliente(demo, tmp_path, concessao)
    caminho = f"{URL}?aba=busca&tipo={tipo}"
    ordem = re.findall(rf'<label class="ep-opcao"><input type="checkbox" name="{LISTA[tipo][1]}" value="([^"]+)"',
                       cli.get(caminho).text)
    assert ordem == LISTA[tipo][2]
    a = abrir(cli, caminho)
    m = a.pg.evaluate(ARRANJO)
    assert m["filhos"] == ["LEGEND", "INPUT.ep-filtro", "UL.ep-fichas", "DIV.ep-opcoes-lista"], m["filhos"]
    assert m["naLista"] == ordem and m["todas"] == ordem and m["fora"] == 0, m
    assert m["scELista"] and m["scDeTodas"] and m["maxAltura"] == "288px", m
    assert a.erros == []


# ---------------------------------------------------------------- 4. o filtro

# (texto digitado, UFs que ficam visíveis); o texto da opção é a sigla e o nome unidos por um espaço
FILTRO_UFS = [
    ("", SIGLAS),
    ("   ", SIGLAS),
    ("pi", ["ES", "PI"]),                     # "Espírito" também contém "pi"
    ("piaui", ["PI"]),
    ("PIAUÍ", ["PI"]),
    ("Piauí", ["PI"]),
    ("parana", ["PR"]),
    ("para", ["PA", "PB", "PR"]),
    ("SÃO", ["SP"]),
    ("São", ["SP"]),                    # o til como marca combinante (NFD)
    ("  rio ", ["RJ", "RN", "RS"]),
    ("rio grande", ["RN", "RS"]),
    ("mato grosso", ["MT", "MS"]),
    ("mato  grosso", []),                     # os espaços de dentro ficam como foram digitados
    ("ceará", ["CE"]),
    ("sp", ["ES", "SP"]),                     # a sigla conta: São Paulo pela sigla, Espírito Santo pelo nome
    ("df", ["DF"]),                           # só pela sigla
    ("al", ["AL", "DF"]),
    ("pi p", ["PI"]),                         # a sigla e o nome separados por um espaço
    ("ipi", []),                              # nunca a sigla grudada no nome ("PIPiauí")
    ("ama", ["AP", "AM"]),                    # nem "MAMaranhão"
    ("xyz", []),
    ("a(", []),
    (".*", []),
    ("[", []),
    ("\\", []),
]


@pytest.mark.parametrize("texto, esperadas", FILTRO_UFS, ids=[repr(t) for t, _ in FILTRO_UFS])
def test_filtro_das_ufs(demo, tmp_path, abrir, texto, esperadas):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf")
    _filtrar(a, "zz")                                          # antes, um filtro que esconde tudo
    assert _visiveis(a.estado()) == []
    _filtrar(a, texto)
    m = a.estado()
    assert _visiveis(m) == esperadas
    for o in m["opcoes"]:
        assert o["hidden"] == (o["codigo"] not in esperadas) and (o["rects"] == 0) == o["hidden"], o
    assert a.erros == []


FILTRO_TERMOS = [("", TERMOS), ("dois", ["LA2"]), ("LB", ["LB1"]), ("CONSULTA", TERMOS), ("três", ["LB1"]),
                 ("la", ["LA1", "LA2"]), ("a1 c", ["LA1"]), ("1consulta", []), ("nada", [])]


@pytest.mark.parametrize("texto, esperados", FILTRO_TERMOS, ids=[repr(t) for t, _ in FILTRO_TERMOS])
def test_filtro_dos_termos(demo, tmp_path, abrir, texto, esperados):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=academico")
    _filtrar(a, texto)
    assert _visiveis(a.estado()) == esperados and a.erros == []


@pytest.mark.parametrize("tipo", ["pipeline-uf", "academico"])
def test_escape_limpa_o_filtro(demo, tmp_path, abrir, tipo):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo={tipo}")
    _filtrar(a, "xyz")
    assert _visiveis(a.estado()) == []
    a.pg.press("input.ep-filtro", "Escape")
    m = a.estado()
    assert m["filtro"]["valor"] == "" and _visiveis(m) == LISTA[tipo][2]
    assert a.envios == []


def test_filtro_digitado_tecla_a_tecla(demo, tmp_path, abrir):  # noqa: F811
    """As teclas de atalho do painel ("e", "/") não são tomadas quando a pessoa digita no filtro."""
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf")
    assert a.pg.locator("input.ep-filtro").count() == 1, "sem o campo de filtro"
    a.pg.click("input.ep-filtro")
    a.pg.keyboard.type("sergipe")
    m = a.estado()
    assert m["filtro"]["valor"] == "sergipe" and _visiveis(m) == ["SE"]
    a.pg.keyboard.type("/")
    m = a.estado()
    assert m["filtro"]["valor"] == "sergipe/" and _visiveis(m) == [] and m["foco"] == "ep-filtro"


def test_enter_no_filtro_nao_envia(demo, tmp_path, abrir):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=academico")
    _filtrar(a, "dois")
    a.pg.press("input.ep-filtro", "Enter")
    a.pg.wait_for_timeout(300)
    assert a.envios == [] and _visiveis(a.estado()) == ["LA2"]


# ---------------------------------------------------------------- 5. as fichas e a contagem

def _fichas(m):
    return [f["primeiro"] for f in m["fichas"]]


def test_fichas_na_ordem_das_opcoes(demo, tmp_path, abrir):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf")
    vistos = []
    for sigla, esperado, cont in [("SP", ["SP"], 1), ("AC", ["AC", "SP"], 2), ("PI", ["AC", "PI", "SP"], 3)]:
        a.pg.check(f'input[name="ufs"][value="{sigla}"]')
        m = a.estado()
        vistos.append((_fichas(m), m["contagem"], m["legenda"]))
        assert _fichas(m) == [s + " " for s in esperado], vistos
        assert m["contagem"] == CONTAGEM[cont] and m["legenda"] == L_UFS + " " + CONTAGEM[cont]
    for f in m["fichas"]:
        s = f["primeiro"].strip()
        assert (f["tag"], f["classe"], f["texto"], f["filhos"]) == ("LI", "ep-ficha", s + " ×", 1), f
        assert f["botao"] == {**f["botao"], "type": "button", "classe": "ep-ficha-remover", "aria": "Desmarcar " + s,
                              "texto": "×", "disabled": False}, f
    a.pg.uncheck('input[name="ufs"][value="AC"]')                                  # desmarcar a opção tira a ficha
    m = a.estado()
    assert _fichas(m) == ["PI ", "SP "] and m["contagem"] == CONTAGEM[2]
    assert a.envios == [] and a.erros == []


def test_botao_da_ficha_desmarca(demo, tmp_path, abrir):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf")
    for sigla in ("AC", "PI", "SP"):
        a.pg.check(f'input[name="ufs"][value="{sigla}"]')
    _desmarcar(a, "PI")
    m = a.estado()
    assert _fichas(m) == ["AC ", "SP "] and m["contagem"] == CONTAGEM[2]
    assert [o["codigo"] for o in m["opcoes"] if o["checked"]] == ["AC", "SP"]
    assert m["foco"] == "ep-filtro"                                              # o foco não se perde: vai ao filtro
    _desmarcar(a, "AC")
    _desmarcar(a, "SP")
    m = a.estado()
    assert m["fichas"] == [] and m["contagem"] == CONTAGEM[0] and not any(o["checked"] for o in m["opcoes"])
    assert m["fichasAttr"]["caixa"]["height"] == 0                               # a lista vazia não ocupa espaço
    assert a.envios == [] and a.erros == []


def test_fichas_seguem_com_o_filtro_escondendo(demo, tmp_path, abrir):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf")
    for sigla in ("AC", "SP"):
        a.pg.check(f'input[name="ufs"][value="{sigla}"]')
    _filtrar(a, "rio")
    m = a.estado()
    assert _visiveis(m) == ["RJ", "RN", "RS"] and _fichas(m) == ["AC ", "SP "] and m["contagem"] == CONTAGEM[2]
    a.pg.check('input[name="ufs"][value="RN"]')
    m = a.estado()
    assert _fichas(m) == ["AC ", "RN ", "SP "] and m["contagem"] == CONTAGEM[3]


def test_fichas_dos_termos_com_o_codigo(demo, tmp_path, abrir):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=academico")
    a.pg.check('input[name="termos"][value="LB1"]')
    a.pg.check('input[name="termos"][value="LA1"]')
    m = a.estado()
    assert _fichas(m) == ["LA1 ", "LB1 "] and [f["botao"]["aria"] for f in m["fichas"]] == ["Desmarcar LA1", "Desmarcar LB1"]
    assert m["legenda"] == L_TERMOS + " (2 marcados)"


def _marcar(valores, nome="ufs"):
    def trocar(html):
        for v in valores:
            antes = f'name="{nome}" value="{v}"'
            assert html.count(antes) == 1
            html = html.replace(antes, antes + " checked")
        return html
    return trocar


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_opcoes_ja_marcadas_ao_abrir(demo, tmp_path, abrir, concessao):  # noqa: F811
    """Opções que já chegam marcadas (o navegador devolve o estado do formulário) aparecem nas fichas e na contagem ao abrir;
    sem concessão, o filtro e os botões das fichas ficam desativados."""
    a = abrir(_cliente(demo, tmp_path, concessao), f"{URL}?aba=busca&tipo=pipeline-uf", trocar=_marcar(["SP", "PI"]))
    m = a.estado()
    assert _fichas(m) == ["PI ", "SP "] and m["contagem"] == CONTAGEM[2]
    assert m["filtro"]["disabled"] == (not concessao)
    assert [f["botao"]["disabled"] for f in m["fichas"]] == [not concessao] * 2
    if not concessao:
        _desmarcar(a, "PI", force=True)
        m = a.estado()
        assert _fichas(m) == ["PI ", "SP "] and [o["codigo"] for o in m["opcoes"] if o["checked"]] == ["PI", "SP"]


@pytest.mark.parametrize("marcadas", [[], ["AC"], ["AC", "PI", "SP"], SIGLAS], ids=["zero", "uma", "tres", "todas"])
def test_contagem_por_quantidade(demo, tmp_path, abrir, marcadas):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=busca-web", trocar=_marcar(marcadas))
    m = a.estado()
    assert m["contagem"] == CONTAGEM[len(marcadas)] and _fichas(m) == [s + " " for s in marcadas]


# ---------------------------------------------------------------- 6. o envio

def test_envio_leva_so_os_campos_de_sempre(demo, tmp_path, abrir):  # noqa: F811
    cli = _cliente(demo, tmp_path)
    a = abrir(cli, f"{URL}?aba=busca&tipo=pipeline-uf")
    for sigla in ("SP", "AC", "PI"):
        a.pg.check(f'input[name="ufs"][value="{sigla}"]')
    _desmarcar(a, "PI")
    _filtrar(a, "rio")                                         # AC e SP escondidas, ainda marcadas
    a.pg.fill("#pu-limite", "2")
    a.pg.fill("#pu-custo", "0,5")
    with a.pg.expect_navigation():
        a.pg.click("section.ep-cartao button.botao[type=submit]")
    assert len(a.envios) == 1
    [campos] = a.envios
    assert campos == [("csrf", _csrf(cli)), ("comando", "pipeline-uf"), ("ufs", "AC"), ("ufs", "SP"), ("perfil", ""),
                      ("limite", "2"), ("max_custo", "0,5")], campos
    assert a.resposta.status_code == 200
    assert "python main.py pipeline-uf --banco vies" in _texto(a.resposta)


# ---------------------------------------------------------------- 7. sem JavaScript

@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", list(LISTA))
def test_sem_javascript_a_pagina_de_antes(demo, tmp_path, abrir, tipo, concessao):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path, concessao), f"{URL}?aba=busca&tipo={tipo}", js=False)
    m = a.estado()
    assert m["filtros"] == m["listas"] == m["contagens"] == 0 and "ep-com-filtro" not in m["classes"]
    assert m["legenda"] == LISTA[tipo][0]
    assert _visiveis(m) == LISTA[tipo][2] and m["rolagem"] is None               # todas as opções, sem rolagem própria


# ---------------------------------------------------------------- 8. aparência

@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", ["pipeline-uf", "academico"])
def test_aparencia(demo, tmp_path, abrir, largura, tema, concessao, tipo):  # noqa: F811
    _, nome, codigos = LISTA[tipo]
    marcadas = codigos[:]                                                        # todas marcadas: o maior número de fichas
    a = abrir(_cliente(demo, tmp_path, concessao), f"{URL}?aba=busca&tipo={tipo}", largura=largura, tema=tema,
              trocar=_marcar(marcadas, nome))
    m = a.estado()
    assert len(m["fichas"]) == len(codigos)
    r = m["rolagem"]
    assert r is not None and r["dentro"] and not r["contemFiltro"] and not r["contemFichas"], r   # só as opções rolam
    assert all(o["emSc"] for o in m["opcoes"])
    assert r["ch"] <= m["rem18"] + 0.5, (r, m["rem18"])
    if tipo == "pipeline-uf":
        assert r["sh"] > r["ch"], r                                              # 27 UFs: a área rola por dentro
    assert r["sw"] <= r["cw"] and m["fsw"] <= m["fcw"] and m["pagina"] <= 0, m["pagina"]
    fl = m["filtro"]["caixa"]["width"]
    assert abs(fl - min(m["rem24"], m["larguraF"])) <= 1, (fl, m["rem24"], m["larguraF"])
    fa = m["fichasAttr"]
    assert fa["sw"] <= fa["cw"]
    linhas = {round(f["caixa"]["top"]) for f in m["fichas"]}
    if tipo == "pipeline-uf":
        assert len(linhas) >= 2, linhas                                          # as fichas quebram em linhas
    for f in m["fichas"]:
        assert f["borda"] == m["acento"] and f["fundo"] == m["acentoFundo"], f
        assert f["raio"] >= f["caixa"]["height"] / 2 - 0.5 and f["fonte"] < m["fonteCorpo"], f      # pílula pequena
        assert f["caixa"]["left"] >= fa["caixa"]["left"] - 0.5 and f["caixa"]["right"] <= fa["caixa"]["right"] + 0.5, f
        b = f["botao"]["caixa"]
        assert b["width"] >= 24 and b["height"] >= 24, b                         # alvo mínimo do painel
    assert m["corContagem"] == m["suave"] and m["pesoContagem"] == "400" and m["linhasContagem"] == 1, m["linhasContagem"]
    assert a.erros == []


LONGO = ("inteligência artificial segurança pública viés algorítmico investigação criminal reconhecimento facial "
         "policiamento preditivo")


@pytest.mark.parametrize("largura, tema", TELAS)
def test_opcao_de_texto_longo_inteira_na_area_que_rola(demo, tmp_path, abrir, largura, tema):  # noqa: F811
    """Com mais opções do que cabem na área que rola (as 27 UFs) e uma delas de várias linhas, cada opção aparece inteira: a
    altura acompanha o texto, nunca se encolhe até a altura mínima para caber na área."""
    def trocar(html):
        assert html.count("<span>Acre</span>") == 1
        return html.replace("<span>Acre</span>", f"<span>{LONGO}</span>")
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf", largura=largura, tema=tema, trocar=trocar)
    m = a.estado()
    assert m["rolagem"] is not None and m["rolagem"]["sh"] > m["rolagem"]["ch"], m["rolagem"]
    for o in m["opcoes"]:
        assert o["sh"] <= o["ch"] + 1, o
    [ac] = [o for o in m["opcoes"] if o["codigo"] == "AC"]
    [al] = [o for o in m["opcoes"] if o["codigo"] == "AL"]
    if largura == 390:
        assert ac["ch"] > al["ch"] + 20, (ac, al)                               # várias linhas: mais alta que as outras


@pytest.mark.parametrize("largura", [1366, 390])
def test_opcoes_escondidas_nao_ocupam_espaco(demo, tmp_path, abrir, largura):  # noqa: F811
    a = abrir(_cliente(demo, tmp_path), f"{URL}?aba=busca&tipo=pipeline-uf", largura=largura)
    _filtrar(a, "rio")
    m = a.estado()
    assert _visiveis(m) == ["RJ", "RN", "RS"]
    assert m["rolagem"]["sh"] <= m["rolagem"]["ch"] + 1                          # três opções cabem sem rolar
