"""Envio de PDFs em lote pelo painel: a página /literatura/matriz/pdfs recebe vários arquivos `<número do artigo>.pdf` e decide
cada um pela mesma regra da linha de comando (`aplicacao.matriz.registrar_lote`), mostrando as linhas e o resumo."""
import asyncio
import io
import re
import shutil
import threading

import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from apoio_pdf import pdf_com_paginas
from dominio import autenticacao as A
from painel.rotas_extras import matriz as RM
from test_autenticacao import _csrf
from test_matriz_painel import _montar
from test_painel import demo  # noqa: F401

ROTA = "/literatura/matriz/pdfs"
PDF_A = pdf_com_paginas(["Primeira pagina do artigo.", "Segunda pagina."])
PDF_B = pdf_com_paginas(["Outro artigo."])
FORM = 'action="/literatura/matriz/pdfs"'
ENTRADA = '<input id="pdfs-lote" type="file" name="arquivos" accept="application/pdf" multiple required>'


def _t(h):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()


@pytest.fixture
def amb(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path)
    repo = RepositorioSQLite(banco)
    ids = [r[0] for r in repo.conn.execute("SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 3")]
    repo.conn.close()
    return {"cli": clis, "banco": banco, "ids": ids}


def _enviar(cli, arquivos, csrf=None):
    files = [("arquivos", (n, io.BytesIO(c), "application/pdf")) for n, c in arquivos]
    return cli.post(ROTA, data={"csrf": _csrf(cli) if csrf is None else csrf}, files=files or None, follow_redirects=False)


def _docs(banco):
    repo = RepositorioSQLite(banco)
    try:
        return {r[0]: (r[1], r[2]) for r in repo.conn.execute("SELECT artigo_id, origem, enviado_por FROM artigo_documentos")}
    finally:
        repo.conn.close()


# ======================= permissões e ligação =======================

def test_regras_da_rota():
    regras = {(m, c): p for m, c, p in A.REGRAS_ROTAS}
    assert regras[("GET", ROTA)] == "triar_artigos" and regras[("POST", ROTA)] == "triar_artigos"


@pytest.mark.parametrize("grupo, ve", [("Revisor", True), ("Administrador", True), ("Leitor", False)])
def test_link_na_matriz_so_para_quem_envia(amb, grupo, ve):
    h = amb["cli"][grupo].get("/literatura/matriz").text
    assert ('<a class="botao secundario" href="/literatura/matriz/pdfs">Enviar PDFs em lote</a>' in h) is ve


def test_leitor_nao_abre_nem_envia(amb):
    cli = amb["cli"]["Leitor"]
    assert cli.get(ROTA, follow_redirects=False).status_code == 403
    assert _enviar(cli, [(f"{amb['ids'][0]}.pdf", PDF_A)], csrf="x").status_code == 403
    assert _docs(amb["banco"]) == {}


# ======================= página =======================

def test_pagina_com_formulario(amb):
    r = amb["cli"]["Revisor"].get(ROTA)
    h = r.text
    assert r.status_code == 200
    assert "<title>Enviar PDFs em lote" in h and "<h1>Enviar PDFs em lote</h1>" in h
    assert '<p class="trilha"><a href="/literatura/artigos">Literatura</a> › <a href="/literatura/matriz">Matriz de revisão</a> › Enviar PDFs em lote</p>' in h
    assert ("Cada arquivo deve se chamar &lt;número do artigo&gt;.pdf, por exemplo 123.pdf. "
            "No máximo 20 arquivos por envio e 20 MB por arquivo.") in h
    assert f'<form method="post" {FORM} enctype="multipart/form-data">' in h
    assert '<label for="pdfs-lote">Arquivos PDF</label>' in h and ENTRADA in h
    assert '<button class="botao" type="submit">Enviar</button>' in h
    assert re.search(r'<input type="hidden" name="csrf" value="[^"]+">', h)
    assert 'role="status"' not in h


@pytest.mark.parametrize("ctx, texto", [
    ({"brutos_aqui": False}, "O envio de PDF só funciona no computador da coleta."),
    ({"extrator": False}, "O envio de PDF não está configurado neste painel."),
    ({"brutos_aqui": False, "extrator": False}, "O envio de PDF só funciona no computador da coleta."),
])
def test_pagina_sem_envio_possivel_mostra_o_motivo(demo, tmp_path, ctx, texto):  # noqa: F811
    extra = dict(ctx)
    extrator = extra.pop("extrator", True)
    clis, _ = _montar(demo, tmp_path, extrator=extrator, **extra)
    h = clis["Revisor"].get(ROTA).text
    assert texto in _t(h) and FORM not in h and ENTRADA not in h


# ======================= envio =======================

def test_lote_misto(amb):
    a, b, c = amb["ids"]
    cli = amb["cli"]["Revisor"]
    r = _enviar(cli, [(f"{a}.pdf", PDF_A), ("leia-me.txt", b"x"), (f"{b}.pdf", PDF_B), ("999999.pdf", PDF_A),
                      (f"{c}.pdf", pdf_com_paginas([""]))])
    assert r.status_code == 200
    t = _t(r.text)
    linhas = [
        f"{a}.pdf: registrado para o artigo {a}, 2 páginas (2 com texto).",
        "leia-me.txt: ignorado (o nome deve ser <número do artigo>.pdf)",
        f"{b}.pdf: registrado para o artigo {b}, 1 páginas (1 com texto).",
        "999999.pdf: recusado (Artigo inexistente.)",
        f"{c}.pdf: recusado (O documento não tem texto em nenhuma página.)",
    ]
    assert '<p class="aviso" role="status">Registrados: 2. Já registrados: 0. Recusados: 2. Ignorados: 1.</p>' in r.text
    assert re.findall(r"<li>(.*?)</li>", r.text.split('role="status"')[1].split("</ul>")[0]) == [
        l.replace("<", "&lt;").replace(">", "&gt;") for l in linhas]
    assert t.index("Registrados: 2.") < t.index(linhas[0])
    assert FORM in r.text and ENTRADA in r.text                    # o formulário continua na página, para outro lote
    assert _docs(amb["banco"]) == {a: ("envio", "revisor"), b: ("envio", "revisor")}


def test_reenvio_do_mesmo_lote_nao_muda_nada(amb):
    a = amb["ids"][0]
    cli = amb["cli"]["Revisor"]
    _enviar(cli, [(f"{a}.pdf", PDF_A)])
    antes = _docs(amb["banco"])
    r = _enviar(cli, [(f"{a}.pdf", PDF_A)])
    assert f"{a}.pdf: já estava registrado para o artigo {a}." in _t(r.text)
    assert "Registrados: 0. Já registrados: 1. Recusados: 0. Ignorados: 0." in r.text
    assert _docs(amb["banco"]) == antes


def test_nome_com_marcacao_e_escapado(amb):
    r = _enviar(amb["cli"]["Revisor"], [("<b>.pdf", b"x")])
    assert "<li>&lt;b&gt;.pdf: ignorado (o nome deve ser &lt;número do artigo&gt;.pdf)</li>" in r.text


def test_arquivo_acima_de_20_mb_e_recusado_sem_ler(amb):
    a = amb["ids"][0]
    r = _enviar(amb["cli"]["Revisor"], [(f"{a}.pdf", b"%PDF-" + b"0" * 20_000_000)])
    assert r.status_code == 200 and f"{a}.pdf: recusado (O arquivo passa de 20 MB.)" in _t(r.text)


@pytest.mark.parametrize("tamanho", [20_000_000, 20_000_001])
def test_tamanho_de_cada_arquivo_e_o_recebido(amb, monkeypatch, tamanho):
    vistos = []

    def falso(repo, bruto, extrator, arquivos, enviado_por):
        vistos.extend((n, t) for n, t, _ in arquivos)               # não chama ler(): só o tamanho vale aqui
        return {"linhas": [], "resumo": "r", "registrados": 0, "ja_registrados": 0, "recusados": 0, "ignorados": 0}

    monkeypatch.setattr(RM, "registrar_lote", falso)
    _enviar(amb["cli"]["Revisor"], [("1.pdf", b"0" * tamanho)])
    assert vistos == [("1.pdf", tamanho)]


def test_usa_a_regra_da_aplicacao(amb, monkeypatch):
    recebidos = []

    def falso(repo, bruto, extrator, arquivos, enviado_por):
        recebidos.extend((n, t, ler()) for n, t, ler in arquivos)
        recebidos.append(enviado_por)
        return {"linhas": ["linha <um>"], "resumo": "o resumo", "registrados": 0, "ja_registrados": 0, "recusados": 0,
                "ignorados": 0}

    monkeypatch.setattr(RM, "registrar_lote", falso)
    r = _enviar(amb["cli"]["Revisor"], [("b.pdf", b"12"), ("a.pdf", b"1")])
    assert recebidos == [("b.pdf", 2, b"12"), ("a.pdf", 1, b"1"), "revisor"]  # na ordem enviada, com o tamanho de cada um
    assert '<p class="aviso" role="status">o resumo</p>' in r.text and "<li>linha &lt;um&gt;</li>" in r.text


def test_colunas_fixas_antes_do_lote_numa_escrita(amb, monkeypatch):
    ordem = []
    original = RepositorioSQLite.garantir_colunas_fixas
    monkeypatch.setattr(RepositorioSQLite, "garantir_colunas_fixas", lambda self, cols: ordem.append(("colunas", id(self))) or original(self, cols))

    def falso(repo, bruto, extrator, arquivos, enviado_por):
        ordem.append(("lote", id(repo)))
        return {"linhas": [], "resumo": "r", "registrados": 0, "ja_registrados": 0, "recusados": 0, "ignorados": 0}

    monkeypatch.setattr(RM, "registrar_lote", falso)
    _enviar(amb["cli"]["Revisor"], [("1.pdf", b"x")])
    assert [o for o, _ in ordem] == ["colunas", "lote"] and ordem[0][1] == ordem[1][1]   # o mesmo repositório: uma escrita


def test_erro_inesperado_propaga(amb, monkeypatch):
    def explode(*a, **k):
        raise RuntimeError("disco cheio")

    monkeypatch.setattr(RM, "registrar_lote", explode)
    with pytest.raises(RuntimeError, match="disco cheio"):
        _enviar(amb["cli"]["Revisor"], [(f"{amb['ids'][0]}.pdf", PDF_A)])
    assert _docs(amb["banco"]) == {}


# ======================= recusas do pedido inteiro (página de erro do painel, nada gravado) =======================

def test_sem_arquivo(amb):
    r = _enviar(amb["cli"]["Revisor"], [])
    assert _pagina_de_erro(r, "Escolha ao menos um arquivo PDF.")


def test_arquivo_sem_nome_conta_como_nenhum(amb):
    cli = amb["cli"]["Revisor"]
    r = cli.post(ROTA, data={"csrf": _csrf(cli)}, files=[("arquivos", ("", io.BytesIO(b""), "application/octet-stream"))],
                 follow_redirects=False)
    assert r.status_code == 400 and "Escolha ao menos um arquivo PDF." in _t(r.text)


def _pagina_de_erro(r, texto):
    return (r.status_code == 400 and r.headers["content-type"].startswith("text/html") and "<h1>PDFs não registrados</h1>" in r.text
            and texto in _t(r.text))


def test_mais_de_20_arquivos(amb):
    a = amb["ids"][0]
    r = _enviar(amb["cli"]["Revisor"], [(f"{a}.pdf", PDF_A)] * 21)
    assert _pagina_de_erro(r, "Não foi possível ler o envio: confira os arquivos e envie no máximo 20 por vez.")
    assert _docs(amb["banco"]) == {}


def test_limite_de_arquivos_vai_ao_leitor_do_formulario(amb, monkeypatch):
    from starlette.requests import Request
    pedidos = []
    original = Request.form

    def espiao(self, *a, **k):
        pedidos.append(k)
        return original(self, *a, **k)
    monkeypatch.setattr(Request, "form", espiao)
    _enviar(amb["cli"]["Revisor"], [(f"{amb['ids'][0]}.pdf", PDF_A)])
    assert RM.MAX_ARQUIVOS_LOTE == 20 and [(p.get("max_files"), p.get("max_fields")) for p in pedidos] == [(20, 5)]


@pytest.mark.parametrize("corpo, lido", [
    # corpo cortado: o leitor aceita o que veio, e sem o campo csrf a escrita é recusada
    (b"--b\r\nContent-Disposition: form-data; name=\"arquivos\"; filename=\"1.pdf\"\r\n\r\nabc", True),
    (b"lixo sem fronteira", False),
    (b"--outra\r\n\r\n--outra--\r\n", False),
])
def test_multipart_malformado(amb, corpo, lido):
    cli = amb["cli"]["Revisor"]
    r = cli.post(ROTA, content=corpo, headers={"content-type": "multipart/form-data; boundary=b"}, follow_redirects=False)
    if lido:
        assert r.status_code == 403 and "A verificação de segurança do formulário falhou." in _t(r.text)
    else:
        assert _pagina_de_erro(r, "Não foi possível ler o envio: confira os arquivos e envie no máximo 20 por vez.")
    assert _docs(amb["banco"]) == {}


def test_formulario_sem_multipart_nao_tem_arquivos(amb):
    cli = amb["cli"]["Revisor"]
    r = cli.post(ROTA, data={"csrf": _csrf(cli), "arquivos": "1.pdf"}, follow_redirects=False)
    assert _pagina_de_erro(r, "Escolha ao menos um arquivo PDF.") and _docs(amb["banco"]) == {}


def test_20_arquivos_passam(amb):
    a = amb["ids"][0]
    r = _enviar(amb["cli"]["Revisor"], [(f"{a}.pdf", PDF_A)] * 20)
    assert r.status_code == 200 and "Registrados: 1. Já registrados: 19. Recusados: 0. Ignorados: 0." in r.text


def _cru(app, cabecalhos):
    """Chama o app ASGI direto com os cabeçalhos dados e um corpo mínimo: o tamanho declarado pode ser mentira."""
    respostas = []

    async def receive():
        return {"type": "http.request", "body": b"--x--\r\n", "more_body": False}

    async def send(msg):
        respostas.append(msg)
    scope = {"type": "http", "method": "POST", "path": ROTA, "raw_path": ROTA.encode(), "query_string": b"",
             "headers": [(b"host", b"testserver"), (b"origin", b"http://testserver"),
                         (b"content-type", b"multipart/form-data; boundary=x")] + cabecalhos,
             "scheme": "http", "server": ("testserver", 80), "client": ("127.0.0.1", 1), "http_version": "1.1", "root_path": ""}
    erro = []

    def rodar():
        try:
            asyncio.run(app(scope, receive, send))
        except BaseException as e:  # noqa: BLE001 - devolvido ao teste
            erro.append(e)
    t = threading.Thread(target=rodar)
    t.start()
    t.join()
    if erro:
        raise erro[0]
    inicio = next(m for m in respostas if m["type"] == "http.response.start")
    html = b"".join(m.get("body", b"") for m in respostas if m["type"] == "http.response.body").decode()
    tipo = dict(inicio["headers"]).get(b"content-type", b"").decode()
    if inicio["status"] == 400:                      # toda recusa é a página de erro do painel
        assert tipo.startswith("text/html") and "<h1>PDFs não registrados</h1>" in html
    return inicio["status"], _t(html)


@pytest.fixture
def app_local(demo, tmp_path):  # noqa: F811
    from test_painel import _app
    copia = tmp_path / "demo.db"
    shutil.copy(demo[0], copia)
    app, _ = _app(copia, demo[1], tmp_path)
    return app


@pytest.fixture
def sem_ler_corpo(monkeypatch):
    from starlette.requests import Request
    lidos = []

    async def form_proibido(self, *a, **k):
        lidos.append(1)
        raise AssertionError("o corpo não devia ser lido")
    monkeypatch.setattr(Request, "form", form_proibido)
    return lidos


@pytest.mark.parametrize("tamanho", [b"420000001", b"9" * 5000, b"1" + b"0" * 40])
def test_corpo_acima_do_limite_do_lote_recusado_sem_ler(app_local, sem_ler_corpo, tamanho):
    status, corpo = _cru(app_local, [(b"content-length", tamanho)])
    assert status == 400 and "O lote passa de 400 MB; envie menos arquivos por vez." in corpo and sem_ler_corpo == []


@pytest.mark.parametrize("cab", [[], [(b"content-length", b"abc")], [(b"content-length", b"-1")], [(b"content-length", b"")],
                                 [(b"content-length", b" ")]])
def test_corpo_sem_tamanho_declarado(app_local, sem_ler_corpo, cab):
    status, corpo = _cru(app_local, cab)
    assert status == 400 and "O envio precisa declarar o tamanho do arquivo." in corpo and sem_ler_corpo == []


def test_corpo_no_limite_segue(app_local):
    status, corpo = _cru(app_local, [(b"content-length", b"420000000")])
    assert "O lote passa de 400 MB" not in corpo and "declarar o tamanho" not in corpo


def test_limite_do_lote():
    assert RM.LIMITE_CORPO_LOTE == 420_000_000


def test_csrf_invalido(amb):
    r = _enviar(amb["cli"]["Revisor"], [(f"{amb['ids'][0]}.pdf", PDF_A)], csrf="errado")
    assert r.status_code == 403 and "A verificação de segurança do formulário falhou." in _t(r.text)
    assert _docs(amb["banco"]) == {}


def test_outra_origem_recusada(amb):
    cli = amb["cli"]["Revisor"]
    r = cli.post(ROTA, data={"csrf": _csrf(cli)}, files=[("arquivos", (f"{amb['ids'][0]}.pdf", io.BytesIO(PDF_A), "application/pdf"))],
                 headers={"origin": "http://outro.exemplo"}, follow_redirects=False)
    assert r.status_code == 403 and "O pedido veio de outro site ou de outra porta" in _t(r.text) and _docs(amb["banco"]) == {}


@pytest.mark.parametrize("ctx, texto", [
    ({"brutos_aqui": False}, "O envio de PDF só funciona no computador da coleta."),
    ({"extrator": False}, "O envio de PDF não está configurado neste painel."),
    ({"brutos_aqui": False, "extrator": False}, "O envio de PDF só funciona no computador da coleta."),
])
def test_envio_impossivel_recusa(demo, tmp_path, ctx, texto):  # noqa: F811
    extra = dict(ctx)
    extrator = extra.pop("extrator", True)
    clis, banco = _montar(demo, tmp_path, extrator=extrator, **extra)
    repo = RepositorioSQLite(banco)
    a = repo.conn.execute("SELECT MIN(artigo_id) FROM artigos").fetchone()[0]
    repo.conn.close()
    r = _enviar(clis["Revisor"], [(f"{a}.pdf", PDF_A)])
    assert r.status_code == 400 and texto in _t(r.text) and _docs(banco) == {}


def test_somente_leitura_vem_antes_dos_outros_motivos(demo, tmp_path):  # noqa: F811
    clis, _ = _montar(demo, tmp_path, extrator=False, logins=False, somente_leitura=True, autenticacao=False, brutos_aqui=False)
    h = clis["Visitante"].get(ROTA).text
    assert "O painel foi iniciado com --somente-leitura; nenhum arquivo é gravado." in _t(h) and "computador da coleta" not in _t(h)


def test_somente_leitura(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, logins=False, somente_leitura=True, autenticacao=False)
    cli = clis["Visitante"]
    assert "O painel foi iniciado com --somente-leitura; nenhum arquivo é gravado." in _t(cli.get(ROTA).text)
    assert FORM not in cli.get(ROTA).text
    assert 'href="/literatura/matriz/pdfs"' not in cli.get("/literatura/matriz").text
    r = cli.post(ROTA, data={"csrf": "x"}, files=[("arquivos", ("1.pdf", io.BytesIO(PDF_A), "application/pdf"))], follow_redirects=False)
    assert r.status_code == 403 and _docs(banco) == {}



# ======================= ordem das conferências =======================

def test_tamanho_vem_antes_do_csrf(app_local, sem_ler_corpo):
    status, corpo = _cru(app_local, [(b"content-length", b"420000001")])           # sem csrf nenhum
    assert status == 400 and "O lote passa de 400 MB" in corpo


def test_sem_tamanho_vem_antes_do_csrf(app_local, sem_ler_corpo):
    status, corpo = _cru(app_local, [])
    assert status == 400 and "declarar o tamanho" in corpo


def _sem_banco(amb):
    amb["banco"].unlink()


def test_get_sem_banco(amb):
    _sem_banco(amb)
    r = amb["cli"]["Revisor"].get(ROTA)
    assert r.status_code == 503 and FORM not in r.text


def test_csrf_vem_antes_do_banco(amb):
    cli = amb["cli"]["Revisor"]
    _sem_banco(amb)
    r = _enviar(cli, [("1.pdf", PDF_A)], csrf="errado")
    assert r.status_code == 403


def test_banco_vem_antes_do_motivo(demo, tmp_path):  # noqa: F811
    clis, banco = _montar(demo, tmp_path, brutos_aqui=False)
    cli = clis["Revisor"]
    csrf = _csrf(cli)
    banco.unlink()
    r = cli.post(ROTA, data={"csrf": csrf}, files=[("arquivos", ("1.pdf", io.BytesIO(PDF_A), "application/pdf"))], follow_redirects=False)
    assert r.status_code == 503 and "computador da coleta" not in _t(r.text)


def test_motivo_vem_antes_da_falta_de_arquivo(demo, tmp_path):  # noqa: F811
    clis, _ = _montar(demo, tmp_path, brutos_aqui=False)
    r = _enviar(clis["Revisor"], [])
    assert r.status_code == 400 and "O envio de PDF só funciona no computador da coleta." in _t(r.text)
