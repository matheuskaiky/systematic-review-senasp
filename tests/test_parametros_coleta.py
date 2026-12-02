"""Contrato único dos parâmetros da busca geral (`academico` e `buscar-literatura`): valida os valores escolhidos e
devolve o comando equivalente da CLI como lista de argumentos. Todo comando gerado, passado ao parser de `main.py`, dá
exatamente os mesmos valores."""
import copy
import pathlib

import pytest

import main
from config import consultas as C, settings as S
from dominio.parametros_coleta import (ErroParametrosColeta, M_LIMITE_ACADEMICO, OpcoesBuscaGeral,
                                       comando_equivalente)

OP = OpcoesBuscaGeral(bancos=("real", "vies"),
                      termos_por_banco={"real": ("T01", "T02", "T03"), "vies": ("LA1", "LA2", "LB1")},
                      conjuntos=("A", "B", "C"), max_paginas=3, idiomas=("lang_pt",))
MAXI = 9223372036854775807
RUN = "20261201_101500_a1b2c3"
AC, LI = "academico", "buscar-literatura"


def _erros(cmd, valores, opcoes=OP):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_equivalente(cmd, valores, opcoes)
    assert valores == antes                                                           # a entrada não é alterada
    assert isinstance(e.value, ValueError) and str(e.value) == "\n".join(e.value.erros)
    assert isinstance(e.value.erros, tuple)
    return list(e.value.erros)


# ---------------------------------------------------------------- comandos válidos: argumentos exatos

@pytest.mark.parametrize("cmd, valores, esperado", [
    (AC, {"banco": "vies"}, [AC, "--banco", "vies"]),
    (AC, {"banco": "real", "termos": None, "paginas": None, "idioma_resultados": None, "retomar": None},
     [AC, "--banco", "real"]),                                                         # None = não informado
    (AC, {"banco": "vies", "termos": ["LB1", "LA1"]}, [AC, "--banco", "vies", "--termos", "LB1", "LA1"]),   # ordem dada
    (AC, {"banco": "vies", "paginas": 1}, [AC, "--banco", "vies", "--paginas", "1"]),
    (AC, {"banco": "vies", "paginas": 3}, [AC, "--banco", "vies", "--paginas", "3"]),
    (AC, {"banco": "vies", "idioma_resultados": "lang_pt"}, [AC, "--banco", "vies", "--idioma-resultados", "lang_pt"]),
    (AC, {"retomar": RUN, "idioma_resultados": "lang_pt", "paginas": 2, "termos": ["LA2"], "banco": "vies"},
     [AC, "--banco", "vies", "--termos", "LA2", "--paginas", "2", "--idioma-resultados", "lang_pt", "--retomar", RUN]),
    (LI, {"banco": "vies", "conjunto": ["A"]}, [LI, "--banco", "vies", "--conjunto", "A"]),
    (LI, {"banco": "vies", "conjunto": ["C", "A"], "limite": 1}, [LI, "--banco", "vies", "--conjunto", "C", "A", "--limite", "1"]),
    (LI, {"banco": "real", "conjunto": ["B"], "limite": MAXI, "retomar": RUN},
     [LI, "--banco", "real", "--conjunto", "B", "--limite", str(MAXI), "--retomar", RUN]),
    (LI, {"limite": None, "retomar": None, "conjunto": ["A", "B", "C"], "banco": "vies"},
     [LI, "--banco", "vies", "--conjunto", "A", "B", "C"]),
])
def test_comando_valido(cmd, valores, esperado):
    antes = repr(valores)
    assert comando_equivalente(cmd, valores, OP) == esperado
    assert repr(valores) == antes                                                     # a entrada não é alterada


# ---------------------------------------------------------------- comando e forma dos valores

@pytest.mark.parametrize("cmd, msg", [
    ("tudo", "comando desconhecido: 'tudo'"), ("", "comando desconhecido: ''"), (None, "comando desconhecido: None"),
    ("Academico", "comando desconhecido: 'Academico'"), ("academico ", "comando desconhecido: 'academico '"),
    (["academico"], "comando desconhecido: ['academico']"),
])
def test_comando_desconhecido(cmd, msg):
    assert _erros(cmd, {"banco": "vies", "chave_estranha": 1}) == [msg]               # nada mais é verificado


@pytest.mark.parametrize("valores", [None, [], [("banco", "vies")], "banco=vies", 1])
def test_valores_que_nao_sao_dicionario(valores):
    assert _erros(AC, valores) == ["os parâmetros precisam ser um dicionário"]


def test_comando_desconhecido_vem_antes_dos_valores():
    assert _erros("tudo", None) == ["comando desconhecido: 'tudo'"]


# ---------------------------------------------------------------- valores que repr() não consegue mostrar

G = 10 ** 10000
ILEGIVEL = "<valor ilegível>"


def test_lista_aninhada_demais_tambem_e_ilegivel():
    """repr() de uma lista aninhada demais levanta RecursionError: o mesmo marcador."""
    fundo = []
    for _ in range(100_000):
        fundo = [fundo]
    with pytest.raises(ErroParametrosColeta) as e:
        comando_equivalente(AC, {"banco": "vies", "termos": [fundo]}, OP)
    assert e.value.erros == (f"--termos: id inválido: {ILEGIVEL}",)


@pytest.mark.parametrize("cmd, valores, erros", [
    pytest.param(G, {"banco": "vies"}, [f"comando desconhecido: {ILEGIVEL}"], id="cmd"),
    pytest.param(AC, {"banco": G}, [f"--banco inválido: {ILEGIVEL}; use um de: real, vies"], id="banco"),
    pytest.param(AC, {"banco": "vies", "termos": [G]}, [f"--termos: id inválido: {ILEGIVEL}"], id="termos"),
    pytest.param(AC, {"banco": "vies", "idioma_resultados": G},
                 [f"--idioma-resultados inválido: {ILEGIVEL}; use um de: lang_pt"], id="idioma"),
    pytest.param(AC, {"banco": "vies", "retomar": [G]}, [f"--retomar inválido: {ILEGIVEL}"], id="retomar"),
    pytest.param(LI, {"banco": "vies", "conjunto": [G]}, [f"--conjunto: {ILEGIVEL} não é um conjunto; use um de: A, B, C"],
                 id="conjunto"),
    pytest.param(AC, {"banco": "vies", G: 1}, [f"parâmetro desconhecido: {ILEGIVEL}"], id="chave"),
])
def test_valor_que_repr_nao_mostra(cmd, valores, erros):
    """repr() de um inteiro com mais de 4.300 dígitos levanta ValueError: a mensagem mostra um marcador fixo."""
    assert _erros(cmd, valores) == erros


# ---------------------------------------------------------------- chaves estranhas ou de outro comando

@pytest.mark.parametrize("cmd, valores, erros", [
    (AC, {"banco": "vies", "limite": 5}, [M_LIMITE_ACADEMICO]),
    (AC, {"banco": "vies", "limite": None}, [M_LIMITE_ACADEMICO]),                    # a chave basta
    (AC, {"banco": "vies", "conjunto": ["A"]}, ["--conjunto não vale para academico"]),
    (AC, {"banco": "vies", "conjunto": None}, ["--conjunto não vale para academico"]),      # a chave basta
    (LI, {"banco": "vies", "conjunto": ["A"], "termos": None}, ["--termos não vale para buscar-literatura"]),
    (AC, {"banco": "vies", "simulado": None}, ["parâmetro desconhecido: 'simulado'"]),
    (LI, {"banco": "vies", "conjunto": ["A"], "termos": ["LA1"]}, ["--termos não vale para buscar-literatura"]),
    (LI, {"banco": "vies", "conjunto": ["A"], "paginas": 1}, ["--paginas não vale para buscar-literatura"]),
    (LI, {"banco": "vies", "conjunto": ["A"], "idioma_resultados": "lang_pt"},
     ["--idioma-resultados não vale para buscar-literatura"]),
    (AC, {"banco": "vies", "simulado": True}, ["parâmetro desconhecido: 'simulado'"]),
    (AC, {"banco": "vies", "idioma-resultados": "lang_pt"}, ["parâmetro desconhecido: 'idioma-resultados'"]),
    (AC, {"banco": "vies", 1: "x"}, ["parâmetro desconhecido: 1"]),
    (AC, {"banco": "vies", None: "x"}, ["parâmetro desconhecido: None"]),
    (AC, {"zz": 1, "banco": "vies", "limite": 1, "aa": 2},                             # na ordem do dicionário
     ["parâmetro desconhecido: 'zz'", M_LIMITE_ACADEMICO, "parâmetro desconhecido: 'aa'"]),
])
def test_chaves_que_nao_valem(cmd, valores, erros):
    assert _erros(cmd, valores) == erros


def test_mensagem_do_limite_academico():
    assert M_LIMITE_ACADEMICO == "--limite não vale para a busca acadêmica: limite a busca com --termos e --paginas."


def test_main_usa_a_mesma_mensagem_do_limite_academico():
    """Uma só cópia do texto: o main.py usa a constante do contrato."""
    fonte = pathlib.Path(main.__file__).read_text(encoding="utf-8")
    assert "limite a busca com --termos" not in fonte and "M_LIMITE_ACADEMICO" in fonte


# ---------------------------------------------------------------- banco

@pytest.mark.parametrize("cmd, valores, erros", [
    (AC, {}, ["--banco é obrigatório"]),
    (AC, {"banco": None}, ["--banco é obrigatório"]),
    (LI, {"conjunto": ["A"]}, ["--banco é obrigatório"]),
    (AC, {"banco": ""}, ["--banco inválido: ''; use um de: real, vies"]),
    (AC, {"banco": "  "}, ["--banco inválido: '  '; use um de: real, vies"]),
    (AC, {"banco": "vies "}, ["--banco inválido: 'vies '; use um de: real, vies"]),
    (AC, {"banco": "VIES"}, ["--banco inválido: 'VIES'; use um de: real, vies"]),
    (AC, {"banco": "demo"}, ["--banco inválido: 'demo'; use um de: real, vies"]),
    (AC, {"banco": 1}, ["--banco inválido: 1; use um de: real, vies"]),
    (AC, {"banco": ["vies"]}, ["--banco inválido: ['vies']; use um de: real, vies"]),
    (AC, {"banco": {"vies": 1}}, ["--banco inválido: {'vies': 1}; use um de: real, vies"]),
])
def test_banco(cmd, valores, erros):
    assert _erros(cmd, valores) == erros


def test_banco_invalido_nao_confere_se_os_termos_sao_do_banco():
    """Sem banco válido não há lista de termos: só a forma dos termos é conferida (isolamento)."""
    assert _erros(AC, {"banco": "demo", "termos": ["LA1", 7]}) == [
        "--banco inválido: 'demo'; use um de: real, vies", "--termos: id inválido: 7"]
    assert _erros(AC, {"termos": ["XX"]}) == ["--banco é obrigatório"]
    assert _erros(AC, {"banco": None, "termos": ["XX", "LA1", "XX"]}) == ["--banco é obrigatório", "--termos: 'XX' repetido"]
    assert _erros(AC, {"banco": "demo", "termos": ["XX", "XX"]}) == [
        "--banco inválido: 'demo'; use um de: real, vies", "--termos: 'XX' repetido"]


def test_lista_de_bancos_vem_das_opcoes():
    op = OpcoesBuscaGeral(bancos=("vies",), termos_por_banco={"vies": ("LA1",)}, conjuntos=("A",), max_paginas=1,
                          idiomas=())
    assert _erros(AC, {"banco": "real"}, op) == ["--banco inválido: 'real'; use um de: vies"]
    assert _erros(AC, {"banco": "vies", "idioma_resultados": "lang_pt"}, op) == [
        "--idioma-resultados inválido: 'lang_pt'; use um de: (nenhum)"]
    assert _erros(LI, {"banco": "vies", "conjunto": ["B"]}, op) == ["--conjunto: 'B' não é um conjunto; use um de: A"]
    assert _erros(AC, {"banco": "vies", "paginas": 2}, op) == ["--paginas precisa ser um inteiro de 1 a 1"]


def test_listas_das_mensagens_na_ordem_das_opcoes():
    """As listas das mensagens seguem a ordem das opções (sem ordenar)."""
    op = OpcoesBuscaGeral(bancos=("vies", "real"), termos_por_banco={"vies": ("LA1",), "real": ("T01",)},
                          conjuntos=("C", "A"), max_paginas=3, idiomas=("lang_pt", "lang_es"))
    assert _erros(AC, {"banco": "x"}, op) == ["--banco inválido: 'x'; use um de: vies, real"]
    assert _erros(AC, {"banco": "vies", "idioma_resultados": "x"}, op) == [
        "--idioma-resultados inválido: 'x'; use um de: lang_pt, lang_es"]
    assert _erros(LI, {"banco": "vies", "conjunto": ["x"]}, op) == ["--conjunto: 'x' não é um conjunto; use um de: C, A"]


class _IgualATudo:
    def __eq__(self, outro):
        return True

    def __hash__(self):
        return hash("A")

    def __repr__(self):
        return "IgualATudo()"


def test_item_que_nao_e_texto_nunca_passa_por_igualdade():
    assert _erros(LI, {"banco": "vies", "conjunto": [_IgualATudo()]}) == [
        "--conjunto: IgualATudo() não é um conjunto; use um de: A, B, C"]
    assert _erros(AC, {"banco": _IgualATudo()}) == ["--banco inválido: IgualATudo(); use um de: real, vies"]
    assert _erros(AC, {"banco": "vies", "termos": [_IgualATudo()]}) == ["--termos: id inválido: IgualATudo()"]
    assert _erros(AC, {"banco": "vies", "idioma_resultados": _IgualATudo()}) == [
        "--idioma-resultados inválido: IgualATudo(); use um de: lang_pt"]


# ---------------------------------------------------------------- termos (academico)

@pytest.mark.parametrize("termos, erros", [
    ([], ["--termos vazio: escolha ao menos um termo"]),
    ("LA1", ["--termos precisa ser uma lista de ids"]),
    (("LA1",), ["--termos precisa ser uma lista de ids"]),
    ({"LA1"}, ["--termos precisa ser uma lista de ids"]),
    (1, ["--termos precisa ser uma lista de ids"]),
    (["T01"], ["--termos: 'T01' não é termo do banco vies"]),                         # termo do outro banco
    (["LA1 "], ["--termos: 'LA1 ' não é termo do banco vies"]),                       # sem strip: id exato
    (["la1"], ["--termos: 'la1' não é termo do banco vies"]),
    ([""], ["--termos: '' não é termo do banco vies"]),
    (["  "], ["--termos: '  ' não é termo do banco vies"]),
    ([None], ["--termos: id inválido: None"]),
    ([1], ["--termos: id inválido: 1"]),
    ([True], ["--termos: id inválido: True"]),
    ([["LA1"]], ["--termos: id inválido: ['LA1']"]),                                   # item que não é hashable
    ([{"a": 1}], ["--termos: id inválido: {'a': 1}"]),
    (["LA1", "LA1"], ["--termos: 'LA1' repetido"]),
    (["LA2", "LA1", "LA2", "LA1", "LA2"], ["--termos: 'LA2' repetido", "--termos: 'LA1' repetido"]),
    # erros de item na ordem da lista; repetidos por último, na ordem da primeira aparição
    (["LA1", "XX", 3, "XX", "LA1"],
     ["--termos: 'XX' não é termo do banco vies", "--termos: id inválido: 3", "--termos: 'XX' não é termo do banco vies",
      "--termos: 'LA1' repetido", "--termos: 'XX' repetido"]),
    ([["a"], ["a"]], ["--termos: id inválido: ['a']", "--termos: id inválido: ['a']"]),   # não entram nos repetidos
])
def test_termos(termos, erros):
    assert _erros(AC, {"banco": "vies", "termos": termos}) == erros


def test_termos_do_banco_real():
    assert comando_equivalente(AC, {"banco": "real", "termos": ["T03", "T01"]}, OP) == [
        AC, "--banco", "real", "--termos", "T03", "T01"]
    assert _erros(AC, {"banco": "real", "termos": ["LA1"]}) == ["--termos: 'LA1' não é termo do banco real"]


# ---------------------------------------------------------------- páginas, idioma, limite, retomar

@pytest.mark.parametrize("paginas", [0, 4, -1, MAXI + 1, pytest.param(10 ** 10000, id="10**10000"), True, False, 1.0, "1", " 1", "", [1], None])
def test_paginas_invalidas(paginas):
    if paginas is None:
        assert comando_equivalente(AC, {"banco": "vies", "paginas": None}, OP) == [AC, "--banco", "vies"]
    else:
        assert _erros(AC, {"banco": "vies", "paginas": paginas}) == ["--paginas precisa ser um inteiro de 1 a 3"]


@pytest.mark.parametrize("idioma", ["", " ", "lang_pt ", "LANG_PT", "lang_en", 1, ["lang_pt"], False])
def test_idioma_invalido(idioma):
    assert _erros(AC, {"banco": "vies", "idioma_resultados": idioma}) == [
        f"--idioma-resultados inválido: {idioma!r}; use um de: lang_pt"]


@pytest.mark.parametrize("limite", [0, -1, MAXI + 1, pytest.param(10 ** 10000, id="10**10000"), True, False, 1.0, "1", "", [1], {"a": 1}])
def test_limite_invalido(limite):
    assert _erros(LI, {"banco": "vies", "conjunto": ["A"], "limite": limite}) == [
        f"--limite precisa ser um inteiro de 1 a {MAXI}"]


@pytest.mark.parametrize("retomar", ["", " ", RUN + " ", " " + RUN, RUN.upper(), "20261201_101500_a1b2c", "20261201_101500_a1b2c3d",
                                     "2026120_101500_a1b2c3", "20261201-101500-a1b2c3", "20261201_101500_g1b2c3",
                                     RUN + "\n", "../x", 20261201, ["x"], True,
                                     "\uff12\uff10\uff12\uff16\uff11\uff12\uff10\uff11_101500_a1b2c3",   # dígitos de largura total
                                     "\u0662\u0660\u0662\u0666\u0661\u0662\u0660\u0661_101500_a1b2c3"])  # dígitos arábicos
def test_retomar_invalido(retomar):
    assert _erros(AC, {"banco": "vies", "retomar": retomar}) == [f"--retomar inválido: {retomar!r}"]
    assert _erros(LI, {"banco": "vies", "conjunto": ["A"], "retomar": retomar}) == [f"--retomar inválido: {retomar!r}"]


# ---------------------------------------------------------------- conjunto (buscar-literatura)

@pytest.mark.parametrize("valores, erros", [
    ({"banco": "vies"}, ["--conjunto é obrigatório"]),
    ({"banco": "vies", "conjunto": None}, ["--conjunto é obrigatório"]),
    ({"banco": "vies", "conjunto": []}, ["--conjunto vazio: escolha ao menos um conjunto"]),
    ({"banco": "vies", "conjunto": "A"}, ["--conjunto precisa ser uma lista"]),
    ({"banco": "vies", "conjunto": ("A",)}, ["--conjunto precisa ser uma lista"]),
    ({"banco": "vies", "conjunto": {"A": 1}}, ["--conjunto precisa ser uma lista"]),
    ({"banco": "vies", "conjunto": ["D"]}, ["--conjunto: 'D' não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": ["a"]}, ["--conjunto: 'a' não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": ["A "]}, ["--conjunto: 'A ' não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": [""]}, ["--conjunto: '' não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": [None]}, ["--conjunto: None não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": [1]}, ["--conjunto: 1 não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": [["A"]]}, ["--conjunto: ['A'] não é um conjunto; use um de: A, B, C"]),
    ({"banco": "vies", "conjunto": ["A", "A"]}, ["--conjunto: 'A' repetido"]),
    ({"banco": "vies", "conjunto": ["B", "X", "A", "B", "X", "A"]},
     ["--conjunto: 'X' não é um conjunto; use um de: A, B, C", "--conjunto: 'X' não é um conjunto; use um de: A, B, C",
      "--conjunto: 'B' repetido", "--conjunto: 'X' repetido", "--conjunto: 'A' repetido"]),
])
def test_conjunto(valores, erros):
    assert _erros(LI, valores) == erros


# ---------------------------------------------------------------- combinações: lista completa, ordem fixa

def test_todos_os_erros_do_academico_na_ordem_dos_campos():
    valores = {"retomar": "x", "idioma_resultados": "en", "paginas": 9, "termos": ["ZZ"], "banco": "vies",
               "limite": 1, "outro": 0}
    assert _erros(AC, valores) == [M_LIMITE_ACADEMICO, "parâmetro desconhecido: 'outro'",
                                   "--termos: 'ZZ' não é termo do banco vies", "--paginas precisa ser um inteiro de 1 a 3",
                                   "--idioma-resultados inválido: 'en'; use um de: lang_pt", "--retomar inválido: 'x'"]


def test_todos_os_erros_da_literatura_na_ordem_dos_campos():
    valores = {"retomar": 1, "limite": 0, "conjunto": [], "paginas": 1}
    assert _erros(LI, valores) == ["--paginas não vale para buscar-literatura", "--banco é obrigatório",
                                   "--conjunto vazio: escolha ao menos um conjunto",
                                   f"--limite precisa ser um inteiro de 1 a {MAXI}", "--retomar inválido: 1"]


# ---------------------------------------------------------------- paridade com o parser de main.py

def _opcoes_reais():
    return OpcoesBuscaGeral(bancos=tuple(S.BANCOS),
                            termos_por_banco={b: tuple(t.id for t in S.termos_do_banco(b)) for b in S.BANCOS},
                            conjuntos=tuple(C.CONJUNTOS_LITERATURA), max_paginas=C.MAX_PAGINAS_ACADEMICO,
                            idiomas=("lang_pt",))


@pytest.mark.parametrize("cmd, valores", [
    (AC, {"banco": "vies"}),
    (AC, {"banco": "real", "termos": ["T25", "T01"], "paginas": 1}),
    (AC, {"banco": "vies", "termos": ["LC5", "LA1"], "paginas": C.MAX_PAGINAS_ACADEMICO, "idioma_resultados": "lang_pt",
          "retomar": RUN}),
    (LI, {"banco": "vies", "conjunto": ["B", "A"]}),
    (LI, {"banco": "vies", "conjunto": ["C"], "limite": 7, "retomar": RUN}),
    (LI, {"banco": "real", "conjunto": ["A", "B", "C"], "limite": MAXI}),
])
def test_o_parser_de_main_le_os_mesmos_valores(cmd, valores):
    argumentos = comando_equivalente(cmd, valores, _opcoes_reais())
    a = main.construir_parser().parse_args(argumentos)
    campos = ("termos", "paginas", "idioma_resultados", "retomar") if cmd == AC else ("conjunto", "limite", "retomar")
    assert a.cmd == cmd and a.banco == valores["banco"] and a.simulado is False
    for campo in campos:
        assert getattr(a, campo) == valores.get(campo), campo
    if cmd == AC:
        assert a.limite is None


def test_construir_parser_e_o_parser_do_main(monkeypatch):
    """main() usa construir_parser(): um parser substituído é o que lê a linha de comando."""
    class Parou(Exception):
        pass

    class Falso:
        def parse_args(self, *a, **k):
            raise Parou

    monkeypatch.setattr(main, "construir_parser", lambda: Falso())
    with pytest.raises(Parou):
        main.main()
