"""Alvos de clique e alturas de controle medidos no navegador. Todo controle independente (link fora de frase, botao,
campo, resumo, caixa de selecao medida pelo rotulo) tem pelo menos 24 x 24 px com qualquer ponteiro. Com ponteiro fino os
controles ficam em quatro alturas (28, 36, 40 e 44 px, mais o piso de 24 do titulo de coluna que ordena); no toque,
botoes, campos, fichas e linhas de decisao tem 44 px e o botao pequeno, 36 px."""
import re
import socket
import threading
import time
from pathlib import Path

import pytest

from test_painel import demo  # noqa: F401
from test_matriz_painel import _montar
from test_autenticacao import _entrar  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
STATIC = RAIZ / "painel" / "static"

PAGINAS = (
    "/", "/estados", "/estados/pi", "/achados", "/achados/1", "/revisao/achados", "/solucoes", "/buscar-texto",
    "/literatura", "/literatura/artigos", "/literatura/artigos/1", "/literatura/triagem", "/literatura/prisma",
    "/literatura/referencias", "/literatura/matriz", "/triagem-escopo", "/analises", "/classificadores", "/metodologia",
    "/execucoes", "/execucoes/comparar", "/chamadas", "/chamadas/1", "/estatisticas-usuarios", "/conta", "/admin",
    "/admin/usuarios", "/admin/usuarios/1", "/admin/grupos", "/admin/grupos/1", "/admin/grupos/1/editar",
    "/admin/auditoria", "/admin/divulgacao", "/sobre",
)
ENTRADA = "/entrar"          # aberta sem sessao: e a unica pagina com .botao.grande e .campo input

CAMPOS = ('select, input[type="text"], input[type="search"], input[type="password"], input[type="email"], '
          'input[type="number"], input[type="date"], input[type="url"]')
# familia -> (seletor, altura com ponteiro fino, altura no toque); "min" = pelo menos esse valor (a linha pode crescer)
FAMILIAS = {
    "botao": (".botao:not(.pequeno):not(.grande)", 36, 44),
    "botao pequeno": (".botao.pequeno", 28, 36),
    "botao grande": (".botao.grande", 44, 44),
    "alternar menu e tema": (".menu-alternar, .tema-alternar", 36, 44),
    "sair": (".form-sair button", 36, 44),
    "ficha de motivo": (".chip-motivo", 36, 44),
    "campo": (CAMPOS, 36, 44),
    "linha de decisao": (".btn-decisao, .btn-pular", "min40", "min44"),
    "titulo de coluna que ordena": ("button.ordenar", 24, 24),
}

MEDIR = """(familias) => {
  const visivel = el => { const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity === 0) return false;
    const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const nome = e => `${e.tagName.toLowerCase()}.${(e.className || '').toString().trim().replace(/\\s+/g, '.').slice(0, 40)}`;
  const linhas = e => { const g = document.createRange(); g.selectNodeContents(e);
    return new Set([...g.getClientRects()].filter(r => r.width > 1 && r.height > 1).map(r => Math.round(r.top))).size; };
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], label.rotulo-opcao';
  const pequenos = [];
  [...document.querySelectorAll(sel)].filter(visivel).forEach(e => {
    let alvo = e;
    if (e.tagName === 'INPUT' && (e.type === 'checkbox' || e.type === 'radio')) {
      const l = e.closest('label') || (e.labels && e.labels[0]); if (l) alvo = l; }
    const r = alvo.getBoundingClientRect();
    if (r.width >= 23.95 && r.height >= 23.95) return;
    if (getComputedStyle(alvo).display === 'inline') return;
    pequenos.push(`${nome(alvo)} "${(alvo.textContent || '').trim().slice(0, 25)}" ${r.width.toFixed(1)}x${r.height.toFixed(1)}`);
  });
  const medidas = {};
  for (const [familia, seletor] of Object.entries(familias)) {
    medidas[familia] = [...document.querySelectorAll(seletor)].filter(visivel)
      .map(e => [nome(e), +e.getBoundingClientRect().height.toFixed(2), linhas(e)]);
  }
  const botoes = [...document.querySelectorAll('button, .botao, input[type=submit]')].filter(visivel)
    .filter(e => linhas(e) <= 1).map(e => Math.round(e.getBoundingClientRect().height));
  return { pequenos, medidas, botoes, grosso: matchMedia('(pointer: coarse)').matches };
}"""


def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def navegador(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente: os alvos não foram medidos no navegador.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("alvos")
    clis, _ = _montar(demo, pasta, hosts_permitidos=("testserver", "127.0.0.1"))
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
    yield chromium, f"http://127.0.0.1:{porta}", cookies
    chromium.close()
    playwright.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


def _medir(navegador, toque):
    chromium, base, cookies = navegador
    opcoes = ({"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True} if toque
              else {"viewport": {"width": 1440, "height": 900}})
    seletores = {k: v[0] for k, v in FAMILIAS.items()}
    saida = {}
    for com_sessao, caminhos in ((True, PAGINAS), (False, (ENTRADA,))):
        ctx = chromium.new_context(**opcoes)
        if com_sessao:
            ctx.add_cookies(cookies)
        pg = ctx.new_page()
        for caminho in caminhos:
            resposta = pg.goto(base + caminho, wait_until="networkidle")
            assert resposta.status == 200, caminho
            saida[caminho] = pg.evaluate(MEDIR, seletores)
            assert saida[caminho]["grosso"] is toque, caminho
        ctx.close()
    return saida


@pytest.fixture(scope="module")
def computador(navegador):
    return _medir(navegador, toque=False)


@pytest.fixture(scope="module")
def celular(navegador):
    return _medir(navegador, toque=True)


def _fora_da_altura(medidas, coluna):
    erros = []
    for caminho, m in medidas.items():
        for familia, (_, fino, toque) in FAMILIAS.items():
            alvo = (fino, toque)[coluna]
            for nome, altura, linhas in m["medidas"][familia]:
                if isinstance(alvo, str):                                   # "min40": pelo menos 40 px
                    ok = altura >= int(alvo[3:]) - .05
                elif linhas > 1:                                            # rotulo que quebra so aumenta a altura
                    ok = altura >= alvo - .05
                else:
                    ok = abs(altura - alvo) <= .5
                if not ok:
                    erros.append((caminho, familia, nome, altura, alvo))
    return erros


# ---------------- tokens ----------------
def test_tokens_de_altura():
    css = (STATIC / "painel.css").read_text(encoding="utf-8")
    for nome, valor in (("--altura-compacta", "1.75rem"), ("--altura-controle", "2.25rem"), ("--altura-linha", "2.5rem"),
                        ("--tap", "2.75rem")):
        assert re.search(rf"{nome}:\s*{re.escape(valor)};", css), nome
    todas = "".join(f.read_text(encoding="utf-8") for f in sorted(STATIC.glob("*.css")))
    assert "--tap-grande" not in todas


# ---------------- piso de 24 px ----------------
def test_piso_de_24_px_no_computador(computador):
    assert {p: m["pequenos"] for p, m in computador.items() if m["pequenos"]} == {}


def test_piso_de_24_px_no_toque(celular):
    assert {p: m["pequenos"] for p, m in celular.items() if m["pequenos"]} == {}


# ---------------- alturas por familia ----------------
def test_cada_familia_aparece(computador, celular):
    """A tabela de familias so cerca o que existe: cada uma e medida em pelo menos uma pagina, nos dois aparelhos."""
    for medidas in (computador, celular):
        faltam = [f for f in FAMILIAS if not any(m["medidas"][f] for m in medidas.values())]
        assert faltam == []


def test_alturas_com_ponteiro_fino(computador):
    assert _fora_da_altura(computador, 0) == []


def test_alturas_no_toque(celular):
    assert _fora_da_altura(celular, 1) == []


def test_poucas_alturas_de_botao_no_computador(computador):
    alturas = sorted({h for m in computador.values() for h in m["botoes"]})
    assert set(alturas) <= {24, 28, 36, 40, 44}, alturas
