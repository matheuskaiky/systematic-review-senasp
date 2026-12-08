"""Página "Nova execução", aba Busca: uma fileira de cartões, um por tipo de busca, e abaixo só o formulário do tipo
escolhido, com o seu único botão principal. A escolha vai no endereço (`?aba=busca&tipo=<comando>`), funciona sem
JavaScript e um link pode apontar para um tipo; qualquer outro valor cai na busca acadêmica, sem mensagem."""
import hashlib
import html
import re

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import _csrf, _postar, _texto
from test_cartoes_baixar_classificar import (B1, ENTRADA_BAIXAR, ENTRADA_CLASS, P1, VAZIO, W1, _espiar_leitura,
                                             _pagina as _pagina_estadual)
from test_formulario_triagem_painel import TRIAGEM
from test_formulario_estadual_painel import ESTADUAL
from test_nova_execucao_ux56 import TELAS, ROLAGEM, _html, _medir

URL = "/nova-execucao"

# (tipo, título do cartão e do <h2>, descrição), na ordem dos cartões; os quatro últimos só com a busca estadual
TIPOS = (
    ("academico", "Busca acadêmica (Google Scholar)", "Termos do cadastro no Google Acadêmico, por páginas de resultados."),
    ("buscar-literatura", "Busca de literatura na web", "Conjuntos de consultas na web, em busca de artigos e documentos."),
    ("busca-web", "Busca estadual na web", "Sites das secretarias estaduais, por UF, tecnologia e perfil."),
    ("pipeline-uf", "Busca, download e classificação por UF",
     "A busca estadual seguida do download e da classificação das páginas."),
    ("baixar", "Download das páginas", "Baixa as páginas das buscas estaduais concluídas."),
    ("classificar", "Classificação das páginas", "Classifica as páginas baixadas com o modelo de linguagem."),
)
TITULO = {t: titulo for t, titulo, _ in TIPOS}
ESTADUAIS = ("busca-web", "pipeline-uf", "baixar", "classificar")


def _nav(escolhido, estadual=True):
    """A navegação exata dos cartões: um link por tipo disponível, cada um na sua linha com recuo de dois espaços."""
    linhas = ['<nav class="ep-tipos" aria-label="Tipo de busca">']
    for t, titulo, descricao in TIPOS:
        if not estadual and t in ESTADUAIS:
            continue
        atual = ' aria-current="true"' if t == escolhido else ""
        linhas.append(f'  <a href="/nova-execucao?aba=busca&amp;tipo={t}"{atual}><strong>{titulo}</strong>'
                      f'<span>{descricao}</span></a>')
    linhas.append("</nav>")
    return "\n".join(linhas)


NAV_PADRAO = _nav("academico")


def _secoes(t):
    """Cada `<section class="cartao ep-cartao…">` da página, de `<section` até o `</section>` dela."""
    return [t[m.start():t.index("</section>", m.start()) + len("</section>")]
            for m in re.finditer(r'<section class="cartao ep-cartao[^"]*">', t)]


def _escolhido(t):
    """O tipo marcado na navegação (o único `aria-current` dentro dela)."""
    nav = re.search(r'<nav class="ep-tipos"[^>]*>(.*?)</nav>', t, re.S).group(1)
    return re.findall(r'tipo=([^"]+)" aria-current="true"', nav)


def _pagina(demo, tmp_path, estadual=ESTADUAL, triagem=TRIAGEM, concessao=True, execucoes=None):  # noqa: F811
    extra = {} if execucoes is None else {"execucoes": execucoes}
    cli, contas, ids, copia = _pagina_estadual(demo, tmp_path, concessao=concessao, triagem=triagem, estadual=estadual,
                                               **extra)
    return cli


# ---------------------------------------------------------------- 1. a navegação exata

@pytest.mark.parametrize("consulta, escolhido, estadual", [
    ("", "academico", True),
    ("?aba=busca", "academico", True),
    *[(f"?aba=busca&tipo={t}", t, True) for t, _, _ in TIPOS],
    *[(f"?tipo={t}", t, True) for t, _, _ in TIPOS],                         # sem `aba`, a aba Busca
    ("", "academico", False),
    ("?aba=busca&tipo=buscar-literatura", "buscar-literatura", False),
    *[(f"?aba=busca&tipo={t}", "academico", False) for t in ESTADUAIS],      # sem a busca estadual: volta à acadêmica
], ids=lambda v: str(v))
def test_navegacao_dos_tipos(demo, tmp_path, consulta, escolhido, estadual):  # noqa: F811
    cli = _pagina(demo, tmp_path, estadual=ESTADUAL if estadual else None)
    r = cli.get(URL + consulta)
    assert r.status_code == 200
    t = r.text
    nav = _nav(escolhido, estadual)
    assert t.count('<nav class="ep-tipos"') == 1 and nav in t
    assert t.count('aria-current="true"') == 2                                 # a aba Busca e o cartão escolhido
    assert t.count('<a href="/nova-execucao?aba=busca&amp;tipo=') == (6 if estadual else 2)
    # logo depois da barra da situação, e logo antes do formulário
    assert re.search(r'<section class="ep-situacao" aria-label="Execuções de busca">.*?</section>\s*'
                     + re.escape(nav) + r'\s*<section class="cartao ep-cartao">', t, re.S)


# ---------------------------------------------------------------- 2. um formulário só, o do tipo escolhido

# impressão digital de cada seção como era antes da escolha por cartões (todas na mesma página), já com os campos curtos
# na grade e as execuções de entrada em duas linhas (a data e a hora inteiras), com o código de proteção do formulário
# trocado por "{csrf}": a marcação do formulário escolhido não muda (o atributo `data-escolha` das listas longas fica de fora)
ANTES = {
    ("academico", True): "bb78f42edcae599b874b5f0987895e68d5ea60c6548946f55886d7961f451ce5",
    ("buscar-literatura", True): "71d4fc4b773a6a6eec792fa59c355646209f6af602e9a408fd30b7df09a21d9a",
    ("busca-web", True): "fb6535c69ce606c8711be344b061740b51b90844442222d75f4c5a52d89c1041",
    ("pipeline-uf", True): "5504493b84d00e294cd884f1b53a3f7e85b9c01a1f72ad8ef8157e447a6b3caf",
    ("baixar", True): "0bce574a8905db4e3c273d682cc6674e2b219985e6d39dceb1a891f55ef523a6",
    ("classificar", True): "3e81cb1a40225ed105825550f70c2aac26fe4dcca4b167612a9f95015dc87dac",
    ("academico", False): "58feef63fb340e43b16db975d698a4f390f4e4f0f4faeedf6bb945df63c22920",
    ("buscar-literatura", False): "00922ee1aa1492a91b91bc4fd848f0cb839f210a81f23cee31a0d5cb00f597b2",
    ("busca-web", False): "342b8e9eeccb4ccab4642db9c9ea4488d7657f6b78219914882a8307ecd25984",
    ("pipeline-uf", False): "1d6ec65f2cd772e6d3a3815b6da2a3ccf151137e21df204bb8bb163f2ba9a0bb",
    ("baixar", False): "f59f692d53265e0b4757ba5a299e21c1a41c79ccaaabc40e0b9d0e923394bb9d",
    ("classificar", False): "b1522e7ec9a7244f215240df37e6c5fe703616cbe11642765d31b25bcd972c29",
}


def _digital(secao, csrf):
    secao = secao.replace('<fieldset class="ep-opcoes" data-escolha>', '<fieldset class="ep-opcoes">')
    return hashlib.sha256(secao.replace(csrf, "{csrf}").encode("utf-8")).hexdigest()


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
@pytest.mark.parametrize("tipo", [t for t, _, _ in TIPOS])
def test_so_o_formulario_escolhido_e_igual_ao_de_antes(demo, tmp_path, tipo, concessao):  # noqa: F811
    cli = _pagina(demo, tmp_path, concessao=concessao)
    t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
    secoes = _secoes(t)
    assert len(secoes) == 1, [re.search(r"<h2>(.*?)</h2>", s).group(1) for s in secoes]
    [s] = secoes
    assert s.startswith('<section class="cartao ep-cartao ep-bloqueado">' if not concessao
                        else '<section class="cartao ep-cartao">')
    assert re.findall(r"<h2>(.*?)</h2>", s) == [TITULO[tipo]]
    assert re.findall(r'<input type="hidden" name="comando" value="([^"]*)">', t) == [tipo]
    assert len(re.findall(r'class="botao"', t.split("</h1>")[1].split("</main>")[0])) == 1   # um só botão principal
    for _, titulo, _ in TIPOS:
        if titulo != TITULO[tipo]:
            assert f"<h2>{titulo}</h2>" not in t, titulo
    assert _digital(s, _csrf(cli)) == ANTES[(tipo, concessao)]


# ---------------------------------------------------------------- 3. valores fora do contrato

@pytest.mark.parametrize("consulta", [
    "?aba=busca",
    "?aba=busca&tipo=",
    "?aba=busca&tipo=%20%20%20",
    "?aba=busca&tipo=ACADEMICO",
    "?aba=busca&tipo=BAIXAR",
    "?aba=busca&tipo=%20baixar",
    "?aba=busca&tipo=baixar%20",
    "?aba=busca&tipo=baixar%09",
    "?aba=busca&tipo=x",
    "?aba=busca&tipo=triar-escopo",
    "?aba=busca&tipo=matriz-buscar-documentos",
    "?aba=busca&tipo=baixar&tipo=classificar",
    "?aba=busca&tipo=baixar&tipo=baixar",
    "?aba=busca&tipo=academico&tipo=academico",
    "?aba=busca&tipo=" + "b" * 5000,
    "?aba=busca&tipo=%C3%A9%00%FF",
    "?aba=busca&tipo=%3Cscript%3E",
    "?aba=busca&Tipo=baixar",
    "?aba=busca&tipo[]=baixar",
], ids=lambda v: v[:60])
def test_tipo_fora_do_contrato_vira_a_busca_academica(demo, tmp_path, consulta):  # noqa: F811
    cli = _pagina(demo, tmp_path)
    r = cli.get(URL + consulta)
    assert r.status_code == 200
    assert NAV_PADRAO in r.text and _escolhido(r.text) == ["academico"]
    assert r.text == cli.get(URL + "?aba=busca&tipo=academico").text          # nenhuma mensagem a mais


@pytest.mark.parametrize("tipo", ESTADUAIS)
def test_tipo_estadual_sem_a_busca_estadual(demo, tmp_path, tipo):  # noqa: F811
    cli = _pagina(demo, tmp_path, estadual=None)
    r = cli.get(f"{URL}?aba=busca&tipo={tipo}")
    assert r.status_code == 200 and _nav("academico", False) in r.text
    assert r.text == cli.get(URL).text
    assert [re.search(r"<h2>(.*?)</h2>", s).group(1) for s in _secoes(r.text)] == [TITULO["academico"]]


# ---------------------------------------------------------------- 4. a aba Triagem e a página sem triagem

@pytest.mark.parametrize("consulta", ["?aba=triagem&tipo=baixar", "?tipo=classificar&aba=triagem", "?aba=triagem&tipo=x"])
def test_aba_triagem_ignora_o_tipo(demo, tmp_path, consulta):  # noqa: F811
    cli = _pagina(demo, tmp_path)
    t = cli.get(URL + consulta).text
    assert "ep-tipos" not in t and 'aria-label="Tipo de busca"' not in t
    assert [re.search(r"<h2>(.*?)</h2>", s).group(1) for s in _secoes(t)] == ["Triagem de escopo",
                                                                            "Índice semântico dos artigos"]
    assert t == cli.get(URL + "?aba=triagem").text


@pytest.mark.parametrize("consulta, escolhido", [("", "academico"), ("?aba=busca&tipo=pipeline-uf", "pipeline-uf"),
                                                 ("?aba=triagem&tipo=baixar", "baixar")])
def test_sem_triagem_a_navegacao_aparece_sem_abas(demo, tmp_path, consulta, escolhido):  # noqa: F811
    """Sem triagem não há aba Triagem: `aba=triagem` vale como Busca e o tipo pedido é atendido."""
    cli = _pagina(demo, tmp_path, triagem=None)
    t = cli.get(URL + consulta).text
    assert _nav(escolhido) in t and 'class="abas' not in t
    assert [re.search(r"<h2>(.*?)</h2>", s).group(1) for s in _secoes(t)] == [TITULO[escolhido]]


# ---------------------------------------------------------------- 5. sem concessão

@pytest.mark.parametrize("tipo", ["academico", "baixar", "classificar"])
def test_sem_concessao_a_navegacao_continua_com_links(demo, tmp_path, tipo):  # noqa: F811
    cli = _pagina(demo, tmp_path, concessao=False)
    t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
    assert 'id="execucao-bloqueada"' in t and _nav(tipo) in t
    assert re.findall(r'<section class="cartao ep-cartao[^"]*">', t) == ['<section class="cartao ep-cartao ep-bloqueado">']
    nav = re.search(r'<nav class="ep-tipos".*?</nav>', t, re.S).group(0)
    assert "disabled" not in nav and "ep-bloqueado" not in nav and "tabindex" not in nav


# ---------------------------------------------------------------- 6. leituras das execuções de entrada

@pytest.mark.parametrize("consulta, esperadas", [
    ("", []),
    ("?aba=busca&tipo=academico", []),
    ("?aba=busca&tipo=buscar-literatura", []),
    ("?aba=busca&tipo=busca-web", []),
    ("?aba=busca&tipo=pipeline-uf", []),
    ("?aba=busca&tipo=baixar", [ENTRADA_BAIXAR]),
    ("?aba=busca&tipo=classificar", [ENTRADA_CLASS]),
    ("?aba=busca&tipo=baixar&tipo=baixar", []),
    ("?aba=busca&tipo=x", []),
    ("?aba=triagem", []),
    ("?aba=triagem&tipo=baixar", []),
    ("?aba=triagem&tipo=classificar", []),
], ids=lambda v: str(v))
def test_le_as_entradas_so_do_tipo_escolhido(demo, tmp_path, monkeypatch, consulta, esperadas):  # noqa: F811
    chamadas = _espiar_leitura(monkeypatch)
    cli = _pagina(demo, tmp_path)
    chamadas.clear()
    assert cli.get(URL + consulta).status_code == 200
    assert chamadas == esperadas


@pytest.mark.parametrize("tipo", ["baixar", "classificar"])
def test_sem_entrada_sem_busca_estadual_nenhuma_leitura(demo, tmp_path, monkeypatch, tipo):  # noqa: F811
    chamadas = _espiar_leitura(monkeypatch)
    cli = _pagina(demo, tmp_path, estadual=None)
    chamadas.clear()
    assert cli.get(f"{URL}?aba=busca&tipo={tipo}").status_code == 200 and chamadas == []


@pytest.mark.parametrize("tipo, legenda, runs", [
    ("baixar", "Execuções de entrada (buscas estaduais concluídas; marque ao menos uma)", (W1, P1)),
    ("classificar", "Execuções de entrada (downloads concluídos; marque ao menos uma)", (B1, P1)),
])
@pytest.mark.parametrize("vazio", [False, True], ids=["com-entradas", "sem-entradas"])
def test_lista_de_entrada_do_tipo_escolhido(demo, tmp_path, tipo, legenda, runs, vazio):  # noqa: F811
    cli = _pagina(demo, tmp_path, execucoes=() if vazio else None)
    secoes = _secoes(cli.get(f"{URL}?aba=busca&tipo={tipo}").text)
    assert len(secoes) == 1, len(secoes)
    [s] = secoes
    if vazio:
        assert VAZIO in s and 'name="de"' not in s and legenda not in s
    else:
        assert VAZIO not in s and legenda in s
        assert re.findall(r'name="de" value="([^"]+)"', s) == list(runs)


# ---------------------------------------------------------------- 7. cada formulário ainda leva à sua prévia

PREENCHER = {
    "academico": [("termos", "LA1"), ("paginas", "1")],
    "buscar-literatura": [("conjunto", "A")],
    "busca-web": [("ufs", "PI"), ("limite", "2")],
    "pipeline-uf": [("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")],
    "baixar": [("de", W1), ("ufs", "PI"), ("limite", "2")],
    "classificar": [("de", B1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")],
}


@pytest.mark.parametrize("tipo", [t for t, _, _ in TIPOS])
def test_formulario_escolhido_chega_a_previa(demo, tmp_path, monkeypatch, tipo):  # noqa: F811
    from test_previa_execucao_paga import _estimativa
    cli, contas, ids, copia = _pagina_estadual(demo, tmp_path, estimar=lambda a: _estimativa(1, 0.01))
    t = cli.get(f"{URL}?aba=busca&tipo={tipo}").text
    secoes = _secoes(t)
    assert len(secoes) == 1, len(secoes)
    [s] = secoes
    assert '<form method="post" action="/nova-execucao">' in s
    [comando] = re.findall(r'<input type="hidden" name="comando" value="([^"]*)">', s)
    for nome, _ in PREENCHER[tipo]:
        assert f'name="{nome}"' in s, nome                                       # o campo está no formulário mostrado
    r = _postar(cli, [("comando", comando)] + PREENCHER[tipo])
    assert r.status_code == 200, _texto(r)[:400]
    assert f"python main.py {tipo} --banco vies" in _texto(r)


# ---------------------------------------------------------------- 8. folha de estilo

def test_regras_da_navegacao_na_fonte():
    from pathlib import Path
    fonte = re.sub(r"\s+", " ", Path("design/src/painel/38_execucao_paga.css").read_text(encoding="utf-8"))
    assert re.search(r"\.ep-tipos[^{]*\{[^}]*grid-template-columns: repeat\(auto-fill, minmax\(min\(100%, 18rem\), 1fr\)\)",
                     fonte)
    assert re.search(r"\.ep-tipos a:hover[^{]*\{[^}]*border-color: var\(--acento\)", fonte)          # passar o mouse
    assert "@media" not in fonte                                                # sem regra de largura própria
    assert "outline: none" not in fonte and "outline:none" not in fonte and "outline: 0" not in fonte


# ---------------------------------------------------------------- no navegador

MEDIR_TIPOS = """() => { const cor = v => { const s = document.createElement('span'); s.style.color = 'var(' + v + ')';
    document.body.appendChild(s); const c = getComputedStyle(s).color; s.remove(); return c; };
  const fundo = v => { const s = document.createElement('span'); s.style.backgroundColor = 'var(' + v + ')';
    document.body.appendChild(s); const c = getComputedStyle(s).backgroundColor; s.remove(); return c; };
  const nav = document.querySelector('nav.ep-tipos'), form = document.querySelector('.ep-cartao');
  if (!nav) return null;
  const corpo = getComputedStyle(document.body);
  return {acento: cor('--acento'), acentoFundo: fundo('--acento-fundo'), suave: cor('--texto-suave'), texto: cor('--texto'),
    corCorpo: corpo.color, folga: form.getBoundingClientRect().top - nav.getBoundingClientRect().bottom,
    rolagem: """ + ROLAGEM + """, cartoes: [...nav.querySelectorAll(':scope > a')].map(a => {
      const r = a.getBoundingClientRect(), e = getComputedStyle(a), t = a.querySelector('strong'), d = a.querySelector('span');
      return {atual: a.getAttribute('aria-current') === 'true', top: Math.round(r.top), left: Math.round(r.left),
        right: r.right, borda: e.borderTopColor, fundo: e.backgroundColor, largBorda: e.borderTopWidth,
        corTitulo: getComputedStyle(t).color, corDesc: getComputedStyle(d).color,
        fonteTitulo: parseFloat(getComputedStyle(t).fontSize), fonteDesc: parseFloat(getComputedStyle(d).fontSize),
        sw: a.scrollWidth, cw: a.clientWidth, sublinhado: e.textDecorationLine};
    })}; }"""


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("tipo", ["academico", "pipeline-uf", "classificar"])
def test_cartoes_dos_tipos_no_navegador(demo, tmp_path, largura, tema, tipo):  # noqa: F811
    cli = _pagina(demo, tmp_path)
    m = _medir(_html(cli, f"{URL}?aba=busca&tipo={tipo}"), largura, tema, MEDIR_TIPOS)
    assert m is not None, "sem a navegação dos tipos"
    cs = m["cartoes"]
    assert len(cs) == 6 and [c["atual"] for c in cs] == [t == tipo for t, _, _ in TIPOS], m
    if largura == 1366:                                                           # três por fileira
        assert cs[0]["top"] == cs[1]["top"] == cs[2]["top"] < cs[3]["top"], cs
        assert cs[3]["top"] == cs[4]["top"] == cs[5]["top"] and cs[0]["left"] == cs[3]["left"], cs
    else:                                                                         # um por fileira
        assert len({c["left"] for c in cs}) == 1 and [c["top"] for c in cs] == sorted({c["top"] for c in cs}), cs
    for c in cs:
        if c["atual"]:
            assert c["borda"] == m["acento"] and c["fundo"] == m["acentoFundo"], c
        else:
            assert c["borda"] != m["acento"] and c["fundo"] != m["acentoFundo"], c
        assert c["largBorda"] == "1px", c
        assert c["corTitulo"] == m["corCorpo"] and c["corDesc"] == m["suave"] and c["fonteDesc"] < c["fonteTitulo"], c
        assert c["sw"] <= c["cw"] and c["sublinhado"] == "none", c
    assert m["folga"] >= 16 - 0.5, m
    assert m["rolagem"] <= 0, m


# a cor em rgba pelo canvas (que normaliza qualquer notação), para ler a transparência
ALFA = """const alfa = c => { const x = document.createElement('canvas').getContext('2d'); x.fillStyle = '#010203';
    x.fillStyle = c; const v = x.fillStyle; if (v === '#010203' && !/^#010203$/i.test(c)) return null;
    if (v.startsWith('#')) return 1;
    const m = v.match(/rgba?\\(([^)]*)\\)/); if (!m) return null; const p = m[1].split(',');
    return p.length > 3 ? parseFloat(p[3]) : 1; };"""

MEDIR_FOCO = """() => { """ + ALFA + """
  const a = document.activeElement, e = getComputedStyle(a);
  const partes = t => { const r = []; let n = 0, i0 = 0;
    for (let i = 0; i < t.length; i++) { if (t[i] === '(') n++; else if (t[i] === ')') n--;
      else if (t[i] === ',' && n === 0) { r.push(t.slice(i0, i).trim()); i0 = i + 1; } }
    r.push(t.slice(i0).trim()); return r; };
  const sombras = e.boxShadow === 'none' ? [] : partes(e.boxShadow).map(sh => {
    const cor = (sh.match(/(rgba?\\([^)]*\\)|color\\([^)]*\\)|oklch\\([^)]*\\)|#[0-9a-f]+)/i) || [''])[0];
    const nums = sh.replace(cor, '').replace('inset', '').trim().split(/\\s+/).map(parseFloat);
    return {alfa: alfa(cor), desfoque: nums[2] || 0, espalhamento: nums[3] || 0};
  });
  return {dentro: !!a.closest('nav.ep-tipos'), href: a.getAttribute('href'), estilo: e.outlineStyle,
          largura: parseFloat(e.outlineWidth), alfaContorno: alfa(e.outlineColor), sombras}; }"""


def _foco_visivel(v):
    """Contorno (estilo, largura de 1px ou mais e cor não transparente) ou uma sombra não transparente que se espalha ou
    se desfoca."""
    contorno = v["estilo"] != "none" and v["largura"] >= 1 and (v["alfaContorno"] or 0) > 0
    sombra = any((s["alfa"] or 0) > 0 and (s["desfoque"] > 0 or s["espalhamento"] > 0) for s in v["sombras"])
    return contorno or sombra


@pytest.mark.parametrize("largura, tema", TELAS)
def test_foco_do_teclado_visivel_nos_cartoes(demo, tmp_path, largura, tema):  # noqa: F811
    from playwright.sync_api import sync_playwright
    cli = _pagina(demo, tmp_path)
    pagina = _html(cli, f"{URL}?aba=busca&tipo=baixar")
    with sync_playwright() as p:
        nav = p.chromium.launch()
        try:
            pg = nav.new_page(viewport={"width": largura, "height": 900 if largura > 500 else 844}, color_scheme=tema)
            pg.set_content(pagina)
            vistos = []
            for _ in range(250):
                pg.keyboard.press("Tab")
                m = pg.evaluate(MEDIR_FOCO)
                if m["dentro"]:
                    vistos.append(m)
                    if len(vistos) == 6:
                        break
                elif vistos:
                    break
        finally:
            nav.close()
    assert [v["href"] for v in vistos] == [html.unescape(f"/nova-execucao?aba=busca&amp;tipo={t}") for t, _, _ in TIPOS]
    for v in vistos:
        assert _foco_visivel(v), v


MEDIR_LADRILHO = """() => { const ler = (prop, v) => { const s = document.createElement('span'); s.style[prop] = 'var(' + v + ')';
    document.body.appendChild(s); const c = getComputedStyle(s)[prop]; s.remove(); return c; };
  const cartoes = [...document.querySelectorAll('nav.ep-tipos > a')];
  if (!cartoes.length) return null;
  return {borda: ler('borderTopColor', '--borda'), superficie: ler('backgroundColor', '--superficie'),
    raio: ler('borderTopLeftRadius', '--raio'), acento: ler('borderTopColor', '--acento'),
    cartoes: cartoes.map(a => { const e = getComputedStyle(a);
      return {atual: a.getAttribute('aria-current') === 'true', borda: e.borderTopColor, fundo: e.backgroundColor,
              raio: e.borderTopLeftRadius};
    })}; }"""


@pytest.mark.parametrize("largura, tema", TELAS)
def test_cartoes_nao_escolhidos_e_passar_o_mouse(demo, tmp_path, largura, tema):  # noqa: F811
    """Os cartões não escolhidos têm a borda, o fundo e o raio do painel; passar o mouse num deles leva a borda ao acento, e
    o escolhido continua com o acento."""
    from playwright.sync_api import sync_playwright
    cli = _pagina(demo, tmp_path)
    pagina = _html(cli, f"{URL}?aba=busca&tipo=pipeline-uf")
    with sync_playwright() as p:
        nav = p.chromium.launch()
        try:
            pg = nav.new_page(viewport={"width": largura, "height": 900 if largura > 500 else 844}, color_scheme=tema)
            pg.set_content(pagina)
            pg.mouse.move(0, 0)
            antes = pg.evaluate(MEDIR_LADRILHO)
            assert antes is not None, "sem a navegação dos tipos"
            pg.hover('nav.ep-tipos > a[href$="tipo=baixar"]')
            depois = pg.evaluate(MEDIR_LADRILHO)
        finally:
            nav.close()
    assert [c["atual"] for c in antes["cartoes"]] == [t == "pipeline-uf" for t, _, _ in TIPOS]
    for c in antes["cartoes"]:
        assert c["raio"] == antes["raio"], (c, antes["raio"])
        if not c["atual"]:
            assert c["borda"] == antes["borda"] and c["fundo"] == antes["superficie"], (c, antes)
    sob = depois["cartoes"][4]                                                   # o do download, sob o mouse
    assert not sob["atual"] and sob["borda"] == depois["acento"], sob
    assert depois["cartoes"][3]["borda"] == depois["acento"]                      # o escolhido segue com o acento
    for i, c in enumerate(depois["cartoes"]):
        if i not in (3, 4):
            assert c["borda"] == depois["borda"], c                               # os outros não mudam
