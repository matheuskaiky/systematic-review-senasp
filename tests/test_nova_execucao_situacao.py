"""Em cada aba da página "Nova execução", o que está em andamento e a última execução concluída daquele tipo, com data e
hora (pedido do pesquisador, 05/12/2026). O tipo vem do comando gravado, pela regra única do domínio
(`escopo_execucao.escopo_do_comando`): a aba Busca de artigos junta a busca geral e a estadual; a aba Triagem, a triagem
de escopo. Vale para execuções disparadas pelo painel ou pela linha de comando."""
import re
import sqlite3

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from dominio import escopo_execucao as EE
from dominio import parametros_coleta as PC
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

TRIAGEM = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
CARTAO = '<section class="ep-situacao" aria-label="Execuções de {}">'


def _exec(copia, run_id, comando, status, iniciado, finalizado=None):
    c = sqlite3.connect(copia)
    try:
        c.execute("INSERT INTO execucoes (run_id, iniciado_em, finalizado_em, comando, config_hash, config_json, status) "
                  "VALUES (?, ?, ?, ?, 'h', '{}', ?)", (run_id, iniciado, finalizado, comando, status))
        c.commit()
    finally:
        c.close()


def _limpar(copia):
    c = sqlite3.connect(copia)
    try:
        c.execute("DELETE FROM execucoes")
        c.commit()
    except sqlite3.IntegrityError:
        c.execute("UPDATE execucoes SET status = 'interrompida'")
        c.commit()
    finally:
        c.close()


@pytest.fixture
def p(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM)
    _limpar(copia)
    _exec(copia, "b-velha", "academico", "concluida", "2026-12-01T10:00:00+00:00", "2026-12-01T10:30:00+00:00")
    _exec(copia, "b-nova", "buscar-literatura", "concluida", "2026-12-02T09:00:00+00:00", "2026-12-02T09:45:00+00:00")
    _exec(copia, "e-nova", "busca-web", "concluida", "2026-12-02T08:00:00+00:00", "2026-12-02T08:20:00+00:00")
    _exec(copia, "b-rodando", "academico", "em_andamento", "2026-12-05T13:00:00+00:00")
    _exec(copia, "b-falhou", "academico", "falhou", "2026-12-04T13:00:00+00:00", "2026-12-04T13:05:00+00:00")
    _exec(copia, "t-feita", "triar-escopo", "concluida", "2026-12-03T11:00:00+00:00", "2026-12-03T11:10:00+00:00")
    _exec(copia, "t-rodando", "triar-escopo", "em_andamento", "2026-12-05T14:00:00+00:00")
    _exec(copia, "outro", "matriz-preencher", "em_andamento", "2026-12-05T15:00:00+00:00")
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return cli, copia


# ---------------------------------------------------------------- leitura
def test_leitura_por_escopo(p):
    cli, copia = p
    lt = LeituraPainelSQLite(copia)
    s = lt.situacao_execucoes(("geral", "estadual"))
    assert [e["run_id"] for e in s["em_andamento"]] == ["b-rodando"]
    assert s["ultima"]["run_id"] == "b-nova" and s["ultima"]["finalizado_em"] == "2026-12-02T09:45:00+00:00"
    t = lt.situacao_execucoes(("triagem",))
    assert [e["run_id"] for e in t["em_andamento"]] == ["t-rodando"] and t["ultima"]["run_id"] == "t-feita"
    assert set(s["ultima"]) == {"run_id", "comando", "iniciado_em", "finalizado_em"}


def test_varias_em_andamento_da_mais_nova_para_a_mais_velha(p):
    cli, copia = p
    _exec(copia, "b-rodando-2", "busca-web", "em_andamento", "2026-12-05T13:30:00+00:00")
    s = LeituraPainelSQLite(copia).situacao_execucoes(("geral", "estadual"))
    assert [e["run_id"] for e in s["em_andamento"]] == ["b-rodando-2", "b-rodando"]


def test_simulado_conta_pelo_escopo_do_dominio(p, monkeypatch):
    cli, copia = p
    monkeypatch.setattr(EE, "escopo_do_comando", lambda cmd: "triagem" if cmd == "academico" else "outro")
    t = LeituraPainelSQLite(copia).situacao_execucoes(("triagem",))
    assert [e["run_id"] for e in t["em_andamento"]] == ["b-rodando"] and t["ultima"]["run_id"] == "b-velha"


def test_sem_execucoes(tmp_path):
    caminho = tmp_path / "vazio.db"
    sqlite3.connect(caminho).close()
    assert LeituraPainelSQLite(caminho).situacao_execucoes(("triagem",)) == {"em_andamento": [], "ultima": None}


# ---------------------------------------------------------------- página
def _cartao(t, tipo="busca"):
    assert CARTAO.format(tipo) in t
    return re.sub(r"\s+", " ", t.split(CARTAO.format(tipo))[1].split("</section>")[0])


def test_aba_busca_mostra_a_situacao_da_busca(p):
    cli, copia = p
    _entrar(cli, "chefe")                                                            # pode abrir /execucoes/{run}: há link
    b = _cartao(cli.get("/nova-execucao").text)
    assert ('<p><strong>Em andamento:</strong> <a href="/execucoes/b-rodando"><code>b-rodando</code></a> · academico · '
            'iniciada em 05/12/2026 13:00</p>') in b
    assert ('<p><strong>Última concluída:</strong> <a href="/execucoes/b-nova"><code>b-nova</code></a> · buscar-literatura · '
            'terminada em 02/12/2026 09:45</p>') in b
    assert "t-rodando" not in b and "outro" not in b


def test_aba_triagem_mostra_a_situacao_da_triagem(p):
    cli, copia = p
    _entrar(cli, "chefe")                                                            # pode abrir /execucoes/{run}: há link
    b = _cartao(cli.get("/nova-execucao?aba=triagem").text, "triagem")
    assert ('<p><strong>Em andamento:</strong> <a href="/execucoes/t-rodando"><code>t-rodando</code></a> · triar-escopo · '
            'iniciada em 05/12/2026 14:00</p>') in b
    assert "terminada em 03/12/2026 11:10" in b and "b-rodando" not in b


def test_textos_vazios(p):
    cli, copia = p
    _limpar(copia)
    b = _cartao(cli.get("/nova-execucao?aba=triagem").text, "triagem")
    assert '<p><strong>Em andamento:</strong> nenhuma</p>' in b
    assert '<p><strong>Última concluída:</strong> nenhuma ainda</p>' in b
    b = _cartao(cli.get("/nova-execucao").text)
    assert '<p><strong>Em andamento:</strong> nenhuma</p>' in b


def test_cartao_logo_depois_das_abas(p):
    cli, copia = p
    t = cli.get("/nova-execucao").text
    nav = '<nav class="abas vistas" aria-label="Tipo de execução">'
    c = CARTAO.format("busca")
    assert nav in t and c in t and t.index(nav) < t.index(c) < t.index("<h2>Busca acadêmica (Google Scholar)</h2>")


def test_sem_permissao_de_ver_execucoes_o_codigo_vem_sem_link(p, monkeypatch):
    from painel import navegacao
    cli, copia = p
    real = navegacao.pode_seguir
    monkeypatch.setattr(navegacao, "pode_seguir", lambda href, pode: False if str(href).startswith("/execucoes/") else real(href, pode))
    b = _cartao(cli.get("/nova-execucao").text)
    assert "<strong>Em andamento:</strong> <code>b-rodando</code> · academico" in b and 'href="/execucoes/b-rodando"' not in b


def test_uma_leitura_por_pagina(p, monkeypatch):
    cli, copia = p
    vistos = []
    real = LeituraPainelSQLite.situacao_execucoes
    monkeypatch.setattr(LeituraPainelSQLite, "situacao_execucoes", lambda self, e: vistos.append(tuple(e)) or real(self, e))
    cli.get("/nova-execucao?aba=triagem")
    assert vistos == [("triagem",)]
