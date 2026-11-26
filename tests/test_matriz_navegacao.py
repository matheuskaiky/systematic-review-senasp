"""Painel da matriz (revisão de 26/11): o filtro "só os triados por pessoas" acompanha a navegação, o envio de PDF grande é
recusado pelo tamanho declarado antes de o servidor ler o corpo, e o "Ver mais" é refeito quando a largura muda."""
import asyncio
import re

import pytest

from test_matriz_painel import _post, mat  # noqa: F401
from test_painel import demo  # noqa: F401
from test_matriz_grade import navegador_matriz  # noqa: F401

Q = "?mostrar=triados"


# ---------------------------------------------------------------- P9: o filtro acompanha a navegação
def _triado_por_pessoa(mat):
    import sqlite3
    with sqlite3.connect(mat["banco"]) as c:
        c.execute("DELETE FROM triagem WHERE artigo_id = ?", (mat["aid"],))
        c.execute("INSERT INTO triagem (artigo_id, decisao, revisor, revisado_em) VALUES (?, 'incluir', 'ana', '2026-11-02T00:00:00+00:00')",
                  (mat["aid"],))


def test_links_das_celulas_levam_o_filtro(mat):
    _triado_por_pessoa(mat)
    cid = mat["cels"]["objetivo"]
    com = mat["cli"]["Revisor"].get("/literatura/matriz" + Q).text
    sem = mat["cli"]["Revisor"].get("/literatura/matriz").text
    lixo = mat["cli"]["Revisor"].get("/literatura/matriz?mostrar=x").text
    assert f'href="/literatura/matriz/celulas/{cid}?mostrar=triados"' in com
    assert f'href="/literatura/matriz/celulas/{cid}"' in sem and f'href="/literatura/matriz/celulas/{cid}"' in lixo


def test_pagina_da_celula_volta_para_o_filtro(mat):
    cid = mat["cels"]["objetivo"]
    h = mat["cli"]["Revisor"].get(f"/literatura/matriz/celulas/{cid}" + Q).text
    assert '<a href="/literatura/matriz?mostrar=triados">Matriz de revisão</a>' in h
    assert f'action="/literatura/matriz/celulas/{cid}?mostrar=triados"' in h
    h2 = mat["cli"]["Revisor"].get(f"/literatura/matriz/celulas/{cid}").text
    assert '<a href="/literatura/matriz">Matriz de revisão</a>' in h2 and f'action="/literatura/matriz/celulas/{cid}"' in h2


@pytest.mark.parametrize("consulta, destino", [(Q, "?ok=1&mostrar=triados"), ("", "?ok=1"), ("?mostrar=x", "?ok=1")])
def test_revisao_volta_com_o_filtro(mat, consulta, destino):
    cid = mat["cels"]["objetivo"]
    r = _post(mat["cli"]["Revisor"], f"/literatura/matriz/celulas/{cid}" + consulta, {"acao": "aceitar", "valor": ""})
    assert r.status_code == 303 and r.headers["location"] == f"/literatura/matriz/celulas/{cid}" + destino


def test_nova_coluna_mantem_o_filtro(mat):
    cli = mat["cli"]["Revisor"]
    assert 'action="/literatura/matriz/colunas?mostrar=triados"' in cli.get("/literatura/matriz" + Q).text
    assert 'action="/literatura/matriz/colunas"' in cli.get("/literatura/matriz").text
    r = _post(cli, "/literatura/matriz/colunas" + Q, {"rotulo": "Lacunas", "instrucao": "Quais lacunas?"})
    assert r.status_code == 303 and r.headers["location"] == "/literatura/matriz?ok=coluna&mostrar=triados"
    erro = _post(cli, "/literatura/matriz/colunas" + Q, {"rotulo": "", "instrucao": "x"})
    assert erro.status_code == 400
    assert '<a href="/literatura/matriz?mostrar=triados" aria-current="page">Só os triados por pessoas</a>' in erro.text


# ---------------------------------------------------------------- P7: tamanho declarado antes de ler o corpo
def _enviar_cru(app, cabecalhos):
    """Chama o app ASGI direto, com os cabeçalhos dados e um corpo mínimo (o tamanho declarado pode ser mentira)."""
    respostas = []

    async def receive():
        return {"type": "http.request", "body": b"--x--\r\n", "more_body": False}

    async def send(msg):
        respostas.append(msg)
    scope = {"type": "http", "method": "POST", "path": "/literatura/artigos/1/pdf", "raw_path": b"/literatura/artigos/1/pdf",
             "query_string": b"", "headers": [(b"host", b"testserver"), (b"origin", b"http://testserver")] + cabecalhos,
             "scheme": "http", "server": ("testserver", 80), "client": ("127.0.0.1", 1), "http_version": "1.1",
             "root_path": ""}
    import threading
    erro = []

    def rodar():                                    # thread própria: o Playwright pode manter um laço ativo nesta
        try:
            asyncio.run(app(scope, receive, send))
        except BaseException as e:                  # noqa: BLE001 - devolvido ao teste
            erro.append(e)
    t = threading.Thread(target=rodar)
    t.start()
    t.join()
    if erro:
        raise erro[0]
    status = next(m["status"] for m in respostas if m["type"] == "http.response.start")
    corpo = b"".join(m.get("body", b"") for m in respostas if m["type"] == "http.response.body").decode()
    return status, corpo


@pytest.fixture
def app_local(demo, tmp_path):  # noqa: F811
    import shutil
    from test_painel import _app
    copia = tmp_path / "demo.db"
    shutil.copy(demo[0], copia)
    app, ctx = _app(copia, demo[1], tmp_path)
    return app


@pytest.mark.parametrize("tamanho", [b"21000001", b"999999999999", b"9" * 5000, b"1" + b"0" * 40])
def test_envio_grande_recusado_sem_ler_o_corpo(app_local, monkeypatch, tamanho):
    from starlette.requests import Request
    lidos = []

    async def form_proibido(self, *a, **k):
        lidos.append(1)
        raise AssertionError("o corpo não devia ser lido")
    monkeypatch.setattr(Request, "form", form_proibido)
    status, corpo = _enviar_cru(app_local, [(b"content-type", b"multipart/form-data; boundary=x"), (b"content-length", tamanho)])
    assert status == 400 and "O arquivo passa de 20 MB." in corpo and lidos == []


def test_envio_sem_tamanho_declarado_e_recusado(app_local, monkeypatch):
    from starlette.requests import Request

    async def form_proibido(self, *a, **k):
        raise AssertionError("o corpo não devia ser lido")
    monkeypatch.setattr(Request, "form", form_proibido)
    status, corpo = _enviar_cru(app_local, [(b"content-type", b"multipart/form-data; boundary=x")])
    assert status == 400 and "O envio precisa declarar o tamanho do arquivo." in corpo


@pytest.mark.parametrize("tamanho", [b"21000000", b"abc", b"-1"])
def test_tamanho_no_limite_ou_invalido(app_local, tamanho):
    status, corpo = _enviar_cru(app_local, [(b"content-type", b"multipart/form-data; boundary=x"), (b"content-length", tamanho)])
    if tamanho == b"21000000":
        assert "O arquivo passa de 20 MB." not in corpo                        # no limite: segue para as conferências de sempre
    else:
        assert status == 400 and "O envio precisa declarar o tamanho do arquivo." in corpo


# ---------------------------------------------------------------- P8: "Ver mais" refeito quando a largura muda
def test_ver_mais_e_refeito_ao_mudar_a_janela_e_o_menu(navegador_matriz):  # noqa: F811
    from playwright.sync_api import expect
    chromium, base, cels = navegador_matriz
    ctx = chromium.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page()
    pg.goto(base + "/literatura/matriz")
    longo = pg.locator(f'button[aria-controls="mv-{cels["objetivo"]}"]')
    curto = pg.locator(f'button[aria-controls="mv-{cels["metodo"]}"]')
    expect(longo).to_be_visible()
    pg.evaluate("id => { document.getElementById(id).textContent = 'Curto.'; }", f'mv-{cels["objetivo"]}')
    pg.set_viewport_size({"width": 1200, "height": 900})
    expect(longo).to_be_hidden(timeout=2000)                                  # deixou de estar cortado: o botão some
    pg.evaluate("id => { document.getElementById(id).textContent = 'x '.repeat(900); }", f'mv-{cels["metodo"]}')
    pg.locator("button[data-menu-alternar]").click()
    expect(curto).to_be_visible(timeout=2000)                                 # passou a estar cortado: o botão aparece
    ctx.close()


def test_zeros_a_esquerda_contam_pelo_valor(app_local):
    """`000…021000000` declara 21 000 000: passa da conferência de tamanho (segue para as de sempre)."""
    status, corpo = _enviar_cru(app_local, [(b"content-type", b"multipart/form-data; boundary=x"),
                                            (b"content-length", b"0" * 5000 + b"21000000")])
    assert "O arquivo passa de 20 MB." not in corpo and "precisa declarar" not in corpo
