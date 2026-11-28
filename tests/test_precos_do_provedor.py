"""Precos do provedor de LLM para a guarda de custo da linha de comando: o formato do Gemini (`preco_entrada_por_m`,
`preco_saida_por_m`) e o do segundo provedor (`precos_por_m`, por faixa de tamanho do prompt)."""
import pytest

import main
from config import settings as S

OK = {"entrada": 0.10, "saida": 0.50, "cache_leitura": 0.01, "cache_escrita": 0.125}


@pytest.mark.parametrize("opcoes, esperado", [
    ({"preco_entrada_por_m": 0.3, "preco_saida_por_m": 2.5}, {"entrada": 0.3, "saida": 2.5}),
    ({"preco_entrada_por_m": None, "preco_saida_por_m": 2.5}, None),
    ({"preco_entrada_por_m": 0.3}, None),
    ({"precos_por_m": dict(OK)}, {"entrada": 0.10, "saida": 0.50}),
    ({"precos_por_m": {"entrada": 0, "saida": 0}}, {"entrada": 0, "saida": 0}),
    ({"precos_por_m": {"entrada": 0.1}}, None),
    ({"precos_por_m": {"entrada": None, "saida": 0.5}}, None),
    ({"precos_por_m": {"entrada": True, "saida": 0.5}}, None),
    ({"precos_por_m": {"entrada": "0.1", "saida": 0.5}}, None),
    ({"precos_por_m": {"entrada": -0.1, "saida": 0.5}}, None),
    ({"precos_por_m": {"entrada": float("nan"), "saida": 0.5}}, None),
    ({"precos_por_m": None}, None), ({"precos_por_m": [0.1, 0.5]}, None), ({}, None),
    # o formato do Gemini, quando completo, tem precedencia
    ({"preco_entrada_por_m": 0.3, "preco_saida_por_m": 2.5, "precos_por_m": dict(OK)}, {"entrada": 0.3, "saida": 2.5}),
    # par do Gemini incompleto com tabela valida: vale a tabela
    ({"preco_entrada_por_m": None, "preco_saida_por_m": 2.5, "precos_por_m": dict(OK)}, {"entrada": 0.10, "saida": 0.50}),
    ({"preco_saida_por_m": 2.5, "precos_por_m": dict(OK)}, {"entrada": 0.10, "saida": 0.50}),
    ({"preco_entrada_por_m": 0.3, "preco_saida_por_m": None, "precos_por_m": dict(OK)}, {"entrada": 0.10, "saida": 0.50}),
    ({"preco_entrada_por_m": 0.3, "precos_por_m": dict(OK)}, {"entrada": 0.10, "saida": 0.50}),
    # saida invalida na tabela
    ({"precos_por_m": {"entrada": 0.1, "saida": True}}, None), ({"precos_por_m": {"entrada": 0.1, "saida": [0.5]}}, None),
    ({"precos_por_m": {"entrada": 0.1, "saida": -1}}, None), ({"precos_por_m": {"entrada": 0.1, "saida": None}}, None),
    # o par completo do Gemini e devolvido como esta, sem conferir validade
    ({"preco_entrada_por_m": -5, "preco_saida_por_m": "x"}, {"entrada": -5, "saida": "x"}),
])
def test_precos_do_provedor(monkeypatch, opcoes, esperado):
    monkeypatch.setitem(S.PROVEDORES, "classificador", "teste")
    monkeypatch.setitem(S.OPCOES, "teste", opcoes)
    assert main._precos_triagem() == esperado


def test_configuracao_real_do_segundo_provedor_tem_precos(monkeypatch):
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    assert main._precos_triagem() == {"entrada": 0.10, "saida": 0.50}


def test_configuracao_padrao_continua_a_mesma():
    assert main._precos_triagem() == {"entrada": S.OPCOES["gemini"]["preco_entrada_por_m"],
                                      "saida": S.OPCOES["gemini"]["preco_saida_por_m"]}


def test_regra_unica_de_preco_valido(monkeypatch):
    """`main` e o adaptador usam a mesma funcao de dominio para decidir se um preco e valido."""
    from adaptadores import classificador_anthropic
    from dominio import precos
    assert main.preco_valido is precos.preco_valido and classificador_anthropic.preco_valido is precos.preco_valido
    assert not hasattr(classificador_anthropic, "_preco_valido")            # a copia privada sumiu
    monkeypatch.setattr(main, "preco_valido", lambda v: False)
    monkeypatch.setitem(S.PROVEDORES, "classificador", "anthropic")
    assert main._precos_triagem() is None


@pytest.mark.parametrize("valor, esperado", [
    (0, True), (0.1, True), (10 ** 6, True), (1_000_000.0, True), (10 ** 6 + 1, False), (10 ** 5000, False),
    (-0.1, False), (True, False), (None, False), ("0.1", False), (float("nan"), False), (float("inf"), False),
    (-1, False), (__import__("decimal").Decimal("0.1"), False), (__import__("fractions").Fraction(1, 10), False),
], ids=["zero", "real", "teto_int", "teto_real", "teto_mais_1", "10e5000", "negativo", "bool", "nulo", "texto", "nan", "inf",
        "negativo_int", "decimal", "fracao"])
def test_preco_valido(valor, esperado):
    from dominio.precos import preco_valido
    assert preco_valido(valor) is esperado
