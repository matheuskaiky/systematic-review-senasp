"""Página técnica de uma execução que não fez nenhuma chamada: um cartão só diz isso, no lugar dos cartões vazios de custo e
latência, falhas e métricas (UX-58 A)."""
import json
import re
import sqlite3

from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

CARTAO = ('<section class="cartao" id="sem-chamadas"><h2>Chamadas</h2><p class="vazio">Esta execução não fez nenhuma chamada a '
          'serviços externos.</p></section>')


def _sem_chamadas(copia, comando="busca-web"):
    con = sqlite3.connect(copia)
    run = con.execute("SELECT run_id FROM execucoes WHERE comando LIKE ? || '%' LIMIT 1", (comando,)).fetchone()[0]
    ids = [r[0] for r in con.execute("SELECT chamada_id FROM chamadas WHERE run_id = ?", (run,))]
    for tabela in ("resultados_web", "ocorrencias", "ocorrencias_web", "paginas", "classificacoes", "artigo_documentos"):
        try:
            con.execute(f"DELETE FROM {tabela} WHERE chamada_id IN ({','.join('?' * len(ids))})", ids)
        except sqlite3.OperationalError:
            pass
    con.execute("DELETE FROM chamadas WHERE run_id = ?", (run,))
    con.execute("UPDATE execucoes SET metricas_json = ? WHERE run_id = ?",
                (json.dumps({"chamadas": 0, "sucesso": 0, "falhas": 0, "tokens_entrada": 0, "tokens_saida": 0}), run))
    con.commit()
    return run


def test_um_cartao_no_lugar_dos_vazios(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    run = _sem_chamadas(copia)
    r = cli.get(f"/execucoes/{run}")
    assert r.status_code == 200
    t = r.text
    assert CARTAO in t
    assert "por etapa</h2>" not in t and "<h2>Falhas</h2>" not in t and 'id="metricas"' not in t
    assert "Nenhuma chamada registrada." not in t and "Nenhuma chamada falhou nesta execução." not in t
    assert t.index(CARTAO) < t.index('id="configuracao"')                         # a configuração continua no fim


def test_com_chamadas_nada_muda(demo, tmp_path):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    run = sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE 'busca-web%' LIMIT 1").fetchone()[0]
    t = cli.get(f"/execucoes/{run}").text
    assert 'id="sem-chamadas"' not in t
    assert "Custo e latência por etapa</h2>" in t and "<h2>Falhas</h2>" in t and 'id="metricas"' in t
