"""Nada de corte escondido nas análises e na planilha (regra do pesquisador: paginar pode, cortar nunca): a tabela de
fornecedores lista todas as empresas (o gráfico mostra as 10 maiores e diz isso) e a aba Dominios da planilha completa traz
todas as linhas."""
import pytest

from adaptadores.consultas_exportacao import CONSULTAS_EXPORTACAO
from adaptadores.leitura_sqlite import LeituraPainelSQLite
from painel import analises_blocos as b
from test_leitura_analises import minimo  # noqa: F401


def test_planilha_sem_limite():
    assert CONSULTAS_EXPORTACAO["Dominios"] == "SELECT * FROM v_dominios"
    import re
    # nenhuma aba corta linhas no fim da consulta; LIMIT 1 dentro de uma subconsulta escolhe a última linha, não corta a aba
    assert [n for n, sql in CONSULTAS_EXPORTACAO.items() if re.search(r"LIMIT\s+\d+\s*;?\s*$", sql.strip(), re.I)] == []


def test_leitura_devolve_todas_as_empresas_por_padrao(minimo):  # noqa: F811
    for i in range(35):
        minimo.achado("PI", "leitura_placas", "em_uso", fornecedor=f"Empresa {i:02d}")
    r = LeituraPainelSQLite(minimo.caminho).analise_fornecedores()
    assert len(r["top"]) == 35 and r["n_fornecedores"] == 35
    assert len(LeituraPainelSQLite(minimo.caminho).analise_fornecedores(limite=2)["top"]) == 2


def _dados(n):
    top = [{"fornecedor": f"Empresa {i:02d}", "n_achados": 50 - i, "n_ufs": 1, "n_tecnologias": 1} for i in range(n)]
    return {"top": top, "n_informado": sum(x["n_achados"] for x in top), "n_nao_informado": 4, "n_fornecedores": n,
            "share_top3": 0.2, "tem_dados_humanos": True}


@pytest.mark.parametrize("n, sub", [
    (12, "{inf} achados com fornecedor, de 12 empresas; 4 sem. O gráfico mostra as 10 com mais achados; a tabela, todas."),
    (10, "{inf} achados com fornecedor, de 10 empresas; 4 sem"),
    (1, "{inf} achados com fornecedor, de 1 empresa; 4 sem"),
])
def test_bloco_tabela_inteira_e_grafico_avisado(monkeypatch, n, sub):
    vistos = []
    original = b.g.barras_proporcao
    monkeypatch.setattr(b.g, "barras_proporcao", lambda itens, *a, **k: vistos.append(len(itens)) or original(itens, *a, **k))
    d = _dados(n)
    bl = b.bloco_fornecedores(d)
    assert len(bl["tabela"]["linhas"]) == n and [l[0] for l in bl["tabela"]["linhas"]] == [x["fornecedor"] for x in d["top"]]
    assert vistos == [min(n, 10)]
    assert bl["subtitulo"] == sub.format(inf=d["n_informado"])

