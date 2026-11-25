"""Regras puras dos documentos dos artigos: DOI normalizado (para não pagar duas vezes pela leitura do mesmo artigo),
DOI achado no texto e divisão do texto de uma página HTML em seções citáveis."""
import pytest

from dominio import documentos as D


@pytest.mark.parametrize("entrada, esperado", [
    ("10.1590/abc.2024", "10.1590/abc.2024"),
    ("10.1590/ABC.2024", "10.1590/abc.2024"),
    ("  10.1590/abc.2024  ", "10.1590/abc.2024"),
    ("https://doi.org/10.1590/abc.2024", "10.1590/abc.2024"),
    ("http://dx.doi.org/10.1590/abc.2024", "10.1590/abc.2024"),
    ("https://DOI.org/10.1590/ABC.2024", "10.1590/abc.2024"),
    ("doi:10.1590/abc.2024", "10.1590/abc.2024"),
    ("DOI: 10.1590/abc.2024", "10.1590/abc.2024"),
    ("10.1590/abc.2024.", "10.1590/abc.2024"),
    ("10.12/abc", None),
    ("10.1590", None),
    ("10.1590/", None),
    ("11.1590/abc", None),
    ("10.1590/abc def", None),
    ("não é doi", None),
    ("", None),
    ("   ", None),
    (None, None),
    (10.1590, None),
])
def test_normalizar_doi(entrada, esperado):
    assert D.normalizar_doi(entrada) == esperado


@pytest.mark.parametrize("texto, esperado", [
    ("Disponível em: https://doi.org/10.1590/s0102-311x2024.v40n1. Acesso em 2025.", "10.1590/s0102-311x2024.v40n1"),
    ("DOI: 10.1016/J.CRIM.2023.04.002\nResumo", "10.1016/j.crim.2023.04.002"),
    ("primeiro 10.1000/aaa e depois 10.2000/bbb", "10.1000/aaa"),
    ("(doi:10.5281/zenodo.123456)", "10.5281/zenodo.123456"),
    ("sem identificador", None),
    ("", None),
    (None, None),
])
def test_extrair_doi(texto, esperado):
    assert D.extrair_doi(texto) == esperado


@pytest.mark.parametrize("texto, limite, esperado", [
    ("", 100, []),
    ("   \n\n  ", 100, []),
    ("Um parágrafo só.", 100, [(1, "Um parágrafo só.")]),
    ("A\n\nB\n\nC", 100, [(1, "A\n\nB\n\nC")]),
    ("aaaa\n\nbbbb\n\ncccc", 10, [(1, "aaaa\n\nbbbb"), (2, "cccc")]),
    ("aaaa\n\n\n\n  bbbb  \n\ncccc", 10, [(1, "aaaa\n\nbbbb"), (2, "cccc")]),
    ("x" * 25, 10, [(1, "x" * 10), (2, "x" * 10), (3, "x" * 5)]),
    ("aa\n\n" + "y" * 12 + "\n\nbb", 10, [(1, "aa"), (2, "y" * 10), (3, "yy\n\nbb")]),
])
def test_dividir_em_secoes(texto, limite, esperado):
    assert D.dividir_em_secoes(texto, limite) == esperado


@pytest.mark.parametrize("limite", [0, -1, True, 2.5, None])
def test_dividir_em_secoes_recusa_limite_invalido(limite):
    with pytest.raises(ValueError, match="^O limite de caracteres deve ser um inteiro positivo.$"):
        D.dividir_em_secoes("abc", limite)


def test_tamanho_padrao_da_secao():
    assert D.TAMANHO_SECAO_HTML == 3000
