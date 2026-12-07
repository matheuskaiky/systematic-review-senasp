"""Página técnica de uma execução: as linhas e a coluna de tokens só aparecem quando a execução usou tokens (um modelo de
linguagem); numa busca ou num download, elas sumiriam com zeros e traços (UX-58 A)."""
import re
import sqlite3

import pytest

from painel import execucao_tecnica as ET
from test_execucao_tecnica import FIM, INI, M
from test_pagina_execucao_paga_nova import _entrar, _montar, demo, _nunca_abre_o_data_real  # noqa: F401

TOKENS = ["Tokens de entrada", "Tokens de saída"]


@pytest.mark.parametrize("ent, sai, aparecem", [
    (0, 0, False),
    (0, 5, True),
    (5, 0, True),
    (None, None, True),               # sem o dado: continua com o traço de hoje
    (None, 0, True),
])
def test_linhas_de_tokens(ent, sai, aparecem):
    rotulos = [r for r, _ in ET.metricas({**M, "tokens_entrada": ent, "tokens_saida": sai}, INI, FIM, True)]
    assert all((t in rotulos) == aparecem for t in TOKENS)
    if not aparecem:
        assert rotulos == ["Chamadas", "Com sucesso", "Com falha", "Latência média", "Duração", "Chamadas por minuto", "Custo",
                           "Custo médio por chamada"]


@pytest.mark.parametrize("linhas, esperado", [
    ([], False),
    ([{"tokens_entrada": 0, "tokens_saida": 0}], False),
    ([{"tokens_entrada": None, "tokens_saida": None}], False),
    ([{"tokens_entrada": 0, "tokens_saida": 0}, {"tokens_entrada": 10, "tokens_saida": 0}], True),
    ([{"tokens_entrada": 0, "tokens_saida": 3}], True),
    ([{"tokens_entrada": "x", "tokens_saida": -1}], False),
    (None, False),
    ("lixo", False),
])
def test_com_tokens(linhas, esperado):
    assert ET.com_tokens(linhas) is esperado


def _pagina(demo, tmp_path, comando):  # noqa: F811
    cli, _c, _i, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    run = sqlite3.connect(copia).execute("SELECT run_id FROM execucoes WHERE comando LIKE ? || '%' LIMIT 1", (comando,)).fetchone()[0]
    return cli.get(f"/execucoes/{run}").text


def test_busca_sem_tokens(demo, tmp_path):  # noqa: F811
    t = _pagina(demo, tmp_path, "busca-web")
    assert "Tokens (entrada / saída)" not in t and "Tokens de entrada" not in t and "Tokens de saída" not in t
    assert '<th class="num">Sucesso</th><th class="num">Custo</th>' in t                # a coluna seguinte fica no lugar
    assert re.search(r'<td class="num">100%</td><td class="num">US\$', t)


def test_leitura_com_tokens(demo, tmp_path):  # noqa: F811
    t = _pagina(demo, tmp_path, "classificar")
    assert '<th class="num">Tokens (entrada / saída)</th>' in t and "Tokens de entrada" in t and "Tokens de saída" in t
