"""Regras de domínio dos vetores de embeddings."""


def conferir_dimensao(dimensao):
    """Confere se `dimensao` é inteiro positivo (não booleano) e a devolve; caso contrário, lança `ValueError`."""
    if isinstance(dimensao, bool) or not isinstance(dimensao, int) or dimensao < 1:
        raise ValueError(f"dimensão inválida: {dimensao!r} (use um inteiro positivo)")
    return dimensao
