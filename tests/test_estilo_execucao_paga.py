"""Folha de estilo das páginas de execução paga: uma fonte própria em design/src, publicada em painel.css pelo gerador,
com as classes `ep-*` que só essas páginas usam e o botão desativado na mesma pílula, apagado."""
import re
from pathlib import Path

FONTE = Path("design/src/painel/38_execucao_paga.css")
PUBLICADA = Path("painel/static/painel.css")
TEMPLATES = ("execucao_paga_nova.html", "execucao_paga_previa.html", "execucao_paga_confirmacao.html",
             "execucao_paga_andamento.html", "execucao_paga_listagem.html")
CLASSES = ("ep-tetos", "ep-cartao", "ep-opcoes", "ep-opcao", "ep-termo", "ep-acoes", "ep-numeros",
           "ep-rotulo", "ep-cartao-codigo", "ep-codigo", "ep-dica", "ep-form-codigo", "ep-opcao-corpo", "ep-legenda",
           "ep-legenda-item", "ep-legenda-previa", "ep-situacao", "ep-bloqueado", "ep-grade", "ep-entrada", "ep-ajuda",
           "ep-tipos", "ep-quando", "ep-com-filtro", "ep-opcoes-lista", "ep-filtro", "ep-fichas", "ep-ficha", "ep-ficha-remover",
           "ep-contagem")
GANCHOS = ("ep-prompt",)   # classes só de marcação (sem regra própria), também exclusivas dessas páginas
# classes que só o script da Nova execução põe na página (nenhum modelo as escreve)
SO_DO_SCRIPT = ("ep-com-filtro", "ep-opcoes-lista", "ep-filtro", "ep-fichas", "ep-ficha", "ep-ficha-remover", "ep-contagem")


def _seletores(css):
    return set(re.findall(r"\.(ep-[a-z-]+)", css))


def test_fonte_existe_e_esta_publicada():
    fonte = FONTE.read_text(encoding="utf-8")
    publicada = PUBLICADA.read_text(encoding="utf-8")
    assert _seletores(fonte) == set(CLASSES)
    for regra in re.findall(r"[^{}]+\{[^{}]*\}", fonte):
        assert re.sub(r"\s+", " ", regra.strip()) in re.sub(r"\s+", " ", publicada), regra[:60]


def test_classes_so_nas_paginas_de_execucao_paga():
    for arq in sorted(Path("painel/templates").glob("*.html")):
        usadas = set(re.findall(r'class="[^"]*\b(ep-[a-z-]+)', arq.read_text(encoding="utf-8")))
        if arq.name in TEMPLATES:
            continue
        assert usadas == set(), arq.name
    juntas = "".join(Path("painel/templates", t).read_text(encoding="utf-8") for t in TEMPLATES)
    assert set(re.findall(r'class="[^"]*?\b(ep-[a-z-]+)', juntas)) | set(re.findall(r'class="[^"]*\s(ep-[a-z-]+)', juntas)) == (set(CLASSES) - set(SO_DO_SCRIPT)) | set(GANCHOS)


def test_botao_desativado_apagado_e_sem_sombra():
    fonte = re.sub(r"\s+", " ", FONTE.read_text(encoding="utf-8"))
    m = re.search(r"([^{}]*\.botao:disabled[^{}]*)\{([^{}]*)\}", fonte)
    assert m, "sem regra para o botão desativado"
    corpo = m.group(2)
    assert "cursor: not-allowed" in corpo and "box-shadow: none" in corpo and re.search(r"opacity: \.?\d", corpo)
    assert "border-radius" not in corpo                       # a pílula vem de .botao


def test_outras_paginas_nao_mudam():
    """As regras novas ficam presas às classes ep-*: nenhum seletor solto de elemento."""
    fonte = FONTE.read_text(encoding="utf-8")
    for seletor in re.findall(r"([^{}]+)\{", re.sub(r"/\*.*?\*/", "", fonte, flags=re.S)):
        for parte in seletor.split(","):
            assert ".ep-" in parte, parte.strip()



# ---------------- No navegador ----------------
import sys  # noqa: E402

import pytest  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_pagina_execucao_paga_nova import _montar, _entrar, _conceder  # noqa: E402

MEDIR_OPCOES = """() => [...document.querySelectorAll('label.ep-opcao')].map(l => {
  const c = l.querySelector('input[type=checkbox]');
  const a = l.getBoundingClientRect(), b = c.getBoundingClientRect(), e = getComputedStyle(l);
  return {topo: b.top - a.top - parseFloat(e.paddingTop) - parseFloat(e.borderTopWidth), altura: a.height, display: e.display};
})"""


def _paginas_com_css(demo, tmp_path):
    """O HTML da página Nova execução (Maria, com concessão), com a busca acadêmica e com a de literatura escolhidas (um
    tipo de busca por página), com o painel.css embutido no lugar dos links de folha de estilo."""
    cli, contas, ids, _ = _montar(demo, tmp_path)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    css = PUBLICADA.read_text(encoding="utf-8")
    paginas = []
    for caminho in ("/nova-execucao", "/nova-execucao?aba=busca&tipo=buscar-literatura"):
        r = cli.get(caminho)
        assert r.status_code == 200
        corpo = re.sub(r'<link[^>]+rel="stylesheet"[^>]*>', "", r.text)
        paginas.append(corpo.replace("</head>", "<style>" + css + "</style></head>", 1))
    return paginas


@pytest.mark.parametrize("largura", [1280, 390])
def test_caixa_de_marcar_no_alto_do_cartao_de_opcao(demo, tmp_path, largura):  # noqa: F811
    """A caixa de marcar fica no alto do cartão de opção, junto à primeira linha, e não no meio de um cartão alto (como o de um
    conjunto com a lista das consultas)."""
    from playwright.sync_api import sync_playwright
    medidas = []
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": largura, "height": 900})
        for pagina in _paginas_com_css(demo, tmp_path):
            pg.set_content(pagina)
            medidas += pg.evaluate(MEDIR_OPCOES)
        nav.close()
    assert len(medidas) == 5                                    # 3 termos e 2 conjuntos da configuração do teste
    assert any(m["altura"] > 1.8 * min(x["altura"] for x in medidas) for m in medidas)   # um cartão alto: o conjunto A
    for m in medidas:
        assert m["display"] == "flex"
        assert 0 <= m["topo"] <= 8, m
