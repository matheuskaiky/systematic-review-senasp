"""Estimativa de custo de um pedido de execução paga, sem banco, sem rede e sem criar a fábrica (por onde passam as
chaves): `main.estimativa_do_pedido`
recebe a lista de argumentos que o painel montou, confere-a pela mesma regra do `executar-pedido`
(`main.validar_argumentos_do_pedido`) e conta as chamadas máximas com os mesmos termos, conjuntos, filtros e páginas
que `rodar` usaria, multiplicadas pelo preço por requisição do provedor configurado."""
import sys

import pytest

import config.settings as S
import main
from aplicacao import estimativa_coleta
from aplicacao.estimativa_coleta import Estimativa
from config import consultas as C

T_NAO_EXECUTADO = "O painel ainda não executa o comando {comando}; nada foi executado."
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_BANCO = "Execuções pagas pelo painel não existem neste banco."
RUN = "20261201_000000_abcdef"


@pytest.fixture(autouse=True)
def sem_banco_nem_adaptadores(request, monkeypatch):
    """A estimativa não abre o banco nem cria adaptadores (nenhuma chave, nenhuma rede). Os testes que rodam a CLI
    (com o ambiente de teste da CLI) usam a fábrica simulada de verdade."""
    if "ambiente_cli" in request.fixturenames:
        return
    def proibido(*a, **k):
        raise AssertionError("a estimativa não pode abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)


# ---------------------------------------------------------------- contas (preços da configuração atual)

@pytest.mark.parametrize("argumentos, esperado", [
    (["academico", "--banco", "vies", "--termos", "LA1", "LA2", "--paginas", "2"], Estimativa(4, 0, 0.0)),
    (["academico", "--banco", "vies", "--termos", "LA1"], Estimativa(3, 0, 0.0)),               # páginas: o padrão (3)
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "3"], Estimativa(3, 0, 0.0)),  # o máximo da configuração
    (["academico", "--banco", "vies"], Estimativa(45, 0, 0.0)),                                    # termos padrão do vies: 15 × 3
    (["academico", "--banco", "vies", "--termos"], Estimativa(45, 0, 0.0)),                       # lista vazia: os padrão, como em rodar
    (["academico", "--banco", "vies", "--termos", "LA1", "ZZ9", "--paginas", "1"], Estimativa(1, 0, 0.0)),  # id fora do banco não conta
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--idioma-resultados", "lang_pt"],
     Estimativa(1, 0, 0.0)),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A"], Estimativa(5, 0, 0.025)),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "B"], Estimativa(10, 0, 0.05)),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "A"], Estimativa(5, 0, 0.025)),   # repetido conta uma vez
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "3"], Estimativa(3, 0, 0.015)),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "20"], Estimativa(5, 0, 0.025)),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "C", "B", "--limite", "7"], Estimativa(7, 0, 0.035)),
])
def test_estimativa_pelos_precos_da_configuracao(argumentos, esperado):
    assert main.estimativa_do_pedido(list(argumentos)) == esperado


def test_nao_altera_a_lista_recebida():
    argumentos = ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "3"]
    copia = list(argumentos)
    main.estimativa_do_pedido(argumentos)
    assert argumentos == copia


# ---------------------------------------------------------------- preço e provedor lidos na hora

def test_preco_lido_do_provedor_configurado_na_hora(monkeypatch):
    monkeypatch.setitem(S.OPCOES, "perplexity_search", {**S.OPCOES["perplexity_search"], "preco_por_requisicao_usd": 0.01})
    monkeypatch.setitem(S.OPCOES, "serpapi_scholar", {"preco_por_requisicao_usd": 0.002})
    assert main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "A"]) == Estimativa(5, 0, 0.05)
    assert main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "2"]) == \
        Estimativa(2, 0, 0.004)


def test_provedor_trocado_na_configuracao(monkeypatch):
    monkeypatch.setitem(S.PROVEDORES, "busca_web", "serpapi_google")
    monkeypatch.setitem(S.OPCOES, "serpapi_google", {"preco_por_requisicao_usd": 0.02})
    assert main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "A"]) == Estimativa(5, 0, 0.1)


@pytest.mark.parametrize("opcoes", [
    {}, {"preco_por_requisicao_usd": None}, None,
    {"preco_por_requisicao_usd": "0.005"}, {"preco_por_requisicao_usd": False}, {"preco_por_requisicao_usd": True},
    {"preco_por_requisicao_usd": -0.005}, {"preco_por_requisicao_usd": float("nan")},
    {"preco_por_requisicao_usd": float("inf")}, {"preco_por_requisicao_usd": [0.005]},
    {"preco_por_requisicao_usd": 10 ** 10},
], ids=["vazio", "nulo", "sem-provedor", "texto", "falso", "verdadeiro", "negativo", "nan", "inf", "lista", "enorme"])
def test_sem_preco_conta_as_chamadas_e_deixa_o_custo_em_branco(monkeypatch, opcoes):
    if opcoes is None:
        monkeypatch.delitem(S.OPCOES, "perplexity_search")
    else:
        monkeypatch.setitem(S.OPCOES, "perplexity_search", opcoes)
    assert main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "A"]) == Estimativa(5, 0, None)


# ---------------------------------------------------------------- âncoras: as mesmas fontes de rodar

def test_usa_o_estimador_da_aplicacao_para_a_busca_academica(monkeypatch):
    vistos = []

    def falso(repo, nome_provedor, termos, filtros, paginas, retomar=None, preco_por_chamada_usd=None):
        vistos.append((repo, nome_provedor, [t.id for t in termos], filtros, paginas, retomar, preco_por_chamada_usd))
        return Estimativa(99, 0, 1.5)
    monkeypatch.setattr(estimativa_coleta, "estimar_academico", falso)
    r = main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA2", "LA1", "--paginas", "2",
                                   "--idioma-resultados", "lang_en"])
    assert r == Estimativa(99, 0, 1.5)
    assert len(vistos) == 1
    repo, provedor, termos, filtros, paginas, retomar, preco = vistos[0]
    assert repo is None and provedor == S.PROVEDORES["academico"] and retomar is None
    assert termos == ["LA1", "LA2"]                     # a ordem da configuração, como em rodar
    assert paginas == 2 and filtros.idioma_resultados == "lang_en"
    assert filtros.por_pagina == C.FILTROS_ACADEMICOS.por_pagina
    assert preco == S.OPCOES[S.PROVEDORES["academico"]]["preco_por_requisicao_usd"]


def test_sem_idioma_usa_os_filtros_academicos_da_configuracao(monkeypatch):
    vistos = []
    monkeypatch.setattr(estimativa_coleta, "estimar_academico",
                        lambda repo, nome_provedor, termos, filtros, paginas, **k: vistos.append(filtros) or Estimativa(0, 0, 0.0))
    main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1"])
    assert vistos == [C.FILTROS_ACADEMICOS]


def test_usa_o_estimador_da_aplicacao_para_a_literatura(monkeypatch):
    vistos = []

    def falso(repo, nome_provedor, conjuntos, filtros, limite=None, retomar=None, preco_por_chamada_usd=None):
        vistos.append((repo, nome_provedor, [(k, [t.id for t in ts]) for k, ts in conjuntos], filtros, limite, retomar,
                       preco_por_chamada_usd))
        return Estimativa(7, 0, 0.7)
    monkeypatch.setattr(estimativa_coleta, "estimar_literatura", falso)
    r = main.estimativa_do_pedido(["buscar-literatura", "--banco", "vies", "--conjunto", "B", "A", "B", "--limite", "4"])
    assert r == Estimativa(7, 0, 0.7)
    assert vistos == [(None, S.PROVEDORES["busca_web"],
                       [("B", [t.id for t in C.CONJUNTOS_LITERATURA["B"]]), ("A", [t.id for t in C.CONJUNTOS_LITERATURA["A"]])],
                       C.FILTROS_LITERATURA_WEB, 4, None, S.OPCOES[S.PROVEDORES["busca_web"]]["preco_por_requisicao_usd"])]


def test_termos_vem_da_mesma_fonte_que_rodar(monkeypatch):
    class T:
        def __init__(self, i):
            self.id = i
    monkeypatch.setattr(S, "termos_do_banco", lambda banco: [T("X1"), T("X2"), T("X3")] if banco == "vies" else [])
    vistos = []
    monkeypatch.setattr(estimativa_coleta, "estimar_academico",
                        lambda repo, nome_provedor, termos, filtros, paginas, **k: vistos.append([t.id for t in termos])
                        or Estimativa(0, 0, 0.0))
    main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "X3", "X1"])
    main.estimativa_do_pedido(["academico", "--banco", "vies"])
    assert vistos == [["X1", "X3"], ["X1", "X2", "X3"]]


def test_segue_a_validacao_unica_dos_argumentos(monkeypatch):
    vistos = []

    def falso(argumentos, vigente=None):
        vistos.append((list(argumentos), vigente))
        raise ValueError("recusado pela regra única")
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", falso)
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1"])
    assert str(e.value) == "recusado pela regra única"
    assert vistos == [(["academico", "--banco", "vies", "--termos", "LA1"], None)]


# ---------------------------------------------------------------- recusas (a mesma ordem do executar-pedido)

@pytest.mark.parametrize("argumentos, mensagem", [
    ([], T_ARGS),
    (("academico", "--banco", "vies"), T_ARGS),                                   # tupla, não lista
    ("academico --banco vies", T_ARGS),
    (None, T_ARGS),
    ([1], T_ARGS),
    (["academico", None], T_ARGS),
    (["academico", "--banco", b"vies"], T_ARGS),
    (["indexar-embeddings", "--banco", "vies", "--limite", "1"], T_NAO_EXECUTADO.format(comando="indexar-embeddings")),
    (["matriz-metadados", "--banco", "vies", "--limite", "1"], T_NAO_EXECUTADO.format(comando="matriz-metadados")),
    (["executar-pedido", "--pedido", "1"], T_NAO_EXECUTADO.format(comando="executar-pedido")),
    (["--banco", "vies", "academico"], T_NAO_EXECUTADO.format(comando="--banco")),
    (["matriz-metadados", "--simulado"], T_NAO_EXECUTADO.format(comando="matriz-metadados")),   # comando antes de tudo
    (["academico", "--banco", "vies", "--paginas", "x"], T_ARGS),
    (["academico", "--banco", "vies", "--paginas", "0"], T_ARGS),                     # páginas: só de 1 ao máximo
    (["academico", "--banco", "vies", "--paginas", "-1"], T_ARGS),
    (["academico", "--banco", "vies", "--paginas", "4"], T_ARGS),
    (["academico", "--banco", "vies", "--paginas", "1000000000000"], T_ARGS),
    (["academico", "--banco", "real", "--paginas", "4"], T_ARGS),                     # páginas antes do banco
    (["academico", "--banco", "vies", "--pedido", "1"], T_ARGS),
    (["academico", "--banco", "vies", "-h"], T_ARGS),
    (["buscar-literatura", "--banco", "vies"], T_ARGS),                                # --conjunto obrigatório
    (["buscar-literatura", "--banco", "vies", "--conjunto", "Z"], T_ARGS),
    (["academico", "--banco", "vies", "--simulado"], T_ARGS),
    (["academico", "--banco", "vies", "--sim"], T_ARGS),                               # abreviação também é simulado
    (["academico", "--banco", "vies", "--retomar", RUN], T_ARGS),
    (["academico", "--banco", "vies", "--ret", RUN], T_ARGS),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--retomar", RUN], T_ARGS),
    (["academico", "--banco", "real", "--simulado"], T_ARGS),                          # simulado antes do banco
    (["academico", "--banco", "real", "--retomar", RUN], T_ARGS),                      # retomar antes do banco
    (["academico", "--banco", "real", "--termos", "T01"], T_BANCO),
    (["academico"], T_BANCO),                                                          # sem --banco vale o real
    (["buscar-literatura", "--conjunto", "A"], T_BANCO),
])
def test_recusas_com_a_mensagem_exata(argumentos, mensagem, capsys):
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(argumentos)
    assert str(e.value) == mensagem
    with pytest.raises(ValueError) as e2:
        main.validar_argumentos_do_pedido(argumentos)
    assert str(e2.value) == mensagem


class Texto(str):
    pass


def test_aceita_subclasse_de_texto():
    argumentos = [Texto(x) for x in ["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "3"]]
    assert main.estimativa_do_pedido(argumentos) == Estimativa(3, 0, 0.015)


def test_o_maximo_de_paginas_vem_da_configuracao(monkeypatch):
    monkeypatch.setattr(C, "MAX_PAGINAS_ACADEMICO", 5)
    assert main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "5"]) == \
        Estimativa(5, 0, 0.0)
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "6"])
    assert str(e.value) == T_ARGS


# ---------------------------------------------------------------- rodar usa os mesmos ajudantes

def _espiar(monkeypatch, nome, vistos):
    original = getattr(main, nome)

    def espiao(*a, **k):
        vistos.append(nome)
        return original(*a, **k)
    monkeypatch.setattr(main, nome, espiao)


@pytest.mark.parametrize("argumentos, ajudantes", [
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"], ["_filtros_academicos", "_termos_da_execucao"]),
    (["academico", "--banco", "vies"], ["_filtros_academicos", "_termos_da_execucao"]),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"], ["_conjuntos_da_execucao"]),
])
def test_estimativa_usa_os_mesmos_ajudantes(monkeypatch, argumentos, ajudantes):
    vistos = []
    for nome in ("_termos_da_execucao", "_filtros_academicos", "_conjuntos_da_execucao"):
        _espiar(monkeypatch, nome, vistos)
    main.estimativa_do_pedido(argumentos)
    assert sorted(vistos) == ajudantes


@pytest.mark.parametrize("argv, ajudantes", [
    (["academico", "--simulado", "--termos", "T01", "--paginas", "1"], ["_termos_da_execucao", "_filtros_academicos"]),
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1", "--idioma-resultados", "lang_pt"],
     ["_termos_da_execucao", "_filtros_academicos"]),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"],
     ["_conjuntos_da_execucao", "_termos_da_execucao"]),              # rodar resolve os termos em todo comando
])
def test_rodar_usa_os_mesmos_ajudantes(ambiente_cli, monkeypatch, argv, ajudantes):
    monkeypatch.delenv("CLOUD_RUN_EXECUTION", raising=False)
    monkeypatch.delenv("DB_BACKEND", raising=False)
    monkeypatch.delenv("BRUTO_GCS_BUCKET", raising=False)
    # o banco vies não aceita --simulado: os adaptadores simulados entram pela fábrica (nenhuma rede)
    from adaptadores import simulados
    from composicao import Fabrica
    monkeypatch.setattr(Fabrica, "academico", property(lambda self: simulados.POR_PORTA["academico"]()))
    monkeypatch.setattr(Fabrica, "busca_web", property(lambda self: simulados.POR_PORTA["busca_web"]()))
    vistos = []
    for nome in ("_termos_da_execucao", "_filtros_academicos", "_conjuntos_da_execucao"):
        _espiar(monkeypatch, nome, vistos)
    monkeypatch.setattr(sys, "argv", ["main.py", *argv])
    main.main()
    assert sorted(set(vistos)) == sorted(ajudantes)


@pytest.mark.parametrize("argumentos, cmd, banco", [
    (["academico", "--banco", "vies", "--termos", "LA1", "--paginas", "1"], "academico", "vies"),
    (["buscar-literatura", "--banco", "vies", "--conjunto", "A", "--limite", "1"], "buscar-literatura", "vies"),
])
def test_validacao_devolve_os_argumentos_lidos_pela_cli(argumentos, cmd, banco):
    ns = main.validar_argumentos_do_pedido(list(argumentos))
    esperado = main.construir_parser().parse_args(list(argumentos))
    assert vars(ns) == vars(esperado) and ns.cmd == cmd and ns.banco == banco
