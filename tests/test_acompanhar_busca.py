"""Página resumida de uma busca (Google Acadêmico e literatura na web): o que foi pesquisado (obras por termo), quantas
obras distintas, novas e já vistas, e quantas aguardam a triagem do modelo (UX-57e). "Nova" segue a mesma regra da frase
do topo: a obra cuja primeira vez (`primeira_vez_run`) é esta execução."""
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from painel import analises_blocos_vies as bv
from painel import execucao_visual as EV
from painel import formatacao as fmt
from painel import graficos
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

AGORA = "2026-12-07T10:00:00+00:00"
VAZIO = {"termos": [], "distintas": 0, "novas": 0, "ja_vistas": 0, "sem_triagem": 0}
T_SUB = ("Cada barra é um termo da busca; o número conta as obras distintas que ele trouxe nesta execução. Uma obra trazida "
         "por dois termos conta nos dois.")


def _run(copia, comando="academico"):
    return sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE ? || '%' LIMIT 1",
                                          (comando,)).fetchone()[0]


def _oraculo(copia, run):
    con = sqlite3.connect(copia)
    termos = [{"codigo": c, "n": n} for c, n in con.execute(
        "SELECT termo_id, COUNT(DISTINCT artigo_id) AS n FROM ocorrencias WHERE run_id = ? GROUP BY termo_id "
        "ORDER BY n DESC, termo_id", (run,))]
    ids = {r[0] for r in con.execute("SELECT artigo_id FROM ocorrencias WHERE run_id = ?", (run,))}
    novas = {r[0] for r in con.execute("SELECT artigo_id FROM artigos WHERE primeira_vez_run = ?", (run,))} & ids
    triados = {r[0] for r in con.execute("SELECT item_id FROM triagem_escopo WHERE fonte = 'artigo' AND uf = '' AND valido = 1")}
    return {"termos": termos, "distintas": len(ids), "novas": len(novas), "ja_vistas": len(ids) - len(novas),
            "sem_triagem": len(ids - triados)}


# ---------------------------------------------------------------- leitura
@pytest.fixture
def base(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path)
    return cli, copia


def test_academico_igual_ao_oraculo(base):
    cli, copia = base
    run = _run(copia)
    r = LeituraPainelSQLite(copia).resumo_busca(run, "academico")
    assert r == _oraculo(copia, run)
    assert r["distintas"] > 0 and r["termos"]


def _segunda_busca(copia, run, quantos=3):
    """Uma segunda busca que reencontra `quantos` artigos da primeira, por dois termos (um deles traz os três)."""
    con = sqlite3.connect(copia)
    linhas = con.execute("SELECT artigo_id, MIN(chamada_id) FROM ocorrencias WHERE run_id = ? GROUP BY artigo_id "
                         "ORDER BY artigo_id LIMIT ?", (run, quantos)).fetchall()
    for i, (art, ch) in enumerate(linhas):
        con.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'TZ1', 'r2')", (ch, art))
        if i == 0:
            con.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, 'TZ2', 'r2')", (ch, art))
    con.commit()
    return [a for a, _ in linhas]


def test_busca_que_so_reencontra(base):
    cli, copia = base
    arts = _segunda_busca(copia, _run(copia))
    r = LeituraPainelSQLite(copia).resumo_busca("r2", "academico")
    assert r["termos"] == [{"codigo": "TZ1", "n": 3}, {"codigo": "TZ2", "n": 1}]          # mais obras primeiro
    assert (r["distintas"], r["novas"], r["ja_vistas"]) == (3, 0, 3)
    assert r["sem_triagem"] == len(set(arts) - _triados(copia))


def _triados(copia):
    return {r[0] for r in sqlite3.connect(copia).execute(
        "SELECT item_id FROM triagem_escopo WHERE fonte = 'artigo' AND uf = '' AND valido = 1")}


def test_empate_na_contagem_vai_pela_ordem_do_codigo(base):
    cli, copia = base
    con = sqlite3.connect(copia)
    art, ch = con.execute("SELECT artigo_id, chamada_id FROM ocorrencias LIMIT 1").fetchone()
    for cod in ("TB", "TA", "TC"):
        con.execute("INSERT INTO ocorrencias (chamada_id, artigo_id, termo_id, run_id) VALUES (?, ?, ?, 'r3')", (ch, art, cod))
    con.commit()
    assert [t["codigo"] for t in LeituraPainelSQLite(copia).resumo_busca("r3", "academico")["termos"]] == ["TA", "TB", "TC"]


def _limpar_triagem(con, art):
    con.execute("DELETE FROM triagem_escopo WHERE fonte = 'artigo' AND item_id = ?", (art,))


@pytest.mark.parametrize("fonte, uf, valido, conta_como_triada", [
    ("artigo", "", 1, True),
    ("artigo", "", 0, False),                     # a resposta não passou na conferência: ainda aguarda
    ("artigo", "SP", 1, False),                   # triagem de outra coisa (uma UF)
    ("referencia", "", 1, False),                 # outra fonte com o mesmo número
])
def test_o_que_conta_como_triada(base, fonte, uf, valido, conta_como_triada):
    cli, copia = base
    arts = _segunda_busca(copia, _run(copia), quantos=1)
    con = sqlite3.connect(copia)
    _limpar_triagem(con, arts[0])
    run_t = con.execute("SELECT run_id FROM execucoes LIMIT 1").fetchone()[0]
    con.execute("INSERT INTO triagem_escopo (run_id, fonte, item_id, uf, status, valido, criado_em) VALUES (?, ?, ?, ?, "
                "'elegivel', ?, ?)", (run_t, fonte, arts[0], uf, valido, AGORA))
    con.commit()
    assert LeituraPainelSQLite(copia).resumo_busca("r2", "academico")["sem_triagem"] == (0 if conta_como_triada else 1)


def test_literatura_na_web(base):
    cli, copia = base
    con = sqlite3.connect(copia)
    ch = con.execute("SELECT chamada_id FROM chamadas LIMIT 1").fetchone()[0]
    ids = []
    for i, run in enumerate(("w0", "w1", "w1")):
        cur = con.execute("INSERT INTO referencias_web (url_normalizada, url_original, dominio, primeira_vez_run, primeira_vez_em) "
                          "VALUES (?, ?, 'exemplo.org', ?, ?)", (f"exemplo.org/{i}", f"https://exemplo.org/{i}", run, AGORA))
        ids.append(cur.lastrowid)
    for ref, cons in ((ids[0], "LA1"), (ids[1], "LA1"), (ids[2], "LA1"), (ids[2], "LB1")):
        con.execute("INSERT INTO ocorrencias_web (chamada_id, run_id, conjunto, consulta_id, referencia_id) VALUES (?, 'w1', 'A', ?, ?)",
                    (ch, cons, ref))
    run_t = con.execute("SELECT run_id FROM execucoes LIMIT 1").fetchone()[0]
    con.execute("INSERT INTO triagem_escopo (run_id, fonte, item_id, uf, status, valido, criado_em) VALUES (?, 'referencia', ?, '', "
                "'excluido', 1, ?)", (run_t, ids[1], AGORA))
    con.commit()
    r = LeituraPainelSQLite(copia).resumo_busca("w1", "buscar-literatura")
    assert r == {"termos": [{"codigo": "LA1", "n": 3}, {"codigo": "LB1", "n": 1}], "distintas": 3, "novas": 2, "ja_vistas": 1,
                 "sem_triagem": 2}


@pytest.mark.parametrize("familia", ["classificar", "triar-escopo", "outro", "", None, 5])
def test_familia_sem_resumo(base, familia):
    cli, copia = base
    with pytest.raises(ValueError) as e:
        LeituraPainelSQLite(copia).resumo_busca("r", familia)
    assert str(e.value) == f"família sem resumo de busca: {familia}"


@pytest.mark.parametrize("familia", ["academico", "buscar-literatura"])
def test_run_sem_nada(base, familia):
    cli, copia = base
    assert LeituraPainelSQLite(copia).resumo_busca("nao-existe", familia) == VAZIO


@pytest.mark.parametrize("familia", ["academico", "buscar-literatura"])
def test_banco_sem_tabelas(tmp_path, familia):
    vazio = tmp_path / "v.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).resumo_busca("r", familia) == VAZIO


def test_sem_tabela_da_triagem_tudo_aguarda(base):
    cli, copia = base
    run = _run(copia)
    con = sqlite3.connect(copia)
    con.execute("DROP TABLE triagem_escopo")
    con.commit()
    r = LeituraPainelSQLite(copia).resumo_busca(run, "academico")
    assert r["sem_triagem"] == r["distintas"] > 0


def test_numero_fixo_de_consultas(base, monkeypatch):
    cli, copia = base
    run = _run(copia)
    _segunda_busca(copia, run, quantos=20)
    vezes = []
    orig_c, orig_u = LeituraPainelSQLite._consulta, LeituraPainelSQLite._um

    def c(self, sql, args=()):
        vezes.append(sql)
        return orig_c(self, sql, args)

    def u(self, sql, args=()):
        vezes.append(sql)
        return orig_u(self, sql, args)
    monkeypatch.setattr(LeituraPainelSQLite, "_consulta", c)
    monkeypatch.setattr(LeituraPainelSQLite, "_um", u)
    LeituraPainelSQLite(copia).resumo_busca(run, "academico")
    n1 = len(vezes)
    vezes.clear()
    LeituraPainelSQLite(copia).resumo_busca("r2", "academico")
    assert n1 == len(vezes) <= 4


def test_textos_dos_termos(base):
    """Do cadastro e das consultas livres, promovidas ou não (os registros antigos guardam o código LX)."""
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    from test_criar_conjunto import INICIAIS
    cli, copia = base
    r = RepositorioSQLite(copia)
    try:
        r.garantir_cadastro(INICIAIS, AGORA)
        lx = r.registrar_termo_temporario("consulta livre promovida", "r", AGORA)
        livre = r.registrar_termo_temporario("consulta livre solta", "r", AGORA)
        promovido = r.criar_termo("A", "consulta livre promovida", "ana", AGORA)
    finally:
        r.fechar()
    l = LeituraPainelSQLite(copia)
    assert l.textos_dos_termos(["LA1", lx, livre, promovido, "NADA"]) == {
        "LA1": "inteligência artificial", lx: "consulta livre promovida", livre: "consulta livre solta",
        promovido: "consulta livre promovida"}
    assert l.textos_dos_termos([]) == {}


def test_textos_dos_termos_sem_tabelas(tmp_path):
    vazio = tmp_path / "v.db"
    sqlite3.connect(vazio).close()
    assert LeituraPainelSQLite(vazio).textos_dos_termos(["LA1"]) == {}


# ---------------------------------------------------------------- modelo puro
@pytest.mark.parametrize("resumo, textos, barras", [
    ({"termos": [{"codigo": "LA1", "n": 5}, {"codigo": "T07", "n": 2}]}, {"LA1": "viés algorítmico"}, [("LA1 · viés algorítmico", 5), ("T07", 2)]),
    ({"termos": [{"codigo": "LA1", "n": 5}]}, {"LA1": "   "}, [("LA1", 5)]),
    ({"termos": [{"codigo": "LA1", "n": "x"}, "lixo", {"n": 3}, {"codigo": 5, "n": 1}]}, {}, [("LA1", 0)]),
    ({"termos": "lixo"}, None, []),
    (None, None, []),
])
def test_barras_dos_termos(resumo, textos, barras):
    assert EV.busca(resumo, textos)["barras"] == barras


@pytest.mark.parametrize("d, novas, ja, sem, linha, proximo", [
    (0, 0, 0, 0, "", ""),
    (1, 1, 0, 1, "Obras distintas: 1 · novas nesta execução: 1 · já vistas em buscas anteriores: 0",
     "1 obra desta busca aguarda a triagem do modelo."),
    (1200, 1000, 200, 0, "Obras distintas: 1.200 · novas nesta execução: 1.000 · já vistas em buscas anteriores: 200",
     "Todas as obras desta busca já passaram pela triagem do modelo."),
    (5, 2, 3, 4, "Obras distintas: 5 · novas nesta execução: 2 · já vistas em buscas anteriores: 3",
     "4 obras desta busca aguardam a triagem do modelo."),
])
def test_linha_e_proximo_passo(d, novas, ja, sem, linha, proximo):
    m = EV.busca({"distintas": d, "novas": novas, "ja_vistas": ja, "sem_triagem": sem}, {})
    assert (m["linha"], m["proximo"]) == (linha, proximo)


def test_usa_os_formatos_do_painel(monkeypatch):
    monkeypatch.setattr(fmt, "numero", lambda v: f"<{v}>")
    m = EV.busca({"distintas": 2, "novas": 1, "ja_vistas": 1, "sem_triagem": 2}, {})
    assert m["linha"].startswith("Obras distintas: <2>") and m["proximo"].startswith("<2> obras")


# ---------------------------------------------------------------- página
def _pagina(cli, run):
    return cli.get(f"/acompanhar/{run}").text


def test_pagina_da_busca(base):
    cli, copia = base
    _entrar(cli, "chefe")
    run = _run(copia)
    r = _oraculo(copia, run)
    t = _pagina(cli, run)
    m = re.search(r'<section class="cartao" id="pesquisado"><h2>O que foi pesquisado</h2><p class="sub">(.*?)</p>(.*?)'
                  r'<p class="busca-linha">(.*?)</p></section>', t, re.S)
    assert m, "seção O que foi pesquisado ausente"
    assert m.group(1) == T_SUB
    assert '<svg class="grafico"' in m.group(2)
    assert m.group(3) == (f"Obras distintas: {fmt.numero(r['distintas'])} · novas nesta execução: {fmt.numero(r['novas'])} · "
                          f"já vistas em buscas anteriores: {fmt.numero(r['ja_vistas'])}")
    i, j, k = t.index('id="historia"'), t.index('id="pesquisado"'), t.index('id="encontrados"')
    assert i < j < k                                                              # depois da história, antes da lista
    proximo = re.search(r'<p class="proximo-passo">(.*?)</p>', t, re.S).group(1)
    assert t.index('<p class="proximo-passo">') > k                               # o próximo passo vem no fim
    assert proximo.startswith(EV.busca(r, {})["proximo"])
    assert '<a href="/nova-execucao">Ir para a Nova execução</a>' in proximo


def test_barras_com_a_margem_dos_rotulos(base, monkeypatch):
    cli, copia = base
    _entrar(cli, "chefe")
    vistos = []
    orig = graficos.barras_horizontais

    def espia(*a, **k):
        vistos.append(a)
        return orig(*a, **k)
    monkeypatch.setattr(graficos, "barras_horizontais", espia)
    _pagina(cli, _run(copia))
    assert vistos and bv.MARGEM_ROTULOS in vistos[0] and bv.MAX_ROTULO in vistos[0]


def test_quem_ve_a_pagina_ve_o_link(base):
    """A página pede entrar e ver o painel; a Nova execução pede só entrar: quem vê esta página sempre pode seguir o link."""
    from dominio import autenticacao as A
    assert A.regra_explicita("GET", "/nova-execucao")[2] == A.LOGADO
    cli, copia = base
    _entrar(cli, "maria")                                                         # só vê o painel
    proximo = re.search(r'<p class="proximo-passo">(.*?)</p>', _pagina(cli, _run(copia)), re.S).group(1)
    assert '<a href="/nova-execucao">Ir para a Nova execução</a>' in proximo


def test_busca_sem_obras_sem_blocos(base):
    cli, copia = base
    _entrar(cli, "chefe")
    con = sqlite3.connect(copia)
    run = _run(copia)
    assert 'id="pesquisado"' in _pagina(cli, run)                                # com obras, a seção existe
    con.execute("DELETE FROM ocorrencias WHERE run_id = ?", (run,))
    con.commit()
    t = _pagina(cli, run)
    assert 'id="pesquisado"' not in t and 'class="proximo-passo"' not in t


def test_outros_tipos_sem_blocos_da_busca(base):
    cli, copia = base
    _entrar(cli, "chefe")
    assert 'id="pesquisado"' in _pagina(cli, _run(copia))                       # a busca tem a seção
    for comando in ("busca-web", "baixar", "classificar"):
        t = _pagina(cli, _run(copia, comando))
        assert 'id="pesquisado"' not in t and "busca-linha" not in t, comando
