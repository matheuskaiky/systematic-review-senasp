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
