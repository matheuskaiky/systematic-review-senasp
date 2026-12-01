"""Fila lateral compacta da triagem de artigo e da revisao de achado: o cabecalho mostra a posicao do item aberto na fila
("<k> de <n>"); fora da fila (item ja decidido aberto com ?fila=1) continua o resumo de antes. Cada item da fila mede no maximo
48 px de altura, com o titulo e o estado visiveis, na faixa (1440) e na coluna (1680)."""
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo, _app  # noqa: E402,F401
from test_alvos_minimos import navegador  # noqa: E402,F401
from adaptadores.leitura_sqlite import LeituraPainelSQLite  # noqa: E402


@pytest.fixture
def cli(demo, tmp_path):  # noqa: F811
    banco, raw = demo
    copia = tmp_path / "demo.db"
    shutil.copy(banco, copia)
    app, _ = _app(copia, raw, tmp_path)
    return TestClient(app), copia


def _chip(html):
    i = html.index('<span class="fila-contagem">') + len('<span class="fila-contagem">')
    return html[i:html.index("</span>", i)]


def test_artigo_na_fila_mostra_a_posicao(cli):
    c, banco = cli
    ids = LeituraPainelSQLite(banco).ids_fila_triagem({})
    assert len(ids) >= 3
    for k in (0, 1, len(ids) - 1):
        h = c.get(f"/literatura/artigos/{ids[k]}?fila=1").text
        assert _chip(h) == f"{k + 1} de {len(ids)}"


def test_triagem_abre_o_primeiro_como_1_de_n(cli):
    c, banco = cli
    ids = LeituraPainelSQLite(banco).ids_fila_triagem({})
    assert _chip(c.get("/literatura/triagem").text) == f"1 de {len(ids)}"


def test_artigo_decidido_fora_da_fila_mantem_o_resumo(cli):
    c, banco = cli
    con = sqlite3.connect(banco)
    decidido = con.execute("SELECT artigo_id FROM triagem WHERE decisao IN ('incluir','excluir') ORDER BY artigo_id LIMIT 1").fetchone()[0]
    con.close()
    tri = LeituraPainelSQLite(banco).contagem_triagem()
    assert decidido not in LeituraPainelSQLite(banco).ids_fila_triagem({})
    assert _chip(c.get(f"/literatura/artigos/{decidido}?fila=1").text) == f"{tri['incluidos'] + tri['excluidos']} de {tri['total']} triados"


def test_achado_na_fila_mostra_a_posicao(cli):
    c, banco = cli
    ids = LeituraPainelSQLite(banco).ids_fila_revisao({})
    assert len(ids) >= 3
    for k in (0, 1, len(ids) - 1):
        assert _chip(c.get(f"/achados/{ids[k]}?fila=1").text) == f"{k + 1} de {len(ids)}"


def test_achado_verificado_fora_da_fila_mantem_o_resumo(cli):
    c, banco = cli
    con = sqlite3.connect(banco)
    feito = con.execute("SELECT achado_id FROM achados WHERE verificado=1 ORDER BY achado_id LIMIT 1").fetchone()[0]
    con.close()
    rev = LeituraPainelSQLite(banco).contagem_revisao()
    assert feito not in LeituraPainelSQLite(banco).ids_fila_revisao({})
    assert _chip(c.get(f"/achados/{feito}?fila=1").text) == f"{rev['verificados']} de {rev['total']} verificados"


MEDIR = """() => [...document.querySelectorAll('.fila-lateral .fila-item')].map(li => {
  const t = li.querySelector('.fila-titulo'), e = li.querySelector('.fila-estado');
  const vis = x => { const r = x.getBoundingClientRect(), s = getComputedStyle(x);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && parseFloat(s.fontSize) >= 12; };
  return { h: li.getBoundingClientRect().height, titulo: vis(t) && t.textContent.trim().length > 0, estado: vis(e) }; })"""


@pytest.mark.parametrize("largura", [1440, 1680])
@pytest.mark.parametrize("caminho", ["/literatura/triagem", "/achados/{primeiro}?fila=1"])
def test_itens_da_fila_ate_48_px(navegador, demo, caminho, largura):  # noqa: F811
    chromium, base, cookies = navegador
    caminho = caminho.format(primeiro=LeituraPainelSQLite(demo[0]).ids_fila_revisao({})[0])
    ctx = chromium.new_context(viewport={"width": largura, "height": 900})
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + caminho, wait_until="networkidle").status == 200
    itens = pg.evaluate(MEDIR)
    ctx.close()
    assert len(itens) >= 3
    assert [i for i in itens if not (i["h"] <= 48 and i["titulo"] and i["estado"])] == []
