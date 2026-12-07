"""Página Termos do banco `vies` (`/termos`): os conjuntos e os termos do cadastro, com a situação (ativo ou arquivado) e
quantos artigos (Scholar) e referências (busca na web) cada termo trouxe; depois, as consultas livres com código
temporário `LX`. Só no `vies`; item "Termos" no grupo Literatura do menu do `vies`."""
import html
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio import cadastro_termos as CT
from dominio.modelos import Termo
from painel import navegacao
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-04T22:00:00+00:00"
INICIAIS = {"A": (Termo("LA1", "inteligência artificial segurança pública", "pt", "conjunto_A"),
                  Termo("LA2", "polícia preditiva", "pt", "conjunto_A")),
            "B": (Termo("LB1", "reconhecimento facial", "pt", "conjunto_B"),)}
T_TITULO = "<h1>Termos</h1>"
T_SUB = ("Os termos usados nas buscas desta pesquisa, por conjunto, e as consultas livres com código temporário. "
         "Os números contam os resultados já gravados no banco.")
T_VAZIO = "O cadastro de termos ainda não foi criado; ele é criado na primeira execução de busca depois desta atualização."
T_LIVRES = "Consultas livres (códigos temporários)"
T_SEM_LIVRES = "Nenhuma consulta livre registrada."
CABECALHO = ["Código", "Termo", "Artigos", "Referências", "Situação"]


def _carregar(copia, conjuntos=INICIAIS):
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(conjuntos, AGORA)
    finally:
        r.fechar()


def _sql(copia, sql, args=()):
    c = sqlite3.connect(copia)
    try:
        r = c.execute(sql, args).fetchall()
        c.commit()
        return r
    finally:
        c.close()


def _secoes(t):
    return re.findall(r"<h2[^>]*>(.*?)</h2>", t)


def _linhas(t, id_tabela):
    m = re.search(rf'<table id="{id_tabela}">(.*?)</table>', t, re.S)
    assert m, id_tabela
    corpo = m.group(1)
    cab = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.findall(r"<th[^>]*>(.*?)</th>", corpo.split("</thead>")[0], re.S)]
    linhas = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
              for tr in re.findall(r"<tr>(.*?)</tr>", corpo.split("<tbody>")[1], re.S)]
    return cab, linhas


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    _entrar(cli, "maria")                       # lê o painel e não edita termos: a tabela sem a coluna de ações
    return cli, copia


# ---------------------------------------------------------------- regra e menu
def test_regra_da_rota_e_menu_so_no_vies():
    assert A.regra_explicita("GET", "/termos") == ("GET", "/termos", "ver_painel")
    assert "/termos" in navegacao.SO_VIES
    lit = dict((g[0], g[2]) for g in navegacao._GRUPOS)["literatura"]
    assert [i[:2] for i in lit].index(("/termos", "Termos")) == [i[0] for i in lit].index("/literatura/prisma") + 1


@pytest.mark.parametrize("banco", ["real", "demo", "simulado"])
def test_fora_do_vies_nao_existe(demo, tmp_path, banco):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco)
    _entrar(cli, "chefe")
    r = cli.get("/termos")
    assert r.status_code == 404 and "Página não encontrada" in r.text and "A página Termos existe só no banco vies." in r.text


def test_sem_o_arquivo_do_banco_responde_como_as_outras_paginas(p):
    cli, copia = p
    copia.unlink()
    r, outra = cli.get("/termos"), cli.get("/observatorio")
    assert r.status_code == outra.status_code == 503


# ---------------------------------------------------------------- a página
def test_cadastro_vazio_mostra_o_aviso_e_as_consultas_livres(p):
    cli, copia = p
    t = cli.get("/termos").text
    assert T_TITULO in t and T_SUB in t and T_VAZIO in t
    assert _secoes(t) == [T_LIVRES] and T_SEM_LIVRES in t


def test_conjuntos_termos_e_contagens(p):
    cli, copia = p
    _carregar(copia)
    art = dict(_sql(copia, "SELECT termo_id, COUNT(DISTINCT artigo_id) FROM ocorrencias GROUP BY termo_id"))
    ref = dict(_sql(copia, "SELECT consulta_id, COUNT(DISTINCT referencia_id) FROM ocorrencias_web GROUP BY consulta_id"))
    t = cli.get("/termos").text
    assert T_VAZIO not in t
    assert _secoes(t) == ["Conjunto A", "Conjunto B", T_LIVRES]
    cab, linhas = _linhas(t, "termos-A")
    assert cab == CABECALHO
    assert linhas == [["LA1", "inteligência artificial segurança pública", str(art.get("LA1", 0)), str(ref.get("LA1", 0)), "Ativo"],
                      ["LA2", "polícia preditiva", str(art.get("LA2", 0)), str(ref.get("LA2", 0)), "Ativo"]]
    assert _linhas(t, "termos-B")[1] == [["LB1", "reconhecimento facial", str(art.get("LB1", 0)), str(ref.get("LB1", 0)), "Ativo"]]


def test_contagens_sem_resultados_sao_zero(p):
    cli, copia = p
    _carregar(copia, {"C": (Termo("LC9", "termo sem resultado nenhum", "pt", "conjunto_C"),)})
    assert _linhas(cli.get("/termos").text, "termos-C")[1] == [["LC9", "termo sem resultado nenhum", "0", "0", "Ativo"]]


def test_contagem_e_por_obra_distinta(p):
    cli, copia = p
    _carregar(copia, {"C": (Termo("LC9", "x", "pt", "conjunto_C"),)})
    artigo = _sql(copia, "SELECT artigo_id FROM artigos LIMIT 1")[0][0]
    chamada = _sql(copia, "SELECT chamada_id FROM chamadas LIMIT 1")[0][0]
    for _ in range(2):                                                   # o mesmo artigo achado duas vezes conta uma
        _sql(copia, "INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'LC9', 'r')", (chamada, artigo))
    assert _linhas(cli.get("/termos").text, "termos-C")[1][0][2] == "1"


def test_referencia_repetida_conta_uma_vez(p):
    cli, copia = p
    _carregar(copia, {"C": (Termo("LC9", "x", "pt", "conjunto_C"),)})
    ref = _sql(copia, "SELECT referencia_id FROM referencias_web LIMIT 1")
    ch = _sql(copia, "SELECT chamada_id FROM chamadas LIMIT 1")[0][0]
    if not ref:
        _sql(copia, "INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
             "VALUES ('https://a.b/x', 'https://a.b/x', 'a.b', 'r', '2026-12-04')")
        ref = _sql(copia, "SELECT referencia_id FROM referencias_web LIMIT 1")
    for _ in range(2):
        _sql(copia, "INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) VALUES (?, 'r', 'C', 'LC9', ?)",
             (ch, ref[0][0]))
    assert _linhas(cli.get("/termos").text, "termos-C")[1][0][3] == "1"


@pytest.mark.parametrize("sem", ["ocorrencias", "ocorrencias_web"])
def test_uma_fonte_sem_tabela_conta_zero_e_a_outra_segue(p, sem):
    cli, copia = p
    _carregar(copia, {"C": (Termo("LC9", "x", "pt", "conjunto_C"),)})
    art = _sql(copia, "SELECT artigo_id FROM artigos LIMIT 1")[0][0]
    ch = _sql(copia, "SELECT chamada_id FROM chamadas LIMIT 1")[0][0]
    _sql(copia, "INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'LC9', 'r')", (ch, art))
    _sql(copia, "INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
         "VALUES ('https://a.b/y', 'https://a.b/y', 'a.b', 'r', '2026-12-04')")
    rid = _sql(copia, "SELECT MAX(referencia_id) FROM referencias_web")[0][0]
    _sql(copia, "INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) VALUES (?, 'r', 'C', 'LC9', ?)",
         (ch, rid))
    _sql(copia, "PRAGMA foreign_keys = OFF")
    _sql(copia, f"DROP TABLE {sem}")
    linha = _linhas(cli.get("/termos").text, "termos-C")[1][0]
    assert (linha[2], linha[3]) == (("0", "1") if sem == "ocorrencias" else ("1", "0"))


def test_arquivado_aparece_com_a_situacao(p):
    cli, copia = p
    _carregar(copia)
    _sql(copia, "UPDATE termos_cadastro SET arquivado = 1 WHERE codigo = 'LA2'")
    _sql(copia, "UPDATE conjuntos_termos SET arquivado = 1 WHERE nome = 'B'")
    t = cli.get("/termos").text
    assert _linhas(t, "termos-A")[1][1][4] == "Arquivado"
    assert _secoes(t) == ["Conjunto A", "Conjunto B (arquivado)", T_LIVRES]


def test_consultas_livres_listadas_em_ordem_numerica(p):
    cli, copia = p
    _carregar(copia)
    for cod, txt in (("LX2", "b"), ("LX10", '"reconhecimento facial" site:gov.br'), ("LX1", "a")):
        _sql(copia, "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES (?, ?, ?, 'r', ?)", (cod, txt, CT.chave_igualdade(txt), AGORA))
    t = cli.get("/termos").text
    cab, linhas = _linhas(t, "termos-livres")
    assert cab == ["Código", "Consulta", "Artigos", "Referências"]
    assert [l[0] for l in linhas] == ["LX1", "LX2", "LX10"] and linhas[2][1] == '"reconhecimento facial" site:gov.br'
    assert T_SEM_LIVRES not in t


def test_consultas_livres_com_contagens_e_escape(p):
    cli, copia = p
    _sql(copia, "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES ('LX1', '<i>z</i>', 'z', 'r', ?)", (AGORA,))
    art = _sql(copia, "SELECT artigo_id FROM artigos LIMIT 1")[0][0]
    ch = _sql(copia, "SELECT chamada_id FROM chamadas LIMIT 1")[0][0]
    _sql(copia, "INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'LX1', 'r')", (ch, art))
    t = cli.get("/termos").text
    assert _linhas(t, "termos-livres")[1] == [["LX1", "<i>z</i>", "1", "0"]]
    assert "<i>z</i>" not in t and "&lt;i&gt;z&lt;/i&gt;" in t


def test_codigo_temporario_fora_do_padrao_vai_para_o_fim(p):
    cli, copia = p
    for cod in ("LX2", "LX01", "outro", "LX1"):
        _sql(copia, "INSERT INTO termos_temporarios (codigo, texto, chave, run_id, criado_em) VALUES (?, ?, ?, 'r', ?)", (cod, cod, cod.lower(), AGORA))
    assert [l[0] for l in _linhas(cli.get("/termos").text, "termos-livres")[1]] == ["LX1", "LX2", "LX01", "outro"]


def test_texto_e_escapado(p):
    cli, copia = p
    _carregar(copia, {"C": (Termo("LC1", "<b>x</b> & y", "pt", "conjunto_C"),)})
    t = cli.get("/termos").text
    assert "<b>x</b>" not in t and "&lt;b&gt;x&lt;/b&gt; &amp; y" in t


# ---------------------------------------------------------------- leitura
def test_leitura_em_banco_sem_as_tabelas(tmp_path):
    vazio = tmp_path / "v.db"
    sqlite3.connect(vazio).close()
    lt = LeituraPainelSQLite(vazio)
    assert lt.cadastro_termos() == ([], []) and lt.termos_temporarios() == {} and lt.contagens_por_termo() == {}


def test_leitura_usa_a_mesma_regra_do_repositorio(p, monkeypatch):
    cli, copia = p
    _carregar(copia)
    r = RepositorioSQLite(copia)
    try:
        assert LeituraPainelSQLite(copia).cadastro_termos() == r.cadastro_termos()
    finally:
        r.fechar()
    vistos = []
    real = CT.cadastro_de_linhas
    monkeypatch.setattr(CT, "cadastro_de_linhas", lambda t, c: vistos.append(1) or real(t, c))
    LeituraPainelSQLite(copia).cadastro_termos()
    assert vistos == [1]                                                 # uma regra só, no domínio


def test_consultas_da_pagina(p, monkeypatch):
    """Poucas consultas: o cadastro, os temporários, as contagens por termo e os totais por conjunto (quatro agregações), sem
    consulta por termo."""
    cli, copia = p
    _carregar(copia)
    vezes = []
    orig = LeituraPainelSQLite._consulta
    import functools

    @functools.wraps(orig)
    def contar(self, sql, args=()):
        vezes.append(sql)
        return orig(self, sql, args)
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", contar)
    cli.get("/termos")
    assert len([s for s in vezes if "COUNT(DISTINCT" in s.upper()]) == 4          # quatro agregações, nunca uma por termo
    assert len([s for s in vezes if "termos_cadastro" in s or "conjuntos_termos" in s or "termos_temporarios" in s
                or "ocorrencias" in s]) == 9                    # + os totais por conjunto: duas agregações e a lista dos conjuntos; + as dispensadas
