"""Página técnica da execução (auditoria) para quem é da computação: as métricas com nome e unidade (taxas, tokens, latência,
duração, vazão e custo por chamada), a tabela por etapa com a taxa de sucesso e os tokens, e os contadores da etapa."""
import re
import sqlite3

import pytest

from painel import execucao_tecnica as ET
from painel import formatacao as fmt
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

M = {"chamadas": 248, "sucesso": 237, "falhas": 11, "tokens_entrada": 323287, "tokens_saida": 54447, "custo_usd": 0.2331,
     "latencia_media_ms": 1696.4}
INI, FIM = "2026-12-06T17:55:00+00:00", "2026-12-06T17:59:00+00:00"            # 4 min


# ---------------------------------------------------------------- a função pura
def test_metricas_com_custos():
    assert ET.metricas(M, INI, FIM, True) == [
        ("Chamadas", "248"),
        ("Com sucesso", "237 (96%)"),
        ("Com falha", "11 (4%)"),
        ("Tokens de entrada", "323.287"),
        ("Tokens de saída", "54.447"),
        ("Latência média", "1.696 ms"),
        ("Duração", fmt.duracao(INI, FIM)),
        ("Chamadas por minuto", "62,0"),
        ("Custo", "US$ 0,23"),
        ("Custo médio por chamada", "US$ 0,0009"),
    ]


def test_metricas_sem_custos():
    linhas = ET.metricas(M, INI, FIM, False)
    assert [r for r, _ in linhas] == ["Chamadas", "Com sucesso", "Com falha", "Tokens de entrada", "Tokens de saída",
                                      "Latência média", "Duração", "Chamadas por minuto"]


@pytest.mark.parametrize("fim, vazao", [(None, "—"), (INI, "—"), ("2026-12-06T17:55:30+00:00", "496,0"), ("lixo", "—")])
def test_vazao_e_duracao(fim, vazao):
    d = dict(ET.metricas(M, INI, fim, False))
    assert d["Chamadas por minuto"] == vazao and d["Duração"] == fmt.duracao(INI, fim)


@pytest.mark.parametrize("valor", [None, "248", -1, True, 2.5, float("nan"), float("inf"), [1], 10 ** 16])
def test_contagem_invalida_vira_traco(valor):
    d = dict(ET.metricas({**M, "chamadas": valor}, INI, FIM, True))
    assert d["Chamadas"] == "—" and d["Com sucesso"] == "—" and d["Com falha"] == "—"
    assert d["Chamadas por minuto"] == "—" and d["Custo médio por chamada"] == "—"


@pytest.mark.parametrize("valor", [None, "0.2", -0.1, True, float("nan"), float("inf")])
def test_custo_invalido_vira_traco(valor):
    d = dict(ET.metricas({**M, "custo_usd": valor}, INI, FIM, True))
    assert d["Custo"] == "—" and d["Custo médio por chamada"] == "—"


@pytest.mark.parametrize("valor", [None, "1696", -1, True, float("nan")])
def test_latencia_invalida_vira_traco(valor):
    assert dict(ET.metricas({**M, "latencia_media_ms": valor}, INI, FIM, True))["Latência média"] == "—"


def test_zero_chamadas():
    d = dict(ET.metricas({**M, "chamadas": 0, "sucesso": 0, "falhas": 0, "custo_usd": 0}, INI, FIM, True))
    assert d["Chamadas"] == "0" and d["Com sucesso"] == "0 (—)" and d["Custo médio por chamada"] == "—"
    assert d["Chamadas por minuto"] == "0,0" and d["Custo"] == "US$ 0,00"


@pytest.mark.parametrize("m", [None, {}, [], "x"])
def test_metricas_ausentes(m):
    d = dict(ET.metricas(m, INI, FIM, True))
    assert set(d.values()) <= {"—", fmt.duracao(INI, FIM)}


def test_usa_os_formatos_do_painel(monkeypatch):
    monkeypatch.setattr(fmt, "numero", lambda n: f"<{n}>")
    monkeypatch.setattr(fmt, "moeda_usd", lambda v: f"${v}")
    d = dict(ET.metricas(M, INI, FIM, True))
    assert d["Chamadas"] == "<248>" and d["Custo"] == "$0.2331"


@pytest.mark.parametrize("valor, texto", [(312.0, "312"), (0.0, "0"), (2.5, "2,50"), (None, "—"), (1e16, "—"), (-3.0, "-3"),
                                          ("x", "—"), (float("nan"), "—")])
def test_contador(valor, texto):
    assert ET.contador(valor) == texto


@pytest.mark.parametrize("chave, ver_custos, aparece", [
    ("download_candidatos", False, True), ("classificacao_teto_custo_usd", False, False),
    ("classificacao_teto_custo_usd", True, True), ("triagem_escopo_custo_estimado_proxima_chamada_usd", False, False),
])
def test_contadores_de_custo_so_com_permissao(chave, ver_custos, aparece):
    linhas = ET.contadores([{"chave": chave, "valor": 1.0}], ver_custos)
    assert (linhas == [(chave, "1")]) is aparece and (linhas == []) is (not aparece)


def test_contadores_em_ordem_e_sem_lixo():
    linhas = ET.contadores([{"chave": "b", "valor": 2.0}, {"chave": "a", "valor": 1.0}, {"chave": None, "valor": 1.0},
                            {"chave": "  ", "valor": 1.0}, {"chave": 5, "valor": 1.0}], True)
    assert linhas == [("a", "1"), ("b", "2")]


# ---------------------------------------------------------------- a leitura
def test_leitura_traz_os_contadores(demo, tmp_path):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, _c, _i, copia = _montar(demo, tmp_path)
    con = sqlite3.connect(copia)
    run = con.execute("SELECT run_id FROM metricas_run ORDER BY run_id LIMIT 1").fetchone()[0]
    esperado = [{"chave": k, "valor": v} for k, v in
                con.execute("SELECT chave, valor FROM metricas_run WHERE run_id = ? ORDER BY chave", (run,)).fetchall()]
    assert LeituraPainelSQLite(copia).execucao(run)["contadores"] == esperado


def test_banco_sem_a_tabela_de_contadores(demo, tmp_path):  # noqa: F811
    """Sem a tabela metricas_run, a execução ainda abre, sem contadores; outra falha do banco sobe."""
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    con = sqlite3.connect(copia)
    run = con.execute("SELECT run_id FROM metricas_run LIMIT 1").fetchone()[0]
    con.execute("DROP TABLE metricas_run")
    con.commit()
    con.close()
    leitura = LeituraPainelSQLite(copia)
    assert leitura.execucao(run)["contadores"] == []
    r = cli.get(f"/execucoes/{run}")
    assert r.status_code == 200 and 'id="contadores"' not in r.text and 'id="metricas"' in r.text


def test_outra_falha_ao_ler_os_contadores_sobe(demo, tmp_path, monkeypatch):  # noqa: F811
    from adaptadores.leitura_sqlite import LeituraPainelSQLite
    _cli, _c, _i, copia = _montar(demo, tmp_path)
    run = sqlite3.connect(copia).execute("SELECT run_id FROM metricas_run LIMIT 1").fetchone()[0]
    leitura = LeituraPainelSQLite(copia)
    original = leitura._consulta

    def falha(sql, *a, **k):
        if "metricas_run" in sql:
            raise sqlite3.OperationalError("database is locked")
        return original(sql, *a, **k)

    monkeypatch.setattr(leitura, "_consulta", falha)
    with pytest.raises(sqlite3.OperationalError):
        leitura.execucao(run)


# ---------------------------------------------------------------- a página
def _pagina(demo, tmp_path, comando="classificar%"):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    run = sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE ? LIMIT 1", (comando,)).fetchone()[0]
    return cli.get(f"/execucoes/{run}").text, copia, run


def test_secao_de_metricas(demo, tmp_path):  # noqa: F811
    h, copia, run = _pagina(demo, tmp_path)
    m = re.search(r'<section class="cartao" id="metricas"><h2>Métricas da execução</h2>.*?</section>', h, re.S)
    assert m, "seção de métricas ausente"
    s = m.group(0)
    linhas = re.findall(r'<tr><th scope="row">([^<]+)</th><td class="num">([^<]+)</td></tr>', s)
    assert [r for r, _ in linhas][:3] == ["Chamadas", "Com sucesso", "Com falha"] and ("Custo", linhas[8][1]) == linhas[8]
    assert "<h2>Resumo da execução</h2>" not in h and "tokens_entrada" not in h and "latencia_media_ms" not in h


def test_tabela_por_etapa_com_taxa_e_tokens(demo, tmp_path):  # noqa: F811
    h, copia, run = _pagina(demo, tmp_path)
    assert ('<th class="num">Chamadas</th><th class="num">Falhas</th><th class="num">Sucesso</th>'
            '<th class="num">Tokens (entrada / saída)</th>') in h
    c = sqlite3.connect(copia).execute("SELECT n_chamadas, n_ok, tokens_entrada, tokens_saida FROM v_custos WHERE run_id = ? "
                                       "ORDER BY etapa, provedor LIMIT 1", (run,)).fetchone()
    assert (f'<td class="num">{fmt.pct(c[1], c[0])}</td><td class="num">{fmt.numero(c[2])} / {fmt.numero(c[3])}</td>') in h


def test_contadores_na_pagina(demo, tmp_path):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    con = sqlite3.connect(copia)
    run = con.execute("SELECT run_id FROM metricas_run ORDER BY run_id LIMIT 1").fetchone()[0]
    h = cli.get(f"/execucoes/{run}").text
    m = re.search(r'<section class="cartao" id="contadores"><h2>Contadores da etapa</h2>.*?</section>', h, re.S)
    assert m, "seção de contadores ausente"
    s = m.group(0)
    linhas = re.findall(r"<tr><td><code>([^<]+)</code></td><td class=\"num\">([^<]+)</td></tr>", s)
    esperado = [(k, ET.contador(v)) for k, v in con.execute("SELECT chave, valor FROM metricas_run WHERE run_id = ? ORDER BY chave",
                                                           (run,)).fetchall()]
    assert linhas == esperado


def test_sem_contadores_sem_secao(demo, tmp_path):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path)
    _entrar(cli, "chefe")
    con = sqlite3.connect(copia)
    com = con.execute("SELECT run_id FROM metricas_run LIMIT 1").fetchone()[0]
    assert 'id="contadores"' in cli.get(f"/execucoes/{com}").text                      # a seção existe quando há contadores
    run = con.execute("SELECT run_id FROM execucoes WHERE run_id NOT IN (SELECT run_id FROM metricas_run) LIMIT 1").fetchone()[0]
    assert 'id="contadores"' not in cli.get(f"/execucoes/{run}").text
