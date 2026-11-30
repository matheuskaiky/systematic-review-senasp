"""Cartoes e indicadores planos: o indicador (.kpi e os cartoes do resumo das analises) e um fundo --superficie-subtil, sem borda, sem
sombra, sem gradiente e sem elevacao ao apontar; nenhum cartao dentro de cartao (o interno vira secao separada por filete); a grade dos
indicadores tem 4 por linha a 1440 e 2 a 390, nenhum com menos de 140 px."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_alvos_minimos import navegador, PAGINAS  # noqa: E402,F401

RAIZ = Path(__file__).resolve().parent.parent


def test_sem_elevacao_ao_apontar_no_indicador():
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    assert ".kpi:hover" not in css


MEDIR = """() => {
  const vis = e => e.offsetParent !== null;
  const plano = e => { const c = getComputedStyle(e);
    return c.backgroundImage === 'none' && c.boxShadow === 'none' && ['Top', 'Right', 'Bottom', 'Left'].every(l => parseFloat(c['border' + l + 'Width']) === 0); };
  const indicadores = [...document.querySelectorAll('.kpi, .an-cartoes .cartao')].filter(vis);
  const aninhados = [...document.querySelectorAll('.cartao .cartao')].filter(vis).filter(e => {
    const c = getComputedStyle(e); return c.backgroundColor !== 'rgba(0, 0, 0, 0)' || parseFloat(c.borderLeftWidth) > 0 || c.boxShadow !== 'none'; });
  const grade = [...document.querySelectorAll('.kpis')].filter(vis).find(g => [...g.children].filter(vis).length >= 4);   // a primeira grade com 4 ou mais
  let porLinha = null, menor = null;
  if (grade) { const ks = [...grade.children].filter(vis); const topo = ks.length ? ks[0].getBoundingClientRect().top : 0;
    porLinha = ks.filter(k => Math.abs(k.getBoundingClientRect().top - topo) < 2).length;
    menor = Math.min(...ks.map(k => k.getBoundingClientRect().width)); }
  return { nao_planos: indicadores.filter(e => !plano(e)).map(e => e.className).slice(0, 3), n: indicadores.length,
           aninhados: aninhados.map(e => e.className).slice(0, 3), porLinha, menor };
}"""


@pytest.fixture(scope="module")
def medidas(navegador):  # noqa: F811
    chromium, base, cookies = navegador
    saida = {}
    for largura in (1440, 390):
        ctx = chromium.new_context(viewport={"width": largura, "height": 900})
        ctx.add_cookies(cookies)
        pg = ctx.new_page()
        for caminho in PAGINAS:
            assert pg.goto(base + caminho, wait_until="networkidle").status == 200, caminho
            saida[(largura, caminho)] = pg.evaluate(MEDIR)
        ctx.close()
    return saida


def test_ha_indicadores_para_medir(medidas):
    assert sum(m["n"] for m in medidas.values()) >= 40


def test_indicadores_planos(medidas):
    assert {k: m["nao_planos"] for k, m in medidas.items() if m["nao_planos"]} == {}


def test_nenhum_cartao_dentro_de_cartao(medidas):
    assert {k: m["aninhados"] for k, m in medidas.items() if m["aninhados"]} == {}


@pytest.mark.parametrize("largura, por_linha", [(1440, 4), (390, 2)])
def test_grade_dos_indicadores_da_visao_geral(medidas, largura, por_linha):
    m = medidas[(largura, "/")]
    assert m["porLinha"] == por_linha and m["menor"] >= 140
