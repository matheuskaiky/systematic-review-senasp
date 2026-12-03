"""Contrato dos parâmetros da triagem de escopo do banco de viés (`triar-escopo --banco vies`): valida os valores e
devolve o comando equivalente da CLI. Todo comando gerado, passado ao parser de `main.py`, dá os mesmos valores."""
import copy
import pathlib

import pytest

import main
from config import triagem_escopo as TE
from dominio.parametros_coleta import (ErroParametrosColeta, M_AMOSTRA_OBRIGATORIA, M_ESTRATIFICAR_REFERENCIAS,
                                       OpcoesTriagem, comando_triagem)

OP = OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
MAXI = 9223372036854775807
RUN = "20261201_101500_a1b2c3"
TR = ["triar-escopo", "--banco", "vies"]
G = 10 ** 10000
ILEGIVEL = "<valor ilegível>"


def _erros(valores, opcoes=OP):
    antes = copy.deepcopy(valores)
    with pytest.raises(ErroParametrosColeta) as e:
        comando_triagem(valores, opcoes)
    assert valores == antes
    assert str(e.value) == "\n".join(e.value.erros)
    return list(e.value.erros)


def test_mensagens():
    assert M_ESTRATIFICAR_REFERENCIAS == "--estratificar não vale com --fonte referencias (as referências não têm estratos)."
    assert M_AMOSTRA_OBRIGATORIA == ("Informe --amostra, --limite ou --tudo: enquanto não houver protocolo final de busca, "
                                     "a triagem roda só sobre uma amostra.")


def test_main_usa_a_mesma_mensagem_da_estratificacao():
    fonte = pathlib.Path(main.__file__).read_text(encoding="utf-8")
    assert "as referências não têm estratos" not in fonte and "M_ESTRATIFICAR_REFERENCIAS" in fonte


# ---------------------------------------------------------------- válidos

@pytest.mark.parametrize("valores, esperado", [
    ({"fonte": "artigos", "amostra": 5}, TR + ["--fonte", "artigos", "--amostra", "5"]),
    ({"fonte": "referencias", "limite": 1}, TR + ["--fonte", "referencias", "--limite", "1"]),
    ({"fonte": "artigos", "tudo": True}, TR + ["--fonte", "artigos", "--tudo"]),
    ({"fonte": "artigos", "amostra": 5, "estratificar": True}, TR + ["--fonte", "artigos", "--amostra", "5", "--estratificar"]),
    ({"fonte": "artigos", "amostra": 5, "estratificar": False, "refazer": False, "tudo": False},
     TR + ["--fonte", "artigos", "--amostra", "5"]),                                     # falso não gera bandeira
    ({"fonte": "artigos", "amostra": 5, "estratificar": None, "semente": None, "lote": None, "limite": None,
      "max_custo": None, "refazer": None, "tudo": None, "retomar": None}, TR + ["--fonte", "artigos", "--amostra", "5"]),
    ({"retomar": RUN, "tudo": True, "refazer": True, "max_custo": 0.25, "limite": 7, "lote": 25, "semente": "s-1.a_b",
      "estratificar": True, "amostra": 30, "fonte": "artigos"},
     TR + ["--fonte", "artigos", "--amostra", "30", "--estratificar", "--semente", "s-1.a_b", "--lote", "25",
           "--limite", "7", "--max-custo", "0.25", "--refazer", "--tudo", "--retomar", RUN]),
    ({"fonte": "artigos", "amostra": 1, "lote": 1, "max_custo": 2}, TR + ["--fonte", "artigos", "--amostra", "1", "--lote",
                                                                          "1", "--max-custo", "2.0"]),
    ({"fonte": "artigos", "amostra": 1, "max_custo": 1000000000}, TR + ["--fonte", "artigos", "--amostra", "1",
                                                                       "--max-custo", "1000000000.0"]),
    ({"fonte": "artigos", "amostra": 1, "max_custo": 0.1}, TR + ["--fonte", "artigos", "--amostra", "1", "--max-custo", "0.1"]),
    ({"fonte": "artigos", "amostra": 1, "semente": "a" * 64}, TR + ["--fonte", "artigos", "--amostra", "1", "--semente", "a" * 64]),
    ({"fonte": "artigos", "amostra": MAXI, "limite": MAXI}, TR + ["--fonte", "artigos", "--amostra", str(MAXI), "--limite",
                                                                  str(MAXI)]),
])
def test_comando_valido(valores, esperado):
    antes = copy.deepcopy(valores)
    assert comando_triagem(valores, OP) == esperado and valores == antes


# ---------------------------------------------------------------- forma e chaves

@pytest.mark.parametrize("valores", [None, [], "fonte=artigos", 1])
def test_valores_que_nao_sao_dicionario(valores):
    assert _erros(valores) == ["os parâmetros precisam ser um dicionário"]


@pytest.mark.parametrize("valores, erros", [
    ({"fonte": "artigos", "amostra": 1, "banco": "vies"}, ["parâmetro desconhecido: 'banco'"]),    # o banco é sempre vies
    ({"fonte": "artigos", "amostra": 1, "curta": False}, ["parâmetro desconhecido: 'curta'"]),
    ({"fonte": "artigos", "amostra": 1, "estimar": True}, ["parâmetro desconhecido: 'estimar'"]),
    ({"fonte": "artigos", "amostra": 1, "simulado": None}, ["parâmetro desconhecido: 'simulado'"]),
    ({"fonte": "artigos", "amostra": 1, "max-custo": 1}, ["parâmetro desconhecido: 'max-custo'"]),
    ({"fonte": "artigos", "amostra": 1, G: 1}, [f"parâmetro desconhecido: {ILEGIVEL}"]),
    ({"z": 1, "fonte": "artigos", "amostra": 1, "a": 2}, ["parâmetro desconhecido: 'z'", "parâmetro desconhecido: 'a'"]),
    ({b"fonte": "artigos", "fonte": "artigos", "amostra": 1}, ["parâmetro desconhecido: b'fonte'"]),
    ({1: "x", True: "y", "fonte": "artigos", "amostra": 1}, ["parâmetro desconhecido: 1"]),     # 1 e True são a mesma chave
])
def test_chaves_desconhecidas(valores, erros):
    assert _erros(valores) == erros


# ---------------------------------------------------------------- campos

@pytest.mark.parametrize("fonte, erros", [
    (None, ["--fonte é obrigatório"]),
    ("web", ["--fonte inválido: 'web'; use um de: artigos, referencias"]),          # web não vale no viés
    ("artigos ", ["--fonte inválido: 'artigos '; use um de: artigos, referencias"]),
    ("Artigos", ["--fonte inválido: 'Artigos'; use um de: artigos, referencias"]),
    ("", ["--fonte inválido: ''; use um de: artigos, referencias"]),
    (1, ["--fonte inválido: 1; use um de: artigos, referencias"]),
    (["artigos"], ["--fonte inválido: ['artigos']; use um de: artigos, referencias"]),
    pytest.param(G, [f"--fonte inválido: {ILEGIVEL}; use um de: artigos, referencias"], id="G"),
])
def test_fonte(fonte, erros):
    assert _erros({"fonte": fonte, "amostra": 1}) == erros


def test_fonte_ausente():
    assert _erros({"amostra": 1}) == ["--fonte é obrigatório"]


@pytest.mark.parametrize("campo, valor", [
    ("amostra", 0), ("amostra", -1), ("amostra", MAXI + 1), ("amostra", True), ("amostra", 1.0), ("amostra", "5"),
    ("limite", 0), ("limite", -1), ("limite", MAXI + 1), ("limite", False), ("limite", 2.0), ("limite", "1"),
    pytest.param("amostra", G, id="amostra-G"), pytest.param("limite", G, id="limite-G"),
])
def test_inteiros_positivos(campo, valor):
    assert _erros({"fonte": "artigos", "tudo": True, campo: valor}) == [
        f"--{campo} precisa ser um inteiro de 1 a {MAXI}"]


@pytest.mark.parametrize("lote", [0, 26, -1, True, 1.0, "5", pytest.param(G, id="G")])
def test_lote(lote):
    assert _erros({"fonte": "artigos", "amostra": 1, "lote": lote}) == ["--lote precisa ser um inteiro de 1 a 25"]


def test_lote_maximo_vem_das_opcoes():
    assert _erros({"fonte": "artigos", "amostra": 1, "lote": 6}, OpcoesTriagem(("artigos",), 5, 1, 0.5)) == [
        "--lote precisa ser um inteiro de 1 a 5"]


@pytest.mark.parametrize("max_custo", [0, 0.0, -0.01, -1, 1000000000.5, 1000000001, float("inf"), float("-inf"),
                                       float("nan"), True, False, "0.5", [1], pytest.param(G, id="G"),
                                       pytest.param(-G, id="-G")])
def test_max_custo(max_custo):
    assert _erros({"fonte": "artigos", "amostra": 1, "max_custo": max_custo}) == [
        "--max-custo precisa ser um número maior que 0 e no máximo 1000000000"]


@pytest.mark.parametrize("semente", ["", " ", "-x", "--tudo", "a b", "á", "a" * 65, "x\n", "_x", ".x", 1, ["x"], True,
                                     "ａ"])
def test_semente(semente):
    assert _erros({"fonte": "artigos", "amostra": 1, "semente": semente}) == [f"--semente inválida: {semente!r}"]


@pytest.mark.parametrize("campo, flag", [("estratificar", "estratificar"), ("refazer", "refazer"), ("tudo", "tudo")])
@pytest.mark.parametrize("valor", [0, 1, "sim", "True", [], "", pytest.param(G, id="G")])
def test_sim_ou_nao(campo, flag, valor):
    texto = ILEGIVEL if valor is G else repr(valor)
    assert _erros({"fonte": "artigos", "amostra": 1, campo: valor}) == [f"--{flag} precisa ser verdadeiro ou falso: {texto}"]


@pytest.mark.parametrize("retomar", ["", "x", RUN + "\n", RUN.upper(), 20261201, None])
def test_retomar(retomar):
    if retomar is None:
        assert comando_triagem({"fonte": "artigos", "amostra": 1, "retomar": None}, OP) == TR + ["--fonte", "artigos",
                                                                                                 "--amostra", "1"]
    else:
        assert _erros({"fonte": "artigos", "amostra": 1, "retomar": retomar}) == [f"--retomar inválido: {retomar!r}"]


# ---------------------------------------------------------------- regras entre campos (por último)

@pytest.mark.parametrize("valores, erros", [
    ({"fonte": "referencias", "amostra": 5, "estratificar": True}, [M_ESTRATIFICAR_REFERENCIAS]),
    ({"fonte": "referencias", "amostra": 5, "estratificar": False}, None),
    ({"fonte": "x", "amostra": 5, "estratificar": True}, ["--fonte inválido: 'x'; use um de: artigos, referencias"]),
    ({"fonte": "artigos"}, [M_AMOSTRA_OBRIGATORIA]),
    ({"fonte": "artigos", "amostra": None, "limite": None, "tudo": False}, [M_AMOSTRA_OBRIGATORIA]),
    ({"fonte": "artigos", "amostra": 0}, [f"--amostra precisa ser um inteiro de 1 a {MAXI}"]),   # inválida conta como dada
    ({"fonte": "artigos", "tudo": "sim"}, ["--tudo precisa ser verdadeiro ou falso: 'sim'", M_AMOSTRA_OBRIGATORIA]),
    ({"fonte": "artigos", "tudo": 1}, ["--tudo precisa ser verdadeiro ou falso: 1", M_AMOSTRA_OBRIGATORIA]),
    ({"fonte": "artigos", "limite": 0}, [f"--limite precisa ser um inteiro de 1 a {MAXI}"]),      # inválido conta como dado
    ({"fonte": "referencias", "amostra": 5, "estratificar": 1}, ["--estratificar precisa ser verdadeiro ou falso: 1"]),
    ({"fonte": "referencias", "estratificar": True},
     [M_ESTRATIFICAR_REFERENCIAS, M_AMOSTRA_OBRIGATORIA]),
    ({"retomar": "x", "tudo": 1, "max_custo": 0, "limite": 0, "lote": 0, "semente": "", "estratificar": 1, "amostra": 0,
      "fonte": None, "outro": 1},
     ["parâmetro desconhecido: 'outro'", "--fonte é obrigatório", f"--amostra precisa ser um inteiro de 1 a {MAXI}",
      "--estratificar precisa ser verdadeiro ou falso: 1", "--semente inválida: ''", "--lote precisa ser um inteiro de 1 a 25",
      f"--limite precisa ser um inteiro de 1 a {MAXI}",
      "--max-custo precisa ser um número maior que 0 e no máximo 1000000000",
      "--tudo precisa ser verdadeiro ou falso: 1", "--retomar inválido: 'x'"]),
])
def test_regras_entre_campos(valores, erros):
    if erros is None:
        assert comando_triagem(valores, OP)[-1] == "5"
    else:
        assert _erros(valores) == erros


# ---------------------------------------------------------------- paridade com o parser de main.py

def _opcoes_reais():
    return OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=TE.config_vies(main.EIXOS_EXPLORACAO).lote_maximo,
                         lote_padrao=TE.LOTE_PADRAO_VIES, max_custo_padrao_usd=TE.MAX_CUSTO_PADRAO_VIES_USD)


@pytest.mark.parametrize("valores", [
    {"fonte": "artigos", "amostra": 5},
    {"fonte": "referencias", "limite": 3, "max_custo": 0.5, "refazer": True},
    {"fonte": "artigos", "amostra": 30, "estratificar": True, "semente": "rodada-2", "lote": 10, "limite": 9,
     "max_custo": 1, "tudo": True, "retomar": RUN},
    {"fonte": "artigos", "amostra": MAXI, "limite": MAXI, "max_custo": 5e-324, "semente": "1e5"},
    {"fonte": "artigos", "amostra": 1, "max_custo": 1e-05, "semente": "123"},
    {"fonte": "artigos", "amostra": 1, "max_custo": 999999999.9999999, "semente": "a" * 64},
    {"fonte": "artigos", "amostra": 1, "max_custo": 1000000000},
])
def test_o_parser_de_main_le_os_mesmos_valores(valores):
    a = main.construir_parser().parse_args(comando_triagem(valores, _opcoes_reais()))
    assert (a.cmd, a.banco, a.curta, a.estimar, a.simulado) == ("triar-escopo", "vies", False, False, False)
    assert a.fonte == valores["fonte"] and a.amostra == valores.get("amostra") and a.limite == valores.get("limite")
    assert a.lote == valores.get("lote") and a.retomar == valores.get("retomar")
    assert a.semente == valores.get("semente", "triagem-escopo")
    assert a.max_custo == (None if valores.get("max_custo") is None else float(valores["max_custo"]))
    for b in ("estratificar", "refazer", "tudo"):
        assert getattr(a, b) is bool(valores.get(b)), b


def test_lote_maximo_real_e_o_do_vies():
    assert _opcoes_reais().lote_maximo == TE.LOTE_MAXIMO_VIES


def test_max_custo_segue_o_valor_usd_valido(monkeypatch):
    """Reuso, não cópia: a regra do valor em dólar é a de dominio.execucao_paga (mais "maior que zero")."""
    import dominio.execucao_paga as EP
    monkeypatch.setattr(EP, "valor_usd_valido", lambda v: True)
    assert comando_triagem({"fonte": "artigos", "amostra": 1, "max_custo": -5}, OP)[-2:] == ["--max-custo", "-5.0"]
    assert _erros({"fonte": "artigos", "amostra": 1, "max_custo": 0}) == [
        "--max-custo precisa ser um número maior que 0 e no máximo 1000000000"]


def test_max_custo_mensagem_vem_do_teto(monkeypatch):
    import dominio.execucao_paga as EP
    monkeypatch.setattr(EP, "MAX_VALOR_USD", 7)
    assert _erros({"fonte": "artigos", "amostra": 1, "max_custo": -1}) == [
        "--max-custo precisa ser um número maior que 0 e no máximo 7"]


def test_mostra_valores_pelo_mesmo_ajudante(monkeypatch):
    import dominio.parametros_coleta as PC
    monkeypatch.setattr(PC, "_mostrar_valor", lambda v: "MOSTRADO")
    assert _erros({"fonte": "x", "amostra": 1}) == ["--fonte inválido: MOSTRADO; use um de: artigos, referencias"]
