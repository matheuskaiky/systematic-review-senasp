"""Grade da matriz de revisão: largura total, barra de ações no topo (nova coluna num painel recolhível e planilha), valor
recolhido em linhas com "Ver mais" dentro da célula e o selo da página como link discreto para a célula."""
import re
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from adaptadores.repositorio_sqlite import RepositorioSQLite
from test_painel import _app, demo  # noqa: F401
from test_painel_acessibilidade import _regras, _sem_comentarios
from test_matriz_painel import FIXAS, PAGS, _cel, _post, mat, _t, tipar_artigos  # noqa: F401

RAIZ = Path(__file__).resolve().parent.parent
CSS = _sem_comentarios((RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8"))
JS = (RAIZ / "painel" / "static" / "painel.js").read_text(encoding="utf-8")
LONGO = ("Analisar o uso de reconhecimento facial pela polícia militar em três capitais, com entrevistas, documentos "
         "oficiais e dados de prisões entre 2019 e 2023, comparando taxas de erro e o perfil das pessoas abordadas. ") * 4


def _grade(mat, quem="Revisor"):
    return mat["cli"][quem].get("/literatura/matriz").text


# ---------------------------------------------------------------- largura total
def test_pagina_da_matriz_usa_o_layout_largo(mat):
    assert '<div class="layout layout-largo">' in _grade(mat)


def test_outras_paginas_nao_usam_o_layout_largo(mat):
    h = mat["cli"]["Revisor"].get(f'/literatura/matriz/celulas/{mat["cels"]["objetivo"]}').text
    assert "layout-largo" not in h


def test_layout_largo_libera_a_largura_do_conteudo():
    assert _regras(CSS)[".layout-largo main"].get("--larg-conteudo") == "100%"


# ---------------------------------------------------------------- barra de ações no topo
def test_barra_de_acoes_antes_da_tabela_com_nova_coluna_e_planilha(mat):
    h = _grade(mat)
    barra = h.index('class="matriz-barra"')
    assert barra < h.index("<table")
    trecho = h[barra:h.index("<table")]
    assert re.search(r'<details class="matriz-nova-coluna">\s*<summary class="botao">\+ Nova coluna</summary>', trecho)
    assert 'action="/literatura/matriz/colunas"' in trecho
    assert re.search(r'<a class="botao secundario matriz-baixar" href="/literatura/matriz.xlsx">Baixar a planilha</a>', trecho)
    assert trecho.index("matriz-nova-coluna") < trecho.index("matriz-baixar")


def test_formulario_de_coluna_so_na_barra(mat):
    h = _grade(mat)
    assert h.count('action="/literatura/matriz/colunas"') == 1 and "<h2>Nova coluna</h2>" not in h
    assert h.count("Baixar a planilha") == 1


def test_leitor_nao_ve_nova_coluna(mat):
    h = _grade(mat, "Leitor")
    assert "matriz-nova-coluna" not in h and "+ Nova coluna" not in h


def test_painel_da_coluna_abre_quando_ha_erro_e_mantem_o_digitado(mat):
    cli = mat["cli"]["Revisor"]
    r = _post(cli, "/literatura/matriz/colunas", {"rotulo": "Contexto", "instrucao": ""})
    assert r.status_code == 400
    assert '<details class="matriz-nova-coluna" open>' in r.text and 'value="Contexto"' in r.text


def test_painel_da_coluna_fechado_sem_erro(mat):
    assert '<details class="matriz-nova-coluna" open' not in _grade(mat)


# ---------------------------------------------------------------- célula: valor, ver mais e selo
def test_celula_com_valor_botao_ver_mais_e_selo_link(mat):
    h = _grade(mat)
    cid = mat["cels"]["objetivo"]
    assert re.search(rf'<span class="matriz-valor" id="mv-{cid}">Analisar o reconhecimento facial</span>', h)
    assert re.search(rf'<button type="button" class="matriz-ver-mais" aria-controls="mv-{cid}" aria-expanded="false" hidden>Ver mais</button>', h)
    assert re.search(rf'<a class="matriz-selo" href="/literatura/matriz/celulas/{cid}">Segundo o modelo · p\. 1</a>', h)


def test_celula_sem_valor_nao_tem_ver_mais(demo, tmp_path):  # noqa: F811
    from test_matriz_painel import _montar
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.garantir_colunas_fixas(FIXAS)
    did, _ = repo.salvar_documento_artigo(aid, "pdf", "envio", "a", "s", PAGS, "pypdf")
    repo.salvar_celulas_matriz(aid, did, [_cel("objetivo", None, None, 0)], None, "m1")
    cid = repo.celulas_matriz([aid])[0]["celula_id"]
    repo.conn.close()
    h = clis["Revisor"].get("/literatura/matriz").text
    assert f'aria-controls="mv-{cid}"' not in h and f'href="/literatura/matriz/celulas/{cid}"' in h


def test_valor_recolhido_em_quatro_linhas_e_aberto_sem_limite():
    regras = _regras(CSS)
    assert regras[".matriz-valor"].get("-webkit-line-clamp") == "4"
    aberto = [d for s, d in regras.items() if "matriz-valor-aberto" in s]
    assert aberto and any(d.get("-webkit-line-clamp") in ("none", "unset") or d.get("display") == "block" for d in aberto)


def test_celula_da_tabela_continua_celula_de_tabela_e_o_conteudo_em_grade():
    regras = _regras(CSS)
    for seletor, decl in regras.items():
        if seletor.strip() == ".matriz-celula":
            assert decl.get("display", "table-cell") == "table-cell", (seletor, decl)
    assert regras[".matriz-conteudo"].get("display") == "grid"


def test_script_do_ver_mais():
    assert "matriz-ver-mais" in JS and "matriz-valor-aberto" in JS and "Ver menos" in JS


# ---------------------------------------------------------------- no navegador
def _porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def navegador_matriz(demo, tmp_path_factory):  # noqa: F811
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright não está instalado neste ambiente: o comportamento do painel.js não foi conferido no navegador.")
    import uvicorn
    pasta = tmp_path_factory.mktemp("matriz_navegador")
    copia = pasta / "demo.db"
    shutil.copy(demo[0], copia)
    tipar_artigos(copia)
    repo = RepositorioSQLite(copia)
    aid = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.garantir_colunas_fixas(FIXAS)
    did, _ = repo.salvar_documento_artigo(aid, "pdf", "envio", "a", "s", PAGS, "pypdf")
    repo.salvar_celulas_matriz(aid, did, [_cel("objetivo", LONGO, "Este estudo analisa o reconhecimento facial", 1),
                                          _cel("metodo", "Entrevistas.", "Usamos entrevistas com 30 policiais.", 2)], None, "m1")
    cels = {c["coluna_id"]: c["celula_id"] for c in repo.celulas_matriz([aid])}
    repo.conn.close()
    app, ctx = _app(copia, demo[1], pasta)
    porta = _porta_livre()
    servidor = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="error"))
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
    yield chromium, f"http://127.0.0.1:{porta}", cels
    chromium.close()
    playwright.stop()
    servidor.should_exit = True
    fio.join(timeout=5)


def test_ver_mais_abre_e_fecha_o_texto_longo_e_some_no_curto(navegador_matriz):
    from playwright.sync_api import expect
    chromium, base, cels = navegador_matriz
    ctx = chromium.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page()
    pg.goto(base + "/literatura/matriz")
    longo = pg.locator(f'button[aria-controls="mv-{cels["objetivo"]}"]')
    curto = pg.locator(f'button[aria-controls="mv-{cels["metodo"]}"]')
    valor = pg.locator(f'#mv-{cels["objetivo"]}')
    expect(longo).to_be_visible()
    expect(curto).to_be_hidden()
    altura = valor.bounding_box()["height"]
    longo.click()
    expect(longo).to_have_text("Ver menos")
    expect(longo).to_have_attribute("aria-expanded", "true")
    expect(valor).to_have_class(re.compile(r"\bmatriz-valor-aberto\b"))
    assert valor.bounding_box()["height"] > altura * 1.5
    longo.click()
    expect(longo).to_have_text("Ver mais")
    expect(longo).to_have_attribute("aria-expanded", "false")
    assert abs(valor.bounding_box()["height"] - altura) < 2
    ctx.close()
