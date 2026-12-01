"""Geração criptográfica de códigos de confirmação e sais para pedidos de execução paga."""

import secrets

from dominio.execucao_paga import ALFABETO_CODIGO, TAMANHO_CODIGO


def gerar_codigo() -> str:
    """Sorteia um código de confirmação usando apenas o alfabeto permitido."""
    return "".join(secrets.choice(ALFABETO_CODIGO) for _ in range(TAMANHO_CODIGO))


def gerar_sal() -> str:
    """Sorteia um sal hexadecimal minúsculo de 32 caracteres."""
    return secrets.token_hex(16)
