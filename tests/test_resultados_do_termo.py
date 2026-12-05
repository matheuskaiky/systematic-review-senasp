"""Resultados de um termo no banco `vies` (`/termos/{codigo}`, pedido (d) da D201): todos os artigos (Scholar) e todas as
referências (busca na web) que o termo trouxe, cada um uma vez, com link para a ficha. Vale para termos do cadastro e
consultas livres `LX`. Na página Termos, cada código leva a esta página."""
import html
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio.modelos import Termo
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-04T22:00:00+00:00"
T_SEM_ART = "Nenhum artigo encontrado por este termo."
T_SEM_REF = "Nenhuma referência encontrada por este termo."
T_404 = "Nenhum termo do cadastro nem consulta livre tem este código."


def _sql(copia, sql, args=()):
    c = sqlite3.connect(copia)
    try:
        r = c.execute(sql, args).fetchall()
        c.commit()
        return r
    finally:
        c.close()


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro({"C": (Termo("LC9", "termo <de> teste", "pt", "conjunto_C"),)}, AGORA)
    finally:
        r.fechar()
    _entrar(cli, "chefe")
    return cli, copia


def _ref(copia, url):
    _sql(copia, "INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
                "VALUES (?, ?, 'a.b', 'r', '2026-12-04')", (url, url))
    return _sql(copia, "SELECT referencia_id FROM referencias_web WHERE url_normalizada = ?", (url,))[0][0]


def _ligar(copia, codigo, artigos=(), refs=()):
    ch = _sql(copia, "SELECT chamada_id FROM chamadas LIMIT 1")[0][0]
    for a in artigos:
        _sql(copia, "INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, 'r')", (ch, a, codigo))
    for rid in refs:
        _sql(copia, "INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) VALUES (?, 'r', 'C', ?, ?)",
             (ch, codigo, rid))


def _tabela(t, id_):
    m = re.search(rf'<table id="{id_}">(.*?)</table>', t, re.S)
    assert m, id_
    return [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            for tr in re.findall(r"<tr>(.*?)</tr>", m.group(1).split("<tbody>")[1], re.S)]


def test_regra_da_rota():
    assert A.regra_explicita("GET", "/termos/LA1") == ("GET", "/termos/{codigo}", "ver_painel")


def test_termo_do_cadastro_com_artigos_e_referencias(p):
    cli, copia = p
    arts = [x[0] for x in _sql(copia, "SELECT artigo_id FROM artigos ORDER BY artigo_id LIMIT 2")]
    r1, r2 = _ref(copia, "https://a.b/1"), _ref(copia, "https://a.b/2")
    _ligar(copia, "LC9", artigos=[arts[1], arts[0], arts[0]], refs=[r2, r1, r2])     # repetidos contam uma vez
    r = cli.get("/termos/LC9")
    assert r.status_code == 200
    t = r.text
    assert "<h1>Termo LC9</h1>" in t and "termo &lt;de&gt; teste" in t and '<a href="/termos">Voltar aos termos</a>' in t
    assert "<h2>Artigos (2)</h2>" in t and "<h2>Referências (2)</h2>" in t
    linhas = _tabela(t, "resultados-artigos")
    assert len(linhas) == 2
    titulos = dict(_sql(copia, "SELECT artigo_id, titulo FROM artigos WHERE artigo_id IN (?, ?)", tuple(arts)))
    assert [l[0] for l in linhas] == [titulos[arts[0]], titulos[arts[1]]]               # pela ordem do id
    for a in arts:
        assert f'<a href="/literatura/artigos/{a}">' in t
    assert [l[0] for l in _tabela(t, "resultados-referencias")] == ["https://a.b/1", "https://a.b/2"]
    assert f'<a href="/literatura/referencias/web/{r1}">' in t


def test_consulta_livre_tambem_tem_pagina(p):
    cli, copia = p
    _sql(copia, "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX1', 'consulta livre x', 'consulta livre x', 'r', ?)", (AGORA,))
    t = cli.get("/termos/LX1").text
    assert "<h1>Termo LX1</h1>" in t and "consulta livre x" in t and T_SEM_ART in t and T_SEM_REF in t
    assert "<h2>Artigos (0)</h2>" in t and "<h2>Referências (0)</h2>" in t


@pytest.mark.parametrize("codigo", ["LZ99", "la9", "LC9%20", "x" * 40])
def test_codigo_desconhecido_e_404(p, codigo):
    cli, copia = p
    r = cli.get(f"/termos/{codigo}")
    assert r.status_code == 404 and "Termo não encontrado" in r.text and T_404 in r.text


def test_fora_do_vies_nao_existe(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    r = cli.get("/termos/LA1")
    assert r.status_code == 404 and "A página Termos existe só no banco vies." in r.text


def test_codigos_da_pagina_termos_levam_aos_resultados(p):
    cli, copia = p
    _sql(copia, "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX1', 'y', 'y', 'r', ?)", (AGORA,))
    t = cli.get("/termos").text
    assert '<a href="/termos/LC9">LC9</a>' in t and '<a href="/termos/LX1">LX1</a>' in t


def test_leitura_em_banco_sem_as_tabelas(tmp_path):
    vazio = tmp_path / "v.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).resultados_do_termo("LA1") == {"artigos": [], "referencias": []}


def test_leitura_devolve_campos_exatos(p):
    cli, copia = p
    a = _sql(copia, "SELECT artigo_id, titulo, ano FROM artigos ORDER BY artigo_id LIMIT 1")[0]
    rid = _ref(copia, "https://a.b/z")
    _ligar(copia, "LC9", artigos=[a[0]], refs=[rid])
    res = LeituraPainelSQLite(copia).resultados_do_termo("LC9")
    assert res == {"artigos": [{"artigo_id": a[0], "titulo": a[1], "ano": a[2]}],
                   "referencias": [{"referencia_id": rid, "url_original": "https://a.b/z", "dominio": "a.b"}]}


def test_duas_consultas_por_pagina(p, monkeypatch):
    cli, copia = p
    vezes = []
    orig = LeituraPainelSQLite._consulta

    def contar(self, sql, args=()):
        vezes.append(sql)
        return orig(self, sql, args)
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", contar)
    cli.get("/termos/LC9")
    assert len([s for s in vezes if "ocorrencias" in s]) == 2
