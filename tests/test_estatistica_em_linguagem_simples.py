"""As taxas das Análises dizem o limite de confiança em linguagem comum, sem símbolos de teste."""
import pytest

from painel import analises_blocos as b


def _falsa_exclusao(excluidos_checados, falsas):
    return b.bloco_falsa_exclusao({
        "n_humanos": 500, "n_excluidos": 435, "n_excluidos_checados": excluidos_checados, "n_falsas_exclusoes": falsas,
        "n_artigos_com_veredito": 883,
        "cruzamento": {"excluido": {"incluir": falsas, "excluir": excluidos_checados - falsas, "pendente": 235},
                       "elegivel": {"incluir": 50, "excluir": 50, "pendente": 100}},
        "por_categoria_falsa": {}})


@pytest.mark.parametrize("checados, falsas, esperado", [
    (200, 1, "Taxa de falsa exclusão = 0,5% (1 de 200); com 95% de confiança, a taxa verdadeira é de no máximo 2,35% "
             "(limite superior unilateral, binomial exato); teste binomial exato da hipótese de que a taxa é de 2% ou mais: p = 0,0894"),
    (2, 1, "Taxa de falsa exclusão = 50,0% (1 de 2); com 95% de confiança, a taxa verdadeira é de no máximo 97,47% "
           "(limite superior unilateral, binomial exato); teste binomial exato da hipótese de que a taxa é de 2% ou mais: p = 0,9996"),
])
def test_subtitulo_da_falsa_exclusao(checados, falsas, esperado):
    assert _falsa_exclusao(checados, falsas)["subtitulo"] == esperado


@pytest.mark.parametrize("checados, falsas", [(200, 1), (2, 1), (200, 0)])
def test_falsa_exclusao_sem_simbolos_de_teste_no_subtitulo(checados, falsas):
    s = _falsa_exclusao(checados, falsas)["subtitulo"]
    assert "H₀" not in s and "p ≥" not in s
    assert "limite superior unilateral de 95%" not in s


def test_subtitulo_da_calibracao_explica_a_barra_de_erro():
    bl = b.bloco_calibracao({"tem_dados_humanos": True, "n_achados": 40, "n_verificados": 40,
                             "por_confianca": [{"confianca": "alta", "n_achados": 40, "n_verificados": 40, "n_confirmados": 30,
                                                "n_descartados": 10}]})
    assert bl["subtitulo"] == "40 achados verificados; a barra de erro de cada coluna é o intervalo de confiança de 95% (método de Wilson)"
