"""O título do bloco das consultas diz a consulta pelo código e pelo texto, como o gráfico e a tabela do mesmo bloco."""
import re

import pytest

from painel import analises_blocos_vies as bv
from test_analises_vies import TEXTOS, _itens, _t, _web

IDS = {"A": ["LA1", "LA2"], "B": ["LB1"]}


def _bloco(relevancias, textos):
    web = [_web(i, consultas=c) for i, c in enumerate(relevancias, 1)]
    lista = _itens(web, [], {("referencia", i): _t(status_bruto=r) for i, r in enumerate(relevancias.values(), 1)})
    return bv.bloco_consultas(lista, IDS, textos)


def _rotulos_do_grafico(bloco):
    return re.findall(r'<text class="an-rot"[^>]*>(.*?)</text>', str(bloco["grafico"]))


PIOR_LB1 = {"LA1": "alta", "LA2": "alta", "LB1": "fora_do_escopo"}
EMPATE = {"LA1": "fora_do_escopo", "LA2": "fora_do_escopo", "LB1": "alta"}


@pytest.mark.parametrize("relevancias, textos, esperado", [
    (PIOR_LB1, TEXTOS, "A consulta com menor parte de relevância alta ou média é LB1 · discriminação ética: 0 de 1 item, 1 fora do escopo"),
    (PIOR_LB1, {}, "A consulta com menor parte de relevância alta ou média é LB1: 0 de 1 item, 1 fora do escopo"),
    (PIOR_LB1, {"LB1": ""}, "A consulta com menor parte de relevância alta ou média é LB1: 0 de 1 item, 1 fora do escopo"),
    (EMPATE, TEXTOS, "As consultas com menor parte de relevância alta ou média, empatadas, são "
                     "LA1 · inteligência artificial viés algorítmico; LA2 · investigação criminal"),
    (EMPATE, {"LA2": "investigação criminal"}, "As consultas com menor parte de relevância alta ou média, empatadas, são "
                                              "LA1; LA2 · investigação criminal"),
])
def test_titulo_com_o_texto_da_consulta(relevancias, textos, esperado):
    assert _bloco(relevancias, textos)["titulo"] == esperado


def test_consulta_sem_texto_aparece_so_com_o_codigo_no_grafico_e_na_tabela():
    bloco = _bloco(PIOR_LB1, {"LA1": "inteligência artificial viés algorítmico"})
    assert "LA2" in _rotulos_do_grafico(bloco) and "LB1" in _rotulos_do_grafico(bloco)
    assert [linha[0] for linha in bloco["tabela"]["linhas"]][1:] == ["LA2", "LB1"]


def test_titulo_grafico_e_tabela_seguem_o_mesmo_rotulo(monkeypatch):
    monkeypatch.setattr(bv, "_rotulo_consulta", lambda consulta, textos: f"<{consulta}>")
    bloco = _bloco(PIOR_LB1, TEXTOS)
    assert "é &lt;LB1&gt;:" in bloco["titulo"] or "é <LB1>:" in bloco["titulo"]
    assert "&lt;LB1&gt;" in str(bloco["grafico"]) or "<LB1>" in str(bloco["grafico"])
    assert [linha[0] for linha in bloco["tabela"]["linhas"]] == ["<LA1>", "<LA2>", "<LB1>"]
