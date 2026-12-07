"""Visão geral: o bloco "Decisões humanas" sem nenhuma decisão humana mostra uma frase no lugar dos zeros ("0 de 27",
"0 de 30"), nos dois bancos e para quem entrou e quem não entrou (UX-58 B)."""
import pytest

from painel import visao_geral as VG
from test_visao_geral_montador import LEITOR, ANONIMO, REVISAO, TRIAGEM, _bloco, _real, _vies

T_REAL = "Nenhum achado foi verificado por uma pessoa ainda; os números desta parte aparecem depois da primeira verificação."
T_VIES = "Nenhum artigo passou pela triagem de uma pessoa ainda; os números desta parte aparecem depois da primeira decisão."


@pytest.mark.parametrize("quem", [LEITOR, ANONIMO])
def test_real_sem_verificacao(quem):
    rev = dict(REVISAO, verificados=0, confirmados=0, descartados=0)
    b = _bloco(VG.montar(_real(revisao=rev), quem), "decisoes_humanas")
    assert (b["indicadores"], b["grafico"], b["vazio"]) == ([], None, T_REAL)
    assert b["texto"] == ["Achado ainda não verificado não é achado descartado: falta a leitura de uma pessoa."]


@pytest.mark.parametrize("quem", [LEITOR, ANONIMO])
def test_vies_sem_triagem_humana(quem):
    tri = dict(TRIAGEM, incluidos=0, excluidos=0)
    b = _bloco(VG.montar(_vies(triagem=tri), quem), "decisoes_humanas")
    assert (b["indicadores"], b["grafico"], b["vazio"]) == ([], None, T_VIES)
    assert b["texto"] == ["Artigo ainda sem triagem humana não é artigo excluído: falta a decisão de uma pessoa."]


@pytest.mark.parametrize("montar, bid_ind", [(lambda q: VG.montar(_real(revisao=dict(REVISAO, verificados=1)), q), "verificados"),
                                             (lambda q: VG.montar(_vies(triagem=dict(TRIAGEM, incluidos=0, excluidos=1)), q),
                                              "com_triagem_humana")])
def test_uma_decisao_basta_para_os_numeros(montar, bid_ind):
    b = _bloco(montar(LEITOR), "decisoes_humanas")
    assert b["vazio"] is None and b["indicadores"] and b["indicadores"][0]["id"] == bid_ind


def test_pagina_real_sem_verificacao(demo, tmp_path):  # noqa: F811
    import re
    import sqlite3
    from test_pagina_execucao_paga_nova import _entrar, _montar
    cli, contas, ids, copia = _montar(demo, tmp_path, banco="real")
    _entrar(cli, "chefe")
    t = cli.get("/").text
    assert 'id="vg-ind-ufs_confirmadas"' in t                                        # com verificações: os números
    con = sqlite3.connect(copia)
    con.execute("UPDATE achados SET verificado = 0, status_final = NULL")
    con.commit()
    t = cli.get("/").text
    m = re.search(r'id="vg-bloco-decisoes_humanas".*?</section>', t, re.S).group(0)
    assert f'<p class="vazio">{T_REAL}</p>' in m
    assert 'id="vg-ind-ufs_confirmadas"' not in t and 'class="kpis"' not in m and "<svg" not in m


from test_painel import demo  # noqa: E402,F401
