"""A aba Literatura de Análises (banco real) mostra, depois dos seus blocos, as seções da página Literatura que ainda não
estavam em Análises: Artigos mais citados, Buscas manuais por base, Termos em comum e o Catálogo de referências (D204).
As duas páginas usam o mesmo montador (`painel.literatura_secoes.montar`) e o mesmo trecho de página
(`_literatura_secoes.html`); nenhum número muda de definição. A página Literatura continua igual até ser redirecionada."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import painel.literatura_secoes as LS
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from test_catalogo_painel import cli  # noqa: F401
from test_painel import _app, demo  # noqa: F401

RAIZ = Path(__file__).resolve().parents[1]
TPL = RAIZ / "painel" / "templates"
TITULOS = ["<h2>Artigos mais citados</h2>", "<h2>Buscas manuais por base</h2>", "<h2>Termos em comum</h2>",
           '<h2 id="catalogo-titulo">Catálogo de referências</h2>']
FIGURA = "<figcaption>Artigos em comum entre termos</figcaption>"
ABA = "/analises?secao=literatura"


def _sem_autenticacao(demo, tmp_path):  # noqa: F811
    app, ctx = _app(demo[0], demo[1], tmp_path)
    return TestClient(app), ctx


# ---------------------------------------------------------------- a aba de Análises
def test_aba_literatura_mostra_as_secoes_depois_dos_blocos(cli):  # noqa: F811
    c, _ = cli
    r = c.get(ABA)
    assert r.status_code == 200
    h = r.text
    for t in TITULOS + [FIGURA]:
        assert h.count(t) == 1, t
    pos = [h.index(t) for t in TITULOS]
    assert pos == sorted(pos)                                            # na ordem da página Literatura
    assert h.index('id="multitermo"') < pos[0]                           # depois dos blocos da aba
    assert h.index('id="t-temporal"') < h.index('id="t-multitermo"')     # os blocos continuam na ordem de antes
    assert '<a href="/literatura/artigos/' in h[pos[0]:pos[1]]           # cada artigo citado leva à ficha
    assert '<a class="botao" href="/literatura/catalogo.xlsx?modelo=professor">Baixar no modelo padrão</a>' in h


def test_a_pagina_literatura_continua_igual(cli):  # noqa: F811
    c, _ = cli
    h = c.get("/literatura").text
    for t in TITULOS + [FIGURA, "<h2>Artigos por ano</h2>", "Relevância para Brasil + segurança pública"]:
        assert h.count(t) == 1, t


@pytest.mark.parametrize("secao", ["visao", "adocao", "busca", "termos", "web", "auditoria", "operacao"])
def test_as_outras_abas_nao_mostram_as_secoes(cli, secao):  # noqa: F811
    c, _ = cli
    assert TITULOS[0] in c.get(ABA).text                                 # a aba Literatura tem as seções
    h = c.get(f"/analises?secao={secao}").text
    assert not any(t in h for t in TITULOS) and FIGURA not in h


def test_sem_modelos_de_referencias_nao_ha_catalogo_na_aba(demo, tmp_path):  # noqa: F811
    c, _ = _sem_autenticacao(demo, tmp_path)
    h = c.get(ABA).text
    assert "catalogo-titulo" not in h
    assert "<h2>Artigos mais citados</h2>" in h


def test_banco_sem_artigos_nao_mostra_as_secoes(cli, monkeypatch):  # noqa: F811
    assert TITULOS[0] in cli[0].get(ABA).text                            # com artigos, as seções aparecem
    real = LeituraPainelSQLite.literatura

    def vazia(self):
        d = real(self)
        d.update(n_artigos=0, mais_citados=[], manuais=[], por_termo=[], sobreposicao=[], por_ano=[])
        return d
    monkeypatch.setattr(LeituraPainelSQLite, "literatura", vazia)
    c, _ = cli
    h = c.get(ABA).text
    assert c.get(ABA).status_code == 200
    assert not any(t in h for t in TITULOS) and FIGURA not in h


# ---------------------------------------------------------------- uma regra só para as duas páginas
def test_as_duas_paginas_usam_o_mesmo_montador(cli, monkeypatch):  # noqa: F811
    chamadas = []
    real = LS.montar

    def espiao(leitura, termos):
        chamadas.append(1)
        r = real(leitura, termos)
        r["d"] = dict(r["d"], mais_citados=[{"artigo_id": 987654, "titulo": "Título marcado pelo espião", "ano": 2020,
                                              "citacoes": 3}])
        return r
    monkeypatch.setattr(LS, "montar", espiao)
    c, _ = cli
    for caminho in ("/literatura", ABA):
        h = c.get(caminho).text
        assert "Título marcado pelo espião" in h and '<a href="/literatura/artigos/987654">' in h, caminho
    assert len(chamadas) == 2


def test_a_aba_le_a_literatura_uma_vez(cli, monkeypatch):  # noqa: F811
    vezes = []
    real = LeituraPainelSQLite.literatura
    monkeypatch.setattr(LeituraPainelSQLite, "literatura", lambda self: vezes.append(1) or real(self))
    c, _ = cli
    c.get(ABA)
    assert len(vezes) == 1
    vezes.clear()
    c.get("/analises?secao=visao")
    assert vezes == []                                                   # as outras abas não leem a literatura


def test_os_dois_templates_incluem_o_mesmo_trecho():
    lit = (TPL / "literatura.html").read_text(encoding="utf-8")
    an = (TPL / "analises.html").read_text(encoding="utf-8")
    trecho = (TPL / "_literatura_secoes.html").read_text(encoding="utf-8")
    assert '{% include "_literatura_secoes.html" %}' in lit
    assert an.count('{% include "_literatura_secoes.html" %}') == 1
    for t in ["<h2>Artigos mais citados</h2>", "<h2>Buscas manuais por base</h2>", "<h2>Termos em comum</h2>", "catalogo-titulo"]:
        assert t in trecho and t not in lit and t not in an, t


# ---------------------------------------------------------------- banco sem as tabelas
VAZIA = {"por_ano": [], "sem_ano": 0, "por_termo": [], "sobreposicao": [], "mais_citados": [], "manuais": [], "n_artigos": 0,
         "n_multi": 0, "n_ocultos_llm": 0, "com_citacoes": 0, "sem_citacoes": 0}


def test_literatura_de_banco_sem_tabelas_e_vazia(tmp_path):
    import sqlite3
    vazio = tmp_path / "vazio.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).literatura() == VAZIA


def test_aba_de_banco_sem_tabelas_responde_sem_as_secoes(tmp_path):
    import sqlite3
    vazio = tmp_path / "vazio.db"
    sqlite3.connect(vazio).close()
    app, _ = _app(vazio, tmp_path / "raw", tmp_path, somente_leitura=True)
    r = TestClient(app).get(ABA)
    assert r.status_code == 200
    assert not any(t in r.text for t in TITULOS) and FIGURA not in r.text


def test_banco_com_dados_nao_cai_no_vazio(cli):  # noqa: F811
    d = LeituraPainelSQLite(cli[1]).literatura()
    assert set(d) == set(VAZIA) and d["n_artigos"] > 0 and d["mais_citados"]


@pytest.mark.parametrize("rota", ["/literatura", ABA])
def test_cabecalho_das_buscas_manuais_sem_abreviacoes(cli, rota):  # noqa: F811
    """UX-67 (A46): a tabela das buscas manuais escreve as colunas por extenso, nas duas páginas que a mostram."""
    import re
    c, _ = cli
    h = c.get(rota).text
    cab = re.findall(r"<thead><tr><th>Base</th>.*?</tr></thead>", h)
    assert len(cab) == 1
    assert re.findall(r"<th(?: [^>]*)?>(.*?)</th>", cab[0]) == ["Base", "Buscas", "Resultados", "Após o filtro", "Selecionados"]
    assert 'title="Resultados informados">Resultados</th>' in cab[0] and 'title="Selecionados">Selecionados</th>' in cab[0]
    assert 'title="Após o filtro da base">Após o filtro</th>' in cab[0]
    assert "Result." not in h and "Selec." not in h

