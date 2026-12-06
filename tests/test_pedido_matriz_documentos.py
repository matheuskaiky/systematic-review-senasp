"""Busca de documentos da matriz (`matriz-buscar-documentos`) por pedido pago, com as rotas abertas de texto completo
(`--doi-aberto`, `--core`): o construtor `comando_matriz` aceita as duas caixas e só exige `--max-custo` quando há leitura
paga (`--leitura-api`); o pedido aceita a forma canônica com elas; a estimativa continua zero sem leitura paga; e a prévia da
Nova execução (`POST /nova-execucao`) aceita o comando vindo de um formulário, com os campos `ids`, `doi_aberto`, `core`,
`repetir_falhas`, `leitura_api` e `max_custo`, lidos pelos leitores únicos da página."""
import argparse
import copy
import json
from types import SimpleNamespace

import pytest
from starlette.datastructures import FormData

import main
from aplicacao.estimativa_coleta import Estimativa
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from dominio.parametros_coleta import ErroParametrosColeta
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos, _postar, _recusado, _texto
from test_cartoes_baixar_classificar import _pagina, pag  # noqa: F401
from test_listagem_painel import _ok, lst  # noqa: F401
from test_listagem_painel import _postar as _postar_listagem
from test_listagem_painel import _recusado as _recusado_listagem

T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_MAX_CUSTO = f"--max-custo precisa ser um número maior que 0 e no máximo {EP.MAX_VALOR_USD}"
T_MAX_OBRIGATORIO = "--max-custo é obrigatório"
MAXI = 9223372036854775807
T_IDS = f"--ids precisa ser uma lista de inteiros de 1 a {MAXI}"
T_BANCO_OBRIGATORIO = "--banco é obrigatório"
T_LIMITE_OU_IDS = "informe --limite ou --ids"
T_LIMITE = f"--limite precisa ser um inteiro de 1 a {MAXI}"
T_AMOSTRA = "a busca de documentos vale para no máximo 100 artigos por execução"
G = 10 ** 10000
ILEGIVEL = "<valor ilegível>"
PRE, BUS = "matriz-preencher", "matriz-buscar-documentos"
PRECOS = {"entrada": 1.0, "saida": 2.0}
URL = "/nova-execucao"


def _id(v):
    if v is G:
        return "10**10000"
    try:
        return repr(v)[:60]
    except ValueError:
        return "ilegivel"


def _mostrar(v):
    return ILEGIVEL if v is G else repr(v)


def _booleano_texto(chave, v):
    return f"--{chave.replace('_', '-')} precisa ser verdadeiro ou falso: {_mostrar(v)}"


def _erros(cmd, valores):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        PC.comando_matriz(cmd, valores)
    assert valores == antes and str(e.value) == "\n".join(e.value.erros)
    assert isinstance(e.value.erros, tuple)
    return list(e.value.erros)


@pytest.fixture
def sem_fabrica(monkeypatch):
    """A estimativa não abre a fábrica (nenhuma chave, nenhuma rede)."""
    def proibido(*a, **k):
        raise AssertionError("a estimativa não pode abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)


# ================================================================ A. comando_matriz: campos e saída

def test_campos_da_busca_de_documentos_na_ordem():
    assert PC._CAMPOS_MATRIZ_POR_COMANDO[BUS] == ("banco", "limite", "ids", "max_custo", "leitura_api", "repetir_falhas",
                                                  "doi_aberto", "core")
    assert PC._CAMPOS_MATRIZ_POR_COMANDO[PRE] == ("banco", "limite", "ids", "max_custo", "refazer", "sem_contexto")
    for k in ("doi_aberto", "core"):
        assert k in PC._TODOS_CAMPOS_MATRIZ and k in PC._BOOLEANOS_MATRIZ


VALIDOS = [
    # o exemplo literal da regra
    ({"banco": "vies", "ids": [7], "doi_aberto": True, "core": True},
     [BUS, "--banco", "vies", "--ids", "7", "--doi-aberto", "--core"]),
    # todas as bandeiras, na ordem dos campos, depois do teto
    ({"banco": "vies", "limite": 1, "max_custo": 0.5, "leitura_api": True, "repetir_falhas": True, "doi_aberto": True,
      "core": True},
     [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--leitura-api", "--repetir-falhas", "--doi-aberto",
      "--core"]),
    # a ordem das chaves da entrada não muda a saída
    ({"core": True, "doi_aberto": True, "repetir_falhas": True, "leitura_api": True, "max_custo": 2, "ids": [9, 2],
      "banco": "vies"},
     [BUS, "--banco", "vies", "--ids", "9,2", "--max-custo", "2.0", "--leitura-api", "--repetir-falhas", "--doi-aberto",
      "--core"]),
    ({"banco": "vies", "limite": 3, "core": True}, [BUS, "--banco", "vies", "--limite", "3", "--core"]),
    ({"banco": "vies", "limite": 3, "doi_aberto": True}, [BUS, "--banco", "vies", "--limite", "3", "--doi-aberto"]),
    ({"banco": "vies", "limite": 3, "core": True, "doi_aberto": True},
     [BUS, "--banco", "vies", "--limite", "3", "--doi-aberto", "--core"]),
    # sem leitura paga: o teto ausente não é erro e nada é emitido
    ({"banco": "vies", "limite": 1}, [BUS, "--banco", "vies", "--limite", "1"]),
    ({"banco": "vies", "limite": 1, "max_custo": None}, [BUS, "--banco", "vies", "--limite", "1"]),
    ({"banco": "vies", "ids": [5], "repetir_falhas": True}, [BUS, "--banco", "vies", "--ids", "5", "--repetir-falhas"]),
    ({"banco": "vies", "limite": 1, "leitura_api": False}, [BUS, "--banco", "vies", "--limite", "1"]),
    ({"banco": "vies", "limite": 1, "leitura_api": None, "doi_aberto": False, "core": None},
     [BUS, "--banco", "vies", "--limite", "1"]),
    ({"banco": "vies", "limite": 1, "leitura_api": False, "core": True}, [BUS, "--banco", "vies", "--limite", "1", "--core"]),
    # teto presente sem leitura paga: emitido como antes
    ({"banco": "vies", "limite": 1, "max_custo": 0.5, "core": True},
     [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--core"]),
    ({"banco": "vies", "ids": [MAXI], "max_custo": EP.MAX_VALOR_USD, "doi_aberto": True},
     [BUS, "--banco", "vies", "--ids", str(MAXI), "--max-custo", "1000000000.0", "--doi-aberto"]),
    # com leitura paga e teto
    ({"banco": "vies", "limite": 1, "max_custo": 1e-05, "leitura_api": True, "core": True},
     [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "1e-05", "--leitura-api", "--core"]),
]


@pytest.mark.parametrize("valores, esperado", VALIDOS, ids=lambda v: _id(v))
def test_comando_matriz_da_busca_de_documentos(valores, esperado):
    antes = copy.deepcopy(valores)
    saida = PC.comando_matriz(BUS, valores)
    assert saida == esperado and type(saida) is list and all(type(x) is str for x in saida)
    assert valores == antes


@pytest.mark.parametrize("valores, esperado", VALIDOS, ids=lambda v: _id(v))
def test_comando_gerado_da_os_mesmos_valores_no_parser(valores, esperado):
    ns = main.construir_parser().parse_args(PC.comando_matriz(BUS, valores))
    assert ns.cmd == BUS and ns.banco == "vies" and ns.simulado is False
    assert ns.limite == valores.get("limite") and ns.ids == valores.get("ids")
    assert ns.max_custo == (None if valores.get("max_custo") is None else float(valores["max_custo"]))
    for k in ("leitura_api", "repetir_falhas", "doi_aberto", "core"):
        assert getattr(ns, k) is (valores.get(k) is True)


@pytest.mark.parametrize("valores", [
    {"banco": "vies", "limite": 1, "leitura_api": True, "core": True},
    {"banco": "vies", "limite": 1, "leitura_api": True, "max_custo": None, "doi_aberto": False},
    {"banco": "vies", "ids": [7], "leitura_api": True, "doi_aberto": True, "core": True},
], ids=_id)
def test_teto_obrigatorio_so_com_a_leitura_paga(valores):
    assert _erros(BUS, valores) == [T_MAX_OBRIGATORIO]


@pytest.mark.parametrize("leitura", [1, 1.0, "1", "True", [True]], ids=_id)
def test_leitura_que_nao_e_booleana_nao_exige_o_teto(leitura):
    """Só o verdadeiro booleano exige o teto: um 1 (igual a True em Python) dá só o erro da caixa."""
    assert _erros(BUS, {"banco": "vies", "limite": 1, "leitura_api": leitura, "core": True}) == [
        _booleano_texto("leitura_api", leitura)]


@pytest.mark.parametrize("leitura", ["ausente", None, False, True], ids=repr)
@pytest.mark.parametrize("max_custo", [0, 0.0, -1, True, False, float("nan"), float("inf"), "1", "0.5",
                                       EP.MAX_VALOR_USD + 1, G, [1], {"v": 1}], ids=_id)
def test_teto_invalido_tem_o_texto_da_triagem_com_ou_sem_leitura(max_custo, leitura):
    v = {"banco": "vies", "limite": 1, "max_custo": max_custo, "core": True}
    if leitura != "ausente":
        v["leitura_api"] = leitura
    assert _erros(BUS, v) == [T_MAX_CUSTO]


def test_teto_sem_leitura_segue_o_ajudante_unico(monkeypatch):
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: False)
    assert _erros(BUS, {"banco": "vies", "limite": 1, "max_custo": 0.5, "core": True}) == [T_MAX_CUSTO]


@pytest.mark.parametrize("modo", ["ausente", "None"])
def test_preencher_continua_com_teto_obrigatorio(modo):
    v = {"banco": "vies", "limite": 1, "doi_aberto": True}
    if modo == "None":
        v["max_custo"] = None
    assert _erros(PRE, v) == [f"--doi-aberto não vale para {PRE}", T_MAX_OBRIGATORIO]


@pytest.mark.parametrize("chave", ["doi_aberto", "core"])
@pytest.mark.parametrize("valor", [True, False, None, "x", pytest.param(G, id="G")], ids=_id)
def test_caixas_abertas_nao_valem_no_preencher(chave, valor):
    # o valor do campo do outro comando nem é conferido
    v = {"banco": "vies", "limite": 1, "max_custo": 0.5, chave: valor}
    assert _erros(PRE, v) == [f"--{chave.replace('_', '-')} não vale para {PRE}"]


@pytest.mark.parametrize("chave", ["doi_aberto", "core"])
@pytest.mark.parametrize("valor", [1, 0, "sim", "1", "True", [True], 1.0, ["1", "1"], pytest.param(G, id="G")], ids=_id)
def test_caixa_aberta_que_nao_e_booleana(chave, valor):
    assert _erros(BUS, {"banco": "vies", "limite": 1, chave: valor}) == [_booleano_texto(chave, valor)]


def test_ordem_dos_erros_com_as_caixas_abertas():
    v = {"core": "s", "doi_aberto": 1, "refazer": True, "x": 1, "ids": [0], "max_custo": 0, "repetir_falhas": 2,
         "leitura_api": "n", "banco": "real"}
    assert _erros(BUS, v) == [f"--refazer não vale para {BUS}",
                              "parâmetro desconhecido: 'x'",
                              "--banco inválido: 'real'; use um de: vies",
                              T_IDS,
                              T_MAX_CUSTO,
                              _booleano_texto("leitura_api", "n"),
                              _booleano_texto("repetir_falhas", 2),
                              _booleano_texto("doi_aberto", 1),
                              _booleano_texto("core", "s")]


@pytest.mark.parametrize("valores, erros", [
    ({}, [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS]),
    ({"core": True}, [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS]),
    ({"leitura_api": True, "core": True}, [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS, T_MAX_OBRIGATORIO]),
    ({"leitura_api": True, "doi_aberto": "s"},
     [T_BANCO_OBRIGATORIO, T_LIMITE_OU_IDS, T_MAX_OBRIGATORIO, _booleano_texto("doi_aberto", "s")]),
], ids=_id)
def test_obrigatorios_da_busca_de_documentos(valores, erros):
    assert _erros(BUS, valores) == erros


def test_chaves_do_preencher_em_ordem_com_as_caixas_abertas():
    v = {"core": True, "x": 1, "doi_aberto": None, "banco": "vies", "limite": 1, "max_custo": 0.5}
    assert _erros(PRE, v) == [f"--core não vale para {PRE}", "parâmetro desconhecido: 'x'",
                              f"--doi-aberto não vale para {PRE}"]


def test_teto_de_artigos_por_busca_e_constante_do_modulo():
    assert PC.MAX_ARTIGOS_POR_BUSCA == 100 and type(PC.MAX_ARTIGOS_POR_BUSCA) is int


@pytest.mark.parametrize("valores, esperado", [
    ({"banco": "vies", "limite": 100}, [BUS, "--banco", "vies", "--limite", "100"]),
    ({"banco": "vies", "limite": 100, "leitura_api": False, "core": True},
     [BUS, "--banco", "vies", "--limite", "100", "--core"]),
    ({"banco": "vies", "ids": list(range(1, 101)), "doi_aberto": True},
     [BUS, "--banco", "vies", "--ids", ",".join(str(i) for i in range(1, 101)), "--doi-aberto"]),
    ({"banco": "vies", "limite": 100, "max_custo": 0.5, "leitura_api": True},
     [BUS, "--banco", "vies", "--limite", "100", "--max-custo", "0.5", "--leitura-api"]),
    ({"banco": "vies", "ids": list(range(1, 101)), "max_custo": 0.5, "leitura_api": True, "core": True},
     [BUS, "--banco", "vies", "--ids", ",".join(str(i) for i in range(1, 101)), "--max-custo", "0.5", "--leitura-api",
      "--core"]),
    # o preencher não tem o limite de artigos (o teto de custo o limita)
    ({"banco": "vies", "limite": 101, "max_custo": 0.5}, None),
], ids=["limite-100", "limite-100-leitura-falsa", "ids-100", "limite-100-com-leitura", "ids-100-com-leitura",
        "preencher-101"])
def test_busca_de_documentos_aceita_ate_100_artigos(valores, esperado):
    if esperado is None:
        assert PC.comando_matriz(PRE, valores) == [PRE, "--banco", "vies", "--limite", "101", "--max-custo", "0.5"]
    else:
        assert PC.comando_matriz(BUS, valores) == esperado
    assert PC.MAX_ARTIGOS_POR_BUSCA == 100


@pytest.mark.parametrize("valores, erros", [
    ({"banco": "vies", "limite": 101}, [T_AMOSTRA]),
    ({"banco": "vies", "limite": MAXI, "core": True}, [T_AMOSTRA]),
    ({"banco": "vies", "limite": 101, "max_custo": 0.5}, [T_AMOSTRA]),
    ({"banco": "vies", "limite": 101, "max_custo": 0.5, "leitura_api": False}, [T_AMOSTRA]),
    ({"banco": "vies", "limite": 101, "leitura_api": None}, [T_AMOSTRA]),
    ({"banco": "vies", "ids": list(range(1, 102))}, [T_AMOSTRA]),
    ({"banco": "vies", "ids": list(range(1, 102)), "doi_aberto": True, "max_custo": 1.0}, [T_AMOSTRA]),
    # com a leitura paga e o teto, o limite de artigos vale do mesmo jeito
    ({"banco": "vies", "limite": 101, "max_custo": 0.5, "leitura_api": True}, [T_AMOSTRA]),
    ({"banco": "vies", "limite": MAXI, "max_custo": 0.5, "leitura_api": True, "core": True}, [T_AMOSTRA]),
    ({"banco": "vies", "ids": list(range(1, 102)), "max_custo": 0.5, "leitura_api": True}, [T_AMOSTRA]),
    ({"banco": "vies", "limite": 101, "leitura_api": True}, [T_AMOSTRA, T_MAX_OBRIGATORIO]),
    # leitura que não é booleana: o limite de artigos na fase dele, o erro da caixa no fim
    ({"banco": "vies", "limite": 101, "leitura_api": 1}, [T_AMOSTRA, "--leitura-api precisa ser verdadeiro ou falso: 1"]),
    ({"banco": "vies", "limite": 101, "leitura_api": "1", "max_custo": 0.5},
     [T_AMOSTRA, "--leitura-api precisa ser verdadeiro ou falso: '1'"]),
    # ids repetidos acima do limite: primeiro o repetido, depois o limite
    ({"banco": "vies", "ids": list(range(1, 101)) + [7]}, ["--ids: 7 repetido", T_AMOSTRA]),
    ({"banco": "vies", "ids": [5] + list(range(1, 101)) + [9], "max_custo": 0.5, "leitura_api": True},
     ["--ids: 5 repetido", "--ids: 9 repetido", T_AMOSTRA]),
    # um valor malformado fica só com o próprio texto
    ({"banco": "vies", "limite": 0}, [T_LIMITE]),
    ({"banco": "vies", "limite": "x"}, [T_LIMITE]),
    ({"banco": "vies", "limite": MAXI + 1}, [T_LIMITE]),
    ({"banco": "vies", "limite": 101.0}, [T_LIMITE]),
    ({"banco": "vies", "ids": list(range(1, 101)) + [0]}, [T_IDS]),
    ({"banco": "vies", "ids": list(range(1, 101)) + ["x"]}, [T_IDS]),
    # na ordem das fases: banco, limite/ids (com o limite de artigos), teto, caixas
    ({"banco": "real", "limite": 101, "max_custo": 0, "core": "s"},
     ["--banco inválido: 'real'; use um de: vies", T_AMOSTRA, T_MAX_CUSTO, "--core precisa ser verdadeiro ou falso: 's'"]),
], ids=lambda v: _id(v)[:70])
def test_busca_de_documentos_acima_de_100_artigos(valores, erros):
    assert PC.MAX_ARTIGOS_POR_BUSCA == 100
    assert _erros(BUS, valores) == erros


def test_limite_de_artigos_segue_a_constante(monkeypatch):
    monkeypatch.setattr(PC, "MAX_ARTIGOS_POR_BUSCA", 2)
    texto = "a busca de documentos vale para no máximo 2 artigos por execução"
    assert PC.comando_matriz(BUS, {"banco": "vies", "limite": 2}) == [BUS, "--banco", "vies", "--limite", "2"]
    assert _erros(BUS, {"banco": "vies", "limite": 3}) == [texto]
    assert _erros(BUS, {"banco": "vies", "ids": [1, 2, 3], "max_custo": 0.5, "leitura_api": True}) == [texto]


# ================================================================ B. pedido: forma canônica

ACEITOS = [
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--doi-aberto"],
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--core"],
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--doi-aberto", "--core"],
    [BUS, "--banco", "vies", "--limite", "1"],
    [BUS, "--banco", "vies", "--ids", "7", "--doi-aberto", "--core"],
    [BUS, "--banco", "vies", "--ids", "9,2,7", "--repetir-falhas", "--core"],
    [BUS, "--banco", "vies", "--limite", "2", "--max-custo", "1.5", "--leitura-api", "--repetir-falhas", "--doi-aberto",
     "--core"],
    [BUS, "--banco", "vies", "--limite", "100"],
    [BUS, "--banco", "vies", "--limite", "100", "--max-custo", "0.5", "--core"],
    [BUS, "--banco", "vies", "--limite", "100", "--max-custo", "0.5", "--leitura-api"],
    [BUS, "--banco", "vies", "--ids", ",".join(str(i) for i in range(1, 101)), "--doi-aberto"],
]


@pytest.mark.parametrize("literal", ACEITOS, ids=lambda v: " ".join(v)[:90])
def test_pedido_aceita_a_forma_canonica(literal):
    copia = list(literal)
    ns = main.validar_argumentos_do_pedido(copia)
    assert copia == literal
    assert isinstance(ns, argparse.Namespace) and ns.cmd == BUS and ns.banco == "vies" and ns.simulado is False
    for flag, k in (("--leitura-api", "leitura_api"), ("--repetir-falhas", "repetir_falhas"),
                    ("--doi-aberto", "doi_aberto"), ("--core", "core")):
        assert getattr(ns, k) is (flag in literal)
    assert ns.max_custo == (float(literal[literal.index("--max-custo") + 1]) if "--max-custo" in literal else None)


BASE_ACEITA = [BUS, "--banco", "vies", "--limite", "1", "--core"]


@pytest.mark.parametrize("argumentos", [
    [BUS, "--banco", "vies", "--limite", "1", "--leitura-api"],                          # leitura paga sem teto
    [BUS, "--banco", "vies", "--ids", "7", "--leitura-api", "--doi-aberto", "--core"],
    [BUS, "--banco", "vies", "--limite", "1", "--core", "--doi-aberto"],                 # fora da ordem dos campos
    [BUS, "--banco", "vies", "--limite", "1", "--core", "--max-custo", "0.5"],           # caixa antes do teto
    [BUS, "--banco", "vies", "--limite", "1", "--doi-aberto", "--repetir-falhas"],
    [BUS, "--banco", "vies", "--limite", "1", "--core", "--core"],                       # repetida
    [BUS, "--banco", "vies", "--limite", "1", "--cor"],                                  # abreviação de --core
    [BUS, "--banco", "vies", "--limite", "1", "--doi"],                                  # abreviação de --doi-aberto
    [BUS, "--banco", "vies", "--limite", "1", "--core", "--pausa", "1.0"],               # --pausa continua recusada
    [BUS, "--banco", "vies", "--limite", "1", "--pausa", "1.0"],
    [BUS, "--banco", "vies", "--limite", "1", "--core", "--simulado"],
    [BUS, "--banco", "vies", "--core"],                                                  # sem --limite nem --ids
    [BUS, "--limite", "1", "--core"],                                                    # sem --banco é o banco real
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "1", "--core"],             # canônico: 1.0
    [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--core"],
    [PRE, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--doi-aberto"],
    [PRE, "--banco", "vies", "--limite", "1"],                                           # o preencher exige o teto
    [BUS, "--banco", "vies", "--limite", "101"],                                         # acima de 100 artigos
    [BUS, "--banco", "vies", "--limite", "101", "--max-custo", "0.5", "--leitura-api", "--core"],
    [BUS, "--banco", "vies", "--limite", "101", "--core"],
    [BUS, "--banco", "vies", "--limite", "101", "--max-custo", "0.5", "--doi-aberto"],
    [BUS, "--banco", "vies", "--ids", ",".join(str(i) for i in range(1, 102))],
], ids=lambda v: " ".join(v)[:90])
def test_pedido_recusa_o_que_nao_e_a_forma_canonica(argumentos):
    main.validar_argumentos_do_pedido(list(BASE_ACEITA))                                 # a base com a caixa é aceita
    copia = list(argumentos)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(copia)
    assert str(e.value) == T_ARGS and copia == argumentos


def test_pedido_le_as_caixas_abertas_para_a_regra_unica(monkeypatch):
    vistos = []

    def recusa(cmd, valores):
        vistos.append((cmd, valores))
        raise ErroParametrosColeta(("recusado",))
    monkeypatch.setattr(PC, "comando_matriz", recusa)
    for argumentos in ([BUS, "--banco", "vies", "--ids", "7", "--doi-aberto", "--core"],
                       [BUS, "--banco", "vies", "--limite", "1", "--core"]):
        with pytest.raises(ValueError) as e:
            main.validar_argumentos_do_pedido(argumentos)
        assert str(e.value) == T_ARGS
    assert vistos == [(BUS, {"banco": "vies", "ids": [7], "doi_aberto": True, "core": True}),
                      (BUS, {"banco": "vies", "limite": 1, "core": True})]


# ================================================================ C. estimativa (sem fábrica)

@pytest.mark.parametrize("precos", [None, PRECOS], ids=["sem-precos", "com-precos"])
@pytest.mark.parametrize("argumentos", [
    [BUS, "--banco", "vies", "--limite", "1"],
    [BUS, "--banco", "vies", "--ids", "7", "--doi-aberto", "--core"],
    [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--core"],
    [BUS, "--banco", "vies", "--ids", "7,3", "--max-custo", "9.0", "--repetir-falhas", "--doi-aberto"],
], ids=lambda v: " ".join(v))
def test_estimativa_sem_leitura_paga_e_zero(sem_fabrica, monkeypatch, argumentos, precos):
    monkeypatch.setattr(main, "_precos_triagem", lambda: None if precos is None else dict(precos))
    est = main.estimativa_do_pedido(list(argumentos))
    assert est == Estimativa(None, 0, 0.0) and type(est.custo_maximo_usd) is float


def test_estimativa_com_leitura_paga_e_o_teto(sem_fabrica, monkeypatch):
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    argumentos = [BUS, "--banco", "vies", "--limite", "1", "--max-custo", "0.5", "--leitura-api", "--core"]
    assert main.estimativa_do_pedido(list(argumentos)) == Estimativa(None, 0, 0.5)
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido([BUS, "--banco", "vies", "--limite", "1", "--leitura-api", "--core"])
    assert str(e.value) == T_ARGS


# ================================================================ D. prévia da Nova execução

BASE = [BUS, "--banco", "vies"]


def _aceito():
    """O formulário mínimo da busca de documentos é lido: a recusa de cada linha vem do que ela muda, não do comando."""
    try:
        lido = ROTA._valores_do_formulario(FormData([("comando", BUS), ("ids", "7")]))
    except ValueError as e:
        pytest.fail(f"{BUS} recusado: {e}")
    assert lido == (BUS, {"banco": "vies", "ids": [7]})


@pytest.mark.parametrize("campos, args", [
    # o formulário do botão da ficha do artigo
    ([("ids", "7"), ("doi_aberto", "1"), ("core", "1")], ["--ids", "7", "--doi-aberto", "--core"]),
    ([("ids", "7")], ["--ids", "7"]),
    ([("ids", "9"), ("ids", "2"), ("ids", "7")], ["--ids", "9,2,7"]),                              # a ordem do formulário
    ([("ids", "07"), ("ids", " 3 ")], ["--ids", "7,3"]),                                            # aparado, sem zeros à esquerda
    ([("ids", str(MAXI))], ["--ids", str(MAXI)]),
    ([("ids", "7"), ("core", " 1 "), ("doi_aberto", "")], ["--ids", "7", "--core"]),
    ([("ids", "7"), ("repetir_falhas", "1"), ("doi_aberto", "1")], ["--ids", "7", "--repetir-falhas", "--doi-aberto"]),
    ([("ids", "7"), ("max_custo", "0,5"), ("core", "1")], ["--ids", "7", "--max-custo", "0.5", "--core"]),
    ([("ids", "7"), ("leitura_api", "1"), ("max_custo", " 2 ")], ["--ids", "7", "--max-custo", "2.0", "--leitura-api"]),
    ([("core", "1"), ("leitura_api", "1"), ("repetir_falhas", "1"), ("doi_aberto", "1"), ("max_custo", "1.5"), ("ids", "4")],
     ["--ids", "4", "--max-custo", "1.5", "--leitura-api", "--repetir-falhas", "--doi-aberto", "--core"]),
    ([("ids", "7"), ("max_custo", ""), ("leitura_api", "  ")], ["--ids", "7"]),
    ([("ids", str(i)) for i in range(1, 101)], ["--ids", ",".join(str(i) for i in range(1, 101))]),   # no máximo 100
], ids=lambda v: repr(v)[:70])
def test_previa_da_busca_de_documentos(pag, campos, args):
    esperado = BASE + args
    r = _postar(pag.cli, [("comando", BUS)] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert pag.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(pag.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (pag.ids["maria"], "aguardando_codigo", esperado, 0.015)
    assert f"<strong>{CODIGO}</strong>" in r.text


def test_previa_com_comando_aparado(pag):
    r = _postar(pag.cli, [("comando", f" {BUS} "), ("ids", "7"), ("core", "1")])
    assert r.status_code == 200 and pag.vistos == [BASE + ["--ids", "7", "--core"]]


def test_campos_de_outros_comandos_ignorados(pag):
    """Entram só ids, as quatro caixas e o teto: limite, banco e os campos dos outros cartões ficam de fora."""
    outros = [("limite", "5"), ("banco", "real"), ("termos", "ZZ9"), ("paginas", "0"), ("conjunto", "Z"), ("fonte", "web"),
              ("amostra", "x"), ("lote", "0"), ("semente", "-"), ("estratificar", "z"), ("refazer", "1"),
              ("sem_contexto", "1"), ("ufs", "PI"), ("tecnologias", "x"), ("perfil", "geral"), ("de", "r1"),
              ("so_sem_pagina", "1"), ("so_nao_classificadas", "1"), ("pausa", "0"), ("simulado", "1"), ("outro", "1")]
    r = _postar(pag.cli, [("comando", BUS), ("ids", "7"), ("doi_aberto", "1")] + outros)
    assert r.status_code == 200 and pag.vistos == [BASE + ["--ids", "7", "--doi-aberto"]]


@pytest.mark.parametrize("ids", [
    ["-1"], ["0"], ["000"], ["1.0"], ["abc"], ["1,2"], ["1 2"], ["+1"], [""], ["   "], ["١"], ["7", "x"], ["x", "7"],
    [str(MAXI + 1)], ["9" * 20], [str(i) for i in range(1, 102)],
], ids=lambda v: repr(v)[:40] if len(v) < 100 else f"{len(v)} valores")
def test_ids_fora_do_padrao_sao_formulario_invalido(pag, ids):
    _aceito()
    _recusado(pag, _postar(pag.cli, [("comando", BUS)] + [("ids", i) for i in ids] + [("core", "1")]),
              [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campo", ["ids", "doi_aberto", "core", "repetir_falhas", "leitura_api"])
def test_valor_longo_ou_arquivo_nos_campos_novos(pag, campo):
    _aceito()
    base = [("ids", "7")] if campo != "ids" else []
    _recusado(pag, _postar(pag.cli, [("comando", BUS)] + base + [(campo, "1" + " " * 100)]), [T_FORMULARIO_INVALIDO])
    dados = {"csrf": _csrf(pag.cli), "comando": BUS, **({"ids": "7"} if campo != "ids" else {})}
    r = pag.cli.post(URL, data=dados, files={campo: ("x.txt", b"1", "text/plain")}, follow_redirects=False)
    _recusado(pag, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campo", ["limite", "max_custo"])
def test_campo_lido_ou_nao_passa_pela_conferencia_geral(pag, campo):
    """A conferência de tipo e tamanho de todos os campos do formulário vem antes: um limite (não lido por este comando)
    ou um teto longo demais, ou enviado como arquivo, é formulário inválido."""
    _aceito()
    _recusado(pag, _postar(pag.cli, [("comando", BUS), ("ids", "7"), (campo, "1" + " " * 100)]), [T_FORMULARIO_INVALIDO])
    r = pag.cli.post(URL, data={"csrf": _csrf(pag.cli), "comando": BUS, "ids": "7"},
                     files={campo: ("x.txt", b"1", "text/plain")}, follow_redirects=False)
    _recusado(pag, r, [T_FORMULARIO_INVALIDO])
    r = _postar(pag.cli, [("comando", BUS), ("ids", "7"), (campo, "1" + " " * 99)])          # no limite do tamanho
    assert r.status_code == 200
    esperado = BASE + (["--ids", "7"] if campo == "limite" else ["--ids", "7", "--max-custo", "1.0"])
    assert pag.vistos == [esperado]


@pytest.mark.parametrize("livre", ["x", ""], ids=["texto", "vazio"])
def test_consultas_livres_nao_valem(pag, livre):
    _aceito()
    _recusado(pag, _postar(pag.cli, [("comando", BUS), ("ids", "7"), ("consultas_livres", livre)]), [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campos, motivos", [
    ([("ids", "7"), ("leitura_api", "1")], [T_MAX_OBRIGATORIO]),
    ([("ids", "7"), ("leitura_api", "1"), ("max_custo", "")], [T_MAX_OBRIGATORIO]),
    ([("ids", "7"), ("leitura_api", "1"), ("max_custo", "   ")], [T_MAX_OBRIGATORIO]),
    ([("ids", "7"), ("max_custo", "abc")], [T_MAX_CUSTO]),
    ([("ids", "7"), ("max_custo", "x" * 100)], [T_MAX_CUSTO]),                                    # no limite do tamanho
    ([("ids", "7"), ("max_custo", "1" * 11)], [T_MAX_CUSTO]),
    ([("ids", "7"), ("max_custo", "0")], [T_MAX_CUSTO]),
    ([("ids", "7"), ("max_custo", "1"), ("max_custo", "2")], [T_MAX_CUSTO]),
    ([("ids", "7"), ("doi_aberto", "sim")], [_booleano_texto("doi_aberto", "sim")]),
    ([("ids", "7"), ("core", "0")], [_booleano_texto("core", "0")]),
    ([("ids", "7"), ("core", "true")], [_booleano_texto("core", "true")]),
    ([("ids", "7"), ("core", "1"), ("core", " 1")], [_booleano_texto("core", ["1", "1"])]),
    ([("ids", "7"), ("repetir_falhas", "x")], [_booleano_texto("repetir_falhas", "x")]),
    ([("ids", "7"), ("leitura_api", "2")], [_booleano_texto("leitura_api", "2")]),               # sem exigir o teto
    ([("ids", "7"), ("ids", "7")], ["--ids: 7 repetido"]),
    ([("ids", "7"), ("ids", "3"), ("ids", "07")], ["--ids: 7 repetido"]),
    ([], [T_LIMITE_OU_IDS]),
    ([("limite", "5")], [T_LIMITE_OU_IDS]),                                                       # o limite não é lido
    ([("doi_aberto", "x"), ("leitura_api", "1")], [T_LIMITE_OU_IDS, T_MAX_OBRIGATORIO, _booleano_texto("doi_aberto", "x")]),
], ids=lambda v: repr(v)[:70])
def test_formulario_da_busca_de_documentos_invalido(pag, campos, motivos):
    _aceito()
    _recusado(pag, _postar(pag.cli, [("comando", BUS)] + campos), motivos)


def test_recusas_respondem_antes_da_concessao(demo, tmp_path):
    vistos = []
    cli, contas, ids, copia = _pagina(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa(), concessao=False)
    alvo = SimpleNamespace(copia=copia, vistos=vistos)
    _recusado(alvo, _postar(cli, [("comando", BUS), ("ids", "7"), ("leitura_api", "1")]), [T_MAX_OBRIGATORIO])
    _recusado(alvo, _postar(cli, [("comando", BUS), ("ids", "x")]), [T_FORMULARIO_INVALIDO])
    r = _postar(cli, [("comando", BUS), ("ids", "7"), ("core", "1")])
    assert r.status_code == 403 and vistos == [] and _pedidos(copia) == []      # válido, vale a regra da concessão


@pytest.mark.parametrize("triagem, estadual", [(False, False), (True, False), (False, True), (True, True)])
def test_leitura_do_formulario_sempre_aceita_o_comando(triagem, estadual):
    form = FormData([("comando", BUS), ("ids", "9"), ("ids", " 2 "), ("doi_aberto", "1"), ("core", "x"), ("repetir_falhas", ""),
                     ("leitura_api", "1"), ("max_custo", "0,25"), ("limite", "3")])
    assert ROTA._valores_do_formulario(form, aceita_triagem=triagem, aceita_estadual=estadual) == (
        BUS, {"banco": "vies", "ids": [9, 2], "doi_aberto": True, "core": "x", "leitura_api": True, "max_custo": 0.25})


def test_listagem_sem_custo_continua_so_do_download_e_da_classificacao(lst, monkeypatch):
    _aceito()
    _ok(lst)
    construidos = []
    monkeypatch.setattr(PC, "comando_matriz", lambda *a: construidos.append(a) or ["x"])
    _recusado_listagem(lst, _postar_listagem(lst.cli, [("comando", BUS), ("ids", "7"), ("core", "1")]),
                       [T_FORMULARIO_INVALIDO])
    assert construidos == []


def test_as_outras_previas_nao_mudam(pag):
    r = _postar(pag.cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2"), ("ids", "7"), ("core", "1")])
    assert r.status_code == 200
    r = _postar(pag.cli, [("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5"), ("ids", "7"),
                          ("doi_aberto", "1"), ("leitura_api", "1")])
    assert r.status_code == 200
    assert pag.vistos == [["busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "2"],
                          ["pipeline-uf", "--banco", "vies", "--ufs", "PI", "--limite", "2", "--max-custo", "0.5"]]


# ================================================================ E. leitores únicos da página

def test_a_previa_usa_a_regra_unica_do_construtor(pag, monkeypatch):
    vistos = []
    original = PC.comando_matriz

    def espia(cmd, valores):
        vistos.append((cmd, dict(valores)))
        return original(cmd, valores)
    monkeypatch.setattr(PC, "comando_matriz", espia)
    assert _postar(pag.cli, [("comando", BUS), ("ids", "7"), ("doi_aberto", "1"), ("core", "1")]).status_code == 200
    # a primeira chamada é a da página; a estimativa falsa confere o pedido pela mesma regra e a chama de novo
    assert vistos[0] == (BUS, {"banco": "vies", "ids": [7], "doi_aberto": True, "core": True})
    assert len(vistos) == 2 and vistos[1] == vistos[0]


def test_a_previa_segue_o_construtor(pag, monkeypatch):
    """A lista mostrada e gravada é a que o construtor devolve (e não uma forma montada à parte)."""
    monkeypatch.setattr(PC, "comando_matriz", lambda cmd, valores: [BUS, "--banco", "vies", "--limite", "3"])
    assert _postar(pag.cli, [("comando", BUS), ("ids", "7")]).status_code == 200
    assert pag.vistos == [[BUS, "--banco", "vies", "--limite", "3"]]


def test_as_caixas_passam_pelo_leitor_unico(pag, monkeypatch):
    original = ROTA._booleano_do_formulario
    nomes = []

    def espia(form, nome, valores):
        nomes.append(nome)
        r = original(form, nome, valores)
        valores[nome] = True                       # o leitor manda: a caixa aparece mesmo sem o campo
        return r
    monkeypatch.setattr(ROTA, "_booleano_do_formulario", espia)
    r = _postar(pag.cli, [("comando", BUS), ("ids", "7"), ("max_custo", "0,5")])
    assert r.status_code == 200
    assert sorted(nomes) == ["core", "doi_aberto", "leitura_api", "repetir_falhas"]
    assert pag.vistos == [BASE + ["--ids", "7", "--max-custo", "0.5", "--leitura-api", "--repetir-falhas", "--doi-aberto",
                                  "--core"]]


def test_o_teto_passa_pelo_leitor_unico(pag, monkeypatch):
    chamadas = []

    def leitor(form, valores):
        chamadas.append(1)
        valores["max_custo"] = 3.0
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario", leitor)
    r = _postar(pag.cli, [("comando", BUS), ("ids", "7"), ("max_custo", "0,5"), ("leitura_api", "1")])
    assert r.status_code == 200 and chamadas == [1]
    assert pag.vistos == [BASE + ["--ids", "7", "--max-custo", "3.0", "--leitura-api"]]
    pag.vistos.clear()
    chamadas.clear()
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario", lambda form, valores: chamadas.append(1))
    r = _postar(pag.cli, [("comando", BUS), ("ids", "8"), ("max_custo", "0,5")])
    assert r.status_code == 200 and chamadas == [1] and pag.vistos == [BASE + ["--ids", "8"]]


def test_os_ids_passam_pelo_inteiro_canonico(pag, monkeypatch):
    vistos = []
    monkeypatch.setattr(ROTA, "_inteiro_canonico", lambda t: vistos.append(t) or 5)
    r = _postar(pag.cli, [("comando", BUS), ("ids", "x"), ("ids", "y")])
    assert vistos == ["x", "y"]
    assert r.status_code == 400 and pag.vistos == []          # dois ids 5: o construtor acusa o repetido
    vistos.clear()
    monkeypatch.setattr(ROTA, "_inteiro_canonico", lambda t: vistos.append(t) or None)
    _recusado(pag, _postar(pag.cli, [("comando", BUS), ("ids", "7")]), [T_FORMULARIO_INVALIDO])
    assert vistos == ["7"]

