"""Regras dos comandos sugeridos em mensagens e páginas."""


def sufixo_banco(banco) -> str:
    """O que acrescentar a um comando sugerido para ele rodar no mesmo banco (D111): " --banco vies" só no banco vies."""
    return " --banco vies" if isinstance(banco, str) and banco == "vies" else ""
