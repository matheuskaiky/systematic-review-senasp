"""O texto da consulta nos gráficos e tabelas das Análises: tira o par de aspas de uma frase única e não mexe em mais nada
(antes, tirar só as aspas das pontas deixava aspas soltas no meio de consultas com operadores)."""
import pytest

from painel import analises_blocos_cobertura as cob


@pytest.mark.parametrize("consulta, esperado", [
    ('"reconhecimento facial"', "reconhecimento facial"),                                  # uma frase entre aspas: sem as aspas
    ("reconhecimento facial", "reconhecimento facial"),                                    # sem aspas: igual
    ('  "reconhecimento facial"  ', "reconhecimento facial"),                              # espaços em volta saem antes
    ('"aprendizado de máquina" AND ("segurança pública" OR polícia OR policiamento)',
     '"aprendizado de máquina" AND ("segurança pública" OR polícia OR policiamento)'),     # com operadores: igual, aspas no lugar
    ('"aprendizado de máquina" "segurança pública"', '"aprendizado de máquina" "segurança pública"'),   # duas frases: igual
    ('"abc', '"abc'),                                                                       # aspa aberta e não fechada: igual
    ('abc"', 'abc"'),
    ('"', '"'),                                                                             # uma aspa só: igual
    ('""', ""),                                                                             # par vazio: nada sobra
    ("", ""), (None, ""), ("   ", ""),
    ('" reconhecimento facial "', "reconhecimento facial"),                                 # espaços de dentro saem também
])
def test_consulta_exibida(consulta, esperado):
    assert cob._consulta(consulta) == esperado


@pytest.mark.parametrize("termo_id, consulta, esperado", [
    ("T47", '"aprendizado de máquina" AND ("segurança pública" OR polícia)', 'T47 · "aprendizado de máquina" AND ("segurança pública" OR polícia)'),
    ("T01", '"reconhecimento facial"', "T01 · reconhecimento facial"),
    ("T02", '""', "T02"),
    ("T03", None, "T03"),
])
def test_rotulo_do_termo(termo_id, consulta, esperado):
    assert cob._rot(termo_id, consulta) == esperado
