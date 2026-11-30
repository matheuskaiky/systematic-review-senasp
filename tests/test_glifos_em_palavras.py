"""Glifo de texto nao carrega significado: o estado e dito pela palavra. Nenhum selo, legenda, rotulo, opcao ou marca de lista
das paginas usa os glifos de estado (◆ ● ○ ◐ ▣ ◇ ✔ ✓ ✕ ✗ ⚠ ▲ ▼ ◔ ★ ⇄ ≈ ▽); a seta entre as fases do PRISMA e desenhada pelo CSS. Os
glifos dentro dos graficos SVG ficam para o item dos graficos."""
import re
from pathlib import Path

import pytest

from test_painel import demo  # noqa: F401
from test_alvos_minimos import navegador, PAGINAS, ENTRADA  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "painel" / "templates"
GLIFOS = "◆●○◐▣◇✔✓✕✗⚠▲▼◔★⇄≈▽"
PADRAO = re.compile(f"[{GLIFOS}]")

# texto visivel da <main> fora dos <svg> (os rotulos dos graficos sao de outro item)
TEXTO = """() => {
  const main = document.querySelector('main') || document.body;
  const andar = document.createTreeWalker(main, NodeFilter.SHOW_TEXT, { acceptNode: n =>
    n.parentElement.closest('svg, script, style, template') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
  const partes = []; let n;
  while ((n = andar.nextNode())) {
    const e = n.parentElement; const cs = getComputedStyle(e);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    if (/[""" + GLIFOS + """]/.test(n.textContent)) partes.push((e.className || e.tagName) + ': ' + n.textContent.trim().slice(0, 40));
  }
  for (const o of main.querySelectorAll('option, optgroup'))
    if (/[""" + GLIFOS + """]/.test(o.label || o.textContent)) partes.push('option: ' + (o.label || o.textContent).trim().slice(0, 40));
  return partes;
}"""


# ---------------- fontes ----------------
def test_templates_sem_glifo_de_estado():
    erros = [(f.name, i + 1, l.strip()[:80]) for f in sorted(TEMPLATES.glob("*.html"))
             for i, l in enumerate(f.read_text(encoding="utf-8").splitlines()) if PADRAO.search(l)]
    assert erros == []


@pytest.mark.parametrize("arquivo", ["painel/selos_estatisticos.py", "painel/rotulos_escopo.py"])
def test_rotulos_em_python_sem_glifo(arquivo):
    texto = (RAIZ / arquivo).read_text(encoding="utf-8")
    assert PADRAO.findall(texto) == []


def test_mapas_de_glifo_sairam():
    from painel import rotulos_escopo
    assert not hasattr(rotulos_escopo, "STATUS_ICONE") and not hasattr(rotulos_escopo, "VEREDITO_ICONE")
    selos = (TEMPLATES / "_selos.html").read_text(encoding="utf-8")
    assert "{% set icones" not in selos and "STATUS_ICONE" not in selos and "VEREDITO_ICONE" not in selos


def test_relatorio_estatico_so_com_a_seta_do_prisma():
    from painel import relatorio
    assert not hasattr(relatorio, "ICONES_STATUS")
    texto = (RAIZ / "painel" / "relatorio.py").read_text(encoding="utf-8")
    linhas = [l.strip() for l in texto.splitlines() if PADRAO.search(l)]
    assert linhas == ["partes.append('<div class=\"seta-prisma\" aria-hidden=\"true\">▼</div>')"]


@pytest.mark.parametrize("tipo, n, esperado", [
    ("proibido", 3, '<span class="selo robots-proibido">3</span>'),
    ("preventivo", 1200, '<span class="selo robots-preventivo">1.200</span>'),
    ("proibido", 0, '<span class="an-zero">0</span>'),
])
def test_selo_de_bloqueio_sem_glifo(tipo, n, esperado):
    from painel import graficos_analises as G
    assert G._selo_motivo(tipo, n) == esperado


def test_seta_do_prisma_desenhada_pelo_css():
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    regra = re.search(r"\.seta-prisma \{([^}]*)\}", css).group(1)
    assert "height: 1.25rem" in regra and "width: 2px" in regra and "background: var(--borda-forte)" in regra
    assert "margin: var(--esp-1) auto" in regra


# ---------------- navegador ----------------
@pytest.fixture(scope="module")
def textos(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    saida = {}
    for com_sessao, caminhos in ((True, PAGINAS), (False, (ENTRADA,))):
        ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
        if com_sessao:
            ctx.add_cookies(cookies)
        pg = ctx.new_page()
        for caminho in caminhos:
            assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
            saida[caminho] = pg.evaluate(TEXTO)
        ctx.close()
    return saida


def test_paginas_sem_glifo_de_estado(textos):
    assert {p: t for p, t in textos.items() if t} == {}
