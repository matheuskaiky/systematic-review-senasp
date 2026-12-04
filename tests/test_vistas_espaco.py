"""Espaco da barra de vistas e das paginas curtas no celular: a barra fica a 12 px do que vem abaixo dela, e no celular o conteudo comeca
logo abaixo do menu mesmo numa pagina curta (antes a grade esticava a linha do menu e abria um vao acima do conteudo)."""
import re
import threading
import time
from pathlib import Path

import pytest

from test_painel import _app, demo  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
FONTE_COMP = RAIZ / "design/src/painel/30_componentes.css"
FONTE_LAYOUT = RAIZ / "design/src/painel/20_layout.css"
PUBLICADO = RAIZ / "painel/static/painel.css"


def test_regras_no_fonte_e_no_publicado():
    comp, layout, pub = (p.read_text(encoding="utf-8") for p in (FONTE_COMP, FONTE_LAYOUT, PUBLICADO))
    regra = re.compile(r"\.abas\.vistas\s*\{[^}]*\bmargin-bottom:\s*var\(--esp-3\);[^}]*\}")
    assert len(regra.findall(comp)) == 1 and len(regra.findall(pub)) == 1
    celular = re.search(r"@media \(max-width: 900px\) \{\s*\.layout \{([^}]*)\}", layout).group(1)
    assert "align-content: start;" in celular
    assert re.search(r"@media \(max-width: 900px\) \{\s*\.layout \{[^}]*align-content: start;[^}]*\}", pub)


MEDIR = """() => {
  const m = document.querySelector('main'), menu = document.querySelector('nav.menu'), v = document.querySelector('nav.vistas');
  const prox = v ? v.nextElementSibling : null;
  return {vao: m.getBoundingClientRect().top - menu.getBoundingClientRect().bottom,
          barra_titulo: prox ? prox.getBoundingClientRect().top - v.getBoundingClientRect().bottom : null};
}"""


@pytest.fixture(scope="module")
def navegador(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente.")
    import socket
    import uvicorn
    banco, raw = demo
    app, _ = _app(banco, raw, tmp_path_factory.mktemp("espaco"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error"))
    fio = threading.Thread(target=servidor.run, daemon=True)
    fio.start()
    for _ in range(100):
        if servidor.started:
            break
        time.sleep(.05)
    pw = sync_playwright().start()
    try:
        chromium = pw.chromium.launch()
    except Exception as erro:  # noqa: BLE001
        pw.stop()
        servidor.should_exit = True
        pytest.skip(f"Chromium não pôde ser aberto ({str(erro).splitlines()[0][:120]}).")
    yield chromium, f"http://127.0.0.1:{porta}"
    chromium.close()
    pw.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


@pytest.mark.parametrize("largura", [390, 1440])
@pytest.mark.parametrize("rota, com_barra", [("/execucoes/comparar", True), ("/execucoes", True), ("/chamadas", True),
                                             ("/pagina-que-nao-existe", False), ("/sobre", False)])
def test_espacos_no_navegador(navegador, largura, rota, com_barra):
    chromium, base = navegador
    pg = chromium.new_page(viewport={"width": largura, "height": 844})
    pg.goto(base + rota, wait_until="networkidle")
    m = pg.evaluate(MEDIR)
    pg.close()
    if largura == 390:
        assert m["vao"] <= 1, m                     # conteudo colado ao menu, sem vao
    if com_barra:
        assert abs(m["barra_titulo"] - 12) <= 1, m  # 0,75 rem abaixo da barra
    else:
        assert m["barra_titulo"] is None
