"""Contrato dos parâmetros da busca estadual (`busca-web`, `baixar`, `classificar`, `pipeline-uf`): valida os valores e
devolve o comando equivalente da CLI. Todo comando gerado, passado ao parser de `main.py`, dá os mesmos valores."""
import copy

import pytest

import config.settings as S
import config.vocabulario as V
import main
from config import consultas as C
from dominio.parametros_coleta import ErroParametrosColeta, M_LISTAR_RETOMAR, OpcoesEstadual, comando_estadual

OP = OpcoesEstadual(bancos=("real", "vies"), ufs=("PI", "CE", "SP"), tecnologias=("reconhecimento_facial", "drones"),
                    perfis=("oficial", "geral"))
MAXI = 9223372036854775807
R1, R2 = "20261201_101500_a1b2c3", "20261202_080000_ffffff"
BW, BX, CL, PU = "busca-web", "baixar", "classificar", "pipeline-uf"
G = 10 ** 10000
ILEGIVEL = "<valor ilegível>"


def _erros(cmd, valores, opcoes=OP):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_estadual(cmd, valores, opcoes)
    assert valores == antes and str(e.value) == "\n".join(e.value.erros)
    return list(e.value.erros)


def _b(**k):
    """Valores mínimos válidos de cada comando, mais `k`."""
    return {"banco": "vies", "ufs": ["PI"], "limite": 1, **k}


def test_mensagem_listar_retomar():
    assert M_LISTAR_RETOMAR == "--listar não vale com --retomar: a prévia não conhece as chamadas já feitas da execução."


def test_main_usa_a_mesma_mensagem_do_listar():
    import pathlib
    fonte = pathlib.Path(main.__file__).read_text(encoding="utf-8")
    assert "a prévia não conhece as chamadas" not in fonte and "M_LISTAR_RETOMAR" in fonte


# ---------------------------------------------------------------- válidos

@pytest.mark.parametrize("cmd, valores, esperado", [
    (BW, _b(), [BW, "--banco", "vies", "--ufs", "PI", "--limite", "1"]),
    (PU, _b(ufs=["SP", "PI"]), [PU, "--banco", "vies", "--ufs", "SP", "PI", "--limite", "1"]),      # ordem dada
    (BW, _b(tecnologias=["drones", "reconhecimento_facial"], perfil="geral", retomar=R1),
     [BW, "--banco", "vies", "--ufs", "PI", "--tecnologias", "drones", "reconhecimento_facial", "--perfil", "geral",
      "--limite", "1", "--retomar", R1]),
    (PU, _b(auditoria=0), [PU, "--banco", "vies", "--ufs", "PI", "--limite", "1", "--auditoria", "0"]),
    (PU, _b(auditoria=3, tecnologias=["drones"]), [PU, "--banco", "vies", "--ufs", "PI", "--tecnologias", "drones",
                                                   "--limite", "1", "--auditoria", "3"]),
    (BX, _b(de=[R1]), [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1"]),
    (BX, _b(de=[R2, R1], so_sem_pagina=True, listar=True, auditoria=MAXI, limite=MAXI),
     [BX, "--banco", "vies", "--de", R2, R1, "--ufs", "PI", "--limite", str(MAXI), "--auditoria", str(MAXI),
      "--so-sem-pagina", "--listar"]),
    (BX, _b(de=[R1], so_sem_pagina=False, listar=False), [BX, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1"]),
    (CL, _b(de=[R1], so_nao_classificadas=True, banco="real"),
     [CL, "--banco", "real", "--de", R1, "--ufs", "PI", "--limite", "1", "--so-nao-classificadas"]),
    (CL, _b(de=[R1], retomar=R2), [CL, "--banco", "vies", "--de", R1, "--ufs", "PI", "--limite", "1", "--retomar", R2]),
    (BW, _b(tecnologias=None, perfil=None, retomar=None), [BW, "--banco", "vies", "--ufs", "PI", "--limite", "1"]),
])
def test_comando_valido(cmd, valores, esperado):
    antes = copy.deepcopy(valores)
    assert comando_estadual(cmd, valores, OP) == esperado and valores == antes


# ---------------------------------------------------------------- comando, forma e chaves

@pytest.mark.parametrize("cmd", ["tudo", "academico", "", None, "Baixar", ["baixar"], pytest.param(G, id="G")])
def test_comando_desconhecido(cmd):
    texto = ILEGIVEL if cmd is G else repr(cmd)
    assert _erros(cmd, None) == [f"comando desconhecido: {texto}"]


@pytest.mark.parametrize("valores", [None, [], "x", 1])
def test_valores_que_nao_sao_dicionario(valores):
    assert _erros(BW, valores) == ["os parâmetros precisam ser um dicionário"]


@pytest.mark.parametrize("cmd, extra, erro", [
    (BW, {"de": [R1]}, "--de não vale para busca-web"),
    (PU, {"de": None}, "--de não vale para pipeline-uf"),                                   # a chave basta
    (BW, {"auditoria": 1}, "--auditoria não vale para busca-web"),
    (CL, {"auditoria": 0, "de": [R1]}, "--auditoria não vale para classificar"),
    (BX, {"tecnologias": ["drones"], "de": [R1]}, "--tecnologias não vale para baixar"),
    (CL, {"perfil": "geral", "de": [R1]}, "--perfil não vale para classificar"),
    (BW, {"listar": False}, "--listar não vale para busca-web"),
    (PU, {"so_sem_pagina": True}, "--so-sem-pagina não vale para pipeline-uf"),
    (CL, {"so_sem_pagina": True, "de": [R1]}, "--so-sem-pagina não vale para classificar"),
    (BX, {"so_nao_classificadas": True, "de": [R1]}, "--so-nao-classificadas não vale para baixar"),
    (BW, {"simulado": True}, "parâmetro desconhecido: 'simulado'"),
    (BX, {"urls": [1], "de": [R1]}, "parâmetro desconhecido: 'urls'"),
    (BX, {"so_falha": "x", "de": [R1]}, "parâmetro desconhecido: 'so_falha'"),
    (BW, {"termos": ["T01"]}, "parâmetro desconhecido: 'termos'"),
    (BW, {b"ufs": ["PI"]}, "parâmetro desconhecido: b'ufs'"),
    (BW, {1: 1}, "parâmetro desconhecido: 1"),
    (BW, {G: 1}, f"parâmetro desconhecido: {ILEGIVEL}"),
])
def test_chaves_que_nao_valem(cmd, extra, erro):
    assert _erros(cmd, {**_b(), **extra}) == [erro]


# ---------------------------------------------------------------- campos

@pytest.mark.parametrize("valores, erros", [
    ({"ufs": ["PI"], "limite": 1}, ["--banco é obrigatório"]),
    (_b(banco="demo"), ["--banco inválido: 'demo'; use um de: real, vies"]),
    (_b(banco=" vies"), ["--banco inválido: ' vies'; use um de: real, vies"]),
    (_b(banco=G), [f"--banco inválido: {ILEGIVEL}; use um de: real, vies"]),
])
def test_banco(valores, erros):
    assert _erros(BW, valores) == erros


@pytest.mark.parametrize("ufs, erros", [
    (None, ["--ufs é obrigatório: escolha ao menos uma UF"]),
    ([], ["--ufs é obrigatório: escolha ao menos uma UF"]),
    ("PI", ["--ufs precisa ser uma lista de siglas"]),
    (("PI",), ["--ufs precisa ser uma lista de siglas"]),
    (["pi"], ["--ufs: 'pi' não é uma UF; use uma de: PI, CE, SP"]),
    (["PI "], ["--ufs: 'PI ' não é uma UF; use uma de: PI, CE, SP"]),
    (["RJ"], ["--ufs: 'RJ' não é uma UF; use uma de: PI, CE, SP"]),
    ([1], ["--ufs: 1 não é uma UF; use uma de: PI, CE, SP"]),
    ([["PI"]], ["--ufs: ['PI'] não é uma UF; use uma de: PI, CE, SP"]),
    ([G], [f"--ufs: {ILEGIVEL} não é uma UF; use uma de: PI, CE, SP"]),
    (["PI", "PI"], ["--ufs: 'PI' repetida"]),
    (["CE", "X", "PI", "CE", "X", "PI"], ["--ufs: 'X' não é uma UF; use uma de: PI, CE, SP",
                                          "--ufs: 'X' não é uma UF; use uma de: PI, CE, SP",
                                          "--ufs: 'CE' repetida", "--ufs: 'X' repetida", "--ufs: 'PI' repetida"]),
])
def test_ufs(ufs, erros):
    v = _b(ufs=ufs)
    assert _erros(BW, v) == erros


def test_ufs_ausente():
    assert _erros(BW, {"banco": "vies", "limite": 1}) == ["--ufs é obrigatório: escolha ao menos uma UF"]


@pytest.mark.parametrize("tecnologias, erros", [
    ([], ["--tecnologias vazio: escolha ao menos uma tecnologia"]),
    ("drones", ["--tecnologias precisa ser uma lista"]),
    (["Drones"], ["--tecnologias: 'Drones' não é uma tecnologia; use uma de: reconhecimento_facial, drones"]),
    ([None], ["--tecnologias: None não é uma tecnologia; use uma de: reconhecimento_facial, drones"]),
    (["drones", "drones"], ["--tecnologias: 'drones' repetida"]),
])
def test_tecnologias(tecnologias, erros):
    assert _erros(PU, _b(tecnologias=tecnologias)) == erros


@pytest.mark.parametrize("perfil", ["", "Oficial", "oficial ", 1, ["oficial"], True])
def test_perfil(perfil):
    assert _erros(BW, _b(perfil=perfil)) == [f"--perfil inválido: {perfil!r}; use um de: oficial, geral"]


@pytest.mark.parametrize("limite, erros", [
    (None, ["--limite é obrigatório"]),
    (0, [f"--limite precisa ser um inteiro de 1 a {MAXI}"]), (-1, [f"--limite precisa ser um inteiro de 1 a {MAXI}"]),
    (MAXI + 1, [f"--limite precisa ser um inteiro de 1 a {MAXI}"]), (True, [f"--limite precisa ser um inteiro de 1 a {MAXI}"]),
    ("1", [f"--limite precisa ser um inteiro de 1 a {MAXI}"]), (1.0, [f"--limite precisa ser um inteiro de 1 a {MAXI}"]),
    pytest.param(G, [f"--limite precisa ser um inteiro de 1 a {MAXI}"], id="G"),
])
def test_limite(limite, erros):
    assert _erros(BW, _b(limite=limite)) == erros


def test_limite_ausente():
    assert _erros(BW, {"banco": "vies", "ufs": ["PI"]}) == ["--limite é obrigatório"]


@pytest.mark.parametrize("auditoria", [-1, MAXI + 1, True, False, 1.0, "0", pytest.param(G, id="G")])
def test_auditoria(auditoria):
    assert _erros(PU, _b(auditoria=auditoria)) == [f"--auditoria precisa ser um inteiro de 0 a {MAXI}"]


@pytest.mark.parametrize("de, erros", [
    (None, ["--de é obrigatório: informe a execução que contém a entrada"]),
    ([], ["--de é obrigatório: informe a execução que contém a entrada"]),
    (R1, ["--de precisa ser uma lista de execuções"]),
    ([R1 + "," + R2], [f"--de: execução inválida: {R1 + ',' + R2!r}"]),            # a vírgula não é aceita
    (["x"], ["--de: execução inválida: 'x'"]),
    ([1], ["--de: execução inválida: 1"]),
    ([R1, R1], [f"--de: {R1!r} repetida"]),
])
def test_de(de, erros):
    assert _erros(BX, _b(de=de)) == erros
    assert _erros(CL, _b(de=de)) == erros


def test_de_ausente():
    assert _erros(BX, _b()) == ["--de é obrigatório: informe a execução que contém a entrada"]


@pytest.mark.parametrize("cmd, campo, flag", [(BX, "so_sem_pagina", "so-sem-pagina"), (BX, "listar", "listar"),
                                              (CL, "so_nao_classificadas", "so-nao-classificadas"), (CL, "listar", "listar")])
@pytest.mark.parametrize("valor", [0, 1, "sim", [], pytest.param(G, id="G")])
def test_sim_ou_nao(cmd, campo, flag, valor):
    texto = ILEGIVEL if valor is G else repr(valor)
    assert _erros(cmd, _b(de=[R1], **{campo: valor})) == [f"--{flag} precisa ser verdadeiro ou falso: {texto}"]


@pytest.mark.parametrize("retomar", ["", "x", R1 + "\n", R1.upper(), 1])
def test_retomar(retomar):
    assert _erros(BW, _b(retomar=retomar)) == [f"--retomar inválido: {retomar!r}"]


# ---------------------------------------------------------------- regras entre campos e ordem

def test_listar_com_retomar():
    assert _erros(BX, _b(de=[R1], listar=True, retomar=R2)) == [M_LISTAR_RETOMAR]
    assert _erros(CL, _b(de=[R1], listar=True, retomar=R2)) == [M_LISTAR_RETOMAR]
    assert comando_estadual(BX, _b(de=[R1], listar=False, retomar=R2), OP)[-2:] == ["--retomar", R2]
    assert _erros(BX, _b(de=[R1], listar=True, retomar="x")) == ["--retomar inválido: 'x'"]   # só com os dois válidos


def test_banco_invalido_nao_impede_os_outros_campos():
    assert _erros(PU, {"banco": "x", "ufs": ["RJ"], "limite": 0, "outro": 1}) == [
        "parâmetro desconhecido: 'outro'", "--banco inválido: 'x'; use um de: real, vies",
        "--ufs: 'RJ' não é uma UF; use uma de: PI, CE, SP", f"--limite precisa ser um inteiro de 1 a {MAXI}"]


def test_todos_os_erros_na_ordem_dos_campos():
    valores = {"retomar": "x", "listar": 1, "so_sem_pagina": 1, "auditoria": -1, "limite": None, "de": [],
               "ufs": [], "banco": None, "perfil": "x"}
    assert _erros(BX, valores) == [
        "--perfil não vale para baixar", "--banco é obrigatório",
        "--de é obrigatório: informe a execução que contém a entrada", "--ufs é obrigatório: escolha ao menos uma UF",
        "--limite é obrigatório", f"--auditoria precisa ser um inteiro de 0 a {MAXI}",
        "--so-sem-pagina precisa ser verdadeiro ou falso: 1", "--listar precisa ser verdadeiro ou falso: 1",
        "--retomar inválido: 'x'"]


# ---------------------------------------------------------------- paridade com o parser de main.py

def _opcoes_reais():
    return OpcoesEstadual(bancos=tuple(S.BANCOS), ufs=tuple(C.UFS), tecnologias=tuple(V.TECNOLOGIAS),
                          perfis=tuple(C.PERFIS_BUSCA_WEB))


TEC = next(iter(V.TECNOLOGIAS))


@pytest.mark.parametrize("cmd, valores", [
    (BW, {"banco": "vies", "ufs": ["PI", "CE"], "limite": 2, "tecnologias": [TEC], "perfil": "oficial", "retomar": R1}),
    (PU, {"banco": "real", "ufs": ["SP"], "limite": MAXI, "auditoria": 2}),
    (BX, {"banco": "vies", "ufs": ["PI"], "limite": 1, "de": [R2, R1], "so_sem_pagina": True, "listar": True,
          "auditoria": 0}),
    (CL, {"banco": "vies", "ufs": ["AC", "TO"], "limite": 3, "de": [R1], "so_nao_classificadas": True, "retomar": R2}),
    (BX, {"banco": "vies", "ufs": ["PI"], "limite": 1, "de": [R1], "retomar": R2}),
    (PU, {"banco": "vies", "ufs": ["PI"], "limite": 1, "perfil": "geral", "tecnologias": [TEC], "retomar": R1}),
    (CL, {"banco": "vies", "ufs": ["PI"], "limite": 1, "de": [R1], "listar": True}),
])
def test_o_parser_de_main_le_os_mesmos_valores(cmd, valores):
    a = main.construir_parser().parse_args(comando_estadual(cmd, valores, _opcoes_reais()))
    assert (a.cmd, a.banco, a.ufs, a.limite, a.retomar, a.simulado) == (
        cmd, valores["banco"], valores["ufs"], valores["limite"], valores.get("retomar"), False)
    assert a.auditoria == valores.get("auditoria", 0)
    if cmd in (BW, PU):
        assert a.tecnologias == valores.get("tecnologias") and a.perfil == valores.get("perfil") and a.de is None
    if cmd in (BX, CL):
        assert a.de == valores["de"] and a.listar is bool(valores.get("listar"))
    if cmd == BX:
        assert a.so_sem_pagina is bool(valores.get("so_sem_pagina"))
    if cmd == CL:
        assert a.so_nao_classificadas is bool(valores.get("so_nao_classificadas"))


def test_listas_das_opcoes_reais():
    op = _opcoes_reais()
    assert len(op.ufs) == 27 and op.perfis == ("oficial", "geral")


# ---------------------------------------------------------------- matriz comando × campo (todas as combinações)

CAMPOS = ("banco", "de", "ufs", "tecnologias", "perfil", "limite", "auditoria", "so_sem_pagina", "so_nao_classificadas",
          "listar", "retomar")
TOMA = {BW: {"banco", "ufs", "tecnologias", "perfil", "limite", "retomar"},
        PU: {"banco", "ufs", "tecnologias", "perfil", "limite", "auditoria", "retomar"},
        BX: {"banco", "de", "ufs", "limite", "auditoria", "so_sem_pagina", "listar", "retomar"},
        CL: {"banco", "de", "ufs", "limite", "so_nao_classificadas", "listar", "retomar"}}
VALIDO = {"banco": "vies", "de": [R1], "ufs": ["PI"], "tecnologias": ["drones"], "perfil": "geral", "limite": 1,
          "auditoria": 1, "so_sem_pagina": True, "so_nao_classificadas": True, "listar": True, "retomar": None}


def _minimo(cmd):
    return {k: VALIDO[k] for k in ("banco", "de", "ufs", "limite") if k in TOMA[cmd]}


@pytest.mark.parametrize("cmd, campo", [(c, k) for c in (BW, PU, BX, CL) for k in CAMPOS if k not in TOMA[c]])
def test_campo_que_o_comando_nao_toma(cmd, campo):
    assert _erros(cmd, {**_minimo(cmd), campo: VALIDO[campo]}) == [f"--{campo.replace('_', '-')} não vale para {cmd}"]


@pytest.mark.parametrize("cmd, campo", [(c, k) for c in (BW, PU, BX, CL) for k in CAMPOS if k in TOMA[c]])
def test_campo_que_o_comando_toma(cmd, campo):
    assert comando_estadual(cmd, {**_minimo(cmd), campo: VALIDO[campo]}, OP)[0] == cmd


OBRIGATORIOS = {"banco": "--banco é obrigatório", "ufs": "--ufs é obrigatório: escolha ao menos uma UF",
                "limite": "--limite é obrigatório", "de": "--de é obrigatório: informe a execução que contém a entrada"}


@pytest.mark.parametrize("cmd, campo", [(c, k) for c in (BW, PU, BX, CL) for k in OBRIGATORIOS if k in TOMA[c]])
@pytest.mark.parametrize("modo", ["ausente", "None"])
def test_obrigatorio_em_cada_comando(cmd, campo, modo):
    v = _minimo(cmd)
    if modo == "ausente":
        del v[campo]
    else:
        v[campo] = None
    assert _erros(cmd, v) == [OBRIGATORIOS[campo]]


@pytest.mark.parametrize("cmd, campo", [(c, k) for c in (BW, PU, BX, CL)
                                        for k in ("tecnologias", "perfil", "auditoria", "so_sem_pagina",
                                                  "so_nao_classificadas", "listar", "retomar") if k in TOMA[c]])
def test_opcional_none_nao_gera_bandeira(cmd, campo):
    assert comando_estadual(cmd, {**_minimo(cmd), campo: None}, OP) == comando_estadual(cmd, _minimo(cmd), OP)


# ---------------------------------------------------------------- ordem de todos os erros

def test_chaves_que_nao_valem_na_ordem_do_dicionario_e_regra_cruzada_por_ultimo():
    v = {"so_nao_classificadas": True, "banco": "vies", "de": [R1], "perfil": "x", "ufs": ["RJ"], "limite": 1,
         "tecnologias": ["drones"], "listar": True, "retomar": R2}
    assert _erros(BX, v) == ["--so-nao-classificadas não vale para baixar", "--perfil não vale para baixar",
                             "--tecnologias não vale para baixar", "--ufs: 'RJ' não é uma UF; use uma de: PI, CE, SP",
                             M_LISTAR_RETOMAR]


# ---------------------------------------------------------------- repetições

@pytest.mark.parametrize("campo, cmd, lista, erros", [
    ("tecnologias", PU, ["drones", "reconhecimento_facial", "drones", "reconhecimento_facial"],
     ["--tecnologias: 'drones' repetida", "--tecnologias: 'reconhecimento_facial' repetida"]),
    ("tecnologias", PU, ["x", "x"], ["--tecnologias: 'x' não é uma tecnologia; use uma de: reconhecimento_facial, drones"] * 2
     + ["--tecnologias: 'x' repetida"]),
    ("tecnologias", PU, [["x"], ["x"]], ["--tecnologias: ['x'] não é uma tecnologia; use uma de: reconhecimento_facial, drones"] * 2),
    ("de", BX, [R2, R1, R2, R1], [f"--de: {R2!r} repetida", f"--de: {R1!r} repetida"]),
    ("de", BX, ["x", "x"], ["--de: execução inválida: 'x'", "--de: execução inválida: 'x'", "--de: 'x' repetida"]),
    ("de", BX, [["x"], ["x"]], ["--de: execução inválida: ['x']"] * 2),
])
def test_repeticoes(campo, cmd, lista, erros):
    assert _erros(cmd, {**_minimo(cmd), campo: lista}) == erros


# ---------------------------------------------------------------- valores que repr() não mostra e o mesmo ajudante

@pytest.mark.parametrize("cmd, campo, valor, erro", [
    (BX, "de", [G], f"--de: execução inválida: {ILEGIVEL}"),
    (PU, "tecnologias", [G], f"--tecnologias: {ILEGIVEL} não é uma tecnologia; use uma de: reconhecimento_facial, drones"),
    (BW, "perfil", G, f"--perfil inválido: {ILEGIVEL}; use um de: oficial, geral"),
    (BW, "retomar", G, f"--retomar inválido: {ILEGIVEL}"),
], ids=["de", "tecnologias", "perfil", "retomar"])
def test_valor_que_repr_nao_mostra(cmd, campo, valor, erro):
    assert _erros(cmd, {**_minimo(cmd), campo: valor}) == [erro]


def test_mostra_valores_pelo_mesmo_ajudante(monkeypatch):
    import dominio.parametros_coleta as PC
    monkeypatch.setattr(PC, "_mostrar_valor", lambda v: "M")
    assert _erros(BW, _b(perfil="x")) == ["--perfil inválido: M; use um de: oficial, geral"]
    assert _erros(PU, {"z": 1, "banco": "x", "ufs": ["RJ", "PI", "PI"], "tecnologias": ["t"], "limite": 1, "retomar": "r"}) == [
        "parâmetro desconhecido: M", "--banco inválido: M; use um de: real, vies", "--ufs: M não é uma UF; use uma de: PI, CE, SP",
        "--ufs: M repetida", "--tecnologias: M não é uma tecnologia; use uma de: reconhecimento_facial, drones",
        "--retomar inválido: M"]
    assert _erros(BX, {**_minimo(BX), "de": ["x", R1, R1]}) == ["--de: execução inválida: M", "--de: M repetida"]
    assert _erros(CL, {**_minimo(CL), "listar": 1}) == ["--listar precisa ser verdadeiro ou falso: M"]


class _IgualATudo:
    def __eq__(self, outro):
        return True

    def __hash__(self):
        return hash("PI")

    def __repr__(self):
        return "IgualATudo()"


@pytest.mark.parametrize("cmd, campo, valor, erro", [
    (BW, "banco", _IgualATudo(), "--banco inválido: IgualATudo(); use um de: real, vies"),
    (BW, "ufs", [_IgualATudo()], "--ufs: IgualATudo() não é uma UF; use uma de: PI, CE, SP"),
    (PU, "tecnologias", [_IgualATudo()], "--tecnologias: IgualATudo() não é uma tecnologia; use uma de: reconhecimento_facial, drones"),
    (BW, "perfil", _IgualATudo(), "--perfil inválido: IgualATudo(); use um de: oficial, geral"),
], ids=["banco", "ufs", "tecnologias", "perfil"])
def test_igualdade_customizada_nunca_passa(cmd, campo, valor, erro):
    assert _erros(cmd, {**_minimo(cmd), campo: valor}) == [erro]


def test_listas_das_mensagens_na_ordem_das_opcoes():
    op = OpcoesEstadual(bancos=("vies", "real"), ufs=("SP", "PI"), tecnologias=("drones", "a"), perfis=("geral", "oficial"))
    assert _erros(BW, {"banco": "x", "ufs": ["RJ"], "limite": 1, "perfil": "y", "tecnologias": ["z"]}, op) == [
        "--banco inválido: 'x'; use um de: vies, real", "--ufs: 'RJ' não é uma UF; use uma de: SP, PI",
        "--tecnologias: 'z' não é uma tecnologia; use uma de: drones, a", "--perfil inválido: 'y'; use um de: geral, oficial"]


def test_chaves_desconhecidas_e_que_nao_valem_juntas_na_ordem_do_dicionario():
    assert _erros(BX, {"z": 1, **_minimo(BX), "perfil": "geral", "a": 2}) == [
        "parâmetro desconhecido: 'z'", "--perfil não vale para baixar", "parâmetro desconhecido: 'a'"]
