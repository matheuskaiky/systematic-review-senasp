"""Busca por frase: normalização da frase digitada e chave do cache de vetores (RB48-06b). Sem I/O."""
import hashlib
import unicodedata

from dominio.erros import ErroBuscaSentido

T_FRASE = "Escreva uma frase de 3 a 300 caracteres, sem quebras de linha."


def limpar_frase(texto) -> str:
    """Confere a frase (texto com 3 a 300 caracteres depois do strip, sem caracteres de controle) e devolve a forma
    normalizada: minúsculas por casefold e espaços colapsados."""
    if not isinstance(texto, str):
        raise ErroBuscaSentido(T_FRASE)
    aparada = texto.strip()
    if not (3 <= len(aparada) <= 300) or any(unicodedata.category(c) == "Cc" for c in aparada):
        raise ErroBuscaSentido(T_FRASE)
    return " ".join(texto.strip().casefold().split())


def chave_consulta(texto_normalizado, provedor, modelo, dimensao) -> str:
    """Impressão da frase normalizada com o provedor, o modelo e a dimensão do vetor (a versão 'consulta-v1' separa o
    formato da chave de outros usos)."""
    base = "consulta-v1" + "\x1f" + provedor + "\x1f" + modelo + "\x1f" + str(dimensao) + "\x1f" + texto_normalizado
    return hashlib.sha256(base.encode("utf-8")).hexdigest()
