"""PRISMA como diagrama: as origens ficam lado a lado (no estudo real, o grupo do Google Scholar e o das buscas manuais dentro da
identificacao; no banco de vies, a identificacao do Scholar e a da busca na web), so a coluna do Scholar tem a seta para a triagem, e o
fluxo inteiro cabe em 1.200 px de altura a 1440 x 900 no estudo real e em 1.700 px no banco de vies. No celular tudo empilha, sem rolagem lateral da pagina."""
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import _app, demo  # noqa: E402,F401
from test_triagem_vies import construir_vies  # noqa: E402
import config.settings as S  # noqa: E402
from adaptadores.bruto_local import BrutoLocal  # noqa: E402
from adaptadores.leitura_sqlite import LeituraPainelSQLite  # noqa: E402
from adaptadores.repositorio_sqlite import RepositorioSQLite  # noqa: E402
from config import consultas as C, triagem_escopo as TE, vocabulario as V  # noqa: E402
from config.eixos_tematicos import EIXOS_EXPLORACAO  # noqa: E402
from painel.app import Contexto, criar_app  # noqa: E402

SCHOLAR = "Identificação: Google Scholar"
WEB = "Identificação e organização: busca na web e obras"


def _app_vies(banco, pasta):
    """O painel do banco de vies como o dos testes de analises (somente leitura), servindo tambem em 127.0.0.1."""
    ctx = Contexto(banco="vies", nome_banco="busca.db", somente_leitura=True, pasta_backup=pasta / "b", ufs=dict(C.UFS),
                   status_permitidos=set(V.STATUS), status_definicoes=dict(V.STATUS), hosts_permitidos=("testserver", "127.0.0.1"),
                   termos={t.id: t.query for t in S.termos_do_banco("vies")},
                   conjunto_da_consulta={t.id: n for n, ts in C.CONJUNTOS_LITERATURA.items() for t in ts},
                   consultas_literatura={t.id: t.query for ts in C.CONJUNTOS_LITERATURA.values() for t in ts},
                   eixos_exploracao=dict(EIXOS_EXPLORACAO), versao_triagem_vies=TE.PROMPT_TRIAGEM_VIES_VERSAO)
    return criar_app(LeituraPainelSQLite(banco), lambda: RepositorioSQLite(banco), BrutoLocal(pasta), ctx)


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def prisma_nav(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente: o diagrama não foi medido no navegador.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("prisma")
    construir_vies(pasta / "busca.db", pasta / "raw")
    apps = {"real": _app(demo[0], demo[1], pasta, nome="real")[0], "vies": _app_vies(pasta / "busca.db", pasta)}
    servidores, bases = [], {}
    for nome, app in apps.items():
        porta = _porta_livre()
        sv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error"))
        threading.Thread(target=sv.run, daemon=True).start()
        for _ in range(100):
            if sv.started:
                break
            time.sleep(.05)
        servidores.append(sv)
        bases[nome] = f"http://127.0.0.1:{porta}"
    playwright = sync_playwright().start()
    try:
        chromium = playwright.chromium.launch()
    except Exception as erro:  # noqa: BLE001
        playwright.stop()
        for sv in servidores:
            sv.should_exit = True
        pytest.skip(f"Chromium não pôde ser aberto ({str(erro).splitlines()[0][:120]}).")
    yield chromium, bases
    chromium.close()
    playwright.stop()
    for sv in servidores:
        sv.should_exit = True


def _abrir(prisma_nav, banco, largura, altura=900, toque=False):
    chromium, bases = prisma_nav
    ctx = chromium.new_context(viewport={"width": largura, "height": altura}, is_mobile=toque, has_touch=toque)
    pg = ctx.new_page()
    assert pg.goto(bases[banco] + "/literatura/prisma", wait_until="networkidle").status == 200
    return ctx, pg


CAIXA = "(e) => { const r = e.getBoundingClientRect(); return { x: r.left, y: r.top, d: r.right, b: r.bottom }; }"


@pytest.mark.parametrize("banco, limite", [("real", 1200), ("vies", 1700)])   # vies: 11 caixas na coluna do Scholar (antes 3.046 px)
def test_fluxo_inteiro_cabe_no_limite(prisma_nav, banco, limite):
    ctx, pg = _abrir(prisma_nav, banco, 1440)
    altura = pg.evaluate("() => document.querySelector('.prisma').getBoundingClientRect().height")
    ctx.close()
    assert altura <= limite, altura


def test_estudo_real_scholar_e_buscas_manuais_lado_a_lado(prisma_nav):
    ctx, pg = _abrir(prisma_nav, "real", 1440)
    sch = pg.eval_on_selector_all("li.caixa-prisma.origem-scholar", f"els => els.map({CAIXA})")
    man = pg.eval_on_selector_all("li.caixa-prisma.origem-manual", f"els => els.map({CAIXA})")
    ctx.close()
    assert sch and man
    assert abs(sch[0]["y"] - man[0]["y"]) <= 1
    assert max(c["d"] for c in sch) <= min(c["x"] for c in man)


def test_vies_scholar_e_web_lado_a_lado_e_a_seta_so_do_scholar(prisma_nav):
    ctx, pg = _abrir(prisma_nav, "vies", 1440)
    m = pg.evaluate(f"""() => {{
      const s = document.querySelector('section.prisma-fase[aria-label="{SCHOLAR}"]'), w = document.querySelector('section.prisma-fase[aria-label="{WEB}"]');
      const seta = w.nextElementSibling, nota = seta && seta.nextElementSibling;
      const r = e => e.getBoundingClientRect();
      return {{ s: [r(s).left, r(s).top, r(s).right], w: [r(w).left, r(w).top, r(w).right],
               seta: seta && seta.classList.contains('seta-prisma') ? (r(seta).left + r(seta).right) / 2 : null,
               nota: nota && nota.tagName === 'P' ? [r(nota).left, r(nota).right] : null }}; }}""")
    ctx.close()
    assert abs(m["s"][1] - m["w"][1]) <= 1 and m["s"][2] <= m["w"][0], m
    assert m["seta"] is not None and m["s"][0] <= m["seta"] <= m["s"][2], m
    assert m["nota"] is not None and m["nota"][0] >= m["w"][0] - 1 and m["nota"][1] <= m["w"][2] + 1, m


@pytest.mark.parametrize("banco", ["real", "vies"])
def test_celular_empilha_sem_rolagem_lateral(prisma_nav, banco):
    ctx, pg = _abrir(prisma_nav, banco, 390, 844, toque=True)
    m = pg.evaluate(f"""() => {{
      const fases = [...document.querySelectorAll('section.prisma-fase')].map(e => e.getBoundingClientRect());
      return {{ cabe: document.documentElement.scrollWidth <= window.innerWidth,
               empilha: fases.every((r, i) => i === 0 || r.top >= fases[i - 1].bottom - 1) }}; }}""")
    ctx.close()
    assert m == {"cabe": True, "empilha": True}, m


def test_caixas_do_estudo_real_marcadas_pela_origem(demo, tmp_path):  # noqa: F811
    from fastapi.testclient import TestClient
    h = TestClient(_app(demo[0], demo[1], tmp_path, nome="real")[0]).get("/literatura/prisma").text
    n_sch, n_man = h.count('<li class="caixa-prisma origem-scholar">'), h.count('<li class="caixa-prisma origem-manual">')
    assert n_sch >= 3 and n_man >= 3
    assert n_sch + n_man + h.count('<li class="caixa-prisma">') == 20
