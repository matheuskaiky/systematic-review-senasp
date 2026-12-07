"""Pedido pago das etapas estaduais `baixar`, `classificar` e `pipeline-uf` no banco `vies`: a lista de argumentos só é
aceita na forma canônica que `dominio.parametros_coleta.comando_estadual` produz; `classificar` e `pipeline-uf` exigem
`--max-custo` (o teto da classificação, conferido pela mesma regra da triagem); a estimativa dá o custo máximo sem abrir o
banco nem a rede, e a conferência dos preços e do máximo de tokens do classificador mora num ajudante único de `main`,
usado pela estimativa e por `rodar`."""
import argparse
import copy

import pytest

import config.settings as S
import main
from aplicacao import estimativa_coleta
from aplicacao.estimativa_coleta import Estimativa
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from dominio.parametros_coleta import ErroParametrosColeta, OpcoesEstadual, OpcoesTriagem, comando_estadual, comando_triagem
from test_classificacao_teto_custo import _capturar_executar, _download, _n_execucoes, _rodar, cli  # noqa: F401

T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
T_SEM_PRECO = ("--max-custo exige os preços por milhão de tokens e o máximo de tokens de saída do classificador "
               "em config/settings.py.")
T_MAX_CUSTO = f"--max-custo precisa ser um número maior que 0 e no máximo {EP.MAX_VALOR_USD}"
MAXI = 9223372036854775807
R1, R2 = "20261201_101500_a1b2c3", "20261202_080000_ffffff"
BW, BX, CL, PU = "busca-web", "baixar", "classificar", "pipeline-uf"
TEC = "reconhecimento_facial"
OP = OpcoesEstadual(bancos=("real", "vies"), ufs=("PI", "CE", "SP"), tecnologias=("reconhecimento_facial", "drones"),
                    perfis=("oficial", "geral"))
OP_TRIAGEM = OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
PRECOS = {"entrada": 1.0, "saida": 2.0}
G = 10 ** 10000


def _id(v):
    """Identificador legível de um caso (inteiros gigantes não têm repr)."""
    return "10**10000" if v is G else repr(v)[:60]


def _b(**k):
    """Valores mínimos válidos de cada comando, mais `k`."""
    return {"banco": "vies", "ufs": ["PI"], "limite": 1, **k}


def _erros(cmd, valores, opcoes=OP):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_estadual(cmd, valores, opcoes)
    assert valores == antes and str(e.value) == "\n".join(e.value.erros)
    return list(e.value.erros)


@pytest.fixture
def sem_fabrica(monkeypatch):
    """A estimativa não abre a fábrica (nenhuma chave, nenhuma rede)."""
    def proibido(*a, **k):
        raise AssertionError("a estimativa não pode abrir a fábrica")
    monkeypatch.setattr(main, "Fabrica", proibido)


# ================================================================ 1. lista dos comandos executáveis

def test_as_tres_etapas_estaduais_entram_na_lista_na_ordem():
    assert EP.COMANDOS_EXECUTAVEIS_POR_PEDIDO == ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                                  "baixar", "classificar", "pipeline-uf",
                                                  "matriz-buscar-documentos", "matriz-preencher", "indexar-embeddings")


# ================================================================ 2. comando_estadual com max_custo

@pytest.mark.parametrize("cmd, valores, esperado", [
    (CL, _b(de=[R1], max_custo=0.5), [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5"]),
    (PU, _b(auditoria=3, max_custo=2), [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--auditoria", "3",
                                        "--max-custo", "2.0"]),                                    # inteiro vira 2.0
    (PU, _b(max_custo=1.5), [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--max-custo", "1.5"]),  # sem auditoria
    (PU, _b(auditoria=0, max_custo=1.5), [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--auditoria", "0",
                                          "--max-custo", "1.5"]),
    (PU, _b(tecnologias=[TEC], perfil="geral", max_custo=0.25, retomar=R2),
     [PU, "--banco", "vies", "--ufs", "PI", "--tecnologias", TEC, "--perfil", "geral", "--limite", "1",
      "--max-custo", "0.25", "--retomar", R2]),
    (CL, _b(de=[R1], max_custo=0.5, so_nao_classificadas=True),
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5", "--so-nao-classificadas"]),
    (CL, _b(de=[R1], max_custo=0.5, so_nao_classificadas=True, listar=True),
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5", "--so-nao-classificadas",
      "--listar"]),
    (CL, _b(de=[R1], max_custo=0.5, retomar=R2),
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5", "--retomar", R2]),
    (CL, _b(de=[R1], max_custo=EP.MAX_VALOR_USD),
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "1000000000.0"]),   # o máximo
    (CL, _b(de=[R1], max_custo=1e-05), [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1",
                                        "--max-custo", "1e-05"]),
], ids=repr)
def test_max_custo_emitido_depois_da_auditoria(cmd, valores, esperado):
    antes = copy.deepcopy(valores)
    assert comando_estadual(cmd, valores, OP) == esperado and valores == antes


@pytest.mark.parametrize("cmd, valores", [
    (CL, _b(de=[R1])),
    (PU, _b(auditoria=2)),
])
@pytest.mark.parametrize("modo", ["ausente", "None"])
def test_max_custo_ausente_ou_none_nao_gera_bandeira(cmd, valores, modo):
    v = dict(valores) if modo == "ausente" else {**valores, "max_custo": None}
    saida = comando_estadual(cmd, v, OP)
    assert "--max-custo" not in saida and saida == comando_estadual(cmd, dict(valores), OP)


@pytest.mark.parametrize("cmd", [CL, PU])
@pytest.mark.parametrize("max_custo", [0, 0.0, -1, -0.01, True, False, float("nan"), float("inf"), float("-inf"), "1",
                                       "0.5", EP.MAX_VALOR_USD + 1, EP.MAX_VALOR_USD + 0.5, G, [1], {"v": 1}],
                         ids=_id)
def test_max_custo_invalido_tem_o_texto_da_triagem(cmd, max_custo):
    v = _b(max_custo=max_custo, **({"de": [R1]} if cmd == CL else {}))
    assert _erros(cmd, v) == [T_MAX_CUSTO]


def test_texto_do_max_custo_invalido_e_o_mesmo_da_triagem():
    with pytest.raises(ErroParametrosColeta) as e:
        comando_triagem({"fonte": "artigos", "amostra": 1, "max_custo": 0}, OP_TRIAGEM)
    assert e.value.erros == (T_MAX_CUSTO,)


@pytest.mark.parametrize("valor", [0.5, 0, -1, True, "x", None])
@pytest.mark.parametrize("cmd, extra", [(BX, {"de": [R1]}), (BW, {})])
def test_max_custo_nao_vale_para_baixar_nem_busca_web(cmd, extra, valor):
    # só o erro do campo que não vale: o valor nem é conferido (como os outros campos fora do comando)
    assert _erros(cmd, _b(max_custo=valor, **extra)) == [f"--max-custo não vale para {cmd}"]


def test_posicao_do_erro_do_max_custo_no_pipeline_uf():
    v = {"retomar": "x", "max_custo": 0, "auditoria": -1, "limite": 0, "banco": "vies", "ufs": ["PI"]}
    assert _erros(PU, v) == [f"--limite precisa ser um inteiro de 1 a {MAXI}",
                             f"--auditoria precisa ser um inteiro de 0 a {MAXI}",
                             T_MAX_CUSTO,
                             "--retomar inválido: 'x'"]


def test_posicao_do_erro_do_max_custo_na_classificacao():
    v = {"retomar": "x", "listar": 1, "so_nao_classificadas": 1, "max_custo": -1, "limite": 0, "banco": "vies",
         "de": [R1], "ufs": ["PI"]}
    assert _erros(CL, v) == [f"--limite precisa ser um inteiro de 1 a {MAXI}",
                             T_MAX_CUSTO,
                             "--so-nao-classificadas precisa ser verdadeiro ou falso: 1",
                             "--listar precisa ser verdadeiro ou falso: 1",
                             "--retomar inválido: 'x'"]


# ================================================================ 3. ajudante único da validade do max_custo

@pytest.mark.parametrize("valor, esperado", [
    (0.5, True), (1, True), (EP.MAX_VALOR_USD, True), (5e-324, True),
    (0, False), (0.0, False), (-1, False), (True, False), (float("nan"), False), (float("inf"), False),
    ("1", False), (None, False), (EP.MAX_VALOR_USD + 1, False), (G, False),
], ids=_id)
def test_ajudante_max_custo_valido(valor, esperado):
    assert PC._max_custo_valido(valor) is esperado


def test_ajudante_segue_o_valor_usd_valido_e_recusa_zero(monkeypatch):
    monkeypatch.setattr(EP, "valor_usd_valido", lambda v: True)
    assert PC._max_custo_valido(-5) is True
    assert PC._max_custo_valido(0) is False


def test_triagem_e_estadual_seguem_o_ajudante_recusando(monkeypatch):
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: False)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_triagem({"fonte": "artigos", "amostra": 1, "max_custo": 0.5}, OP_TRIAGEM)
    assert e.value.erros == (T_MAX_CUSTO,)
    assert _erros(CL, _b(de=[R1], max_custo=0.5)) == [T_MAX_CUSTO]
    assert _erros(PU, _b(max_custo=0.5)) == [T_MAX_CUSTO]


def test_triagem_e_estadual_seguem_o_ajudante_aceitando(monkeypatch):
    monkeypatch.setattr(PC, "_max_custo_valido", lambda v: True)
    assert comando_triagem({"fonte": "artigos", "amostra": 1, "max_custo": 0}, OP_TRIAGEM)[-2:] == ["--max-custo", "0.0"]
    assert comando_estadual(CL, _b(de=[R1], max_custo=0), OP)[-2:] == ["--max-custo", "0.0"]
    assert comando_estadual(PU, _b(max_custo=0), OP)[-2:] == ["--max-custo", "0.0"]


# ================================================================ 4. pedido: aceitos na forma canônica

ACEITOS = [
    (BX, {"de": [R1], "ufs": ["PI"], "limite": 1},
     [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1"]),
    (BX, {"de": [R1], "ufs": ["PI"], "limite": 1, "auditoria": 2, "so_sem_pagina": True},
     [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--auditoria", "2", "--so-sem-pagina"]),
    (BX, {"de": [R2, R1], "ufs": ["SP", "PI"], "limite": MAXI},
     [BX, "--banco", "vies", "--de", R2, R1, "--ufs", "SP", "PI", "--limite", str(MAXI)]),
    (CL, {"de": [R1, R2], "ufs": ["PI"], "limite": 3, "max_custo": 0.5},
     [CL, "--banco", "vies", "--de", R1, R2, "--ufs", "PI", "--limite", "3", "--max-custo", "0.5"]),
    (CL, {"de": [R1], "ufs": ["PI"], "limite": 3, "max_custo": 0.5, "so_nao_classificadas": True},
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "3", "--max-custo", "0.5", "--so-nao-classificadas"]),
    (CL, {"de": [R1], "ufs": ["PI"], "limite": 1, "max_custo": 1e-05},
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "1e-05"]),
    (CL, {"de": [R1], "ufs": ["PI"], "limite": 1, "max_custo": 1000000000.0},
     [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "1000000000.0"]),
    (PU, {"ufs": ["PI", "SP"], "tecnologias": [TEC], "perfil": "oficial", "limite": 2, "auditoria": 1, "max_custo": 1.5},
     [PU, "--banco", "vies", "--ufs", "PI", "SP", "--tecnologias", TEC, "--perfil", "oficial", "--limite", "2",
      "--auditoria", "1", "--max-custo", "1.5"]),
    (PU, {"ufs": ["PI"], "limite": 1, "max_custo": 2.0},
     [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--max-custo", "2.0"]),
]


@pytest.mark.parametrize("cmd, valores, literal", ACEITOS, ids=lambda v: repr(v)[:60])
def test_pedido_aceita_a_forma_canonica(cmd, valores, literal):
    canonico = comando_estadual(cmd, {"banco": "vies", **valores}, main.opcoes_estadual_do_pedido())
    assert canonico == literal
    copia = list(literal)
    ns = main.validar_argumentos_do_pedido(copia)
    assert copia == literal
    assert isinstance(ns, argparse.Namespace) and ns.cmd == cmd and ns.banco == "vies"
    assert ns.ufs == valores["ufs"] and ns.limite == valores["limite"] and ns.simulado is False and ns.retomar is None
    assert ns.auditoria == valores.get("auditoria", 0)
    if cmd in (BX, CL):
        assert ns.de == valores["de"] and ns.listar is False
    if cmd in (CL, PU):
        assert ns.max_custo == float(valores["max_custo"])
    if cmd == BX:
        assert ns.so_sem_pagina is bool(valores.get("so_sem_pagina"))
    if cmd == CL:
        assert ns.so_nao_classificadas is bool(valores.get("so_nao_classificadas"))
    if cmd == PU:
        assert ns.tecnologias == valores.get("tecnologias") and ns.perfil == valores.get("perfil")


# ================================================================ 5. pedido: recusados

def _bx(*resto):
    return [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", *resto]


def _cl(*resto):
    return [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5", *resto]


def _pu(*resto):
    return [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5", *resto]


@pytest.mark.parametrize("argumentos", [
    # bandeiras que o pedido não carrega
    _bx("--listar"),
    _cl("--listar"),
    _bx("--simulado"),
    _cl("--simulado"),
    _pu("--simulado"),
    _bx("--retomar", R2),
    _cl("--retomar", R2),
    _pu("--retomar", R2),
    _bx("--urls", "5"),
    _cl("--urls", "5"),
    _bx("--so-falha", "erro_de_rede"),
    _bx("--termos", "T01"),
    _pu("--termos", "T01"),
    _bx("--paginas", "1"),
    _pu("--paginas", "1"),
    _bx("--idioma-resultados", "lang_pt"),
    _pu("--idioma-resultados", "lang_pt"),
    _bx("--auditoria", "0"),                                                     # o padrão escrito: fora da forma canônica
    _pu("--auditoria", "0"),
    _cl("--auditoria", "2"),                                                     # classificar não toma --auditoria
    _bx("--perfil", "oficial"),                                                  # baixar não toma --perfil
    _cl("--perfil", "oficial"),
    _pu("--de", R1),                                                             # pipeline-uf não toma --de
    # ordem e grafia diferentes da forma canônica
    [BX, "--banco", "vies", "--ufs", "PI", "--de", R1, "--limite", "1"],          # --ufs antes de --de
    [BX, "--de", R1, "--banco", "vies", "--ufs", "PI", "--limite", "1"],          # --banco depois
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--max-custo", "0.5", "--limite", "1"],
    [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5", "--auditoria", "1"],
    _bx("--so-sem-pagina", "--auditoria", "2"),
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "1"],      # canônico: 1.0
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.50"],
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "1e0"],
    [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--max-custo", "2"],
    [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "01"],
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "01", "--max-custo", "0.5"],
    [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--auditoria", "02"],
    [BX, "--banco", "vies", "--de", R1, R1, "--ufs", "PI", "--limite", "1"],      # --de repetida
    [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "PI", "--limite", "1"],    # UF repetida
    # --max-custo obrigatório em classificar e pipeline-uf; não existe em baixar
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1"],
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--so-nao-classificadas"],
    [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1"],
    [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--auditoria", "1"],
    _bx("--max-custo", "0.5"),
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "1000000001.0"],  # acima do máximo
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0"],
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "nan"],
    [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "inf"],
    # obrigatórios ausentes e valores inválidos
    [BX, "--banco", "vies", "--ufs", "PI", "--limite", "1"],                     # sem --de
    [CL, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5"],
    [BX, "--banco", "vies", "--de", R1, "--limite", "1"],                        # sem --ufs
    [PU, "--banco", "vies", "--limite", "1", "--max-custo", "0.5"],
    [BX, "--banco", "vies", "--de", R1, "--ufs", "PI"],                          # sem --limite
    [PU, "--banco", "vies", "--ufs", "PI", "--max-custo", "0.5"],
    [BX, "--banco", "vies", "--de", R1, "--ufs", "XX", "--limite", "1"],         # UF desconhecida
    [PU, "--banco", "vies", "--ufs", "XX", "--limite", "1", "--max-custo", "0.5"],
    [BX, "--banco", "vies", "--de", "x", "--ufs", "PI", "--limite", "1"],        # execução inválida
    [CL, "--banco", "vies", "--de", "x", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5"],
    [PU, "--banco", "vies", "--ufs", "PI", "--tecnologias", "x", "--limite", "1", "--max-custo", "0.5"],
    [PU, "--banco", "vies", "--ufs", "PI", "--perfil", "x", "--limite", "1", "--max-custo", "0.5"],
    [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "0"],
    # outro banco: sem --banco é o banco real
    [BX, "--banco", "real", "--de", R1, "--ufs", "PI", "--limite", "1"],
    [CL, "--banco", "real", "--de", R1, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5"],
    [PU, "--banco", "real", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5"],
    [BX, "--de", R1, "--ufs", "PI", "--limite", "1"],
    [PU, "--ufs", "PI", "--limite", "1", "--max-custo", "0.5"],
], ids=lambda v: " ".join(v)[:90])
def test_pedido_recusa_o_que_nao_e_a_forma_canonica(argumentos):
    copia = list(argumentos)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(copia)
    assert str(e.value) == T_ARGS and copia == argumentos


def test_pedido_valido_passa_primeiro_pela_regra_unica(monkeypatch):
    """A recusa do `comando_estadual` vira o texto dos argumentos recusados, e ele recebe os valores lidos do pedido."""
    vistos = []

    def recusa(cmd, valores, opcoes):
        vistos.append((cmd, valores, opcoes))
        raise ErroParametrosColeta(("recusado",))
    monkeypatch.setattr(PC, "comando_estadual", recusa)
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(_cl("--so-nao-classificadas"))
    assert str(e.value) == T_ARGS
    assert vistos == [(CL, {"banco": "vies", "de": [R1], "ufs": ["PI"], "limite": 1, "max_custo": 0.5,
                            "so_nao_classificadas": True}, main.opcoes_estadual_do_pedido())]


# ================================================================ 6. ajudante único do teto da classificação

@pytest.mark.parametrize("opcoes, tokens", [({"max_tokens_saida": 321}, 321), ({"max_tokens": 77}, 77)],
                         ids=["max_tokens_saida", "max_tokens"])
def test_teto_da_classificacao_valido(monkeypatch, opcoes, tokens):
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    monkeypatch.setattr(main, "_opcoes_llm", lambda: dict(opcoes))
    assert main._teto_da_classificacao() == (PRECOS, tokens)


@pytest.mark.parametrize("precos, opcoes", [
    (None, {"max_tokens_saida": 100}),
    ({"entrada": float("nan"), "saida": 2.0}, {"max_tokens_saida": 100}),
    ({"entrada": 1.0, "saida": -1.0}, {"max_tokens_saida": 100}),
    ({"entrada": True, "saida": 2.0}, {"max_tokens_saida": 100}),
    ({"entrada": 1.0, "saida": "2.0"}, {"max_tokens_saida": 100}),
    ({"entrada": 1.0}, {"max_tokens_saida": 100}),
    (PRECOS, {}),
    (PRECOS, {"max_tokens_saida": True}),
    (PRECOS, {"max_tokens_saida": 0}),
    (PRECOS, {"max_tokens_saida": "4096"}),
    (PRECOS, {"max_tokens_saida": None, "max_tokens": 4096}),
    (PRECOS, {"max_tokens": 0}),
], ids=repr)
def test_teto_da_classificacao_invalido(monkeypatch, precos, opcoes):
    monkeypatch.setattr(main, "_precos_triagem", lambda: None if precos is None else dict(precos))
    monkeypatch.setattr(main, "_opcoes_llm", lambda: dict(opcoes))
    assert main._teto_da_classificacao() is None


def test_rodar_recusa_quando_o_ajudante_recusa(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    monkeypatch.setattr(main, "_opcoes_llm", lambda: {"max_tokens_saida": 100})
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: None)
    antes = _n_execucoes(cli)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--max-custo", "0.5")
    assert e.value.code == T_SEM_PRECO == main.M_MAX_CUSTO_SEM_PRECO
    assert _n_execucoes(cli) == antes


def test_pipeline_uf_recusa_quando_o_ajudante_recusa(cli, monkeypatch):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: None)
    with pytest.raises(SystemExit) as e:
        _rodar(monkeypatch, "pipeline-uf", "--simulado", "--ufs", "PI", "--limite", "1", "--max-custo", "0.5")
    assert e.value.code == T_SEM_PRECO
    assert _n_execucoes(cli) == 0


def test_rodar_usa_os_precos_e_tokens_do_ajudante(cli, monkeypatch):
    dl = _download(cli, monkeypatch)
    precos = {"entrada": 3.0, "saida": 4.0}
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: (precos, 55))
    recebidos = _capturar_executar(monkeypatch)
    _rodar(monkeypatch, "classificar", "--simulado", "--de", dl, "--max-custo", "0.5")
    assert len(recebidos) == 1
    kw = recebidos[0]
    assert kw["max_custo_usd"] == 0.5 and kw["precos"] == precos and kw["tokens_saida_max"] == 55


# ================================================================ 7. estimativa (sem banco, sem rede, sem fábrica)

def _preco_web(monkeypatch, preco):
    provedor = S.PROVEDORES["busca_web"]
    monkeypatch.setitem(S.OPCOES, provedor, {**S.OPCOES[provedor], "preco_por_requisicao_usd": preco})


def _web(argumentos, preco):
    ns = main.construir_parser().parse_args(list(argumentos))
    consultas = main._consultas_busca_web(ns)
    assert consultas                                                  # o exemplo precisa ter ao menos uma consulta
    return estimativa_coleta.estimar_busca_web(consultas, ns.limite, preco_por_chamada_usd=preco)


@pytest.mark.parametrize("argumentos", [
    _bx(),
    [BX, "--banco", "vies", "--de", R1, R2, "--ufs", "PI", "SP", "--limite", "50", "--auditoria", "2", "--so-sem-pagina"],
], ids=repr)
def test_estimativa_do_baixar_e_zero(sem_fabrica, monkeypatch, argumentos):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: None)
    _preco_web(monkeypatch, None)
    assert main.estimativa_do_pedido(list(argumentos)) == Estimativa(chamadas_maximas=0, ja_feitas=0, custo_maximo_usd=0.0)


def test_estimativa_da_classificacao_e_o_teto(sem_fabrica, monkeypatch):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: (dict(PRECOS), 100))
    argumentos = [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "3", "--max-custo", "0.5"]
    est = main.estimativa_do_pedido(list(argumentos))
    assert est == Estimativa(3, 0, 0.5) and isinstance(est.custo_maximo_usd, float)


def test_estimativa_da_classificacao_sem_teto_valido_e_none(sem_fabrica, monkeypatch):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: None)
    argumentos = [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "3", "--max-custo", "0.5"]
    assert main.estimativa_do_pedido(argumentos) == Estimativa(3, 0, None)


def test_estimativa_da_classificacao_segue_o_ajudante_e_nao_os_precos(sem_fabrica, monkeypatch):
    """Preços da configuração ausentes, mas o ajudante aceita: vale o ajudante (uma só regra)."""
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: (dict(PRECOS), 100))
    assert main.estimativa_do_pedido(_cl()) == Estimativa(1, 0, 0.5)


def test_estimativa_da_classificacao_pela_configuracao(sem_fabrica, monkeypatch):
    """Sem trocar o ajudante: preços ausentes dão custo nulo; preços e tokens válidos dão o teto."""
    monkeypatch.setattr(main, "_precos_triagem", lambda: None)
    assert main.estimativa_do_pedido(_cl()) == Estimativa(1, 0, None)
    monkeypatch.setattr(main, "_precos_triagem", lambda: dict(PRECOS))
    monkeypatch.setattr(main, "_opcoes_llm", lambda: {"max_tokens_saida": 0})
    assert main.estimativa_do_pedido(_cl()) == Estimativa(1, 0, None)
    monkeypatch.setattr(main, "_opcoes_llm", lambda: {"max_tokens_saida": 100})
    assert main.estimativa_do_pedido(_cl()) == Estimativa(1, 0, 0.5)


PU_EST = [PU, "--banco", "vies", "--ufs", "PI", "--tecnologias", TEC, "--perfil", "oficial", "--limite", "1",
          "--max-custo", "0.2"]
PU_EST_GRANDE = [PU, "--banco", "vies", "--ufs", "PI", "SP", "--limite", "7", "--auditoria", "1", "--max-custo", "1.5"]


@pytest.mark.parametrize("argumentos, preco", [(PU_EST, 0.1), (PU_EST_GRANDE, 0.005)], ids=["arredonda", "duas-ufs"])
def test_estimativa_do_pipeline_uf_soma_busca_e_classificacao(sem_fabrica, monkeypatch, argumentos, preco):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: (dict(PRECOS), 100))
    _preco_web(monkeypatch, preco)
    w = _web(argumentos, preco)
    max_custo = float(argumentos[argumentos.index("--max-custo") + 1])
    limite = int(argumentos[argumentos.index("--limite") + 1])
    esperado = Estimativa(w.chamadas_maximas + limite, 0, round(w.custo_maximo_usd + max_custo, 6))
    assert main.estimativa_do_pedido(list(argumentos)) == esperado


def test_estimativa_do_pipeline_uf_arredonda_a_soma(sem_fabrica, monkeypatch):
    """0,1 + 0,2 em ponto flutuante é 0,30000000000000004; a estimativa arredonda a 6 casas."""
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: (dict(PRECOS), 100))
    _preco_web(monkeypatch, 0.1)
    assert _web(PU_EST, 0.1) == Estimativa(1, 0, 0.1)
    assert 0.1 + 0.2 != 0.3
    est = main.estimativa_do_pedido(list(PU_EST))
    assert est == Estimativa(2, 0, 0.3) and est.custo_maximo_usd == 0.3


@pytest.mark.parametrize("preco", [None, "0.005", True, -0.01, float("nan")], ids=repr)
def test_estimativa_do_pipeline_uf_sem_preco_da_busca_e_none(sem_fabrica, monkeypatch, preco):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: (dict(PRECOS), 100))
    _preco_web(monkeypatch, preco)
    w = _web(PU_EST, None)
    assert main.estimativa_do_pedido(list(PU_EST)) == Estimativa(w.chamadas_maximas + 1, 0, None)


def test_estimativa_do_pipeline_uf_sem_teto_da_classificacao_e_none(sem_fabrica, monkeypatch):
    monkeypatch.setattr(main, "_teto_da_classificacao", lambda: None)
    _preco_web(monkeypatch, 0.1)
    w = _web(PU_EST, 0.1)
    assert main.estimativa_do_pedido(list(PU_EST)) == Estimativa(w.chamadas_maximas + 1, 0, None)


def test_estimativa_recusa_como_a_validacao(sem_fabrica):
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido([CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1"])
    assert str(e.value) == T_ARGS

