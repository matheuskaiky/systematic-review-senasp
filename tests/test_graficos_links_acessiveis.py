"""Graficos com link: um SVG com `<a>` dentro tem `role="group"` (um papel `img` nao admite filhos interativos); sem link,
`role="img"`; todos com `<title>` e `<desc>`. O link de grafico (`a.an-link`) nao tem `aria-label`: o nome e a dica vem de um
`<title>` que e o primeiro filho do link, "<dica> (ver os registros)"; dentro do link nao ha outro `<title>` (o texto dele
entraria no texto visivel do link), e cada texto visivel do link (cada `<text>`) esta contido no nome. Conferido no axe-core 4.10 e na arvore de acessibilidade
do Chromium."""
import re
import unicodedata
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from painel import graficos
from test_graficos_analises import TODOS
from test_painel import _app, demo  # noqa: F401

ITENS = [("Só A", 3), ("Só B", 0), ("A + C", 2)]


def _tag(e):
    return e.tag.rsplit("}", 1)[-1]


def _svgs(html):
    raiz = ET.fromstring(f"<raiz>{html}</raiz>")
    return [e for e in raiz.iter() if _tag(e) == "svg"]


def _norm(t):
    """Como o axe compara: sem pontuacao nem simbolos, minusculas, espacos colapsados."""
    t = "".join(c if not unicodedata.category(c).startswith(("P", "S")) else " " for c in t)
    return " ".join(t.lower().split())


def _visiveis(a):
    """Cada texto visivel do link (um por elemento <text>), na ordem."""
    return [t for t in ("".join(e.itertext()).strip() for e in a.iter() if _tag(e) == "text") if t]


GRAFICOS = {**{f"analises:{k}": v for k, v in TODOS.items()},
            "barras_horizontais_com_links": lambda: graficos.barras_horizontais(ITENS, "t", "d", str, hrefs=["/a", None, "/c"]),
            "barras_horizontais_sem_links": lambda: graficos.barras_horizontais(ITENS, "t", "d"),
            "mapa_do_brasil": lambda: graficos.mapa_do_brasil({"PI": ("confirmado", "x")}, "Situação", "Mapa por UF")}


@pytest.mark.parametrize("nome", sorted(GRAFICOS))
def test_papel_do_svg_segue_os_links(nome):
    for svg in _svgs(GRAFICOS[nome]()):
        tem_link = any(_tag(e) == "a" for e in svg.iter())
        assert svg.get("role") == ("group" if tem_link else "img"), nome
        assert [_tag(c) for c in svg][:2] == ["title", "desc"], nome
        assert svg.get("aria-labelledby")


def _links_de_grafico(nome):
    return [e for svg in _svgs(GRAFICOS[nome]()) for e in svg.iter() if _tag(e) == "a" and e.get("class") == "an-link"]


@pytest.mark.parametrize("nome", sorted(GRAFICOS))
def test_link_de_grafico_tem_o_nome_no_title_inicial(nome):
    for a in _links_de_grafico(nome):
        filhos = list(a)
        assert a.get("aria-label") is None, nome
        assert filhos and _tag(filhos[0]) == "title", nome
        nome_acessivel = "".join(filhos[0].itertext())
        assert nome_acessivel.endswith(" (ver os registros)") and nome_acessivel != " (ver os registros)", (nome, nome_acessivel)
        assert [e for e in a.iter() if _tag(e) == "title"] == [filhos[0]], (nome, ET.tostring(a)[:160])
        for visivel in _visiveis(a):                                # cada texto visivel esta no nome (WCAG 2.5.3)
            assert _norm(visivel) in _norm(nome_acessivel), (nome, visivel, nome_acessivel)


def test_os_casos_conhecidos_tem_link():
    """Garante que a tabela acima exercita grafico com link (senao os testes passariam no vazio)."""
    com_link = [n for n, f in GRAFICOS.items() if any(_tag(e) == "a" for s in _svgs(f()) for e in s.iter())]
    assert "barras_horizontais_com_links" in com_link and "mapa_do_brasil" in com_link and len(com_link) >= 8
    assert len([n for n in GRAFICOS if _links_de_grafico(n)]) >= 8


def test_barras_com_link_exemplo_literal():
    svg = graficos.barras_horizontais(ITENS, "t", "d", str, hrefs=["/a", None, "/c"])
    assert '<a class="an-link" href="/a"><title>Só A: 3 (ver os registros)</title><g' in svg
    assert "aria-label" not in svg.split('<a class="an-link"', 1)[1]


def test_mapa_mantem_a_dica_de_cada_uf():
    """O mapa nao muda por dentro (link sem aria-label, dica da UF no proprio grupo): so o papel do SVG."""
    svg = graficos.mapa_do_brasil({"PI": ("confirmado", "x")}, "Situação", "Mapa por UF")
    assert '<a href="/estados/PI"><g class="bloco confirmado">' in svg and "<title>PI: x</title>" in svg


def test_barras_sem_link_continuam_img_e_com_dica():
    """Sem link nada muda: a barra continua com a dica (`<title>`) de hoje."""
    svg = graficos.barras_horizontais(ITENS, "t", "d")
    assert 'role="img"' in svg and 'role="group"' not in svg and "<a " not in svg


@pytest.mark.parametrize("visivel, rotulo, contem", [
    ("Só A", "Só A: 136 (ver os registros)", True),
    ("92%", "x: 92% de concordância humana (n = 25); IC 95%: 75% a 98% (ver os registros)", True),
    ("n = 25", "x: 92% de concordância humana (n = 25); IC 95%: 75% a 98% (ver os registros)", True),
    ("97", "Só A × Viés algorítmico: 97 (ver os registros)", True),
    ("Só A: 136 Só A 136", "Só A: 136 (ver os registros)", False),
    ("50", "Ver os achados que citam SPiA", False),
])
def test_regra_de_comparacao(visivel, rotulo, contem):
    assert (_norm(visivel) in _norm(rotulo)) is contem


# ====================== indicador de Solucoes conhecidas ======================

def test_indicador_tem_o_numero_no_inicio_do_nome(demo, tmp_path):
    import painel_demo
    banco, raw = demo
    app, ctx = _app(banco, raw, tmp_path)
    ctx.solucoes_conhecidas = painel_demo.SOLUCOES_CONHECIDAS_DEMO
    h = TestClient(app).get("/solucoes").text
    links = re.findall(r'<a class="indicador" href="[^"]*" aria-label="([^"]*)"[^>]*>([^<]*)</a>', h)
    assert links
    for rotulo, visivel in links:
        assert rotulo.startswith(f"{visivel}: "), (rotulo, visivel)
    assert re.search(r'aria-label="\d+: Ver os achados que citam ', h)
    assert re.search(r'<span class="indicador-zero" title="Nenhum">0</span>', h) or "indicador-zero" not in h
