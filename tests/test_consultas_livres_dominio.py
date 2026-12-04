"""Consultas livres do banco `vies`: a chave de igualdade de termos (D201) e o código temporário `LX` (nunca reaproveitado,
sempre depois do maior já usado). Regras puras do domínio."""
import unicodedata

import pytest

from dominio import cadastro_termos as CT
from dominio.cadastro_termos import PREFIXO_TEMPORARIO_VIES, chave_igualdade, proximo_codigo_temporario


def test_prefixo_temporario_do_vies():
    assert PREFIXO_TEMPORARIO_VIES == "LX"


# ---------------------------------------------------------------- chave de igualdade

@pytest.mark.parametrize("texto, chave", [
    ("Polícia", "policia"),
    ("POLÍCIA  Preditiva", "policia preditiva"),                       # caixa e espaços repetidos
    ("  a\t b\n", "a b"),                                              # espaços nas pontas, tabulação e quebra de linha
    ("Ação  e  Reação", "acao e reacao"),
    ("é", "e"),                                                  # acento combinante (forma decomposta)
    ("é", "e"),                                                   # o mesmo acento na forma composta
    ('"Polícia Preditiva"', '"policia preditiva"'),                    # aspas ficam
    ("-Polícia", "-policia"),                                          # o menos do início fica
    ("Site:GOV.BR", "site:gov.br"),                                    # site: em qualquer caixa
    ("Straße", "strasse"),                                             # casefold, não lower
    ("ΟΔΟΣ", "οδοσ"),                                                  # outro alfabeto: só a caixa muda
    ("ﬁlme", "filme"),                                            # ligadura desfeita pelo casefold
    ("ＡＢ", "ａｂ"),                                                   # largura total não vira ASCII
    ("İ", "i"),
    ("", ""),
    ("   ", ""),
])
def test_chave_igualdade(texto, chave):
    assert chave_igualdade(texto) == chave


def test_chave_igualdade_e_a_expressao_da_regra():
    """A chave é exatamente NFD, sem marcas combinantes, casefold e espaços colapsados."""
    def regra(t):
        return " ".join("".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c)).casefold().split())
    for t in ("Polícia", "ÇÃO", "a  b", "Straße", "-x", '"y"', "ＡＢ", "ﬁ", "Ἀθῆναι", "Øresund", "ł"):
        assert chave_igualdade(t) == regra(t), t


@pytest.mark.parametrize("a, b", [
    ('"policia preditiva"', "policia preditiva"),                      # aspas são significativas
    ("-policia", "policia"),                                           # o menos do início é significativo
    ("site:gov.br policia", "policia"),
    ("ＡＢ", "ab"),
    ("policia-preditiva", "policia preditiva"),                        # pontuação não vira espaço
    ("Øresund", "oresund"),                                            # Ø não é letra com acento combinante
])
def test_textos_diferentes_nao_colidem(a, b):
    assert chave_igualdade(a) != chave_igualdade(b)


@pytest.mark.parametrize("a, b", [
    ("Polícia Preditiva", "policia preditiva"),
    ("POLICIA  PREDITIVA", " policia preditiva "),
    ("Site:Gov.br", "site:gov.br"),
    ("Straße", "STRASSE"),
])
def test_textos_iguais_colidem(a, b):
    assert chave_igualdade(a) == chave_igualdade(b)


@pytest.mark.parametrize("valor", [None, 1, 1.5, True, b"policia", ["policia"], ("policia",), {"policia": 1}])
def test_chave_igualdade_recusa_o_que_nao_e_texto(valor):
    with pytest.raises(ValueError) as e:
        chave_igualdade(valor)
    assert str(e.value) == "Texto inválido."


# ---------------------------------------------------------------- próximo código temporário

@pytest.mark.parametrize("existentes, codigo", [
    ([], "LX1"),
    (["LX1"], "LX2"),
    (["LX1", "LX3"], "LX4"),                                           # depois do maior, sem preencher buracos
    (["LX3", "LX1"], "LX4"),
    (["LA1", "LX", "LXa", "lx2"], "LX1"),                              # outros prefixos e formas são ignorados
    (["LA9", "LX2", "LB7"], "LX3"),
    (["LX9"], "LX10"),
    (["LX10", "LX9"], "LX11"),                                         # ordem numérica, não alfabética
    (["LX01"], "LX2"),
    ([None, 5, "LX2", ["LX8"]], "LX3"),                                # itens que não são texto são ignorados
    (("LX4",), "LX5"),
    ({"LX6"}, "LX7"),
])
def test_proximo_codigo_temporario(existentes, codigo):
    assert proximo_codigo_temporario(existentes) == codigo


def test_proximo_codigo_temporario_aceita_iteravel_de_uma_passada():
    assert proximo_codigo_temporario(iter(["LX2", "LX5"])) == "LX6"
    assert proximo_codigo_temporario(c for c in ["LX1"]) == "LX2"


def test_proximo_codigo_temporario_usa_o_gerador_de_codigos_do_cadastro(monkeypatch):
    """Âncora: o código temporário vem de `proximo_codigo` com o prefixo LX e largura 1, sem cópia da regra."""
    vistos = []

    def falso(prefixo, existentes, largura):
        vistos.append((prefixo, list(existentes), largura))
        return "SENTINELA"
    monkeypatch.setattr(CT, "proximo_codigo", falso)
    assert proximo_codigo_temporario(["LX3"]) == "SENTINELA"
    assert vistos == [("LX", ["LX3"], 1)]
    vistos.clear()
    assert proximo_codigo_temporario([]) == "SENTINELA"
    assert vistos == [("LX", [], 1)]


@pytest.mark.parametrize("existentes", [["LX999999999"], ["LX1", "LX999999999"]])
def test_codigos_temporarios_esgotados(existentes):
    """Depois de LX999999999 não há código novo: nunca um código reaproveitado nem de dez dígitos."""
    with pytest.raises(ValueError, match="^Códigos temporários esgotados.$"):
        proximo_codigo_temporario(existentes)


def test_ultimo_codigo_antes_do_limite():
    assert proximo_codigo_temporario(["LX999999998"]) == "LX999999999"

