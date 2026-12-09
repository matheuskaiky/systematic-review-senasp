"""Combinação dos dois rankings da busca (por palavras e por sentido) numa lista só, pela fusão de posições (RRF)."""
import pytest

from dominio.busca_hibrida import combinar_rankings

K = 60


def _pts(*posicoes, k=K):
    return sum(1 / (k + p) for p in posicoes)


def _ids(saida):
    return [d["artigo_id"] for d in saida]


def test_exemplo_do_contrato():
    saida = combinar_rankings([5, 7], [7, 9])
    assert saida == [
        {"artigo_id": 7, "pontos": _pts(2, 1), "origem": "ambas", "posicao_palavras": 2, "posicao_sentido": 1},
        {"artigo_id": 5, "pontos": _pts(1), "origem": "palavras", "posicao_palavras": 1, "posicao_sentido": None},
        {"artigo_id": 9, "pontos": _pts(2), "origem": "sentido", "posicao_palavras": None, "posicao_sentido": 2},
    ]


@pytest.mark.parametrize("palavras, sentido, esperado", [
    ([], [], []),
    (None, None, []),
    (None, [3, 1], [3, 1]),
    ([3, 1], None, [3, 1]),
    ([], [8], [8]),
    ([8], [], [8]),
    # quem aparece nas duas listas passa quem aparece só numa, mesmo em posição pior
    ([1, 2, 3], [9, 8, 3], [3, 1, 9, 2, 8]),
    # empate de pontos desempata pelo artigo_id menor (1ª de palavras empata com 1ª de sentido)
    ([20], [10], [10, 20]),
    ([10], [20], [10, 20]),
    # repetição dentro de uma lista vale só a primeira posição (a segunda ocorrência não conta nem desloca)
    ([4, 4, 6], [], [4, 6]),
])
def test_ordem(palavras, sentido, esperado):
    assert _ids(combinar_rankings(palavras, sentido)) == esperado


def test_repeticao_nao_desloca_as_posicoes():
    saida = {d["artigo_id"]: d for d in combinar_rankings([4, 4, 6], [])}
    assert saida[4]["posicao_palavras"] == 1 and saida[6]["posicao_palavras"] == 2
    assert saida[6]["pontos"] == _pts(2)


def test_o_k_muda_os_pontos():
    saida = combinar_rankings([1], [1], k=10)
    assert saida[0]["pontos"] == _pts(1, 1, k=10)
    assert saida[0]["pontos"] != combinar_rankings([1], [1])[0]["pontos"]


def test_aceita_iteradores_de_uma_passada():
    saida = combinar_rankings(iter([5, 7]), (i for i in [7, 9]))
    assert _ids(saida) == [7, 5, 9]


def test_nao_altera_as_entradas():
    p, s = [5, 7], [7, 9]
    combinar_rankings(p, s)
    assert p == [5, 7] and s == [7, 9]


@pytest.mark.parametrize("palavras, sentido", [
    ([True], []), ([1.5], []), (["3"], []), ([None], []), ([[1]], []),
    ([], [True]), ([], [2**63]), ([-1], []), ([], [0]),
])
def test_id_invalido_e_recusado(palavras, sentido):
    with pytest.raises(ValueError) as e:
        combinar_rankings(palavras, sentido)
    assert str(e.value).startswith("artigo_id inválido: ")


@pytest.mark.parametrize("k", [0, -1, True, 1.5, "60", None])
def test_k_invalido_e_recusado(k):
    with pytest.raises(ValueError) as e:
        combinar_rankings([1], [1], k=k)
    assert str(e.value) == "k deve ser um inteiro positivo"


def test_id_no_limite_de_64_bits_e_aceito():
    assert _ids(combinar_rankings([2**63 - 1], [])) == [2**63 - 1]

