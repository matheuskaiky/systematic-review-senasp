"""Busca por sentido sem teto: todas as obras indexadas entram, em páginas (10, 20, 50 ou 100 por página), com ordenação
escolhida e um filtro por faixa de semelhança feito no servidor, para valer sobre todas as páginas."""
import re

import pytest

from adaptadores.leitura_sqlite import LeituraPainelSQLite
from dominio import embeddings as E
from painel.rotas_extras import busca_literatura as BL
from test_busca_sentido_pagina import _montar, _postar
from test_painel import demo  # noqa: F401

ORDENS = [("semelhanca", "Maior semelhança"), ("semelhanca_menor", "Menor semelhança"),
          ("recentes", "Publicação mais recente"), ("antigas", "Publicação mais antiga"),
          ("encontradas_recentes", "Encontrada há menos tempo"), ("encontradas_antigas", "Encontrada há mais tempo"),
          ("citacoes", "Mais citadas"), ("titulo", "Título (A–Z)")]


def _bruto(aid, s):
    return {"artigo_id": aid, "titulo": f"Obra {aid:03d}", "similaridade": s, "campo": "titulo", "notas": {"titulo": s}}


def _det(ano=None, em=None, cit=None):
    return {"autores": None, "ano": ano, "trecho": None, "resumo": None, "encontrada_em": em, "citacoes": cit}


# ---------------------------------------------------------------- sem teto
def test_sem_teto_no_dominio_e_na_leitura():
    cands = [(i, {"titulo": (1.0, i / 1000)}) for i in range(1, 121)]
    assert len(E.vizinhos_por_campo((1.0, 0.0), iter(cands), None)) == 120
    assert BL.OBRAS_PROXIMAS is None


def test_rota_pede_todas(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    vistos = []
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, v, m, d, k: vistos.append(k) or [])
    cli.get(r.headers["location"])
    assert vistos == [None]


# ---------------------------------------------------------------- organizar (função pura)
SIMS = {1: 0.9, 2: 0.5, 3: 0.7, 4: 0.5, 5: 0.1}
DETS = {1: _det(2019, "2026-12-01T10:00:00+00:00", 5), 2: _det(2023, "2026-12-03T10:00:00+00:00", None),
        3: _det(None, None, 40), 4: _det(2023, "2026-11-20T10:00:00+00:00", 5), 5: _det(2010, "ontem", 0)}


def _itens():
    return BL.itens_busca_sentido([_bruto(a, s) for a, s in SIMS.items()], DETS)


@pytest.mark.parametrize("ordem, esperado", [
    ("semelhanca", [1, 3, 2, 4, 5]),
    ("semelhanca_menor", [5, 2, 4, 3, 1]),                         # empate: o menor número primeiro
    ("recentes", [2, 4, 1, 5, 3]),                                 # sem ano: no fim; empate de ano: pela semelhança
    ("antigas", [5, 1, 2, 4, 3]),
    ("encontradas_recentes", [2, 1, 4, 3, 5]),                     # data ilegível ou ausente: no fim, pela semelhança
    ("encontradas_antigas", [4, 1, 2, 3, 5]),
    ("citacoes", [3, 1, 4, 5, 2]),                                 # sem número: no fim
    ("titulo", [1, 2, 3, 4, 5]),
])
def test_ordenar(ordem, esperado):
    assert [i["artigo_id"] for i in BL.ordenar_obras(_itens(), ordem)] == esperado


def test_ordenar_titulo_sem_acento_e_maiuscula():
    itens = BL.itens_busca_sentido([dict(_bruto(1, .5), titulo="Ética"), dict(_bruto(2, .5), titulo="abc"),
                                    dict(_bruto(3, .5), titulo="Zeta"), dict(_bruto(4, .5), titulo="éter")], {})
    assert [i["artigo_id"] for i in BL.ordenar_obras(itens, "titulo")] == [2, 4, 1, 3]


def test_ordens_e_padrao():
    assert BL.ORDENS == ORDENS and BL.ORDEM_PADRAO == "semelhanca"
    assert BL.POR_PAGINA == (10, 20, 50, 100) and BL.POR_PAGINA_PADRAO == 20


@pytest.mark.parametrize("bruto, esperado", [
    ({}, ("semelhanca", 20, 1, None, None)),
    ({"ordem": "citacoes", "por_pagina": "50", "pagina": "3", "de": "10", "ate": "80"}, ("citacoes", 50, 3, 10, 80)),
    ({"ordem": "x", "por_pagina": "7", "pagina": "0", "de": "-1", "ate": "101"}, ("semelhanca", 20, 1, None, None)),
    ({"pagina": "02", "de": " 5", "ate": "5.0"}, ("semelhanca", 20, 1, None, None)),     # só inteiros canônicos
    ({"pagina": "9" * 30}, ("semelhanca", 20, 1, None, None)),
    ({"por_pagina": "100"}, ("semelhanca", 100, 1, None, None)),
])
def test_ler_opcoes(bruto, esperado):
    assert BL.opcoes_da_lista(bruto) == esperado


# ---------------------------------------------------------------- página
def _pagina(demo, tmp_path, monkeypatch, n, dets=None):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    sims = [round(1 - i / (n + 1), 4) for i in range(n)]
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, *a: [_bruto(i + 1, s) for i, s in enumerate(sims)])
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: dets or {})
    return cli, r.headers["location"]


def _ids(t):
    return [int(x) for x in re.findall(r'<td class="quebra"><a href="/literatura/artigos/(\d+)">', t)]


def _contagem(t):
    m = re.search(r'<p class="contagem" id="contagem-obras" role="status">([^<]*)</p>', t)
    return m.group(1) if m else None


def test_todas_as_obras_alcancaveis_em_paginas(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 45)
    vistos = []
    for p in (1, 2, 3):
        t = cli.get(f"{url}&pagina={p}").text
        vistos += _ids(t)
    assert vistos == list(range(1, 46))
    t1 = cli.get(url).text
    assert _contagem(t1) == "Obras 1 a 20 de 45."
    assert _contagem(cli.get(f"{url}&pagina=3").text) == "Obras 41 a 45 de 45."
    assert _ids(cli.get(f"{url}&pagina=99").text) == list(range(41, 46))           # além do fim: a última


def test_navegacao_entre_paginas_mantem_as_escolhas(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 45)
    c = re.search(r"c=([0-9a-f]{64})", url).group(1)
    t = cli.get(f"{url}&ordem=titulo&por_pagina=10&pagina=2&de=10&ate=90").text
    nav = re.search(r'<nav class="paginacao" aria-label="Páginas">(.*?)</nav>', t, re.S).group(1)
    base = f"/literatura/buscar?aba=sentido&amp;c={c}&amp;ordem=titulo&amp;por_pagina=10&amp;de=10&amp;ate=90"
    assert f'<a href="{base}&amp;pagina=1">← Anterior</a>' in nav and f'<a href="{base}&amp;pagina=3">Próxima →</a>' in nav
    assert "<span>Página 2 de 4</span>" in nav


def test_uma_pagina_so_sem_navegacao(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 3)
    t = cli.get(url).text
    assert 'class="paginacao"' not in t and _contagem(t) == "Obras 1 a 3 de 3."


def test_uma_obra_no_singular(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 1)
    assert _contagem(cli.get(url).text) == "1 obra."


def test_faixa_filtra_no_servidor(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 45)                # de 100% a 4%
    t = cli.get(f"{url}&de=50&ate=80").text
    assert len(_ids(t)) == 15 and _contagem(t) == "Obras 1 a 15 de 15 na faixa de 50% a 80% (a busca achou 45)."
    t0 = cli.get(f"{url}&de=99&ate=99").text                           # nenhuma obra com 99%
    assert _ids(t0) == [] and _contagem(t0) == "Nenhuma obra na faixa de 99% a 99% (a busca achou 45)."
    t1 = cli.get(f"{url}&de=0&ate=2").text                             # abaixo da menor: recortada a 4%
    assert _contagem(t1) == "1 obra na faixa de 4% a 4% (a busca achou 45)."


def test_faixa_invertida_e_recortada(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 45)
    t = cli.get(f"{url}&de=80&ate=50").text
    assert "na faixa de 80% a 80%" in _contagem(t)                         # o máximo sobe até o mínimo


def test_controles_da_lista(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, url = _pagina(demo, tmp_path, monkeypatch, 45)
    c = re.search(r"c=([0-9a-f]{64})", url).group(1)
    t = cli.get(f"{url}&ordem=citacoes&por_pagina=50&de=20&ate=70").text
    f = re.search(r'<form class="lista-controles" method="get" action="/literatura/buscar">(.*?)</form>', t, re.S).group(1)
    assert '<input type="hidden" name="aba" value="sentido">' in f and f'<input type="hidden" name="c" value="{c}">' in f
    opcoes = re.findall(r'<option value="([a-z_]+)"( selected)?>([^<]*)</option>', re.search(r'<select id="ordem" name="ordem">(.*?)</select>', f, re.S).group(1))
    assert [(v, r) for v, _, r in opcoes] == ORDENS and [v for v, s, _ in opcoes if s] == ["citacoes"]
    pp = re.findall(r'<option value="(\d+)"( selected)?>', re.search(r'<select id="por_pagina" name="por_pagina">(.*?)</select>', f, re.S).group(1))
    assert [v for v, _ in pp] == ["10", "20", "50", "100"] and [v for v, s in pp if s] == ["50"]
    assert '<label for="ordem">Ordenar por</label>' in f and '<label for="por_pagina">Por página</label>' in f
    assert re.search(r'<input type="range" id="faixa-min" name="de" min="4" max="100" step="1" value="20" '
                     r'aria-label="Semelhança mínima">', f)
    assert re.search(r'<input type="range" id="faixa-max" name="ate" min="4" max="100" step="1" value="70" '
                     r'aria-label="Semelhança máxima">', f)
    assert '<output id="faixa-de" for="faixa-min">20%</output>' in f and '<output id="faixa-ate" for="faixa-max">70%</output>' in f
    assert '<button class="botao" type="submit">Aplicar</button>' in f and 'name="pagina"' not in f   # aplicar volta à página 1
    assert '<script src="/static/faixa_semelhanca.js" defer></script>' in t
    i = t.index('<form class="lista-controles"')
    assert t.index("O que é a semelhança?") < i < t.index('id="contagem-obras"') < t.index('<table class="tabela-busca-texto">')


@pytest.mark.parametrize("n, sims", [(1, None), (2, "iguais")])
def test_sem_faixa_quando_nao_ha_o_que_filtrar(demo, tmp_path, monkeypatch, n, sims):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, *a: [_bruto(i + 1, .5) for i in range(n)])
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: {})
    t = cli.get(r.headers["location"]).text
    assert 'id="faixa-min"' not in t and '<form class="lista-controles"' in t          # ordenar e por página continuam


def test_detalhes_lidos_de_todas_uma_vez(demo, tmp_path, monkeypatch):  # noqa: F811
    cli, _ = _montar(demo, tmp_path)
    r = _postar(cli, frase="viés algorítmico")
    monkeypatch.setattr(LeituraPainelSQLite, "obras_por_vetor", lambda self, *a: [_bruto(i + 1, .5) for i in range(45)])
    vistos = []
    monkeypatch.setattr(LeituraPainelSQLite, "detalhes_das_obras", lambda self, ids: vistos.append(list(ids)) or {})
    cli.get(r.headers["location"] + "&pagina=2")
    assert vistos == [list(range(1, 46))]                                   # a ordenação usa todas, não só a página


def test_detalhes_com_data_e_citacoes(tmp_path):
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    repo = RepositorioSQLite(tmp_path / "d.db")
    try:
        repo._inserir("artigos", artigo_id=1, chave_dedup="k1", titulo="Um", ano=2020, citacoes=7,
                      primeira_vez_em="2026-12-01T10:00:00+00:00")
        repo.conn.commit()
    finally:
        repo.fechar()
    d = LeituraPainelSQLite(tmp_path / "d.db").detalhes_das_obras([1])
    assert d == {1: {"autores": None, "ano": 2020, "trecho": None, "resumo": None,
                     "encontrada_em": "2026-12-01T10:00:00+00:00", "citacoes": 7}}
