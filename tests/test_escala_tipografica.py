"""Escala tipografica do painel: oito degraus de tamanho, pesos 400 a 700, nenhum texto em caixa alta nem com espacamento
positivo de letras, serifa so no resumo do artigo e no trecho citado, h1 em Inter com tamanho fluido."""
import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
STATIC = RAIZ / "painel" / "static"
FOLHAS = sorted(STATIC.glob("*.css"))
DEGRAUS = {"--fs-xs": ".75rem", "--fs-sm": ".8125rem", "--fs-md": ".9375rem", "--fs-base": "1rem", "--fs-lg": "1.1875rem",
           "--fs-xl": "1.375rem", "--fs-2xl": "1.75rem", "--fs-3xl": "2.125rem"}
H1 = "clamp(1.625rem, 1.35rem + 1.1vw, 2.125rem)"
EM_COM_PISO = "max(var(--fs-xs), .875em)"
PERMITIDOS = {f"var({k})" for k in DEGRAUS} | {"0", EM_COM_PISO, H1}
# texto de grafico SVG fica para o item dos graficos (UX-22)
SVG = {".an-svg", ".an-ct", ".an-val-dentro", ".an-matriz .an-cab"}


def _regras(css):
    """(seletor, declaracoes, dentro de @media print) de cada regra, com @media aninhado; comentarios fora."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    saida, pilha, buf = [], [], ""
    for ch in css:
        if ch == "{":
            pilha.append(buf.strip())
            buf = ""
        elif ch == "}":
            if pilha:
                sel = pilha.pop()
                if not sel.startswith("@"):
                    saida.append((" ".join(sel.split()), buf, any(p.startswith("@media") and "print" in p for p in pilha)))
            buf = ""
        else:
            buf += ch
    return saida


def _decl(d, prop):
    return [v.strip() for v in re.findall(rf"(?:^|;)\s*{prop}\s*:\s*([^;]+)", d)]


def _todas():
    for f in FOLHAS:
        for s, d, impressao in _regras(f.read_text(encoding="utf-8")):
            yield f.name, s, d, impressao


def _isenta(s, d, impressao):
    """Glifo de icone (pseudo-elemento ou fonte de icones), texto de SVG, impressao e a raiz ficam fora da escala de texto."""
    return (impressao or s == "html" or all(("::before" in x or "::after" in x) for x in s.split(","))
            or "var(--fonte-icones)" in d or re.search(r"(?:^|;)\s*fill\s*:", d) or s in SVG)


def test_regras_le_media_aninhada_e_impressao():
    css = "/* a { x } */ @media print { h1 { font-size: 1.6rem; } } @media (max-width: 1px) { .b { color: red; } } .c { x: y; }"
    assert _regras(css) == [("h1", " font-size: 1.6rem; ", True), (".b", " color: red; ", False), (".c", " x: y; ", False)]


def test_oito_degraus():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    for k, v in DEGRAUS.items():
        assert re.search(rf"{k}:\s*{re.escape(v)};", css), k
    todas = "".join(f.read_text(encoding="utf-8") for f in FOLHAS)
    for fora in ("--fs-4xl", "--fs-leitura", "--fs-botao", "--fs-titulo-leitura"):
        assert fora not in todas, fora


def test_todo_tamanho_de_texto_usa_um_degrau():
    erros = [(n, s[:70], v) for n, s, d, imp in _todas() for v in _decl(d, "font-size")
             if v not in PERMITIDOS and not _isenta(s, d, imp)]
    assert erros == []


# tamanho de cada regra que hoje tem valor fora da escala (na ordem em que aparece nas folhas publicadas)
PAPEIS = [
    ("painel.css", "code, pre, kbd", [EM_COM_PISO]),
    ("painel.css", "h1 small", ["var(--fs-base)"]),
    ("painel.css", ".sub", ["var(--fs-base)"]),
    ("painel.css", ".tema-alternar .tema-glifo", ["var(--fs-base)"]),
    ("painel.css", ".menu .marca", ["var(--fs-lg)"]),
    ("painel.css", ".menu .marca small", ["var(--fs-xs)"]),
    ("painel.css", ".menu-grupo > summary", ["var(--fs-xs)"]),
    ("painel.css", ".menu-lista a", ["var(--fs-md)", "var(--fs-sm)"]),             # o segundo e o da tela estreita
    ("painel.css", 'html.icones-ok[data-menu="recolhido"] .layout:not(.layout-entrada) .menu .marca', ["0", "var(--fs-lg)"]),
    ("painel.css", 'html.icones-ok[data-menu="recolhido"] .layout:not(.layout-entrada) .menu-grupo > summary', ["0", "var(--fs-xs)"]),
    ("painel.css", ".cartao > h2:first-child", ["var(--fs-base)"]),
    ("painel.css", ".kpi-valor", ["var(--fs-2xl)", "var(--fs-xl)"]),          # o segundo e o da tela estreita
    ("painel.css", ".kpi-valor small", ["var(--fs-sm)"]),
    ("painel.css", ".kpi-grande .kpi-valor", ["var(--fs-3xl)", "var(--fs-2xl)"]),
    ("painel.css", "th", ["var(--fs-xs)"]),
    ("painel.css", ".cartao-leitura h1.titulo-artigo", ["var(--fs-2xl)"]),
    ("painel.css", ".evidencia-cabecalho h2", ["var(--fs-xs)"]),
    ("painel.css", ".grupo-decisao > legend", ["var(--fs-xs)"]),
    ("painel.css", ".fila-lateral-cabecalho .rotulo-mini", ["var(--fs-xs)"]),
    ("painel.css", ".escopo-guia > summary", ["var(--fs-xs)"]),
    ("painel.css", ".escopo-lista", ["var(--fs-sm)"]),
    ("painel.css", ".escopo-marca", ["var(--fs-xs)"]),
    ("painel.css", "kbd", ["var(--fs-xs)"]),
    ("painel.css", ".atalhos h3", ["var(--fs-xs)"]),
    ("painel.css", ".guia-interpretacao h3", ["var(--fs-xs)"]),
    ("painel.css", ".entrada-chamada", [H1, "var(--fs-lg)"]),
    ("painel.css", ".entrada-icone", ["var(--fs-xl)"]),
    ("painel.css", ".entrada-cartao h1", ["var(--fs-2xl)", "var(--fs-2xl)"]),
    ("painel.css", "h1", [H1]),                                              # a regra da tela estreita sai: o clamp cobre
    ("painel.css", ".leitura", ["var(--fs-base)"]),
    ("painel.css", ".texto-pagina.cockpit-abstract-body", ["var(--fs-base)"]),
    ("analises.css", ".an-cartoes .cartao > strong", ["var(--fs-2xl)", "var(--fs-xl)"]),
    ("analises.css", ".an-bloco > h2", ["var(--fs-lg)"]),
    ("solucoes.css", ".cartao-solucao > h2", ["var(--fs-lg)"]),
]


@pytest.mark.parametrize("folha, seletor, tamanhos", PAPEIS)
def test_tamanho_por_papel(folha, seletor, tamanhos):
    achados = [v for s, d, imp in _regras((STATIC / folha).read_text(encoding="utf-8")) if s == seletor and not imp
               for v in _decl(d, "font-size")]
    assert achados == tamanhos


def test_pesos():
    fora = [(n, s[:60], v) for n, s, d, _ in _todas() for v in _decl(d, "font-weight") if v not in ("400", "500", "600", "700", "inherit")]
    assert fora == []


def test_sem_caixa_alta_nem_espacamento_positivo():
    caixa = [(n, s[:60]) for n, s, d, _ in _todas() if "uppercase" in " ".join(_decl(d, "text-transform"))]
    positivo = [(n, s[:60], v) for n, s, d, _ in _todas() for v in _decl(d, "letter-spacing")
                if re.fullmatch(r"\+?\.?\d[\d.]*(em|px|rem)", v) and float(re.sub(r"[a-z+]", "", v)) > 0]
    assert caixa == [] and positivo == []


def test_serifa_so_no_resumo_e_no_trecho_citado():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    assert re.search(r"--fonte-titulo:\s*var\(--fonte-base\);", css)
    com_serifa = sorted({s for n, s, d, _ in _todas() if "var(--fonte-leitura)" in " ".join(_decl(d, "font-family"))
                         and not all(("::before" in x or "::after" in x) for x in s.split(","))})
    assert com_serifa == [".citado-grande", ".texto-pagina.cockpit-abstract-body"]


def test_titulo_da_pagina():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    regra = [d for s, d, imp in _regras(css) if s == "h1" and not imp]
    assert len(regra) == 1
    d = regra[0]
    assert _decl(d, "font-size") == [H1] and _decl(d, "font-weight") == ["700"] and _decl(d, "letter-spacing") == ["-.028em"]
    assert _decl(d, "font-family") == []
    assert re.search(r"--tracking-titulo:\s*-\.016em;", css)


@pytest.mark.parametrize("folha, seletor, peso", [
    ("painel.css", "th", "600"), ("painel.css", ".filtros label", "500"), ("solucoes.css", ".form-busca label", "500")])
def test_rotulo_de_campo_e_cabecalho_de_tabela(folha, seletor, peso):
    regras = [d for s, d, imp in _regras((STATIC / folha).read_text(encoding="utf-8")) if s == seletor and not imp]
    assert len(regras) == 1
    d = regras[0]
    assert (_decl(d, "font-size"), _decl(d, "font-weight"), _decl(d, "color")) == (["var(--fs-xs)"], [peso], ["var(--texto-mutado)"])
    assert _decl(d, "letter-spacing") == [] and _decl(d, "text-transform") == []
