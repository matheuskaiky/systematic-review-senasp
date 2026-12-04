"""Recusa pelo teto mensal da pesquisa sem valores para quem não vê custos (D196): na prévia e na confirmação da execução
paga, quem não tem `ver_custos` lê só "A execução passaria do teto mensal da pesquisa."; quem tem lê o texto com o uso e o
teto, como antes. Os outros motivos não mudam. A troca é uma regra só do domínio (`motivos_para_quem_ve`)."""
import html
import re
from types import SimpleNamespace

import pytest

from dominio import execucao_paga as EP
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401

CURTO = "A execução passaria do teto mensal da pesquisa."
PREFIXO = "A execução passaria do teto mensal da pesquisa:"
COMPLETO = ("A execução passaria do teto mensal da pesquisa: já usado US$ 19,0000 de US$ 20,0000; "
            "esta execução pode custar até US$ 2,0000.")
PESSOA = ("A execução passaria do seu teto mensal: já usado US$ 3,0000 de US$ 5,0000; "
          "esta execução pode custar até US$ 3,0000.")
EXEC = "A estimativa (US$ 2,0000) passa do teto por execução (US$ 1,0000)."
CODIGO = "ABCD2345"


# ---------------------------------------------------------------- a regra
def test_textos_exatos():
    assert (EP.M_TETO_PESQUISA, EP.PREFIXO_TETO_PESQUISA) == (CURTO, PREFIXO)


def test_o_motivo_completo_comeca_pelo_prefixo():
    av = EP.avaliar_pedido(chave_geral=True, banco="vies", estado="vigente_sem_validade", estimativa_usd=2.0,
                           teto_execucao_usd=10.0, limite_mensal_usuario_usd=100.0, teto_mensal_global_usd=20.0,
                           usado_mes_usuario_usd=0.0, usado_mes_global_usd=19.0, execucao_em_andamento=False)
    assert av.motivos == (COMPLETO,)


@pytest.mark.parametrize("motivos, ver_custos, esperado", [
    ((), True, ()),
    ((), False, ()),
    ((COMPLETO,), True, (COMPLETO,)),
    ((COMPLETO,), False, (CURTO,)),
    ((EXEC, PESSOA, COMPLETO, EP.M_EM_ANDAMENTO), False, (EXEC, PESSOA, CURTO, EP.M_EM_ANDAMENTO)),   # a ordem fica
    ((EXEC, PESSOA, COMPLETO, EP.M_EM_ANDAMENTO), True, (EXEC, PESSOA, COMPLETO, EP.M_EM_ANDAMENTO)),
    ((PESSOA,), False, (PESSOA,)),                          # o teto da própria pessoa continua com os valores dela
    (("Nota: A execução passaria do teto mensal da pesquisa: x",), False,
     ("Nota: A execução passaria do teto mensal da pesquisa: x",)),          # só no começo do texto
    ((CURTO,), False, (CURTO,)),
    ([COMPLETO, EXEC], False, (CURTO, EXEC)),               # lista vira tupla
])
def test_motivos_para_quem_ve(motivos, ver_custos, esperado):
    assert EP.motivos_para_quem_ve(motivos, ver_custos) == esperado


def test_iteravel_de_uma_passada():
    assert EP.motivos_para_quem_ve(iter([COMPLETO, EXEC]), False) == (CURTO, EXEC)
    assert EP.motivos_para_quem_ve((m for m in [COMPLETO]), True) == (COMPLETO,)


@pytest.mark.parametrize("ver_custos", [None, 1, 0, "sim", "True", [True]])
def test_so_o_booleano_true_mostra_os_valores(ver_custos):
    assert EP.motivos_para_quem_ve((COMPLETO,), ver_custos) == (CURTO,)          # na dúvida, esconde


def test_a_regra_le_o_prefixo_do_dominio(monkeypatch):
    monkeypatch.setattr(EP, "PREFIXO_TETO_PESQUISA", "Outro começo:")
    assert EP.motivos_para_quem_ve(("Outro começo: 1",), False) == (CURTO,)
    assert EP.motivos_para_quem_ve((COMPLETO,), False) == (COMPLETO,)


# ---------------------------------------------------------------- as páginas
class Executor:
    def __init__(self):
        self.chamadas = []

    def disparar(self, argumentos):
        self.chamadas.append(list(argumentos))
        return "operacao-1"


@pytest.fixture
def p(demo, tmp_path, monkeypatch):  # noqa: F811
    ex = Executor()
    cli, contas, ids, copia = _montar(demo, tmp_path, executor=ex,
                                      estimar=lambda argumentos: SimpleNamespace(chamadas_maximas=2, ja_feitas=0,
                                                                                 custo_maximo_usd=0.02))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _conceder(contas, ids["rui"])
    return SimpleNamespace(cli=cli, ex=ex)


def _csrf(cli):
    return re.search(r'name="csrf" value="([^"]+)"', cli.get("/conta").text).group(1)


def _lista(r, id_):
    m = re.search(rf'<ul class="aviso" id="{id_}">(.*?)</ul>', r.text, re.S)
    assert m, r.text[:300]
    return [html.unescape(re.sub(r"\s+", " ", x)).strip() for x in re.findall(r"<li>(.*?)</li>", m.group(1), re.S)]


def _recusar(monkeypatch):
    monkeypatch.setattr(EP, "avaliar_pedido", lambda **k: EP.Avaliacao(False, (PESSOA, COMPLETO, EP.M_EM_ANDAMENTO)))


@pytest.mark.parametrize("login, esperado", [("maria", [PESSOA, COMPLETO, EP.M_EM_ANDAMENTO]),     # tem ver_custos
                                             ("rui", [PESSOA, CURTO, EP.M_EM_ANDAMENTO])])         # não tem
def test_previa(p, monkeypatch, login, esperado):
    _entrar(p.cli, login)
    _recusar(monkeypatch)
    r = p.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(p.cli), "comando": "academico"}, follow_redirects=False)
    assert r.status_code == 200
    assert _lista(r, "motivos-da-previa") == esperado
    if login == "rui":
        assert "US$ 19,0000" not in r.text and "US$ 20,0000" not in r.text


@pytest.mark.parametrize("login, esperado", [("maria", [PESSOA, COMPLETO, EP.M_EM_ANDAMENTO]),
                                             ("rui", [PESSOA, CURTO, EP.M_EM_ANDAMENTO])])
def test_confirmacao(p, monkeypatch, login, esperado):
    _entrar(p.cli, login)
    r = p.cli.post("/execucoes-pagas/nova", data={"csrf": _csrf(p.cli), "comando": "academico"}, follow_redirects=False)
    pid = re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1)
    _recusar(monkeypatch)                                    # o teto estoura entre a prévia e a confirmação
    r = p.cli.post("/execucoes-pagas/confirmar", data={"csrf": _csrf(p.cli), "pedido": pid, "codigo": CODIGO},
                   follow_redirects=False)
    assert _lista(r, "motivos-da-confirmacao") == esperado and p.ex.chamadas == []
    if login == "rui":
        assert "US$ 19,0000" not in r.text and "US$ 20,0000" not in r.text
