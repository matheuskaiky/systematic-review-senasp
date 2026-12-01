"""Referencias (banco de vies): a tabela larga rola dentro do proprio conteiner, com o cabecalho fixo no topo e a primeira coluna (ID,
que abre a ficha) fixa a esquerda; o seletor de colunas, aberto, mostra os rotulos em grade de 2 a 3 colunas, cada linha com pelo menos
28 px."""
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_triagem_vies import construir_vies  # noqa: E402
from test_prisma_diagrama import _app_vies  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def nav(tmp_path_factory):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("refs")
    construir_vies(pasta / "busca.db", pasta / "raw")
    porta = _porta_livre()
    sv = uvicorn.Server(uvicorn.Config(_app_vies(pasta / "busca.db", pasta), host="127.0.0.1", port=porta, log_level="error"))
    threading.Thread(target=sv.run, daemon=True).start()
    for _ in range(100):
        if sv.started:
            break
        time.sleep(.05)
    pw = sync_playwright().start()
    try:
        br = pw.chromium.launch()
    except Exception as erro:  # noqa: BLE001
        pw.stop()
        sv.should_exit = True
        pytest.skip(f"Chromium não pôde ser aberto ({str(erro).splitlines()[0][:120]}).")
    yield br, f"http://127.0.0.1:{porta}"
    br.close()
    pw.stop()
    sv.should_exit = True


def test_rolador_proprio_no_modelo():
    t = (RAIZ / "painel" / "templates" / "referencias.html").read_text(encoding="utf-8")
    assert '<div class="tabela-rolavel referencias-rolavel"><table>' in t


def test_cabecalho_e_coluna_id_fixos(nav):
    br, base = nav
    pg = br.new_page(viewport={"width": 1440, "height": 900})
    assert pg.goto(base + "/literatura/referencias", wait_until="networkidle").status == 200
    assert pg.locator(".referencias-rolavel").count() == 1
    m = pg.evaluate("""() => { const c = document.querySelector('.referencias-rolavel'), b = document.querySelector('.banner');
      const barra = b ? b.getBoundingClientRect().bottom : 0;
      window.scrollTo(0, c.getBoundingClientRect().top + window.scrollY - barra);
      const rc0 = c.getBoundingClientRect();
      c.scrollLeft = 300;
      const id = c.querySelector('tbody tr td:first-child'), rid = id.getBoundingClientRect(), rc = c.getBoundingClientRect();
      const e = document.elementFromPoint(rid.left + 6, rid.top + rid.height / 2);
      const th = c.querySelector('thead th:nth-child(4)');
      return { cabe: rc0.top >= barra - 1 && rc0.bottom <= window.innerHeight + 1, rolou: c.scrollLeft > 0,
               id_colado: Math.abs(rid.left - rc.left) <= 2, id_visivel: !!e && id.contains(e),
               id_fundo: getComputedStyle(id).backgroundColor, th_pos: getComputedStyle(th).position }; }""")
    pg.close()
    assert m["cabe"] and m["rolou"] and m["id_colado"] and m["id_visivel"], m
    assert m["id_fundo"] not in ("rgba(0, 0, 0, 0)", "transparent") and m["th_pos"] == "sticky", m


def test_seletor_de_colunas_em_grade_com_linhas_de_28_px(nav):
    br, base = nav
    pg = br.new_page(viewport={"width": 1440, "height": 900})
    pg.goto(base + "/literatura/referencias", wait_until="networkidle")
    pg.click("details.escolha-colunas > summary")
    m = pg.evaluate("""() => { const ls = [...document.querySelectorAll('.escolha-colunas-itens label')];
      return { n: ls.length, alturas: ls.map(l => l.getBoundingClientRect().height),
               colunas: new Set(ls.map(l => Math.round(l.getBoundingClientRect().left))).size }; }""")
    pg.close()
    assert m["n"] >= 10 and min(m["alturas"]) >= 28 and 2 <= m["colunas"] <= 3, m
