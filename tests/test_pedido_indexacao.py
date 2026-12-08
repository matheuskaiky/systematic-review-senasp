"""Pedido pago da indexação semântica (`indexar-embeddings`) no banco `vies`: o construtor puro
`dominio.parametros_coleta.comando_indexacao` valida os valores e devolve a lista canônica de argumentos (com os mesmos
ajudantes e textos do `comando_matriz`); o pedido só é aceito quando a sua lista é igual a essa forma canônica e sem
`--estimar`; a estimativa conta as chamadas pelos lotes e dá o teto de custo só com o preço dos embeddings válido, sem abrir
o banco nem a rede; `executar-pedido` roda a indexação com o gerador simulado e liga a execução ao pedido."""
import argparse
import copy

import pytest

import main
from adaptadores import simulados
from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao.estimativa_coleta import Estimativa
from composicao import Fabrica, banco_escolhido
from config import settings as S
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from dominio.parametros_coleta import ErroParametrosColeta
from test_executar_pedido import _confirmado, _estado, _historico, _novo_pedido, _repo_vies, _rodar_cli, _ver, cli  # noqa: F401
from test_pedido_matriz import _despacho_falso, _proibir_outras_funcoes, sem_fabrica  # noqa: F401

IDX = "indexar-embeddings"
PRE = "matriz-preencher"
MAXI = 9223372036854775807
G = 10 ** 10000
ILEGIVEL = "<valor ilegível>"

# os textos exatos (literais: um texto errado na constante e no uso não passa)
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_NAO_EXECUTADO = "O painel ainda não executa o comando {comando}; nada foi executado."
T_DICIONARIO = "os parâmetros precisam ser um dicionário"
T_BANCO_OBRIGATORIO = "--banco é obrigatório"
T_LIMITE_OU_IDS = "informe --limite ou --ids"
T_JUNTOS = "--limite e --ids não valem juntos"
T_LIMITE = f"--limite precisa ser um inteiro de 1 a {MAXI}"
T_IDS = f"--ids precisa ser uma lista de inteiros de 1 a {MAXI}"
T_LOTE = "--lote precisa ser um inteiro de 1 a 100"
T_MAX_OBRIGATORIO = "--max-custo é obrigatório"
T_MAX_CUSTO = "--max-custo precisa ser um número maior que 0 e no máximo 1000000000"
T_PRECO = "Preço dos embeddings não configurado em config/settings.py: o custo não pode ser estimado nem limitado."
CHAVE_PRECO = S.PROVEDORES["embeddings"]


def _id(v):
    """Identificador legível de um caso (inteiros gigantes não têm repr)."""
    if v is G:
        return "10**10000"
    try:
        return repr(v)[:70]
    except ValueError:
        return "ilegivel"


def _mostrar(v):
    return ILEGIVEL if v is G else repr(v)


def _b(**k):
    """Valores mínimos válidos, mais `k`."""
    return {"banco": "vies", "limite": 1, "lote": 100, "max_custo": 0.5, **k}


def _erros(valores):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        PC.comando_indexacao(valores)
    assert valores == antes and str(e.value) == "\n".join(e.value.erros)
    assert isinstance(e.value.erros, tuple)
    return list(e.value.erros)


def _preco(monkeypatch, valor="ausente"):
    """Troca o preço de entrada dos embeddings da configuração (ou o tira)."""
    opcoes = {k: v for k, v in S.OPCOES[CHAVE_PRECO].items() if k != "preco_entrada_por_m"}
    if valor != "ausente":
        opcoes["preco_entrada_por_m"] = valor
    monkeypatch.setitem(S.OPCOES, CHAVE_PRECO, opcoes)


# ================================================================ 1. lista dos comandos executáveis

def test_a_indexacao_entra_no_fim_da_lista():
    assert EP.COMANDOS_EXECUTAVEIS_POR_PEDIDO == ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                                  "baixar", "classificar", "pipeline-uf",
                                                  "matriz-buscar-documentos", "matriz-preencher", "indexar-embeddings")


# ================================================================ 2. comando_indexacao: saídas válidas

VALIDOS = [
    # o exemplo literal da regra
    ({"banco": "vies", "limite": 50, "lote": 100, "max_custo": 0.05},
     [IDX, "--banco", "vies", "--limite", "50", "--lote", "100", "--max-custo", "0.05"]),
    (_b(), [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0.5"]),
    (_b(lote=1), [IDX, "--banco", "vies", "--limite", "1", "--lote", "1", "--max-custo", "0.5"]),
    (_b(limite=MAXI, lote=37), [IDX, "--banco", "vies", "--limite", str(MAXI), "--lote", "37", "--max-custo", "0.5"]),
    ({"banco": "vies", "ids": [5], "lote": 100, "max_custo": 0.5},
     [IDX, "--banco", "vies", "--ids", "5", "--lote", "100", "--max-custo", "0.5"]),
    ({"banco": "vies", "ids": [9, 2, 7], "lote": 3, "max_custo": 0.5},                  # a ordem dada fica
     [IDX, "--banco", "vies", "--ids", "9,2,7", "--lote", "3", "--max-custo", "0.5"]),
    ({"banco": "vies", "ids": [MAXI, 1], "lote": 100, "max_custo": 0.5},
     [IDX, "--banco", "vies", "--ids", f"{MAXI},1", "--lote", "100", "--max-custo", "0.5"]),
    (_b(max_custo=2), [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "2.0"]),   # inteiro: 2.0
    (_b(max_custo=1e-05), [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "1e-05"]),
    (_b(max_custo=5e-324), [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "5e-324"]),
    (_b(max_custo=EP.MAX_VALOR_USD),
     [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "1000000000.0"]),
    # None conta como ausente
    (_b(ids=None), [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0.5"]),
    ({"banco": "vies", "limite": None, "ids": [4], "lote": 2, "max_custo": 0.5},
     [IDX, "--banco", "vies", "--ids", "4", "--lote", "2", "--max-custo", "0.5"]),
    # a ordem das chaves da entrada não muda a saída
    ({"max_custo": 1.5, "lote": 7, "ids": [2], "banco": "vies"},
     [IDX, "--banco", "vies", "--ids", "2", "--lote", "7", "--max-custo", "1.5"]),
]


@pytest.mark.parametrize("valores, esperado", VALIDOS, ids=lambda v: _id(v))
def test_comando_indexacao_valido(valores, esperado):
    antes = copy.deepcopy(valores)
    saida = PC.comando_indexacao(valores)
    assert saida == esperado and type(saida) is list and all(type(x) is str for x in saida)
    assert valores == antes


@pytest.mark.parametrize("valores, esperado", VALIDOS, ids=lambda v: _id(v))
def test_comando_gerado_da_os_mesmos_valores_no_parser(valores, esperado):
    ns = main.construir_parser().parse_args(PC.comando_indexacao(valores))
    assert ns.cmd == IDX and ns.banco == "vies" and ns.simulado is False and ns.estimar is False
    assert ns.limite == valores.get("limite") and ns.ids == valores.get("ids")
    assert ns.lote == valores["lote"] and ns.max_custo == float(valores["max_custo"])


@pytest.mark.parametrize("max_custo", [0.05, 0.5, 2, 1e-05, 5e-324, 0.1 + 0.2, 1 / 3, 123456789.123, EP.MAX_VALOR_USD],
                         ids=repr)
def test_max_custo_escrito_como_no_comando_matriz(max_custo):
    matriz = PC.comando_matriz(PRE, {"banco": "vies", "limite": 1, "max_custo": max_custo})
    assert PC.comando_indexacao(_b(max_custo=max_custo))[-2:] == matriz[-2:]


def test_max_custo_segue_os_ajudantes_unicos(monkeypatch):
    """A grafia de `--max-custo` vem de um único ajudante, o mesmo do `comando_matriz`; a validade, de `_max_custo_valido`."""
    monkeypatch.setattr(PC, "_max_custo_canonico", lambda v: f"<{v}>")
    assert PC.comando_indexacao(_b(max_custo=0.5))[-2:] == ["--max-custo", "<0.5>"]
    assert PC.comando_matriz(PRE, {"banco": "vies", "limite": 1, "max_custo": 0.5})[-2:] == ["--max-custo", "<0.5>"]
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: False)
    assert _erros(_b()) == [T_MAX_CUSTO]
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: True)
    assert PC.comando_indexacao(_b(max_custo=0))[-2:] == ["--max-custo", "<0>"]


def test_ids_repetidos_seguem_o_ajudante_unico(monkeypatch):
    monkeypatch.setattr(PC, "_repetidos_em_ordem", lambda itens: ["z"])
    assert _erros({"banco": "vies", "ids": [1, 2], "lote": 1, "max_custo": 0.5}) == ["--ids: 'z' repetido"]


def test_inteiros_seguem_o_ajudante_unico(monkeypatch):
    vistos = []

    def falso(v, minimo, maximo):
        vistos.append((v, minimo, maximo))
        return True
    monkeypatch.setattr(PC, "_int_no_intervalo", falso)
    assert PC.comando_indexacao(_b(limite=7, lote=0))[3:7] == ["--limite", "7", "--lote", "0"]
    assert (7, 1, MAXI) in vistos and (0, 1, 100) in vistos


# ================================================================ 3. comando_indexacao: forma e chaves

@pytest.mark.parametrize("valores", [None, [], "x", 1, [("banco", "vies")], (), True], ids=repr)
def test_valores_que_nao_sao_dicionario(valores):
    assert _erros(valores) == [T_DICIONARIO]


@pytest.mark.parametrize("chave", ["refazer", "sem_contexto", "leitura_api", "repetir_falhas", "doi_aberto", "core"])
@pytest.mark.parametrize("valor", [True, "x", None, pytest.param(G, id="G")], ids=_id)
def test_campo_da_matriz_nao_vale(chave, valor):
    # o valor do campo da matriz nem é conferido
    assert _erros(_b(**{chave: valor})) == [f"--{chave.replace('_', '-')} não vale para {IDX}"]


@pytest.mark.parametrize("chave", ["pausa", "simulado", "estimar", "retomar", "pedido", "x", "Banco", "max-custo", "Lote",
                                   " lote", "ufs", "de", 1, None, ("banco",), pytest.param(G, id="G")], ids=_id)
def test_chave_desconhecida(chave):
    assert _erros({**_b(), chave: True}) == [f"parâmetro desconhecido: {_mostrar(chave)}"]


def test_erros_das_chaves_na_ordem_da_entrada():
    v = {"x": 1, "refazer": True, "core": False, **_b(), "pausa": 0}
    assert _erros(v) == ["parâmetro desconhecido: 'x'", f"--refazer não vale para {IDX}", f"--core não vale para {IDX}",
                         "parâmetro desconhecido: 'pausa'"]


# ================================================================ 4. comando_indexacao: banco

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
def test_banco(banco, erro):
    v = _b()
    if banco == "ausente":
        del v["banco"]
    else:
        v["banco"] = banco
    assert _erros(v) == [erro]


# ================================================================ 5. comando_indexacao: limite e ids

@pytest.mark.parametrize("extra", [{}, {"limite": None}, {"ids": None}, {"limite": None, "ids": None}], ids=repr)
def test_nem_limite_nem_ids(extra):
    assert _erros({"banco": "vies", "lote": 100, "max_custo": 0.5, **extra}) == [T_LIMITE_OU_IDS]


@pytest.mark.parametrize("par", [{"ids": [1]}, {"limite": 0, "ids": [1]}, {"ids": [0, 0]}, {"limite": True, "ids": "x"}],
                         ids=repr)
def test_limite_e_ids_juntos(par):
    # juntos: só esse erro; os valores de --limite e --ids nem são conferidos
    assert _erros(_b(**par)) == [T_JUNTOS]


@pytest.mark.parametrize("limite", [0, -1, True, False, "1", 1.5, 1.0, MAXI + 1, 10 ** 30, G, [1]], ids=_id)
def test_limite_invalido(limite):
    assert _erros(_b(limite=limite)) == [T_LIMITE]


@pytest.mark.parametrize("ids", [[], "1,2", "1", 1, True, False, (1, 2), {1: 1}, [0], [-1], [True], [False], ["1"],
                                 [1.0], [None], [[1]], [1, G], [MAXI + 1], [10 ** 30], [1, 1, 0]], ids=_id)
def test_ids_invalidos(ids):
    # uma lista com item inválido dá só esse texto, mesmo com ids repetidos
    assert _erros({"banco": "vies", "ids": ids, "lote": 100, "max_custo": 0.5}) == [T_IDS]


@pytest.mark.parametrize("ids, erros", [
    ([1, 1], ["--ids: 1 repetido"]),
    ([1, 2, 1, 2, 1], ["--ids: 1 repetido", "--ids: 2 repetido"]),               # uma vez cada valor
    ([2, 1, 1, 2], ["--ids: 2 repetido", "--ids: 1 repetido"]),                  # ordem da primeira aparição
    ([3, 4, 5, 5, 4, 3], ["--ids: 3 repetido", "--ids: 4 repetido", "--ids: 5 repetido"]),
    ([MAXI, MAXI], [f"--ids: {MAXI} repetido"]),
], ids=repr)
def test_ids_repetidos(ids, erros):
    assert _erros({"banco": "vies", "ids": ids, "lote": 100, "max_custo": 0.5}) == erros


# ================================================================ 6. comando_indexacao: lote e max_custo

@pytest.mark.parametrize("lote", ["ausente", None, 0, -1, 101, 1000, True, False, 1.0, 50.0, "1", "100", 10 ** 30, G,
                                  [1], {"lote": 1}], ids=_id)
def test_lote_invalido(lote):
    v = _b()
    if lote == "ausente":
        del v["lote"]
    else:
        v["lote"] = lote
    assert _erros(v) == [T_LOTE]


@pytest.mark.parametrize("modo", ["ausente", "None"])
def test_max_custo_obrigatorio(modo):
    v = _b()
    if modo == "ausente":
        del v["max_custo"]
    else:
        v["max_custo"] = None
    assert _erros(v) == [T_MAX_OBRIGATORIO]


@pytest.mark.parametrize("max_custo", [0, 0.0, -1, -0.01, True, False, float("nan"), float("inf"), float("-inf"), "1",
                                       "0.5", EP.MAX_VALOR_USD + 1, EP.MAX_VALOR_USD + 0.5, 10 ** 30, G, [1], {"v": 1}],
                         ids=_id)
def test_max_custo_invalido_tem_o_texto_da_matriz(max_custo):
    assert _erros(_b(max_custo=max_custo)) == [T_MAX_CUSTO]
    with pytest.raises(ErroParametrosColeta) as e:
        PC.comando_matriz(PRE, {"banco": "vies", "limite": 1, "max_custo": max_custo})
    assert list(e.value.erros) == [T_MAX_CUSTO]


# ================================================================ 7. comando_indexacao: ordem dos erros

def test_ordem_de_todos_os_erros():
    v = {"max_custo": 0, "lote": 0, "ids": [0], "x": 1, "refazer": True, "banco": "real"}
    assert _erros(v) == ["parâmetro desconhecido: 'x'",
                         f"--refazer não vale para {IDX}",
                         "--banco inválido: 'real'; use um de: vies",
                         T_IDS,
                         T_LOTE,
                         T_MAX_CUSTO]


def test_dicionario_vazio_da_os_obrigatorios():
    assert _erros({}) == [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS, T_LOTE, T_MAX_OBRIGATORIO]


def test_ids_repetidos_entre_os_outros_erros():
    v = {"banco": None, "ids": [7, 7, 3, 3], "lote": True, "max_custo": None, "sem_contexto": 1}
    assert _erros(v) == [f"--sem-contexto não vale para {IDX}", T_BANCO_OBRIGATORIO, "--ids: 7 repetido",
                         "--ids: 3 repetido", T_LOTE, T_MAX_OBRIGATORIO]


def test_limite_e_ids_juntos_entre_os_outros_erros():
    v = {"banco": "vies", "limite": 1, "ids": [1], "lote": 101, "max_custo": -1}
    assert _erros(v) == [T_JUNTOS, T_LOTE, T_MAX_CUSTO]


# ================================================================ 8. pedido: aceitos na forma canônica

ACEITOS = [
    ({"limite": 50, "lote": 100, "max_custo": 0.05}, [IDX, "--banco", "vies", "--limite", "50", "--lote", "100",
                                                      "--max-custo", "0.05"]),
    ({"limite": 1, "lote": 1, "max_custo": 0.5}, [IDX, "--banco", "vies", "--limite", "1", "--lote", "1",
                                                  "--max-custo", "0.5"]),
    ({"ids": [3, 1], "lote": 2, "max_custo": 2.0}, [IDX, "--banco", "vies", "--ids", "3,1", "--lote", "2",
                                                    "--max-custo", "2.0"]),
    ({"limite": MAXI, "lote": 100, "max_custo": 1e-05}, [IDX, "--banco", "vies", "--limite", str(MAXI), "--lote", "100",
                                                         "--max-custo", "1e-05"]),
    ({"ids": [MAXI], "lote": 100, "max_custo": 1000000000.0}, [IDX, "--banco", "vies", "--ids", str(MAXI), "--lote", "100",
                                                               "--max-custo", "1000000000.0"]),
]


@pytest.mark.parametrize("valores, literal", ACEITOS, ids=lambda v: _id(v))
def test_pedido_aceita_a_forma_canonica(valores, literal):
    assert PC.comando_indexacao({"banco": "vies", **valores}) == literal
    copia = list(literal)
    ns = main.validar_argumentos_do_pedido(copia)
    assert copia == literal
    assert isinstance(ns, argparse.Namespace) and ns.cmd == IDX and ns.banco == "vies"
    assert ns.simulado is False and ns.estimar is False and ns.pausa == 1.0
    assert ns.limite == valores.get("limite") and ns.ids == valores.get("ids")
    assert ns.lote == valores["lote"] and ns.max_custo == float(valores["max_custo"])


# ================================================================ 9. pedido: recusados

def _idx(*resto):
    return [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0.5", *resto]


@pytest.mark.parametrize("argumentos", [
    # bandeiras que o pedido não carrega
    _idx("--estimar"),
    _idx("--simulado"),
    _idx("--pausa", "1.0"),                                                  # o padrão escrito: fora da forma canônica
    _idx("--pausa", "0"),
    _idx("--refazer"),                                                       # bandeira da matriz: o parser não conhece
    _idx("--retomar", "20261201_101500_a1b2c3"),
    _idx("--pedido", "1"),
    _idx("-h"),
    _idx("--est"),                                                           # abreviação de --estimar
    [IDX, "--banco", "vies", "--limite", "1", "--lot", "100", "--max-custo", "0.5"],     # abreviação de --lote
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max", "0.5"],          # abreviação de --max-custo
    # obrigatórios: --lote e --max-custo
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100"],
    [IDX, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"],         # sem --lote: o padrão do parser não basta
    [IDX, "--banco", "vies", "--limite", "1"],
    # --lote de 1 a 100, na grafia canônica
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "0", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "101", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "-1", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "0100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "+5", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", " 5", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "1_0", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "5.0", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "1" + "0" * 30, "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "5", "--lote", "5", "--max-custo", "0.5"],
    # --max-custo na grafia canônica, maior que 0 e até o máximo
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "1"],    # canônico: 1.0
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0.50"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "1e0"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "nan"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "inf"],
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "1000000001.0"],
    # grafias de --limite e --ids diferentes da canônica
    [IDX, "--banco", "vies", "--limite", "01", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "+1", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--ids", "1, 2", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--ids", "01", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--ids", "1,2,1", "--lote", "100", "--max-custo", "0.5"],   # o parser tira o repetido
    [IDX, "--banco", "vies", "--ids", "1,", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--ids", "0", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "0", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", str(MAXI + 1), "--lote", "100", "--max-custo", "0.5"],
    # ordem diferente da canônica
    [IDX, "--limite", "1", "--banco", "vies", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--lote", "100", "--limite", "1", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--lote", "100"],
    [IDX, "--banco", "vies", "--max-custo", "0.5", "--lote", "100", "--limite", "1"],
    # --limite e --ids: um dos dois, nunca os dois
    [IDX, "--banco", "vies", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--limite", "1", "--ids", "1", "--lote", "100", "--max-custo", "0.5"],
    # outro banco: sem --banco é o banco real, e a recusa é a dos argumentos (vem antes da do banco)
    [IDX, "--banco", "real", "--limite", "1", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--limite", "1", "--lote", "100", "--max-custo", "0.5"],
    [IDX, "--banco", "vies", "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0.5"],
], ids=lambda v: " ".join(v)[:90])
def test_pedido_recusa_o_que_nao_e_a_forma_canonica(argumentos):
    copia = list(argumentos)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(copia)
    assert str(e.value) == T_ARGS and copia == argumentos


def test_pedido_valido_passa_primeiro_pela_regra_unica(monkeypatch):
    """A recusa do `comando_indexacao` vira o texto dos argumentos recusados, e ele recebe os valores lidos do pedido,
    sem os ausentes (o `--lote` ausente chega com o padrão do parser)."""
    vistos = []

    def recusa(valores):
        vistos.append(valores)
        raise ErroParametrosColeta(("recusado",))
    monkeypatch.setattr(PC, "comando_indexacao", recusa)
    for argumentos in ([IDX, "--banco", "vies", "--ids", "3,1", "--lote", "5", "--max-custo", "0.5"],
                       [IDX, "--banco", "vies", "--limite", "2", "--max-custo", "0.25"],
                       [IDX, "--banco", "vies", "--lote", "7"]):
        with pytest.raises(ValueError) as e:
            main.validar_argumentos_do_pedido(list(argumentos))
        assert str(e.value) == T_ARGS
    assert vistos == [{"banco": "vies", "ids": [3, 1], "lote": 5, "max_custo": 0.5},
                      {"banco": "vies", "limite": 2, "lote": 100, "max_custo": 0.25},
                      {"banco": "vies", "lote": 7}]


def test_pedido_aceito_e_o_que_a_regra_unica_devolve(monkeypatch):
    """A lista do pedido é comparada com o que o `comando_indexacao` devolve (e não com uma forma montada à parte)."""
    fora_do_padrao = [IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "1"]
    monkeypatch.setattr(PC, "comando_indexacao", lambda valores: list(fora_do_padrao))
    ns = main.validar_argumentos_do_pedido(list(fora_do_padrao))
    assert ns.cmd == IDX and ns.max_custo == 1.0
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_idx())
    assert str(e.value) == T_ARGS


def test_estimar_e_recusado_mesmo_igual_a_regra_unica(monkeypatch):
    """`--estimar` é recusado por si: mesmo quando a regra única devolvesse a lista com ele, o pedido não é aceito."""
    com_estimar = _idx("--estimar")
    monkeypatch.setattr(PC, "comando_indexacao", lambda valores: list(com_estimar))
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(list(com_estimar))
    assert str(e.value) == T_ARGS


@pytest.mark.parametrize("cmd", ["matriz-metadados", "tudo", "indexar_embeddings", "Indexar-embeddings"])
def test_os_outros_comandos_continuam_fora_do_pedido(cmd):
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido([cmd, "--banco", "vies", "--limite", "1"])
    assert str(e.value) == T_NAO_EXECUTADO.format(comando=cmd)


# ================================================================ 10. estimativa (sem banco, sem rede, sem fábrica)

@pytest.mark.parametrize("argumentos, chamadas", [
    ([IDX, "--banco", "vies", "--limite", "50", "--lote", "100", "--max-custo", "0.05"], 1),
    ([IDX, "--banco", "vies", "--limite", "100", "--lote", "100", "--max-custo", "0.05"], 1),
    ([IDX, "--banco", "vies", "--limite", "101", "--lote", "100", "--max-custo", "0.05"], 2),
    ([IDX, "--banco", "vies", "--limite", "250", "--lote", "100", "--max-custo", "0.05"], 3),
    ([IDX, "--banco", "vies", "--limite", "1", "--lote", "1", "--max-custo", "0.05"], 1),
    ([IDX, "--banco", "vies", "--limite", "1", "--lote", "100", "--max-custo", "0.05"], 1),
    ([IDX, "--banco", "vies", "--ids", "1,2,3,4,5,6,7", "--lote", "3", "--max-custo", "0.05"], 3),
    ([IDX, "--banco", "vies", "--ids", "9", "--lote", "100", "--max-custo", "0.05"], 1),
    ([IDX, "--banco", "vies", "--ids", "4,5", "--lote", "1", "--max-custo", "0.05"], 2),
    # contas inteiras: o teto de chamadas não perde precisão com números grandes
    ([IDX, "--banco", "vies", "--limite", str(MAXI), "--lote", "1", "--max-custo", "0.05"], MAXI),
    ([IDX, "--banco", "vies", "--limite", str(MAXI), "--lote", "100", "--max-custo", "0.05"], 92233720368547759),
], ids=lambda v: _id(v))
def test_estimativa_conta_as_chamadas_pelos_lotes(sem_fabrica, monkeypatch, argumentos, chamadas):
    _preco(monkeypatch, 0.2)
    est = main.estimativa_do_pedido(list(argumentos))
    assert est == Estimativa(chamadas, 0, 0.05) and type(est.chamadas_maximas) is int
    assert type(est.custo_maximo_usd) is float


@pytest.mark.parametrize("max_custo, custo", [("0.05", 0.05), ("2.0", 2.0), ("1e-05", 1e-05),
                                              ("1000000000.0", 1000000000.0)])
@pytest.mark.parametrize("preco", [0.2, 1, 1e-9, 1000.0], ids=repr)
def test_estimativa_com_preco_valido_e_o_teto(sem_fabrica, monkeypatch, preco, max_custo, custo):
    _preco(monkeypatch, preco)
    est = main.estimativa_do_pedido([IDX, "--banco", "vies", "--ids", "3,1", "--lote", "1", "--max-custo", max_custo])
    assert est == Estimativa(2, 0, custo) and type(est.custo_maximo_usd) is float


@pytest.mark.parametrize("preco", ["ausente", None, 0, 0.0, -1, -0.2, float("nan"), float("inf"), float("-inf"), True,
                                   False, "0.2", [0.2], {"v": 0.2}, 10 ** 400], ids=_id)
def test_estimativa_sem_preco_valido_fica_sem_custo(sem_fabrica, monkeypatch, preco):
    _preco(monkeypatch, preco)
    est = main.estimativa_do_pedido(_idx())
    assert est == Estimativa(1, 0, None)


def test_estimativa_e_indexacao_seguem_o_mesmo_ajudante_do_preco(sem_fabrica, monkeypatch):
    """O preço é conferido num único ajudante, chamado pela estimativa e pela indexação."""
    _preco(monkeypatch, 0.2)
    monkeypatch.setattr(main, "_preco_embeddings", lambda: None)
    assert main.estimativa_do_pedido(_idx()) == Estimativa(1, 0, None)
    ns = main.construir_parser().parse_args([IDX, "--simulado", "--estimar"])
    with pytest.raises(SystemExit) as e:
        main.indexar_embeddings(ns, object())                    # recusa antes de tocar a fábrica
    assert str(e.value) == T_PRECO
    _preco(monkeypatch, None)
    monkeypatch.setattr(main, "_preco_embeddings", lambda: 0.2)
    assert main.estimativa_do_pedido(_idx()) == Estimativa(1, 0, 0.5)


@pytest.mark.parametrize("preco, esperado", [(0.2, 0.2), (1, 1), (1e-9, 1e-9), ("ausente", None), (None, None), (0, None),
                                             (-1, None), (float("nan"), None), (float("inf"), None), (True, None),
                                             ("0.2", None), (10 ** 400, None)], ids=_id)
def test_ajudante_do_preco(monkeypatch, preco, esperado):
    _preco(monkeypatch, preco)
    assert main._preco_embeddings() == esperado


@pytest.mark.parametrize("argumentos", [
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "100"],
    _idx("--estimar"),
    _idx("--pausa", "0"),
    [IDX, "--banco", "vies", "--limite", "1", "--lote", "0", "--max-custo", "0.5"],
], ids=lambda v: " ".join(v))
def test_estimativa_recusa_como_a_validacao(sem_fabrica, monkeypatch, argumentos):
    _preco(monkeypatch, 0.2)
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(list(argumentos))
    assert str(e.value) == T_ARGS


# ================================================================ 11. executar-pedido: despacho

def test_executar_pedido_chama_a_indexacao_uma_vez_com_os_argumentos_guardados(cli, monkeypatch):
    vistos, recebidos = [], []
    despacho = _despacho_falso(vistos)

    def falso(a, fab):
        recebidos.append(a)
        despacho(a, fab)
    monkeypatch.setattr(main, "indexar_embeddings", falso)
    _proibir_outras_funcoes(monkeypatch, "matriz_preencher", "matriz_buscar_documentos", "rodar", "triar_escopo")
    pid = _novo_pedido([IDX, "--banco", "vies", "--ids", "3,1", "--lote", "2", "--max-custo", "0.5"])
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert vistos == [(IDX, pid, Fabrica)]
    (a,) = recebidos
    assert (a.cmd, a.banco, a.limite, a.ids, a.lote, a.max_custo, a.simulado, a.estimar, a.pausa, a.pedido) == (
        IDX, "vies", None, [3, 1], 2, 0.5, False, False, 1.0, pid)
    assert _ver(pid)[0][0] == "concluido"


def test_falha_da_indexacao_marca_o_pedido(cli, monkeypatch):
    def falha(a, fab):
        raise RuntimeError("caiu")
    monkeypatch.setattr(main, "indexar_embeddings", falha)
    pid = _novo_pedido(_idx())
    with pytest.raises(RuntimeError):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    (estado, *_), hist = _ver(pid)
    assert estado == "falhou" and hist[-1] == ("em_execucao", "falhou", "RuntimeError")


# ================================================================ 12. executar-pedido de ponta a ponta (gerador simulado)

ARTIGOS = [(1, "k1", "Policiamento preditivo", "Trecho um"), (2, "k2", "Reconhecimento facial", "Trecho dois"),
           (3, "k3", "   ", "Trecho três")]                                 # o 3 não tem título: fica sem vetor


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def banco_vies(request, cli, monkeypatch, tmp_path):
    """O banco vies do pedido (SQLite no tmp ou um PostgreSQL descartável), com três artigos, o gerador de embeddings
    simulado na fábrica de verdade (nenhuma chave, nenhuma rede) e o preço dos embeddings válido. Devolve quem abre o
    repositório; quem abre fecha."""
    monkeypatch.setattr(Fabrica, "embeddings", property(lambda self: simulados.POR_PORTA["embeddings"]()))
    _preco(monkeypatch, 0.2)
    pool = None
    if request.param == "sqlite":
        abrir = _repo_vies
    else:
        import adaptadores.migrador_postgres as Mg
        from adaptadores.postgres.conexao import chaves_do_banco, criar_pool
        from adaptadores.repositorio_postgres import RepositorioPostgres
        url = request.getfixturevalue("pg_url")
        Mg.aplicar(url)
        Mg.aplicar(url, esquema="vies")
        monkeypatch.setenv("DB_BACKEND", "postgres")
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setitem(S.OPCOES["local"], "raiz", tmp_path / "raw")
        pool = criar_pool(url, 2, "vies")

        def abrir():
            return RepositorioPostgres(pool, chaves_do_banco(pool))
    r = abrir()
    for artigo_id, chave, titulo, snippet in ARTIGOS:
        r._inserir("artigos", artigo_id=artigo_id, chave_dedup=chave, titulo=titulo, snippet=snippet)
    r.conn.commit()
    r.fechar()
    abrir.tipo = request.param
    yield abrir
    if pool is not None:
        pool.close()


def _consultar(abrir, sql, *p):
    r = abrir()
    try:
        return [tuple(x) for x in r.conn.execute(sql, p).fetchall()]
    finally:
        r.fechar()


def _pedido_confirmado(abrir, argumentos):
    r = abrir()
    try:
        return _confirmado(r, argumentos=argumentos)
    finally:
        r.fechar()


def _situacao(abrir, pid):
    r = abrir()
    try:
        return _estado(r, pid), _historico(r, pid)
    finally:
        r.fechar()


def _espiar_indexacao(monkeypatch, pid, vistos):
    """Envolve a etapa da aplicação: guarda (execução ligada ao pedido no momento, execução da etapa, pausa) e roda a
    etapa de verdade sem dormir."""
    original = main.embeddings_app.indexar

    def espiao(repo, bruto, gerador, run_id, *a, **k):
        vistos.append((repo.pedido_execucao_paga(pid)["run_id"], run_id, k.get("pausa")))
        return original(repo, bruto, gerador, run_id, *a, dormir=lambda s: None, **k)
    monkeypatch.setattr(main.embeddings_app, "indexar", espiao)


@pytest.mark.parametrize("argumentos, chamadas", [
    ([IDX, "--banco", "vies", "--limite", "3", "--lote", "1", "--max-custo", "0.5"], 4),   # 4 textos: título e trecho de 1 e 2
    ([IDX, "--banco", "vies", "--ids", "2,1,3", "--lote", "100", "--max-custo", "0.5"], 1),
], ids=["limite", "ids"])
def test_pedido_de_ponta_a_ponta_indexa_e_liga_a_execucao(banco_vies, monkeypatch, argumentos, chamadas):
    _proibir_outras_funcoes(monkeypatch, "rodar", "triar_escopo", "matriz_preencher", "matriz_buscar_documentos")
    pid = _pedido_confirmado(banco_vies, argumentos)
    vistos = []
    _espiar_indexacao(monkeypatch, pid, vistos)
    _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    (run, comando, status), = _consultar(banco_vies, "SELECT run_id, comando, status FROM execucoes")
    assert (comando, status) == (IDX, "concluida")
    assert vistos == [(run, run, 1.0)]                         # já ligada quando a etapa começa
    (estado, run_pedido, custo, fim), hist = _situacao(banco_vies, pid)
    soma, n = _consultar(banco_vies, "SELECT COALESCE(SUM(custo_usd), 0), COUNT(*) FROM chamadas WHERE run_id = ?", run)[0]
    assert (estado, run_pedido) == ("concluido", run) and fim is not None
    assert n == chamadas and custo == pytest.approx(soma) and custo == 0.0      # o simulado custa zero
    assert hist[-1] == ("em_execucao", "concluido", None)
    assert _consultar(banco_vies, "SELECT artigo_id, campo, modelo, dimensao FROM embeddings ORDER BY embedding_id") == [
        (1, "titulo", "simulado", 768), (1, "trecho", "simulado", 768), (2, "titulo", "simulado", 768),
        (2, "trecho", "simulado", 768)]


@pytest.mark.parametrize("preco", [None, 10 ** 400], ids=["None", "10**400"])   # 10**400 não cabe num float
def test_preco_ausente_na_execucao_falha_o_pedido_sem_execucao(banco_vies, monkeypatch, preco):
    pid = _pedido_confirmado(banco_vies, _idx())
    _preco(monkeypatch, preco)
    with pytest.raises(SystemExit) as e:
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert str(e.value) == T_PRECO
    (estado, run, custo, fim), hist = _situacao(banco_vies, pid)
    assert (estado, run, custo) == ("falhou", None, None) and fim is not None
    assert hist[-1] == ("em_execucao", "falhou", T_PRECO)
    assert _consultar(banco_vies, "SELECT COUNT(*) FROM execucoes") == [(0,)]
    assert _consultar(banco_vies, "SELECT COUNT(*) FROM embeddings") == [(0,)]


@pytest.mark.parametrize("banco_vies", ["sqlite"], indirect=True)
def test_falha_ao_ligar_a_execucao_termina_a_execucao_e_o_pedido(banco_vies, monkeypatch):
    """A ligação fica dentro da proteção da execução: se falhar, a execução termina `falhou` (nunca fica em andamento),
    nada é indexado e o pedido falha."""
    def quebra(self, **k):
        raise RuntimeError("ligação caiu")
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", quebra)
    pid = _pedido_confirmado(banco_vies, _idx())
    with pytest.raises(RuntimeError):
        _rodar_cli(monkeypatch, "executar-pedido", "--pedido", str(pid))
    assert [s for _, _, s in _consultar(banco_vies, "SELECT run_id, comando, status FROM execucoes")] == ["falhou"]
    assert _consultar(banco_vies, "SELECT COUNT(*) FROM embeddings") == [(0,)]
    (estado, run, _, _), hist = _situacao(banco_vies, pid)
    assert (estado, run) == ("falhou", None) and hist[-1] == ("em_execucao", "falhou", "RuntimeError")


@pytest.mark.parametrize("banco_vies", ["sqlite"], indirect=True)
@pytest.mark.parametrize("pedido", ["sem-atributo", None])
def test_sem_pedido_nada_e_ligado(banco_vies, monkeypatch, pedido):
    vinculos = []
    monkeypatch.setattr(RepositorioSQLite, "vincular_run_pedido_execucao_paga", lambda self, **k: vinculos.append(k))
    ns = main.construir_parser().parse_args([IDX, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--pausa", "0"])
    if pedido is None:
        ns.pedido = None
    with banco_escolhido("vies"):
        main.indexar_embeddings(ns, Fabrica())
    assert vinculos == []
    assert [s for _, _, s in _consultar(banco_vies, "SELECT run_id, comando, status FROM execucoes")] == ["concluida"]
