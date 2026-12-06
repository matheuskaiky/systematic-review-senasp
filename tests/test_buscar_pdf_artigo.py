"""Botão "Buscar o PDF" na página do artigo (RD34): monta o pedido da busca de documentos pelas rotas abertas (DOI e CORE) para
esse artigo e leva à prévia da Nova execução, onde a pessoa confirma; só aparece quando o painel tem execução paga e o artigo
ainda não tem PDF registrado."""
import hashlib
import re
import sqlite3

from types import SimpleNamespace

import pytest

import main
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401
from test_pedido_matriz_documentos import BASE
from test_previa_execucao_paga import _estimativa, _pedidos, _texto

@pytest.fixture
def pag(demo, tmp_path):  # noqa: F811
    """Banco vies da demonstração com execução paga, maria com concessão; a estimativa confere os argumentos pela regra
    única do pedido pago e devolve um valor fixo (sem rede)."""
    def estimar(argumentos):
        main.validar_argumentos_do_pedido(list(argumentos))
        return _estimativa(chamadas=1, custo=0.0)
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia)


FORM = re.compile(r'<form method="post" action="/nova-execucao" class="buscar-pdf">(.*?)</form>', re.S)


def _sem_documento(copia):
    return sqlite3.connect(copia).execute(
        "SELECT MIN(artigo_id) FROM artigos WHERE artigo_id NOT IN (SELECT artigo_id FROM artigo_documentos)").fetchone()[0]


def test_formulario_exato(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}").text
    m = FORM.search(h)
    assert m, "formulário ausente"
    assert re.sub(r'name="csrf" value="[^"]*"', 'name="csrf" value="X"', m.group(0)) == (
        '<form method="post" action="/nova-execucao" class="buscar-pdf">'
        '<input type="hidden" name="csrf" value="X">'
        '<input type="hidden" name="comando" value="matriz-buscar-documentos">'
        f'<input type="hidden" name="ids" value="{aid}">'
        '<input type="hidden" name="doi_aberto" value="1">'
        '<input type="hidden" name="core" value="1">'
        '<input type="hidden" name="repetir_falhas" value="1">'
        '<button class="botao secundario" type="submit">Buscar o PDF</button>'
        '<p class="explica">Procura o texto completo em fontes abertas (OpenAlex, Unpaywall e CORE). Antes de buscar, o painel '
        'mostra a prévia do pedido para você confirmar; a busca não usa leitura paga.</p></form>')
    assert h.index('id="matriz"') < h.index('class="buscar-pdf"')                     # dentro da seção da matriz
    s = h[h.index('id="matriz"'):]
    assert s.index('class="buscar-pdf"') < s.index("</section>")


def test_enviar_leva_a_previa_com_o_pedido_certo(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    h = pag.cli.get(f"/literatura/artigos/{aid}").text
    assert FORM.search(h), "formulário ausente"
    campos = re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', FORM.search(h).group(1))
    r = pag.cli.post("/nova-execucao", data=dict(campos), follow_redirects=False)
    esperado = BASE + ["--ids", str(aid), "--repetir-falhas", "--doi-aberto", "--core"]
    assert r.status_code == 200 and "python main.py " + " ".join(esperado) in _texto(r)
    [(_pid, uid, estado, _args, _est)] = _pedidos(pag.copia)
    assert (uid, estado) == (pag.ids["maria"], "aguardando_codigo")


def test_com_pdf_registrado_sem_botao(pag):  # noqa: F811
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    aid = _sem_documento(pag.copia)
    assert 'class="buscar-pdf"' in pag.cli.get(f"/literatura/artigos/{aid}").text
    repo = RepositorioSQLite(pag.copia)
    repo.salvar_documento_artigo(aid, "pdf", "envio", "p", hashlib.sha256(b"x").hexdigest(), [(1, "texto")], "pypdf")
    repo.conn.close()
    assert 'class="buscar-pdf"' not in pag.cli.get(f"/literatura/artigos/{aid}").text


def test_com_documento_html_o_botao_continua(pag):  # noqa: F811
    """Uma página HTML registrada não é o PDF: o botão continua."""
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    aid = _sem_documento(pag.copia)
    repo = RepositorioSQLite(pag.copia)
    repo.salvar_documento_artigo(aid, "html", "download", "p", hashlib.sha256(b"h").hexdigest(), [(1, "texto")], "html")
    repo.conn.close()
    assert 'class="buscar-pdf"' in pag.cli.get(f"/literatura/artigos/{aid}").text


def test_sem_execucao_paga_sem_botao(demo, tmp_path):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path, config=None)
    _entrar(cli, "chefe")
    aid = _sem_documento(copia)
    h = cli.get(f"/literatura/artigos/{aid}").text
    assert 'id="matriz"' in h and 'class="buscar-pdf"' not in h


def test_fora_do_vies_sem_botao(demo, tmp_path):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    aid = _sem_documento(copia)
    h = cli.get(f"/literatura/artigos/{aid}").text
    assert 'class="buscar-pdf"' not in h
