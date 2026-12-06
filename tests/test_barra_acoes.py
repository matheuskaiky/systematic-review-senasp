"""Barra de ações (UX-29): toda linha com dois ou mais botões-link vira uma pílula longa da largura do conteúdo, em trilho --fill, com
um só botão principal; os demais ficam transparentes sobre o trilho e ganham fundo --fill-2 ao passar o mouse. A barra de vistas do
topo (Artigos, Triar artigos, Matriz...) ocupa a mesma largura, com a vista aberta sobre --superficie; os segmentos não abertos de
todo controle segmentado ganham fundo --fill-2 ao passar o mouse. Na impressão a barra some."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401
from test_painel_acessibilidade import _hex, _temas, contraste  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"

# (template, textos dos botões na ordem; o primeiro é o principal)
BARRAS = [
    ("literatura.html", ["Continuar a triagem", "Ver todos os artigos", "Fluxo PRISMA"]),
    ("_literatura_secoes.html", ["Baixar no modelo padrão", "Baixar no modelo do projeto"]),
    ("fila_vazia.html", ["Ver todos os achados", "Ver por estado"]),
    ("triagem_vazia.html", ["Ver o fluxo PRISMA", "Ver os incluídos (texto completo)"]),
    ("admin_grupo.html", ["Editar permissões", "Comparar com uma referência"]),
    ("execucao_paga_confirmacao.html", ["Acompanhar o andamento", "Ver as execuções"]),
    ("execucao_paga_confirmacao.html", ["Acompanhar o andamento", "Ver as execuções"]),
    ("matriz_pendentes.html", ["Baixar a planilha", "Enviar PDFs em lote"]),
    ("execucao_paga_listagem.html", ["Voltar para Nova execução"]),
]
_P = re.compile(r"<p\b([^>]*)>(.*?)</p>", re.S)
_BOTAO = re.compile(r'<a\b[^>]*\bclass="(botao[^"]*)"[^>]*>([^<{]*)')


def _paragrafos():
    for arq in sorted(TEMPLATES.glob("*.html")):
        for m in _P.finditer(arq.read_text(encoding="utf-8")):
            yield arq.name, m.group(1), _BOTAO.findall(m.group(2))


def test_toda_linha_de_botoes_e_uma_barra():
    """Regra para as linhas de hoje e as futuras: um parágrafo com dois ou mais botões-link tem a classe barra-acoes."""
    soltas = [(a, [t.strip() for _, t in b]) for a, attrs, b in _paragrafos()
              if len(b) >= 2 and "barra-acoes" not in re.findall(r'class="([^"]*)"', attrs + 'class=""')[0].split()]
    assert soltas == []


def test_as_cinco_barras_de_hoje():
    achadas = [(a, list(dict.fromkeys(re.sub(r"\s*\($", "", t.strip()) for _, t in b)))
               for a, attrs, b in _paragrafos() if "barra-acoes" in attrs]
    assert sorted(achadas) == sorted(BARRAS)


@pytest.mark.parametrize("arquivo, textos", [x for x in BARRAS if x[1][0] != "Continuar a triagem"])
def test_um_so_principal_e_ele_vem_primeiro(arquivo, textos):
    """As barras sem condição dentro do parágrafo; a barra de navegação da Literatura é conferida na página, nos três estados."""
    for a, attrs, b in _paragrafos():
        if a == arquivo and "barra-acoes" in attrs and b[0][1].strip().startswith(textos[0]):
            classes = [c.split() for c, _ in b]
            assert classes[0] == ["botao"], classes
            assert all(c == ["botao", "secundario"] for c in classes[1:]), classes
            return
    pytest.fail(f"barra não achada em {arquivo}")


def _barras_da_pagina(html):
    """[[(classes, texto)]] de cada p.barra-acoes da página, na ordem em que aparecem."""
    return [[(c.split(), t.strip()) for c, t in _BOTAO.findall(m.group(2))]
            for m in _P.finditer(html) if "barra-acoes" in m.group(1)]


@pytest.fixture
def clientes_literatura(demo, tmp_path):  # noqa: F811
    from test_matriz_painel import _montar
    clis, _ = _montar(demo, tmp_path)
    return clis


# (cliente, sem pendentes?, textos da barra de navegação na ordem; o primeiro é o único principal)
ESTADOS = [
    ("Administrador", False, ["Continuar a triagem (", "Ver todos os artigos", "Fluxo PRISMA"]),
    ("Administrador", True, ["Ver todos os artigos", "Fluxo PRISMA"]),
    ("Leitor", False, ["Ver todos os artigos", "Fluxo PRISMA"]),
]


@pytest.mark.parametrize("cliente, sem_pendentes, textos", ESTADOS)
def test_um_so_principal_em_cada_estado_da_literatura(clientes_literatura, monkeypatch, cliente, sem_pendentes, textos):
    """Sem "Continuar a triagem" (nenhum artigo pendente, ou quem não pode triar), o primeiro botão que aparece vira o principal."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    if sem_pendentes:
        original = LeituraPainelSQLite.contagem_triagem
        monkeypatch.setattr(LeituraPainelSQLite, "contagem_triagem", lambda self: {**original(self), "pendentes": 0})
    r = clientes_literatura[cliente].get("/literatura")
    assert r.status_code == 200
    navegacao = [b for b in _barras_da_pagina(r.text) if any(t == "Fluxo PRISMA" for _, t in b)]
    assert len(navegacao) == 1
    barra = navegacao[0]
    assert [t if not t.startswith("Continuar a triagem (") else "Continuar a triagem (" for _, t in barra] == textos
    assert barra[0][0] == ["botao"] and all(c == ["botao", "secundario"] for c, _ in barra[1:]), barra


def test_catalogo_guarda_a_classe_da_impressao():
    h = (TEMPLATES / "_literatura_secoes.html").read_text(encoding="utf-8")
    assert '<p class="acoes-texto barra-acoes"><a class="botao" href="/literatura/catalogo.xlsx?modelo=professor">' in h


@pytest.mark.parametrize("indice", [0, 1])
@pytest.mark.parametrize("frente", ["--texto", "--texto-suave"])
def test_contraste_sobre_o_fundo_do_mouse(indice, frente):
    tema = _temas()[indice]
    assert contraste(_hex(f"var({frente})", tema["tokens"]), _hex("var(--fill-2)", tema["tokens"])) >= 4.5


# ---------------------------------------------------------------- no navegador

SONDA = """v => { const e = document.createElement('span'); e.style.background = 'var(' + v + ')'; document.body.appendChild(e);
  const c = getComputedStyle(e).backgroundColor; e.remove(); return c; }"""
MEDIR_BARRA = """sel => {
  const b = document.querySelector(sel); if (!b) return null;
  const pai = b.parentElement, cp = getComputedStyle(pai), cb = getComputedStyle(b);
  const largura_pai = pai.getBoundingClientRect().width - parseFloat(cp.paddingLeft) - parseFloat(cp.paddingRight)
    - parseFloat(cp.borderLeftWidth) - parseFloat(cp.borderRightWidth);
  const r = b.getBoundingClientRect();
  const itens = [...b.children].map(a => { const s = getComputedStyle(a), q = a.getBoundingClientRect();
    return { texto: a.textContent.trim(), fundo: s.backgroundColor, imagem: s.backgroundImage, borda: s.borderTopColor, sombra: s.boxShadow, cor: s.color,
             altura: q.height, direita: q.right, topo: q.top, classes: a.className, atual: a.getAttribute('aria-current') }; });
  return { largura: r.width, largura_pai, altura: r.height, direita: r.right, raio: parseFloat(cb.borderTopLeftRadius),
           fundo: cb.backgroundColor, padding: cb.paddingTop, quebra: cb.flexWrap, itens,
           rolagem_pagina: document.documentElement.scrollWidth > window.innerWidth };
}"""


def _abrir(navegador, caminho, largura, tema, midia="screen"):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": 900}, color_scheme=tema)
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + caminho, wait_until="networkidle").status == 200
    pg.emulate_media(media=midia)
    return ctx, pg


@pytest.mark.parametrize("tema", ["light", "dark"])
@pytest.mark.parametrize("largura", [1440, 390])
def test_barra_da_literatura_no_navegador(navegador, tema, largura):  # noqa: F811
    ctx, pg = _abrir(navegador, "/literatura", largura, tema)
    fill, fill2, texto, suave = (pg.evaluate(SONDA, v) for v in ("--fill", "--fill-2", "--texto", "--texto-suave"))
    texto_cor = pg.evaluate("""v => { const e = document.createElement('span'); e.style.color = 'var(' + v + ')'; document.body.append(e);
      const c = getComputedStyle(e).color; e.remove(); return c; }""", "--texto")
    m = pg.evaluate(MEDIR_BARRA, "main p.barra-acoes")
    assert m is not None
    assert abs(m["largura"] - m["largura_pai"]) <= 1, m                 # da largura do conteúdo
    assert m["raio"] >= m["altura"] / 2 - 1, m                          # pílula
    assert m["fundo"] == fill and m["padding"] == "3px" and m["quebra"] == "nowrap", m
    assert m["rolagem_pagina"] is False, m
    textos = [i["texto"] for i in m["itens"]]
    assert textos[1:] == ["Ver todos os artigos", "Fluxo PRISMA"] and textos[0].startswith("Continuar a triagem ("), textos
    assert len({round(i["topo"]) for i in m["itens"]}) == 1, m           # uma linha só
    assert len({round(i["altura"]) for i in m["itens"]}) == 1, m
    if largura == 1440:                                                 # os botões preenchem o trilho
        assert abs(m["itens"][-1]["direita"] - (m["direita"] - 3)) <= 1, m
    for i in m["itens"][1:]:
        assert i["fundo"] == "rgba(0, 0, 0, 0)" and i["imagem"] == "none" and i["borda"] == "rgba(0, 0, 0, 0)" and i["sombra"] == "none", i
        assert i["cor"] == pg.evaluate("""() => { const e = document.createElement('span'); e.style.color = 'var(--texto-suave)';
          document.body.append(e); const c = getComputedStyle(e).color; e.remove(); return c; }"""), i
    assert "linear-gradient" in m["itens"][0]["imagem"], m              # o principal continua cheio, com o aro (D197)
    if largura == 1440:
        pg.hover("main p.barra-acoes a.secundario >> nth=0")
        pg.wait_for_timeout(600)
        h = pg.evaluate(MEDIR_BARRA, "main p.barra-acoes")["itens"][1]
        assert h["fundo"] == fill2 and h["cor"] == texto_cor and h["borda"] == "rgba(0, 0, 0, 0)", h
    ctx.close()
    assert fill != fill2 and texto and suave


@pytest.mark.parametrize("tema", ["light", "dark"])
@pytest.mark.parametrize("largura", [1440, 390])
def test_vistas_da_largura_do_conteudo(navegador, tema, largura):  # noqa: F811
    ctx, pg = _abrir(navegador, "/literatura/artigos", largura, tema)
    superficie, fill, fill2 = (pg.evaluate(SONDA, v) for v in ("--superficie", "--fill", "--fill-2"))
    m = pg.evaluate(MEDIR_BARRA, "main nav.abas.vistas")
    assert m is not None
    assert [i["texto"] for i in m["itens"]][:2] == ["Artigos", "Triar artigos"], m
    assert abs(m["largura"] - m["largura_pai"]) <= 1, m
    assert m["fundo"] == fill and m["rolagem_pagina"] is False, m
    atual = [i for i in m["itens"] if i["atual"] == "page"]
    assert [i["texto"] for i in atual] == ["Artigos"] and atual[0]["fundo"] == superficie, m
    if largura == 1440:
        assert abs(m["itens"][-1]["direita"] - (m["direita"] - 3)) <= 1, m
        pg.hover("main nav.abas.vistas a:not([aria-current]) >> nth=0")
        pg.wait_for_timeout(600)
        h = pg.evaluate(MEDIR_BARRA, "main nav.abas.vistas")["itens"][1]
        assert h["fundo"] == fill2, h
        pg.hover("main nav.abas.vistas a[aria-current] >> nth=0")
        pg.wait_for_timeout(600)
        assert pg.evaluate(MEDIR_BARRA, "main nav.abas.vistas")["itens"][0]["fundo"] == superficie
    ctx.close()


@pytest.mark.parametrize("tema", ["light", "dark"])
def test_mouse_no_mostrar_da_matriz(navegador, tema):  # noqa: F811
    ctx, pg = _abrir(navegador, "/literatura/matriz", 1440, tema)
    fill2 = pg.evaluate(SONDA, "--fill-2")
    pg.hover(".matriz-mostrar a:not([aria-current]) >> nth=0")
    pg.wait_for_timeout(600)
    fundo = pg.evaluate("() => getComputedStyle(document.querySelector('.matriz-mostrar a:not([aria-current]):hover')).backgroundColor")
    ctx.close()
    assert fundo == fill2


def test_barra_some_na_impressao(navegador):  # noqa: F811
    ctx, pg = _abrir(navegador, "/literatura", 1440, "light", midia="print")
    exibicao = pg.evaluate("() => [...document.querySelectorAll('main p.barra-acoes')].map(p => getComputedStyle(p).display)")
    ctx.close()
    assert exibicao and set(exibicao) == {"none"}, exibicao
