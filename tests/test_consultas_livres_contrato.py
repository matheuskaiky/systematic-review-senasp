"""Contrato da busca geral com consultas livres (`consultas_livres`): lista não vazia de textos aceitos pela regra do
cadastro, sem dois iguais pela chave de igualdade; em `buscar-literatura`, basta `conjunto` ou `consultas_livres`. O
comando equivalente leva `--consultas-livres` com os textos limpos logo depois de `--termos` ou `--conjunto`."""
import copy

import pytest

import main
from config import consultas as C, settings as S
from dominio.parametros_coleta import ErroParametrosColeta, OpcoesBuscaGeral, comando_equivalente

E_LISTA = "--consultas-livres precisa ser uma lista de textos"
E_VAZIO = "--consultas-livres vazio: escreva ao menos uma consulta"
E_ITEM = "--consultas-livres: consulta inválida: {valor}"
E_OBRIGATORIO = "--consultas-livres: O texto do termo é obrigatório."
E_LONGO = "--consultas-livres: O texto do termo passa de 300 caracteres."
E_CONTROLE = "--consultas-livres: O texto do termo não pode ter quebra de linha nem caractere de controle."
E_REPETIDO = "--consultas-livres: consulta repetida: {texto}"
E_SEM_CONJUNTO = "--conjunto é obrigatório"
E_MENOS = "--consultas-livres: uma consulta não pode começar com '-' sem espaço: {texto}"
E_BANCO = "--consultas-livres só vale no banco vies (use --banco vies)."

OP = OpcoesBuscaGeral(bancos=("real", "vies"),
                      termos_por_banco={"real": ("T01", "T02", "T03"), "vies": ("LA1", "LA2", "LB1")},
                      conjuntos=("A", "B", "C"), max_paginas=3, idiomas=("lang_pt",))
MAXI = 9223372036854775807
RUN = "20261201_101500_a1b2c3"
AC, LI = "academico", "buscar-literatura"
ILEGIVEL = "<valor ilegível>"


def _erros(cmd, valores, opcoes=OP):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_equivalente(cmd, valores, opcoes)
    assert valores == antes                                                           # a entrada não é alterada
    return list(e.value.erros)


# ---------------------------------------------------------------- comandos válidos: argumentos exatos

@pytest.mark.parametrize("cmd, valores, esperado", [
    (AC, {"banco": "vies", "consultas_livres": ["policiamento preditivo"]},
     [AC, "--banco", "vies", "--consultas-livres", "policiamento preditivo"]),
    (AC, {"banco": "vies", "consultas_livres": ["  b  ", "a"]},                        # textos limpos, na ordem dada
     [AC, "--banco", "vies", "--consultas-livres", "b", "a"]),
    (AC, {"paginas": 2, "consultas_livres": ["x y"], "termos": ["LB1"], "banco": "vies", "retomar": RUN,
          "idioma_resultados": "lang_pt"},
     [AC, "--banco", "vies", "--termos", "LB1", "--consultas-livres", "x y", "--paginas", "2",
      "--idioma-resultados", "lang_pt", "--retomar", RUN]),
    (AC, {"banco": "vies", "consultas_livres": None}, [AC, "--banco", "vies"]),       # None = não informado
    (AC, {"banco": "vies", "consultas_livres": ['"policia preditiva"', "policia preditiva", "site:gov.br policia"]},
     [AC, "--banco", "vies", "--consultas-livres", '"policia preditiva"', "policia preditiva", "site:gov.br policia"]),
    (AC, {"banco": "vies", "consultas_livres": ["x" * 300]}, [AC, "--banco", "vies", "--consultas-livres", "x" * 300]),
    (AC, {"banco": "vies", "consultas_livres": ["policia  preditiva"]},                # espaço interno fica
     [AC, "--banco", "vies", "--consultas-livres", "policia  preditiva"]),
    (LI, {"banco": "vies", "consultas_livres": ["policiamento preditivo"]},
     [LI, "--banco", "vies", "--consultas-livres", "policiamento preditivo"]),
    (LI, {"banco": "vies", "conjunto": None, "consultas_livres": ["a"], "limite": 3},
     [LI, "--banco", "vies", "--consultas-livres", "a", "--limite", "3"]),
    (LI, {"limite": 1, "consultas_livres": ["a", "b"], "conjunto": ["C", "A"], "banco": "vies", "retomar": RUN},
     [LI, "--banco", "vies", "--conjunto", "C", "A", "--consultas-livres", "a", "b", "--limite", "1", "--retomar", RUN]),
    (LI, {"banco": "vies", "conjunto": ["A"], "consultas_livres": None}, [LI, "--banco", "vies", "--conjunto", "A"]),
])
def test_comando_valido_com_consultas_livres(cmd, valores, esperado):
    antes = repr(valores)
    assert comando_equivalente(cmd, valores, OP) == esperado
    assert repr(valores) == antes


# ---------------------------------------------------------------- forma e conteúdo da lista

@pytest.mark.parametrize("consultas, erros", [
    ([], [E_VAZIO]),
    ("policia", [E_LISTA]),
    (("policia",), [E_LISTA]),
    ({"policia"}, [E_LISTA]),
    ({"policia": 1}, [E_LISTA]),
    (1, [E_LISTA]),
    (True, [E_LISTA]),
    ([None], [E_ITEM.format(valor="None")]),
    ([1], [E_ITEM.format(valor="1")]),
    ([True], [E_ITEM.format(valor="True")]),
    ([b"policia"], [E_ITEM.format(valor="b'policia'")]),
    ([["policia"]], [E_ITEM.format(valor="['policia']")]),                           # item que não é hashable
    ([{"a": 1}], [E_ITEM.format(valor="{'a': 1}")]),
    ([10 ** 10000], [E_ITEM.format(valor=ILEGIVEL)]),
    ([""], [E_OBRIGATORIO]),
    (["   "], [E_OBRIGATORIO]),
    (["\t\n "], [E_OBRIGATORIO]),
    (["x" * 301], [E_LONGO]),
    (["  " + "x" * 300 + "  "], []),                                                 # o limite vale depois de limpar
    (["a\tb"], [E_CONTROLE]),
    (["a\nb"], [E_CONTROLE]),
    (["a\x00b"], [E_CONTROLE]),
    # repetidos pela chave de igualdade: um erro por item que repete um anterior, com o texto limpo dele
    (["Polícia preditiva", "  policia   PREDITIVA "], [E_REPETIDO.format(texto="policia   PREDITIVA")]),
    (["Straße", "STRASSE"], [E_REPETIDO.format(texto="STRASSE")]),
    (["a", "a", "a"], [E_REPETIDO.format(texto="a"), E_REPETIDO.format(texto="a")]),
    (["a", "b", "B", "A"], [E_REPETIDO.format(texto="B"), E_REPETIDO.format(texto="A")]),
    # não colidem: aspas, menos e pontuação são significativos
    (['"policia"', "policia", "policia-x", "policia x"], []),
    # erros de item na ordem da lista; repetidos por último; item inválido não entra nos repetidos
    (["a", "   ", 7, "A", "x" * 301, "   "],
     [E_OBRIGATORIO, E_ITEM.format(valor="7"), E_LONGO, E_OBRIGATORIO, E_REPETIDO.format(texto="A")]),
])
def test_consultas_livres(consultas, erros):
    for cmd, base in ((AC, {"banco": "vies"}), (LI, {"banco": "vies", "conjunto": ["A"]}), (LI, {"banco": "vies"})):
        valores = {**base, "consultas_livres": consultas}
        if erros:
            assert _erros(cmd, valores) == erros, cmd
        else:
            args = comando_equivalente(cmd, valores, OP)
            i = args.index("--consultas-livres")
            assert args[i + 1:i + 1 + len(consultas)] == [t.strip() for t in consultas], cmd
            assert len(args) == i + 1 + len(consultas), cmd


# ---------------------------------------------------------------- buscar-literatura: conjunto ou consultas livres

@pytest.mark.parametrize("valores, erros", [
    ({"banco": "vies"}, [E_SEM_CONJUNTO]),
    ({"banco": "vies", "conjunto": None, "consultas_livres": None}, [E_SEM_CONJUNTO]),
    ({"banco": "vies", "consultas_livres": []}, [E_VAZIO]),                           # lista vazia não substitui o conjunto
    ({"banco": "vies", "conjunto": [], "consultas_livres": ["a"]}, ["--conjunto vazio: escolha ao menos um conjunto"]),
    ({"banco": "vies", "conjunto": "A", "consultas_livres": ["a"]}, ["--conjunto precisa ser uma lista"]),
    ({"banco": "vies", "consultas_livres": "a"}, [E_LISTA]),
    ({"banco": "vies", "consultas_livres": ["   "]}, [E_OBRIGATORIO]),
])
def test_literatura_precisa_de_conjunto_ou_consultas_livres(valores, erros):
    assert _erros(LI, valores) == erros


# ---------------------------------------------------------------- combinações: lista completa, ordem dos campos

def test_erros_do_academico_com_consultas_livres_na_ordem_dos_campos():
    valores = {"retomar": "x", "paginas": 9, "consultas_livres": ["   ", "a", "A"], "termos": ["ZZ"], "banco": "vies"}
    assert _erros(AC, valores) == ["--termos: 'ZZ' não é termo do banco vies", E_OBRIGATORIO, E_REPETIDO.format(texto="A"),
                                   "--paginas precisa ser um inteiro de 1 a 3", "--retomar inválido: 'x'"]


def test_erros_da_literatura_com_consultas_livres_na_ordem_dos_campos():
    valores = {"retomar": 1, "limite": 0, "consultas_livres": [3], "conjunto": ["D"], "paginas": 1}
    assert _erros(LI, valores) == ["--paginas não vale para buscar-literatura", "--banco é obrigatório",
                                   "--conjunto: 'D' não é um conjunto; use um de: A, B, C", E_ITEM.format(valor="3"),
                                   f"--limite precisa ser um inteiro de 1 a {MAXI}", "--retomar inválido: 1"]


def test_banco_invalido_nao_impede_a_conferencia_das_consultas_livres():
    assert _erros(AC, {"banco": "demo", "consultas_livres": ["a", "a"]}) == [
        "--banco inválido: 'demo'; use um de: real, vies", E_REPETIDO.format(texto="a")]


# ---------------------------------------------------------------- paridade com o parser de main.py

def _opcoes_reais():
    return OpcoesBuscaGeral(bancos=tuple(S.BANCOS),
                            termos_por_banco={b: tuple(t.id for t in S.termos_do_banco(b)) for b in S.BANCOS},
                            conjuntos=tuple(C.CONJUNTOS_LITERATURA), max_paginas=C.MAX_PAGINAS_ACADEMICO,
                            idiomas=("lang_pt",))


@pytest.mark.parametrize("cmd, valores, livres", [
    (AC, {"banco": "vies", "consultas_livres": ["policiamento preditivo", "x y z"]}, ["policiamento preditivo", "x y z"]),
    (AC, {"banco": "vies", "termos": ["LA1"], "consultas_livres": [" a "], "paginas": 1}, ["a"]),
    (AC, {"banco": "vies", "consultas_livres": ['"policia preditiva"', "site:gov.br policia", "-policia preditiva"]},
     ['"policia preditiva"', "site:gov.br policia", "-policia preditiva"]),
    (LI, {"banco": "vies", "consultas_livres": ["policiamento preditivo"], "limite": 2}, ["policiamento preditivo"]),
    (LI, {"banco": "vies", "conjunto": ["B"], "consultas_livres": ["a", "b"]}, ["a", "b"]),
])
def test_o_parser_de_main_le_as_mesmas_consultas(cmd, valores, livres):
    a = main.construir_parser().parse_args(comando_equivalente(cmd, valores, _opcoes_reais()))
    assert a.cmd == cmd and a.consultas_livres == livres
    if cmd == LI:
        assert a.conjunto == valores.get("conjunto") and a.limite == valores.get("limite")
    else:
        assert a.termos == valores.get("termos") and a.paginas == valores.get("paginas")


@pytest.mark.parametrize("cmd", [AC, LI])
def test_consulta_que_comeca_com_menos_sem_espaco_e_recusada(cmd):
    """A linha de comando leria '-policia' como opção: o contrato recusa; com espaço ('-policia preditiva') vale."""
    base = {"banco": "vies", **({"conjunto": ["A"]} if cmd == LI else {})}
    comando_equivalente(cmd, {**base, "consultas_livres": ["-policia preditiva"]}, OP)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_equivalente(cmd, {**base, "consultas_livres": ["ok", " -policia "]}, OP)
    assert list(e.value.erros) == [E_MENOS.format(texto="-policia")]


@pytest.mark.parametrize("cmd", [AC, LI])
def test_consultas_livres_so_no_banco_vies(cmd):
    base = {**({"conjunto": ["A"]} if cmd == LI else {}), "consultas_livres": ["a"]}
    comando_equivalente(cmd, {"banco": "vies", **base}, OP)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_equivalente(cmd, {"banco": "real", **base}, OP)
    assert list(e.value.erros) == [E_BANCO]
