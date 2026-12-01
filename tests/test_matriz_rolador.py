"""Matriz de revisao com rolador proprio: o cabecalho fica no topo do conteiner e a coluna do artigo fica a esquerda, com fundo
opaco; cada celula tem de 224 a 256 px de largura e no maximo quatro linhas de texto em repouso, com "Ver mais" e o selo de
origem de pelo menos 24 px; nenhuma linha passa de 120 px. O titulo do artigo e um link de linha (sem sublinhado, peso 500) e o
aviso permanente vira uma nota de uma linha."""
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_painel import demo  # noqa: E402,F401
from test_matriz_painel import _montar, _cel, FIXAS  # noqa: E402
from adaptadores.repositorio_sqlite import RepositorioSQLite  # noqa: E402

RAIZ = Path(__file__).resolve().parent.parent
NOTA = "Preenchido pelo modelo a partir do texto do artigo; confira a evidência antes de usar."
LONGO = ("O estudo descreve o uso de reconhecimento facial por policiais em grandes eventos, com entrevistas, observação "
         "direta e análise documental, e discute riscos de viés, falta de transparência e ausência de avaliação de impacto. ") * 3
N_ARTIGOS = 30
EXTRAS = [{"id": f"extra{i}", "rotulo": f"Coluna {i}", "instrucao": "z"} for i in range(1, 6)]   # 8 colunas: a grade passa da largura


def _semear(banco):
    repo = RepositorioSQLite(banco)
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT ?", (N_ARTIGOS,))]
    repo.garantir_colunas_fixas(FIXAS + EXTRAS)
    for aid in ids:
        did, _ = repo.salvar_documento_artigo(aid, "pdf", "envio", f"a{aid}", f"s{aid}", [(1, LONGO), (2, "Curto.")], "pypdf",
                                              enviado_por="ana")
        repo.salvar_celulas_matriz(aid, did, [_cel("objetivo", LONGO, "O estudo descreve o uso de reconhecimento facial", 1),
                                              _cel("metodo", "Entrevistas.", "Curto.", 2)]
                                   + [_cel(c["id"], "Curto.", "Curto.", 2) for c in EXTRAS], None, "m1")
    repo.conn.close()
    return ids


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def matriz_nav(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente: a matriz não foi medida no navegador.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("matriz")
    clis, banco = _montar(demo, pasta, hosts_permitidos=("testserver", "127.0.0.1"))
    _semear(banco)
    admin = clis["Administrador"]
    cookies = [{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in admin.cookies.items()]
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(admin.app, host="127.0.0.1", port=porta, log_level="error"))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    for _ in range(100):
        if servidor.started:
            break
        time.sleep(.05)
    playwright = sync_playwright().start()
    try:
        chromium = playwright.chromium.launch()
    except Exception as erro:  # noqa: BLE001
        playwright.stop()
        servidor.should_exit = True
        pytest.skip(f"Chromium não pôde ser aberto ({str(erro).splitlines()[0][:120]}).")
    ctx = chromium.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_cookies(cookies)
    yield ctx, f"http://127.0.0.1:{porta}", admin
    ctx.close()
    chromium.close()
    playwright.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


def _abrir(matriz_nav):
    ctx, base, _ = matriz_nav
    pg = ctx.new_page()
    assert pg.goto(base + "/literatura/matriz", wait_until="networkidle").status == 200
    assert pg.locator(".matriz-tabela tbody tr").count() >= 20        # os excluidos pelo modelo ficam fora por padrao
    return pg


def test_rolador_proprio_no_modelo():
    t = (RAIZ / "painel" / "templates" / "matriz.html").read_text(encoding="utf-8")
    assert '<div class="tabela-rolavel matriz-rolavel">' in t


def test_aviso_vira_nota_de_uma_linha(matriz_nav):
    _, _, admin = matriz_nav
    h = admin.get("/literatura/matriz").text
    assert f'<p class="nota-matriz">{NOTA}</p>' in h
    assert h.count(NOTA) == 1 and f'role="status">{NOTA}' not in h


def test_nota_sem_caixa_e_em_texto_mutado(matriz_nav):
    pg = _abrir(matriz_nav)
    assert pg.locator("p.nota-matriz").count() == 1
    m = pg.evaluate("""() => { const p = document.querySelector('p.nota-matriz'), s = getComputedStyle(p), r = p.getBoundingClientRect();
      const lh = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.5;
      return { borda: s.borderTopWidth, fundo: s.backgroundColor, linhas: Math.round(r.height / lh) }; }""")
    pg.close()
    assert m["borda"] == "0px" and m["fundo"] in ("rgba(0, 0, 0, 0)", "transparent") and m["linhas"] == 1


def test_celulas_e_linhas_contidas(matriz_nav):
    pg = _abrir(matriz_nav)
    m = pg.evaluate("""() => ({
      linhas: [...document.querySelectorAll('.matriz-tabela tbody tr')].map(r => r.getBoundingClientRect().height),
      larguras: [...document.querySelectorAll('.matriz-tabela td.matriz-celula')].map(c => c.getBoundingClientRect().width),
      ver_mais: [...document.querySelectorAll('.matriz-ver-mais')].filter(b => !b.hidden).map(b => b.getBoundingClientRect().height),
      selos: [...document.querySelectorAll('a.matriz-selo')].map(a => a.getBoundingClientRect().height) })""")
    pg.close()
    assert [h for h in m["linhas"] if h > 120] == []
    assert [w for w in m["larguras"] if not 224 <= w <= 256] == []
    assert len(m["ver_mais"]) >= len(m["linhas"]) and [h for h in m["ver_mais"] if h < 24] == []
    assert len(m["selos"]) >= 7 * len(m["linhas"]) and [h for h in m["selos"] if h < 24] == []


def test_ver_mais_abre_o_texto_inteiro(matriz_nav):
    pg = _abrir(matriz_nav)
    b = pg.locator(".matriz-ver-mais:not([hidden])").first
    antes = pg.evaluate("() => document.querySelector('.matriz-tabela tbody tr').getBoundingClientRect().height")
    b.click()
    depois = pg.evaluate("() => document.querySelector('.matriz-tabela tbody tr').getBoundingClientRect().height")
    expandido = b.get_attribute("aria-expanded")
    pg.close()
    assert expandido == "true" and depois > antes


def test_cabecalho_fixo_no_rolador_que_cabe_na_janela(matriz_nav):
    pg = _abrir(matriz_nav)
    assert pg.locator(".matriz-rolavel").count() == 1
    m = pg.evaluate("""() => { const c = document.querySelector('.matriz-rolavel'), b = document.querySelector('.banner');
      const barra = b ? b.getBoundingClientRect().bottom : 0;
      window.scrollTo(0, c.getBoundingClientRect().top + window.scrollY - barra);
      const rc0 = c.getBoundingClientRect();
      c.scrollTop = 600;
      const th = document.querySelector('.matriz-tabela thead th:nth-child(3)'), r = th.getBoundingClientRect(), rc = c.getBoundingClientRect();
      const e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return { cabe: rc0.top >= barra - 1 && rc0.bottom <= window.innerHeight + 1, rolou: c.scrollTop > 0,
               colado: Math.abs(r.top - rc.top) <= 2, visivel: !!e && th.contains(e) }; }""")
    pg.close()
    assert m == {"cabe": True, "rolou": True, "colado": True, "visivel": True}, m


def test_coluna_do_artigo_fixa_com_rolagem_horizontal(matriz_nav):
    pg = _abrir(matriz_nav)
    assert pg.locator(".matriz-rolavel").count() == 1
    m = pg.evaluate("""() => { const c = document.querySelector('.matriz-rolavel'); c.scrollLeft = 300;
      const th = document.querySelector('.matriz-tabela tbody tr th[scope="row"]'), r = th.getBoundingClientRect(), rc = c.getBoundingClientRect();
      const e = document.elementFromPoint(r.left + 8, r.top + 8);
      return { rolou: c.scrollLeft > 0, colado: Math.abs(r.left - rc.left) <= 2, visivel: !!e && th.contains(e),
               fundo: getComputedStyle(th).backgroundColor }; }""")
    pg.close()
    assert m["rolou"] and m["colado"] and m["visivel"], m
    assert m["fundo"] not in ("rgba(0, 0, 0, 0)", "transparent")


def test_titulo_do_artigo_e_link_de_linha(matriz_nav):
    pg = _abrir(matriz_nav)
    m = pg.evaluate("""() => { const a = document.querySelector('.matriz-tabela tbody th[scope="row"] a'), s = getComputedStyle(a);
      return { sub: s.textDecorationLine, peso: s.fontWeight }; }""")
    pg.close()
    assert m == {"sub": "none", "peso": "500"}


def test_na_impressao_a_matriz_sai_inteira(matriz_nav):
    pg = _abrir(matriz_nav)
    pg.emulate_media(media="print")
    m = pg.evaluate("""() => { const c = document.querySelector('.matriz-rolavel'); const s = getComputedStyle(c);
      return { altura: s.maxHeight, rolagem: s.overflowY, inteira: c.scrollHeight <= c.clientHeight + 1 }; }""")
    pg.close()
    assert m == {"altura": "none", "rolagem": "visible", "inteira": True}, m
