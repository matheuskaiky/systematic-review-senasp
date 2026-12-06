"""Regras puras de validade de preços por milhão de tokens."""
import math


def preco_valido(valor):
    """Indica se `valor` é um preço válido por milhão de tokens (`int` ou `float` finito em `[0, 1_000_000]`)."""
    if isinstance(valor, bool):
        return False
    if isinstance(valor, int):
        return 0 <= valor <= 1_000_000
    if isinstance(valor, float):
        return math.isfinite(valor) and 0.0 <= valor <= 1_000_000.0
    return False


def custo_maximo_chamada_usd(textos, precos, tokens_saida_max, caracteres_por_token) -> float:
    """Custo máximo (US$) de uma chamada: os tokens de entrada estimados pelos caracteres (um arredondamento só, para
    cima, sobre a soma) mais a saída no máximo permitida."""
    tokens_entrada = math.ceil(sum(len(t) for t in textos) / caracteres_por_token)
    return (tokens_entrada * precos["entrada"] + tokens_saida_max * precos["saida"]) / 1_000_000
