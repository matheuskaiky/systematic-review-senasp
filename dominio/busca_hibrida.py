"""Fusão dos rankings da busca por palavras e da busca por sentido numa lista só (fusão de posições, RRF).

Módulo puro: só a biblioteca padrão, sem I/O e sem importar nada do projeto.
"""

ID_MAXIMO = 9223372036854775807


def _ids_validos(lista):
    """Os `artigo_id` de uma lista (`None` é lista vazia); recusa o que não é inteiro de 1 a 2^63 - 1."""
    if lista is None:
        return []
    ids = list(lista)
    for aid in ids:
        if isinstance(aid, bool) or not isinstance(aid, int) or not (1 <= aid <= ID_MAXIMO):
            raise ValueError(f"artigo_id inválido: {aid!r}")
    return ids


def _posicoes(ids):
    """Posição de cada id, a partir de 1, na ordem da primeira aparição; repetições não contam nem deslocam as posições."""
    return {aid: pos for pos, aid in enumerate(dict.fromkeys(ids), start=1)}


def combinar_rankings(por_palavras, por_sentido, k=60):
    """Combina dois rankings de `artigo_id` (melhor primeiro) numa lista de `{"artigo_id", "pontos", "origem", ...}`.

    Cada lista em que a obra aparece soma `1 / (k + posição)`. `origem` é "ambas", "palavras" ou "sentido". A saída vai por
    pontos decrescentes e, em empate, por `artigo_id` crescente.
    """
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError("k deve ser um inteiro positivo")
    palavras = _posicoes(_ids_validos(por_palavras))
    sentido = _posicoes(_ids_validos(por_sentido))
    saida = []
    for aid in set(palavras) | set(sentido):
        pos_palavras = palavras.get(aid)
        pos_sentido = sentido.get(aid)
        pontos = sum(1 / (k + pos) for pos in (pos_palavras, pos_sentido) if pos is not None)
        if pos_palavras is not None and pos_sentido is not None:
            origem = "ambas"
        else:
            origem = "palavras" if pos_palavras is not None else "sentido"
        saida.append({"artigo_id": aid, "pontos": pontos, "origem": origem,
                      "posicao_palavras": pos_palavras, "posicao_sentido": pos_sentido})
    saida.sort(key=lambda d: (-d["pontos"], d["artigo_id"]))
    return saida
