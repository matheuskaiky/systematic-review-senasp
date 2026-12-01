"""Detalhe de estado: cada tecnologia e um grupo recolhivel (details aberto, com o h2 dentro do summary) cujo titulo diz quantos
achados o grupo mostra ("Videomonitoramento inteligente · 8 achados"); o trecho citado ocupa no maximo tres linhas, com o texto
inteiro na pagina; o alvo de recolher tem pelo menos 24 px."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_orcamento_de_selos import cenario  # noqa: E402,F401
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent
GRUPO = re.compile(r'<details class="cartao grupo-tecnologia" open>\s*<summary><h2>([^<]+) · (\d+) (achados?)</h2></summary>(.*?)</details>', re.S)


def test_cada_grupo_e_um_details_aberto_com_a_contagem(cenario):  # noqa: F811
    h = cenario.get("/estados/SP").text
    grupos = GRUPO.findall(h)
    assert len(grupos) >= 3
    assert '<section class="cartao">' not in h.split("<h1>", 1)[1]
    for titulo, n, palavra, corpo in grupos:
        itens = len(re.findall(r'class="achado-link"', corpo))
        assert int(n) == itens and palavra == ("achado" if itens == 1 else "achados"), titulo


def test_plural_do_titulo_do_grupo_no_modelo():
    t = (RAIZ / "painel" / "templates" / "estado.html").read_text(encoding="utf-8")
    assert '{{ itens|length }} {{ fmt.pl(itens|length, "achado", "achados") }}' in t


def test_estado_vazio_com_o_texto_de_hoje(cenario):  # noqa: F811
    h = cenario.get("/estados/PI").text
    assert ("<p class=\"vazio\">Nenhum achado encontrado nas páginas coletadas para este estado, nas execuções do relatório. Isso não "
            "indica que o estado não use IA: indica apenas que a coleta não encontrou menções.</p>") in h or "grupo-tecnologia" in h


MEDIR = """() => ({
  resumo: [...document.querySelectorAll('details.grupo-tecnologia > summary')].map(s => s.getBoundingClientRect().height),
  peso: [...document.querySelectorAll('details.grupo-tecnologia > summary h2')].map(h => parseInt(getComputedStyle(h).fontWeight)),
  trechos: [...document.querySelectorAll('.lista-achados blockquote.trecho')].map(b => {
    const s = getComputedStyle(b); return { clamp: s.webkitLineClamp, overflow: s.overflowY, texto: b.textContent.length }; }) })"""


@pytest.mark.parametrize("largura", [1440, 390])
def test_resumo_alvo_titulo_e_trecho_de_tres_linhas(navegador, largura):  # noqa: F811
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": largura, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + "/estados/SP", wait_until="networkidle").status == 200
    m = pg.evaluate(MEDIR)
    ctx.close()
    assert m["resumo"] and min(m["resumo"]) >= 24
    assert m["peso"] and min(m["peso"]) >= 600
    assert m["trechos"] and all(t["clamp"] == "3" and t["overflow"] == "hidden" and t["texto"] > 0 for t in m["trechos"]), m["trechos"][:3]
