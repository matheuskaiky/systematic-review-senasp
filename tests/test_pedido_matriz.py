"""Pedido pago da matriz (`matriz-buscar-documentos` e `matriz-preencher`) no banco `vies`: o construtor puro
`dominio.parametros_coleta.comando_matriz` valida os valores e devolve a lista canônica de argumentos; o pedido só é
aceito quando a sua lista é igual a essa forma canônica, com `--max-custo` obrigatório quando há chamada paga; a estimativa não abre o banco nem
a rede; `executar-pedido` despacha as duas funções da CLI, e cada uma liga a sua execução ao pedido."""
import argparse
import copy

import pytest

import main
from adaptadores import simulados
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao.estimativa_coleta import Estimativa
from composicao import Fabrica, banco_escolhido
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from dominio.parametros_coleta import ErroParametrosColeta
from test_executar_pedido import _novo_pedido, _repo_vies, _rodar_cli, _ver, cli  # noqa: F401

T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_MAX_CUSTO = f"--max-custo precisa ser um número maior que 0 e no máximo {EP.MAX_VALOR_USD}"
MAXI = 9223372036854775807
T_LIMITE = f"--limite precisa ser um inteiro de 1 a {MAXI}"
T_IDS = f"--ids precisa ser uma lista de inteiros de 1 a {MAXI}"
T_BANCO_OBRIGATORIO = "--banco é obrigatório"
T_LIMITE_OU_IDS = "informe --limite ou --ids"
T_JUNTOS = "--limite e --ids não valem juntos"
T_MAX_OBRIGATORIO = "--max-custo é obrigatório"
G = 10 ** 10000
ILEGIVEL = "<valor ilegível>"
PRE, BUS = "matriz-preencher", "matriz-buscar-documentos"
PRECOS = {"entrada": 1.0, "saida": 2.0}


def _id(v):
    """Identificador legível de um caso (inteiros gigantes não têm repr)."""
    if v is G:
        return "10**10000"
    try:
        return repr(v)[:60]
    except ValueError:
        return "ilegivel"


def _mostrar(v):
    return ILEGIVEL if v is G else repr(v)


def _b(**k):
    """Valores mínimos válidos dos dois comandos, mais `k`."""
    return {"banco": "vies", "limite": 1, "max_custo": 0.5, **k}


def _erros(cmd, valores):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        PC.comando_matriz(cmd, valores)
    assert valores == antes and str(e.value) == "\n".join(e.value.erros)
    assert isinstance(e.value.erros, tuple)
    return list(e.value.erros)


@pytest.fixture
def sem_fabrica(monkeypatch):
    """A estimativa não abre a fábrica (nenhuma chave, nenhuma rede) nem o banco."""
    def proibido(*a, **k):
        raise AssertionError("a estimativa não pode abrir a fábrica nem o banco")
    monkeypatch.setattr(main, "Fabrica", proibido)
    monkeypatch.setattr(RepositorioSQLite, "__init__", proibido)


# ================================================================ 1. lista dos comandos executáveis

def test_os_dois_comandos_da_matriz_entram_no_fim_da_lista():
    assert EP.COMANDOS_EXECUTAVEIS_POR_PEDIDO == ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                                  "baixar", "classificar", "pipeline-uf",
                                                  "matriz-buscar-documentos", "matriz-preencher", "indexar-embeddings")


# ================================================================ 2. comando_matriz: saídas válidas

VALIDOS = [
    # o exemplo literal da regra
    (PRE, {"banco": "vies", "ids": [3, 1], "max_custo": 0.5, "refazer": True},
     [PRE, "--banco", "vies", "--ids", "3,1", "--max-custo", "0.5", "--refazer"]),
    (PRE, _b(), [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"]),
    (BUS, _b(), [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"]),
    (PRE, _b(limite=MAXI), [PRE, "--banco", "vies", "--limite", str(MAXI), "--max-custo", "0.5"]),
    (BUS, {"banco": "vies", "ids": [5], "max_custo": 0.5}, [BUS, "--banco", "vies", "--ids", "5", "--max-custo", "0.5"]),
    (BUS, {"banco": "vies", "ids": [9, 2, 7], "max_custo": 0.5},                       # a ordem dada fica
     [BUS, "--banco", "vies", "--ids", "9,2,7", "--max-custo", "0.5"]),
    (PRE, {"banco": "vies", "ids": [MAXI, 1], "max_custo": 0.5},
     [PRE, "--banco", "vies", "--ids", f"{MAXI},1", "--max-custo", "0.5"]),
    (PRE, _b(max_custo=2), [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "2.0"]),          # inteiro vira 2.0
    (BUS, _b(max_custo=1e-05), [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "1e-05"]),
    (BUS, _b(max_custo=EP.MAX_VALOR_USD), [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "1000000000.0"]),
    (PRE, _b(max_custo=5e-324), [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "5e-324"]),
    # None conta como ausente; False não gera bandeira
    (PRE, _b(ids=None, refazer=False, sem_contexto=None), [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"]),
    (PRE, {"banco": "vies", "limite": None, "ids": [4], "max_custo": 0.5},
     [PRE, "--banco", "vies", "--ids", "4", "--max-custo", "0.5"]),
    (BUS, _b(leitura_api=False, repetir_falhas=None), [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"]),
    # bandeiras na ordem dos campos, não na ordem da entrada
    (PRE, _b(sem_contexto=True, refazer=True),
     [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--refazer", "--sem-contexto"]),
    (PRE, _b(sem_contexto=True), [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--sem-contexto"]),
    (BUS, _b(repetir_falhas=True, leitura_api=True),
     [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--leitura-api", "--repetir-falhas"]),
    (BUS, _b(repetir_falhas=True), [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--repetir-falhas"]),
    # a ordem das chaves da entrada não muda a saída
    (BUS, {"leitura_api": True, "max_custo": 1.5, "ids": [2], "banco": "vies"},
     [BUS, "--banco", "vies", "--ids", "2", "--max-custo", "1.5", "--leitura-api"]),
]


@pytest.mark.parametrize("cmd, valores, esperado", VALIDOS, ids=lambda v: _id(v))
def test_comando_matriz_valido(cmd, valores, esperado):
    antes = copy.deepcopy(valores)
    saida = PC.comando_matriz(cmd, valores)
    assert saida == esperado and type(saida) is list and all(type(x) is str for x in saida)
    assert valores == antes


@pytest.mark.parametrize("cmd, valores, esperado", VALIDOS, ids=lambda v: _id(v))
def test_comando_gerado_da_os_mesmos_valores_no_parser(cmd, valores, esperado):
    ns = main.construir_parser().parse_args(PC.comando_matriz(cmd, valores))
    assert ns.cmd == cmd and ns.banco == "vies" and ns.simulado is False
    assert ns.limite == valores.get("limite") and ns.ids == valores.get("ids")
    assert ns.max_custo == float(valores["max_custo"])
    campos = ("refazer", "sem_contexto") if cmd == PRE else ("leitura_api", "repetir_falhas")
    for k in campos:
        assert getattr(ns, k) is (valores.get(k) is True)


# ================================================================ 3. comando_matriz: comando e forma

@pytest.mark.parametrize("cmd", [None, "", "Matriz-preencher", "matriz_preencher", " matriz-preencher",
                                 "matriz-metadados", "baixar", "triar-escopo", [PRE], (BUS,), 1,
                                 pytest.param(G, id="G")], ids=_id)
@pytest.mark.parametrize("valores", [_b(), None, {"x": 1}], ids=["validos", "None", "chave-desconhecida"])
def test_comando_desconhecido_da_so_esse_erro(cmd, valores):
    assert _erros(cmd, valores) == [f"comando desconhecido: {_mostrar(cmd)}"]


@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("valores", [None, [], "x", 1, [("banco", "vies")], (), True], ids=repr)
def test_valores_que_nao_sao_dicionario(cmd, valores):
    assert _erros(cmd, valores) == ["os parâmetros precisam ser um dicionário"]


@pytest.mark.parametrize("cmd, chave, valor, erro", [
    (BUS, "refazer", True, f"--refazer não vale para {BUS}"),
    (BUS, "sem_contexto", True, f"--sem-contexto não vale para {BUS}"),
    (PRE, "leitura_api", True, f"--leitura-api não vale para {PRE}"),
    (PRE, "repetir_falhas", True, f"--repetir-falhas não vale para {PRE}"),
    # o valor do campo do outro comando nem é conferido
    (BUS, "refazer", "x", f"--refazer não vale para {BUS}"),
    (PRE, "leitura_api", None, f"--leitura-api não vale para {PRE}"),
    (PRE, "repetir_falhas", G, f"--repetir-falhas não vale para {PRE}"),
], ids=_id)
def test_campo_do_outro_comando_nao_vale(cmd, chave, valor, erro):
    assert _erros(cmd, _b(**{chave: valor})) == [erro]


@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("chave", ["pausa", "simulado", "retomar", "x", "Banco", "max-custo",
                                   "ufs", "de", "pedido", 1, None, ("banco",), pytest.param(G, id="G")], ids=_id)
def test_chave_desconhecida(cmd, chave):
    assert _erros(cmd, {**_b(), chave: True}) == [f"parâmetro desconhecido: {_mostrar(chave)}"]


def test_erros_das_chaves_na_ordem_da_entrada():
    v = {"x": 1, "leitura_api": True, "core": True, **_b(), "repetir_falhas": False}
    assert _erros(PRE, v) == ["parâmetro desconhecido: 'x'", f"--leitura-api não vale para {PRE}",
                              f"--core não vale para {PRE}", f"--repetir-falhas não vale para {PRE}"]


# ================================================================ 4. comando_matriz: banco

@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("banco, erro", [
    ("ausente", T_BANCO_OBRIGATORIO),
    (None, T_BANCO_OBRIGATORIO),
    ("real", "--banco inválido: 'real'; use um de: vies"),
    ("VIES", "--banco inválido: 'VIES'; use um de: vies"),
    (" vies", "--banco inválido: ' vies'; use um de: vies"),
    ("", "--banco inválido: ''; use um de: vies"),
    (1, "--banco inválido: 1; use um de: vies"),
    (True, "--banco inválido: True; use um de: vies"),
    (["vies"], "--banco inválido: ['vies']; use um de: vies"),
    (G, f"--banco inválido: {ILEGIVEL}; use um de: vies"),
], ids=_id)
def test_banco(cmd, banco, erro):
    v = _b()
    if banco == "ausente":
        del v["banco"]
    else:
        v["banco"] = banco
    assert _erros(cmd, v) == [erro]


# ================================================================ 5. comando_matriz: limite e ids

@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("extra", [{}, {"limite": None}, {"ids": None}, {"limite": None, "ids": None}], ids=repr)
def test_nem_limite_nem_ids(cmd, extra):
    assert _erros(cmd, {"banco": "vies", "max_custo": 0.5, **extra}) == [T_LIMITE_OU_IDS]


@pytest.mark.parametrize("par", [{"ids": [1]}, {"limite": 0, "ids": [1]}, {"ids": [0, 0]}, {"limite": True, "ids": "x"}],
                         ids=repr)
@pytest.mark.parametrize("cmd", [PRE, BUS])
def test_limite_e_ids_juntos(cmd, par):
    # juntos: só esse erro; os valores de --limite e --ids nem são conferidos
    assert _erros(cmd, _b(**par)) == [T_JUNTOS]


@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("limite", [0, -1, True, False, "1", 1.5, 1.0, MAXI + 1, G, [1]], ids=_id)
def test_limite_invalido(cmd, limite):
    assert _erros(cmd, _b(limite=limite)) == [T_LIMITE]


@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("ids", [[], "1,2", "1", 1, True, False, (1, 2), {1: 1}, [0], [-1], [True], [False], ["1"],
                                 [1.0], [None], [[1]], [1, G], [MAXI + 1], [1, 1, 0]], ids=_id)
def test_ids_invalidos(cmd, ids):
    # uma lista com item inválido dá só esse texto, mesmo com ids repetidos
    assert _erros(cmd, {"banco": "vies", "ids": ids, "max_custo": 0.5}) == [T_IDS]


@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("ids, erros", [
    ([1, 1], ["--ids: 1 repetido"]),
    ([1, 2, 1, 2, 1], ["--ids: 1 repetido", "--ids: 2 repetido"]),               # uma vez cada valor
    ([2, 1, 1, 2], ["--ids: 2 repetido", "--ids: 1 repetido"]),                  # ordem da primeira aparição
    ([3, 4, 5, 5, 4, 3], ["--ids: 3 repetido", "--ids: 4 repetido", "--ids: 5 repetido"]),
    ([MAXI, MAXI], [f"--ids: {MAXI} repetido"]),
], ids=repr)
def test_ids_repetidos(cmd, ids, erros):
    assert _erros(cmd, {"banco": "vies", "ids": ids, "max_custo": 0.5}) == erros


# ================================================================ 6. comando_matriz: max_custo e bandeiras

@pytest.mark.parametrize("cmd, extra", [(PRE, {}), (BUS, {"leitura_api": True})], ids=["preencher", "busca-com-leitura"])
@pytest.mark.parametrize("modo", ["ausente", "None"])
def test_max_custo_obrigatorio(cmd, extra, modo):
    v = {"banco": "vies", "limite": 1, **extra} if modo == "ausente" else _b(max_custo=None, **extra)
    assert _erros(cmd, v) == [T_MAX_OBRIGATORIO]


@pytest.mark.parametrize("cmd", [PRE, BUS])
@pytest.mark.parametrize("max_custo", [0, 0.0, -1, -0.01, True, False, float("nan"), float("inf"), float("-inf"), "1",
                                       "0.5", EP.MAX_VALOR_USD + 1, EP.MAX_VALOR_USD + 0.5, G, [1], {"v": 1}],
                         ids=_id)
def test_max_custo_invalido_tem_o_texto_da_triagem(cmd, max_custo):
    assert _erros(cmd, _b(max_custo=max_custo)) == [T_MAX_CUSTO]


def test_max_custo_segue_o_ajudante_unico(monkeypatch):
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: False)
    assert _erros(PRE, _b()) == [T_MAX_CUSTO]
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: True)
    assert PC.comando_matriz(BUS, _b(max_custo=0))[-2:] == ["--max-custo", "0.0"]


@pytest.mark.parametrize("cmd, chave", [(PRE, "refazer"), (PRE, "sem_contexto"), (BUS, "leitura_api"),
                                        (BUS, "repetir_falhas")])
@pytest.mark.parametrize("valor", [1, 0, "sim", "True", [True], 1.0, pytest.param(G, id="G")], ids=_id)
def test_bandeira_que_nao_e_booleana(cmd, chave, valor):
    assert _erros(cmd, _b(**{chave: valor})) == [
        f"--{chave.replace('_', '-')} precisa ser verdadeiro ou falso: {_mostrar(valor)}"]


# ================================================================ 7. comando_matriz: ordem dos erros

def test_ordem_dos_erros_no_preencher():
    v = {"sem_contexto": 2, "refazer": "s", "leitura_api": 1, "x": 1, "max_custo": 0, "ids": [0], "banco": "real"}
    assert _erros(PRE, v) == [f"--leitura-api não vale para {PRE}",
                              "parâmetro desconhecido: 'x'",
                              "--banco inválido: 'real'; use um de: vies",
                              T_IDS,
                              T_MAX_CUSTO,
                              "--refazer precisa ser verdadeiro ou falso: 's'",
                              "--sem-contexto precisa ser verdadeiro ou falso: 2"]


def test_ordem_dos_erros_na_busca_de_documentos():
    v = {"repetir_falhas": "n", "leitura_api": 0, "refazer": True, "pausa": 1.0, "limite": 0}
    assert _erros(BUS, v) == [f"--refazer não vale para {BUS}",
                              "parâmetro desconhecido: 'pausa'",
                              T_BANCO_OBRIGATORIO,
                              T_LIMITE,
                              "--leitura-api precisa ser verdadeiro ou falso: 0",
                              "--repetir-falhas precisa ser verdadeiro ou falso: 'n'"]


@pytest.mark.parametrize("cmd, erros", [(PRE, [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS, T_MAX_OBRIGATORIO]),
                                        (BUS, [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS])])
def test_dicionario_vazio_da_os_obrigatorios(cmd, erros):
    assert _erros(cmd, {}) == erros


def test_ids_repetidos_entre_os_outros_erros():
    v = {"banco": None, "ids": [7, 7], "max_custo": None, "refazer": 1}
    assert _erros(PRE, v) == [T_BANCO_OBRIGATORIO, "--ids: 7 repetido", T_MAX_OBRIGATORIO,
                              "--refazer precisa ser verdadeiro ou falso: 1"]


# ================================================================ 8. pedido: aceitos na forma canônica

ACEITOS = [
    (PRE, {"limite": 1, "max_custo": 0.5}, [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"]),
    (PRE, {"ids": [3, 1], "max_custo": 0.5, "refazer": True},
     [PRE, "--banco", "vies", "--ids", "3,1", "--max-custo", "0.5", "--refazer"]),
    (PRE, {"limite": MAXI, "max_custo": 2.0, "refazer": True, "sem_contexto": True},
     [PRE, "--banco", "vies", "--limite", str(MAXI), "--max-custo", "2.0", "--refazer", "--sem-contexto"]),
    (PRE, {"ids": [MAXI], "max_custo": 1e-05, "sem_contexto": True},
     [PRE, "--banco", "vies", "--ids", str(MAXI), "--max-custo", "1e-05", "--sem-contexto"]),
    (BUS, {"limite": 2, "max_custo": 1.0}, [BUS, "--banco", "vies", "--limite", "2", "--max-custo", "1.0"]),
    (BUS, {"ids": [5, 2, 9], "max_custo": 1000000000.0, "leitura_api": True, "repetir_falhas": True},
     [BUS, "--banco", "vies", "--ids", "5,2,9", "--max-custo", "1000000000.0", "--leitura-api", "--repetir-falhas"]),
    (BUS, {"limite": 3, "max_custo": 0.25, "repetir_falhas": True},
     [BUS, "--banco", "vies", "--limite", "3", "--max-custo", "0.25", "--repetir-falhas"]),
]


@pytest.mark.parametrize("cmd, valores, literal", ACEITOS, ids=lambda v: _id(v))
def test_pedido_aceita_a_forma_canonica(cmd, valores, literal):
    assert PC.comando_matriz(cmd, {"banco": "vies", **valores}) == literal
    copia = list(literal)
    ns = main.validar_argumentos_do_pedido(copia)
    assert copia == literal
    assert isinstance(ns, argparse.Namespace) and ns.cmd == cmd and ns.banco == "vies" and ns.simulado is False
    assert ns.limite == valores.get("limite") and ns.ids == valores.get("ids")
    assert ns.max_custo == float(valores["max_custo"])
    if cmd == PRE:
        assert ns.refazer is bool(valores.get("refazer")) and ns.sem_contexto is bool(valores.get("sem_contexto"))
    else:
        assert ns.leitura_api is bool(valores.get("leitura_api"))
        assert ns.repetir_falhas is bool(valores.get("repetir_falhas"))
        assert ns.core is False and ns.doi_aberto is False


# ================================================================ 9. pedido: recusados

def _pre(*resto):
    return [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", *resto]


def _bus(*resto):
    return [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", *resto]


@pytest.mark.parametrize("argumentos", [
    # bandeiras que o pedido não carrega
    _pre("--simulado"),
    _bus("--simulado"),
    _bus("--pausa", "1.0"),                                                  # o padrão escrito: fora da forma canônica
    _bus("--pausa", "0"),
    _pre("--pausa", "1.0"),                                                  # o preencher nem tem --pausa
    _pre("--core"),
    _pre("--leitura-api"),                                                   # bandeira do outro comando
    _bus("--refazer"),
    _bus("--sem-contexto"),
    _pre("--retomar", "20261201_101500_a1b2c3"),                             # nenhum dos dois tem --retomar
    _bus("--retomar", "20261201_101500_a1b2c3"),
    _pre("--estimar"),
    _bus("--estimar"),
    _pre("--pedido", "1"),
    _pre("-h"),
    _pre("--ref"),                                                           # abreviação de --refazer
    _bus("--leit"),                                                          # abreviação de --leitura-api
    [PRE, "--banco", "vies", "--limite", "1", "--max", "0.5"],               # abreviação de --max-custo
    # --max-custo obrigatório (na busca de documentos, só com a leitura paga), na grafia canônica
    [PRE, "--banco", "vies", "--limite", "1"],
    [BUS, "--banco", "vies", "--limite", "1", "--leitura-api"],
    [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "1"],           # canônico: 1.0
    [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.50"],
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "1e0"],
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0"],
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "nan"],
    [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "inf"],
    [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "1000000001.0"],  # acima do máximo
    # grafias de --limite e --ids diferentes da canônica
    [PRE, "--banco", "vies", "--limite", "01", "--max-custo", "0.5"],
    [BUS, "--banco", "vies", "--limite", "+1", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--ids", "1, 2", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--ids", "01", "--max-custo", "0.5"],
    [BUS, "--banco", "vies", "--ids", "1,2,1", "--max-custo", "0.5"],        # o parser tira o repetido
    [BUS, "--banco", "vies", "--ids", " 1", "--max-custo", "0.5"],
    [BUS, "--banco", "vies", "--ids", "1,", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--ids", "0", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--limite", "0", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--limite", str(MAXI + 1), "--max-custo", "0.5"],
    # ordem diferente da canônica
    [PRE, "--limite", "1", "--banco", "vies", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--max-custo", "0.5", "--limite", "1"],
    _pre("--sem-contexto", "--refazer"),
    _bus("--repetir-falhas", "--leitura-api"),
    [BUS, "--banco", "vies", "--leitura-api", "--limite", "1", "--max-custo", "0.5"],
    _pre("--refazer", "--refazer"),                                          # bandeira repetida
    # --limite e --ids: um dos dois, nunca os dois
    [PRE, "--banco", "vies", "--max-custo", "0.5"],
    [BUS, "--banco", "vies", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--limite", "1", "--ids", "1", "--max-custo", "0.5"],
    [BUS, "--banco", "vies", "--limite", "1", "--ids", "1", "--max-custo", "0.5"],
    # outro banco: sem --banco é o banco real
    [PRE, "--banco", "real", "--limite", "1", "--max-custo", "0.5"],
    [BUS, "--banco", "real", "--limite", "1", "--max-custo", "0.5"],
    [PRE, "--limite", "1", "--max-custo", "0.5"],
    [BUS, "--limite", "1", "--max-custo", "0.5"],
    [PRE, "--banco", "vies", "--banco", "vies", "--limite", "1", "--max-custo", "0.5"],
], ids=lambda v: " ".join(v)[:90])
def test_pedido_recusa_o_que_nao_e_a_forma_canonica(argumentos, capsys):
    copia = list(argumentos)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(copia)
    assert str(e.value) == T_ARGS and copia == argumentos


def test_pedido_valido_passa_primeiro_pela_regra_unica(monkeypatch):
    """A recusa do `comando_matriz` vira o texto dos argumentos recusados, e ele recebe os valores lidos do pedido, sem
    os ausentes e sem as bandeiras falsas."""
    vistos = []

    def recusa(cmd, valores):
        vistos.append((cmd, valores))
        raise ErroParametrosColeta(("recusado",))
    monkeypatch.setattr(PC, "comando_matriz", recusa)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido([PRE, "--banco", "vies", "--ids", "3,1", "--max-custo", "0.5", "--refazer"])
    assert str(e.value) == T_ARGS
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_bus("--leitura-api"))
    assert str(e.value) == T_ARGS
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido([PRE, "--banco", "vies", "--max-custo", "0.5"])
    assert str(e.value) == T_ARGS
    assert vistos == [(PRE, {"banco": "vies", "ids": [3, 1], "max_custo": 0.5, "refazer": True}),
                      (BUS, {"banco": "vies", "limite": 1, "max_custo": 0.5, "leitura_api": True}),
                      (PRE, {"banco": "vies", "max_custo": 0.5})]


def test_pedido_aceito_e_o_que_a_regra_unica_devolve(monkeypatch):
    """A lista do pedido é comparada com o que o `comando_matriz` devolve (e não com uma forma montada à parte)."""
    fora_do_padrao = [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "1"]
    monkeypatch.setattr(PC, "comando_matriz", lambda cmd, valores: list(fora_do_padrao))
    ns = main.validar_argumentos_do_pedido(list(fora_do_padrao))
    assert ns.cmd == PRE and ns.max_custo == 1.0
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_pre())
    assert str(e.value) == T_ARGS


# ================================================================ 10. estimativa (sem banco, sem rede, sem fábrica)

@pytest.mark.parametrize("argumentos, custo", [
    (_pre(), 0.5),
    ([PRE, "--banco", "vies", "--ids", "3,1", "--max-custo", "2.0", "--refazer"], 2.0),
    (_bus("--leitura-api"), 0.5),
    ([BUS, "--banco", "vies", "--ids", "4", "--max-custo", "1e-05", "--leitura-api", "--repetir-falhas"], 1e-05),
], ids=lambda v: _id(v))
def test_estimativa_com_chamada_paga_e_o_teto(sem_fabrica, monkeypatch, argumentos, custo):
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    est = main.estimativa_do_pedido(list(argumentos))
    assert est == Estimativa(None, 0, custo) and type(est.custo_maximo_usd) is float
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    assert main.estimativa_do_pedido(list(argumentos)) == Estimativa(None, 0, None)


@pytest.mark.parametrize("precos", [None, PRECOS], ids=["sem-precos", "com-precos"])
@pytest.mark.parametrize("argumentos", [
    _bus(),
    [BUS, "--banco", "vies", "--ids", "7,3", "--max-custo", "9.0", "--repetir-falhas"],
], ids=lambda v: _id(v))
def test_estimativa_da_busca_sem_leitura_paga_e_zero(sem_fabrica, monkeypatch, argumentos, precos):
    monkeypatch.setattr(main, "_precos_triagem", lambda: None if precos is None else dict(precos))
    est = main.estimativa_do_pedido(list(argumentos))
    assert est == Estimativa(None, 0, 0.0) and type(est.custo_maximo_usd) is float


@pytest.mark.parametrize("argumentos", [
    [PRE, "--banco", "vies", "--limite", "1"],
    [BUS, "--banco", "vies", "--limite", "1", "--leitura-api"],
    _bus("--core", "--doi-aberto"),
], ids=lambda v: " ".join(v))
def test_estimativa_recusa_como_a_validacao(sem_fabrica, monkeypatch, argumentos):
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(list(argumentos))
    assert str(e.value) == T_ARGS


# ================================================================ 11. executar-pedido: despacho

def _despacho_falso(vistos, status="concluida"):
    """Substitui a função da CLI: registra (comando, pedido, fábrica), cria a execução, liga ao pedido e a termina."""
    def falso(a, fab):
        vistos.append((a.cmd, a.pedido, type(fab)))
        r = Fabrica().repo                       # já dentro do banco vies escolhido pelo comando
        run = r.iniciar_execucao(a.cmd, "h", "{}", "c", None)
        r.vincular_run_pedido_execucao_paga(pedido_id=a.pedido, run_id=run)
        r.finalizar_execucao(run, status)
        r.fechar()
    return falso


def _proibir_outras_funcoes(monkeypatch, *nomes):
    for nome in nomes:
        monkeypatch.setattr(main, nome, lambda *a, **k: pytest.fail(f"não deveria rodar {nome}"))


@pytest.mark.parametrize("cmd, funcao, outra", [(PRE, "matriz_preencher", "matriz_buscar_documentos"),
                                                (BUS, "matriz_buscar_documentos", "matriz_preencher")])
def test_executar_pedido_chama_a_funcao_da_cli_uma_vez(cli, monkeypatch, cmd, funcao, outra):
    vistos = []
    monkeypatch.setattr(main, funcao, _despacho_falso(vistos))
    _proibir_outras_funcoes(monkeypatch, outra, "rodar", "triar_escopo")
    argumentos = [cmd, "--banco", "vies", "--ids", "3,1", "--max-custo", "0.5"]
    pid = _novo_pedido(argumentos)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert vistos == [(cmd, pid, Fabrica)]
    assert _ver(pid)[0][0] == "concluido"


@pytest.mark.parametrize("cmd, funcao", [(PRE, "matriz_preencher"), (BUS, "matriz_buscar_documentos")])
def test_executar_pedido_recebe_os_argumentos_guardados(cli, monkeypatch, cmd, funcao):
    recebidos = []

    def falso(a, fab):
        recebidos.append(a)
        _despacho_falso([])(a, fab)
    monkeypatch.setattr(main, funcao, falso)
    flag = "--refazer" if cmd == PRE else "--leitura-api"
    pid = _novo_pedido([cmd, "--banco", "vies", "--limite", "4", "--max-custo", "0.25", flag])
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    (a,) = recebidos
    assert (a.cmd, a.banco, a.limite, a.ids, a.max_custo, a.simulado, a.pedido) == (cmd, "vies", 4, None, 0.25, False, pid)
    assert (a.refazer if cmd == PRE else a.leitura_api) is True


@pytest.mark.parametrize("cmd, funcao", [(PRE, "matriz_preencher"), (BUS, "matriz_buscar_documentos")])
def test_falha_da_funcao_da_matriz_marca_o_pedido(cli, monkeypatch, cmd, funcao):
    def falha(a, fab):
        raise RuntimeError("caiu")
    monkeypatch.setattr(main, funcao, falha)
    pid = _novo_pedido([cmd, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"])
    with pytest.raises(RuntimeError):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    (estado, *_), hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", "RuntimeError")


# ================================================================ 12. ligação da execução ao pedido

@pytest.fixture
def adaptadores_falsos(monkeypatch):
    """Sem chave e sem rede: adaptadores simulados na fábrica de verdade, preços fixos e as etapas da aplicação trocadas
    por falsas que guardam o estado do pedido no momento da chamada."""
    monkeypatch.delenv("BRUTO_GCS_BUCKET", raising=False)
    for porta in ("preenchedor_matriz", "leitor_pdf", "fetcher"):
        monkeypatch.setattr(Fabrica, porta, property(lambda self, p=porta: simulados.POR_PORTA[p]()))
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    momentos = []

    def etapa(repo, *a, **k):
        momentos.append(k)
        return []
    monkeypatch.setattr(main.matriz_app, "preencher", etapa)
    monkeypatch.setattr(main.matriz_app, "obter_documentos", etapa)
    return momentos


def _runs(cmd):
    r = _repo_vies()
    try:
        return [(x[0], x[1]) for x in r.conn.execute(
            "SELECT run_id, status FROM execucoes WHERE comando LIKE ? ORDER BY rowid", (cmd + "%",))]
    finally:
        r.fechar()


def _pedido(pid):
    r = _repo_vies()
    try:
        return r.pedido_execucao_paga(pid)
    finally:
        r.fechar()


@pytest.mark.parametrize("cmd, extra", [(PRE, ()), (PRE, ("--refazer",)), (BUS, ()), (BUS, ("--leitura-api",))])
def test_pedido_de_ponta_a_ponta_liga_a_execucao(cli, monkeypatch, adaptadores_falsos, cmd, extra):
    _proibir_outras_funcoes(monkeypatch, "rodar", "triar_escopo")
    pid = _novo_pedido([cmd, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", *extra])
    vinculos = []
    original = RepositorioSQLite.vincular_run_pedido_execucao_paga

    def espiao(self, **k):
        vinculos.append(k)
        return original(self, **k)
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", espiao)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    (run, status), = _runs(cmd)
    assert status == "concluida" and vinculos == [{"pedido_id": pid, "run_id": run}]
    p = _pedido(pid)
    assert p["run_id"] == run and p["estado"] == "concluido"
    assert len(adaptadores_falsos) == 1


@pytest.mark.parametrize("cmd", [PRE, BUS])
def test_execucao_ja_esta_ligada_quando_a_etapa_comeca(cli, monkeypatch, adaptadores_falsos, cmd):
    pid = _novo_pedido([cmd, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"])
    no_momento = []

    def etapa(repo, *a, **k):
        no_momento.append(repo.pedido_execucao_paga(pid)["run_id"])     # o banco da própria execução
        raise RuntimeError("caiu")
    monkeypatch.setattr(main.matriz_app, "preencher" if cmd == PRE else "obter_documentos", etapa)
    with pytest.raises(RuntimeError):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    (run, status), = _runs(cmd)
    assert no_momento == [run] and status == "falhou"
    p = _pedido(pid)
    assert p["run_id"] == run and p["estado"] == "falhou"


@pytest.mark.parametrize("cmd, funcao", [(PRE, "matriz_preencher"), (BUS, "matriz_buscar_documentos")])
def test_chamada_direta_com_pedido_liga_a_execucao(cli, monkeypatch, adaptadores_falsos, cmd, funcao):
    pid = _novo_pedido([cmd, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"])
    r = _repo_vies()
    assert r.iniciar_pedido_execucao_paga(pedido_id=pid, agora="2026-12-15T12:06:00+00:00",
                                          chave_geral=True)["resultado"] == "iniciado"
    r.fechar()
    ns = main.construir_parser().parse_args([cmd, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"])
    ns.pedido = pid
    with banco_escolhido("vies"):
        getattr(main, funcao)(ns, Fabrica())
    (run, status), = _runs(cmd)
    assert status == "concluida" and _pedido(pid)["run_id"] == run


@pytest.mark.parametrize("pedido", ["sem-atributo", None])
@pytest.mark.parametrize("cmd, funcao", [(PRE, "matriz_preencher"), (BUS, "matriz_buscar_documentos")])
def test_sem_pedido_nada_e_ligado(cli, monkeypatch, adaptadores_falsos, cmd, funcao, pedido):
    vinculos = []
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", lambda self, **k: vinculos.append(k))
    ns = main.construir_parser().parse_args([cmd, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"])
    if pedido is None:
        ns.pedido = None
    with banco_escolhido("vies"):
        getattr(main, funcao)(ns, Fabrica())
    assert vinculos == [] and [s for _, s in _runs(cmd)] == ["concluida"]


@pytest.mark.parametrize("argv", [[PRE, "--simulado", "--limite", "1"], [BUS, "--simulado", "--ids", "1"]])
def test_linha_de_comando_sem_pedido_nao_liga(cli, monkeypatch, adaptadores_falsos, argv):
    vinculos = []
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", lambda self, **k: vinculos.append(k))
    _rodar_cli(monkeypatch, *argv)
    assert vinculos == [] and len(adaptadores_falsos) == 1
