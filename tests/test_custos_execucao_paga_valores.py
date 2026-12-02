"""Página "Custos das execuções pagas": cada valor em dólares fica numa linha só ("US$" junto do número), também no
celular, dentro das tabelas que rolam de lado. As células de valor levam a classe `valor-usd`, que não quebra linha."""
import re
import threading
import time
from pathlib import Path

import pytest

from datetime import datetime, timezone

from test_pagina_custos_execucao_paga import (_entrar, _linhas, _nunca_abre_o_data_real, _pedido, _texto, _montar,  # noqa: F401
                                              URL)
from test_painel import demo  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
REGRA = re.compile(r"td\.valor-usd\s*\{\s*white-space:\s*nowrap;\s*\}")


@pytest.fixture
def painel(demo, tmp_path, monkeypatch):  # noqa: F811
    """O mesmo painel do vies da pagina de custos, aceitando tambem 127.0.0.1 (o servidor do navegador)."""
    from painel import app as P
    original = P.Contexto

    def contexto(*a, **k):
        if k.get("hosts_permitidos") == ("testserver",):
            k["hosts_permitidos"] = ("testserver", "127.0.0.1")
        return original(*a, **k)
    import test_pagina_custos_execucao_paga as T
    monkeypatch.setattr(T, "Contexto", contexto)
    return _montar(demo, tmp_path, "vies")


def _dados(painel):  # noqa: F811
    cli, contas, ids, copia = painel
    contas.conceder_execucao_paga(ids["maria"], banco="vies", motivo="m", limite_mensal_usd=12345.5, valida_ate=None,
                                  admin_login="chefe", agora=datetime.now(timezone.utc).isoformat())
    _pedido(copia, ids["maria"], "maria", "concluido", 1234.5678, custo_real=2345.25)
    _pedido(copia, ids["zuleica"], "zuleica", "confirmado", 0.5)
    _entrar(cli, "chefe")
    return cli


def _celulas(t, tabela_id):
    m = re.search(rf'<table[^>]*id="{tabela_id}".*?</table>', t, re.S)
    assert m is not None, tabela_id
    corpo = re.search(r"<tbody>(.*?)</tbody>", m.group(0), re.S).group(1)
    return [re.findall(r"<td([^>]*)>", tr) for tr in re.findall(r"<tr>(.*?)</tr>", corpo, re.S)]


def test_celulas_de_valor_tem_a_classe(painel):  # noqa: F811
    cli = _dados(painel)
    t = cli.get(URL).text
    # resumo: Pessoa, Pedidos, Reservado, Custo real, Limite mensal, Sem custo real, Acima da estimativa
    for attrs in _celulas(t, "custos-por-pessoa"):
        assert attrs == ["", "", ' class="valor-usd"', ' class="valor-usd"', ' class="valor-usd"', "", ""]
    # pedidos (administrador): Pedido, Pessoa, Situação, Confirmado em, Estimativa, Custo real, Alerta
    for attrs in _celulas(t, "custos-pedidos"):
        assert attrs == ["", "", "", "", ' class="valor-usd"', ' class="valor-usd"', ""]
    assert t.count('class="valor-usd"') == 2 * 3 + 2 * 2


def test_celulas_de_valor_sem_a_coluna_pessoa(painel):  # noqa: F811
    cli, contas, ids, copia = painel
    _pedido(copia, ids["maria"], "maria", "concluido", 1.0, custo_real=1.25)
    _entrar(cli, "maria")
    t = cli.get(URL).text
    for attrs in _celulas(t, "custos-pedidos"):
        assert attrs == ["", "", "", ' class="valor-usd"', ' class="valor-usd"', ""]


def test_textos_das_celulas_nao_mudam(painel):  # noqa: F811
    cli = _dados(painel)
    t = _texto(cli.get(URL))
    assert _linhas(t, "custos-por-pessoa") == [
        ["maria", "1", "US$ 0,0000", "US$ 2345,2500", "US$ 12345,5000", "0", "1"],
        ["zuleica", "1", "US$ 0,5000", "US$ 0,0000", "—", "0", "0"],
    ]


def test_regra_no_fonte_e_no_css_publicado():
    fonte = (RAIZ / "design/src/painel/30_componentes.css").read_text(encoding="utf-8")
    publicado = (RAIZ / "painel/static/painel.css").read_text(encoding="utf-8")
    assert len(REGRA.findall(fonte)) == 1 and len(REGRA.findall(publicado)) == 1
    assert fonte.index(".apoio.livre") < REGRA.search(fonte).start()


def test_classe_nova_so_nesta_pagina():
    usos = [p.name for p in (RAIZ / "painel/templates").glob("*.html") if "valor-usd" in p.read_text(encoding="utf-8")]
    assert usos == ["custos_execucao_paga.html"]


# ---------------------------------------------------------------- no navegador, a 390 px
LINHAS = """() => [...document.querySelectorAll('td.valor-usd')].map(td => {
  const r = document.createRange(); r.selectNodeContents(td);
  const topos = new Set([...r.getClientRects()].filter(x => x.width > 0).map(x => Math.round(x.top)));
  return [td.textContent.trim(), topos.size, getComputedStyle(td).whiteSpace];
})"""


@pytest.fixture
def navegador(painel):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente.")
    import socket
    import uvicorn
    cli = _dados(painel)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    cli.app.state  # noqa: B018 - o mesmo app do cliente
    servidor = uvicorn.Server(uvicorn.Config(cli.app, host="127.0.0.1", port=porta, log_level="error"))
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
    cookies = [{"name": k, "value": v, "domain": "127.0.0.1", "path": "/"} for k, v in cli.cookies.items()]
    yield chromium, f"http://127.0.0.1:{porta}", cookies
    chromium.close()
    pw.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


def test_valores_numa_linha_so_no_celular(navegador):
    chromium, base, cookies = navegador
    ctx = chromium.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    ctx.add_cookies(cookies)
    pg = ctx.new_page()
    assert pg.goto(base + URL, wait_until="networkidle").status == 200
    medidas = pg.evaluate(LINHAS)
    ctx.close()
    assert len(medidas) == 10
    assert [m for m in medidas if m[1] != 1 or m[2] != "nowrap"] == []
