"""Áreas empilhadas com no máximo 6 cores: com mais de 6 séries, ficam as 5 maiores (pelo total do período; empate mantém a
ordem recebida), na ordem recebida, e as demais se juntam numa sexta série "Outras (N)", no alto da pilha, em cinza (s7), sem link,
com N = quantas séries foram juntadas (as de total zero também contam). Até 6 séries, nada muda."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from painel import graficos_analises as g  # noqa: E402

ANOS = [2020, 2021, 2022]
LEGENDA = re.compile(r'<rect class="an-area-s" x="[^"]*" y="[^"]*" width="18" height="12" rx="2" fill="url\(#pt-[^)]*-(s\d)\)"/>'
                     r'<text class="an-leg" x="[^"]*" y="[^"]*">([^<]*)</text>')
DICA = re.compile(r'<title>([^<]*?) no período')


def _series(totais, href=True):
    return [{"rotulo": f"G{i}", "valores": [t, 0, 0], **({"href": f"/literatura/artigos?grupo=G{i}"} if href else {})}
            for i, t in enumerate(totais)]


def _legenda(svg):
    """[(texto da legenda: total do período, variante)], o total lido da dica da área de mesmo rótulo."""
    totais = dict(d.rsplit(": ", 1) for d in DICA.findall(svg))
    return [(f"{rot}: {totais.get(rot, '0')}", var) for var, rot in LEGENDA.findall(svg)]


# (totais por série, legenda esperada [(título, variante)])
CASOS = [
    ([5, 4, 3, 2, 1, 1], [("G0: 5", "s0"), ("G1: 4", "s1"), ("G2: 3", "s2"), ("G3: 2", "s3"), ("G4: 1", "s4"), ("G5: 1", "s5")]),
    ([1, 9, 2, 8, 3, 7, 4], [("G1: 9", "s0"), ("G3: 8", "s1"), ("G4: 3", "s2"), ("G5: 7", "s3"), ("G6: 4", "s4"),
                             ("Outras (2): 3", "s7")]),
    ([3, 3, 3, 3, 3, 3, 3], [("G0: 3", "s0"), ("G1: 3", "s1"), ("G2: 3", "s2"), ("G3: 3", "s3"), ("G4: 3", "s4"),
                             ("Outras (2): 6", "s7")]),
    ([0, 6, 5, 4, 3, 2, 1, 0, 9], [("G1: 6", "s0"), ("G2: 5", "s1"), ("G3: 4", "s2"), ("G4: 3", "s3"), ("G8: 9", "s4"),
                                   ("Outras (4): 3", "s7")]),
    ([2, 2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1], [("G0: 2", "s0"), ("G1: 2", "s1"), ("G2: 2", "s2"), ("G3: 2", "s3"), ("G4: 2", "s4"),
                                            ("Outras (7): 7", "s7")]),
]


@pytest.mark.parametrize("totais, esperado", CASOS)
def test_no_maximo_seis_cores(totais, esperado):
    svg = g.areas_empilhadas(ANOS, _series(totais), "Título", "Descrição")
    assert _legenda(svg) == esperado
    variantes = set(re.findall(r'<pattern id="pt-[^"]*-(s\d)"', svg))
    assert variantes == {v for _, v in esperado}


@pytest.mark.parametrize("totais, esperado", CASOS[1:])
def test_outras_sem_link_e_no_alto(totais, esperado):
    svg = g.areas_empilhadas(ANOS, _series(totais), "Título", "Descrição")
    rotulo, total = esperado[-1][0].split(": ")
    hrefs = re.findall(r'href="([^"]*)"', svg)
    mantidas = [t.split(":")[0] for t, _ in esperado[:-1]]
    assert hrefs == [f"/literatura/artigos?grupo={m}" for m in mantidas] * 2           # áreas, depois a legenda
    dicas = DICA.findall(svg)
    assert dicas[-1] == f"{rotulo}: {total}" and len(dicas) == 6
    assert f"<title>{rotulo}: {total} no período</title>" in svg            # sem "(ver os registros)": não é link
    assert re.search(r'</a><g><title>' + re.escape(f"{rotulo}: {total}") + r"</title><rect", svg)   # legenda: último item


def test_soma_da_pilha_nao_muda():
    """A altura total de cada ano é a mesma com ou sem o agrupamento: os ticks do eixo y não mudam."""
    totais = [1, 9, 2, 8, 3, 7, 4]
    sete = g.areas_empilhadas(ANOS, _series(totais), "Título", "Descrição")
    juntas = [{"rotulo": "x", "valores": [sum(totais), 0, 0]}]
    um = g.areas_empilhadas(ANOS, juntas, "Título", "Descrição")
    ticks = re.compile(r'<text class="an-eixo-val" x="46"[^>]*>([^<]*)</text>')
    assert ticks.findall(sete) == ticks.findall(um) and ticks.findall(sete)


def test_valores_por_ano_somados_nas_outras():
    series = [{"rotulo": f"G{i}", "valores": v} for i, v in
              enumerate([[9, 0, 0], [8, 0, 0], [7, 0, 0], [6, 0, 0], [5, 0, 0], [1, 2, 0], [0, 1, 3]])]
    svg = g.areas_empilhadas(ANOS, series, "Título", "Descrição")
    assert _legenda(svg)[-1] == ("Outras (2): 7", "s7")
    poligonos = re.findall(r'<polygon class="an-area-s" points="([^"]*)"', svg)
    assert len(poligonos) == 6


def test_ate_seis_series_sem_mudanca_de_ordem():
    totais = [1, 9, 2, 8, 3, 7]
    svg = g.areas_empilhadas(ANOS, _series(totais), "Título", "Descrição")
    assert [t for t, _ in _legenda(svg)] == [f"G{i}: {t}" for i, t in enumerate(totais)]
    assert "Outras" not in svg


def test_linha_do_tempo_da_pagina_com_sete_grupos():
    """O bloco da página (/analises?secao=literatura) passa os grupos de termo em ordem alfabética; com 7 grupos, o gráfico
    mostra 5 e "Outras (2)"."""
    from painel import analises_blocos as ab
    grupos = {"A": 1, "B": 9, "C": 2, "D": 8, "E": 3, "F": 7, "sem_grupo": 4}
    d = {"por_ano": [{"ano": 2021, "n_artigos": 34, "n_elegiveis": 0, "n_incluidos": 0}],
         "celulas": [{"ano": 2021, "grupo": gr, "n_artigos": n} for gr, n in grupos.items()], "n_artigos": 34}
    html = str(ab.bloco_temporal(d))
    legenda = [rot for _, rot in LEGENDA.findall(html)]
    assert legenda == ["B", "D", "E", "F", "sem_grupo", "Outras (2)"]
