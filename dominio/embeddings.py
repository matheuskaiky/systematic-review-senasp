"""Regras de domínio dos vetores de embeddings."""
import hashlib
import json
import math

TOKENS_PREFIXO_POR_TEXTO = 8
# TODO(verificar): limite de tokens de entrada por texto do gemini-embedding-2 na documentação oficial
MAX_CARACTERES_TITULO = 500
MAX_CARACTERES_TEXTO = 6000


def conferir_dimensao(dimensao):
    """Confere se `dimensao` é inteiro positivo (não booleano) e a devolve; caso contrário, lança `ValueError`."""
    if isinstance(dimensao, bool) or not isinstance(dimensao, int) or dimensao < 1:
        raise ValueError(f"dimensão inválida: {dimensao!r} (use um inteiro positivo)")
    return dimensao


def texto_do_artigo(artigo: dict) -> tuple[str, str]:
    """Extrai `(titulo, texto)` normalizados e truncados aos limites por texto."""
    bruto_titulo = artigo.get("titulo")
    if not isinstance(bruto_titulo, str) or bruto_titulo.strip() == "":
        raise ValueError("artigo sem título")
    titulo = bruto_titulo.strip()[:MAX_CARACTERES_TITULO]
    for campo in ("resumo", "snippet"):
        candidato = artigo.get(campo)
        if isinstance(candidato, str) and candidato.strip() != "":
            return titulo, candidato.strip()[:MAX_CARACTERES_TEXTO]
    return titulo, titulo


def sha256_do_texto(titulo: str, texto: str) -> str:
    """Devolve o hash SHA-256 hexadecimal do par `(titulo, texto)` serializado em JSON."""
    return hashlib.sha256(json.dumps([titulo, texto], ensure_ascii=False).encode("utf-8")).hexdigest()


def tokens_estimados(entradas, caracteres_por_token) -> int:
    """Estima o total de tokens das entradas `(titulo, texto)` incluindo o prefixo por texto."""
    return sum(
        math.ceil((len(titulo) + len(texto)) / caracteres_por_token) + TOKENS_PREFIXO_POR_TEXTO
        for titulo, texto in entradas
    )


def custo_estimado_usd(tokens: int, preco_por_m: float) -> float:
    """Calcula o custo estimado em dólares a partir do total de tokens e do preço por milhão."""
    return tokens * preco_por_m / 1_000_000
