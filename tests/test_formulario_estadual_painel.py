"""Busca estadual na web (`busca-web` por UF e tecnologia) pela página Nova execução do banco `vies`: o cartão do
formulário, a leitura dos campos, a lista de argumentos montada pelo contrato único da busca estadual, a regra do pedido pago
e a estimativa de custo."""
import json
import re
import sys
from types import SimpleNamespace

import pytest

import config.settings as S
import main
from aplicacao import estimativa_coleta
from aplicacao import execucao_paga_painel as SV
from aplicacao.estimativa_coleta import Estimativa
from config import consultas as C
from config import vocabulario as V
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import (CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos, _postar, _recusado,
                                       _texto)

URL = "/nova-execucao"
ESTADUAL = PC.OpcoesEstadual(bancos=("vies",), ufs=("AC", "PI", "SP"), tecnologias=("reconhecimento_facial", "leitura_placas"),
                             perfis=("oficial", "geral"))
BASE = ["busca-web", "--banco", "vies"]
T_ARGS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."

M_UFS_OBRIGATORIO = "--ufs é obrigatório: escolha ao menos uma UF"
M_LIMITE_OBRIGATORIO = "--limite é obrigatório"
M_LIMITE = "--limite precisa ser um inteiro de 1 a 9223372036854775807"


def M_UF(v):
    return f"--ufs: {v!r} não é uma UF; use uma de: AC, PI, SP"


def M_TEC(v):
    return f"--tecnologias: {v!r} não é uma tecnologia; use uma de: reconhecimento_facial, leitura_placas"


def M_PERFIL(v):
    return f"--perfil inválido: {v!r}; use um de: oficial, geral"


def _cartao(csrf, desativado=False):
    """O cartão da busca estadual exatamente como a página o mostra com as opções `ESTADUAL`."""
    d = " disabled" if desativado else ""
    b = " ep-bloqueado" if desativado else ""
    return f"""<section class="cartao ep-cartao{b}">
  <h2>Busca estadual na web</h2>
  <form method="post" action="/nova-execucao">
    <input type="hidden" name="csrf" value="{csrf}">
    <input type="hidden" name="comando" value="busca-web">
    <fieldset class="ep-opcoes" data-escolha>
      <legend>UFs (marque ao menos uma; enquanto não houver protocolo final de busca, poucas por vez)</legend>
      <label class="ep-opcao"><input type="checkbox" name="ufs" value="AC"{d}><span class="ep-termo">AC</span><span>Acre</span></label>
      <label class="ep-opcao"><input type="checkbox" name="ufs" value="PI"{d}><span class="ep-termo">PI</span><span>Piauí</span></label>
      <label class="ep-opcao"><input type="checkbox" name="ufs" value="SP"{d}><span class="ep-termo">SP</span><span>São Paulo</span></label>
    </fieldset>
    <fieldset class="ep-opcoes">
      <legend>Tecnologias (sem nenhuma marcada, valem todas)</legend>
      <label class="ep-opcao"><input type="checkbox" name="tecnologias" value="reconhecimento_facial"{d}><span>Reconhecimento facial</span></label>
      <label class="ep-opcao"><input type="checkbox" name="tecnologias" value="leitura_placas"{d}><span>Leitura de placas de veículos</span></label>
    </fieldset>
    <fieldset class="ep-opcoes">
      <legend>Perfil das consultas</legend>
      <label class="ep-opcao"><input type="radio" name="perfil" value="" checked{d}><span>Os dois perfis</span></label>
      <label class="ep-opcao"><input type="radio" name="perfil" value="oficial"{d}><span>Oficial</span></label>
      <label class="ep-opcao"><input type="radio" name="perfil" value="geral"{d}><span>Geral</span></label>
    </fieldset>
    <div class="ep-grade">
      <div class="ep-entrada"><label for="bw-limite">Máximo de consultas</label> <input type="number" name="limite" min="1" required id="bw-limite" aria-describedby="bw-limite-ajuda"{d}> <p class="ep-ajuda" id="bw-limite-ajuda">Obrigatório.</p></div>
    </div>
    <div class="ep-acoes"><button type="submit" class="botao"{d}>Ver a prévia da busca estadual</button></div>
  </form>
</section>"""


def _sem_linhas_vazias(texto):
    """As linhas só com espaços que as marcações de laço do modelo deixam não contam."""
    return re.sub(r"\n[ \t]*(?=\n)", "", texto)


@pytest.fixture
def est(demo, tmp_path, monkeypatch):
    vistos = []

    def estimar(argumentos):
        """Confere os argumentos pela regra única do pedido pago (como a estimativa real) e devolve um valor fixo."""
        vistos.append(list(argumentos))
        main.validar_argumentos_do_pedido(list(argumentos))
        return _estimativa(chamadas=3, custo=0.015)
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar, estadual=ESTADUAL)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, vistos=vistos)


# ---------------------------------------------------------------- a página

def test_cartao_da_busca_estadual_depois_da_literatura(demo, tmp_path):
    triagem = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
    cli, contas, ids, _ = _montar(demo, tmp_path, estadual=ESTADUAL, triagem=triagem)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    rs = [cli.get(f"{URL}?aba=busca&tipo={t}") for t in ("academico", "buscar-literatura", "busca-web")]   # um tipo por página
    assert [r.status_code for r in rs] == [200, 200, 200]
    t = "".join(r.text for r in rs)
    assert _cartao(_csrf(cli)) in _sem_linhas_vazias(rs[2].text)
    ordem = ["<h2>Busca acadêmica (Google Scholar)</h2>", "<h2>Busca de literatura na web</h2>", "<h2>Busca estadual na web</h2>"]
    posicoes = [t.find(x) for x in ordem]
    assert -1 not in posicoes and posicoes == sorted(posicoes)              # na aba Busca de artigos, a estadual por último
    assert "<h2>Triagem de escopo</h2>" not in t
    assert t.count('value="busca-web"') == 1


def test_sem_concessao_o_cartao_vem_todo_desativado(demo, tmp_path):
    cli, contas, ids, _ = _montar(demo, tmp_path, estadual=ESTADUAL)
    _entrar(cli, "maria")                                     # sem concessão: a página mostra o motivo
    r = cli.get(URL + "?aba=busca&tipo=busca-web")
    assert r.status_code == 200 and 'id="execucao-bloqueada"' in r.text
    assert _cartao(_csrf(cli), desativado=True) in _sem_linhas_vazias(r.text)


def test_sem_opcoes_estaduais_nao_ha_cartao(demo, tmp_path):
    cli, contas, ids, _ = _montar(demo, tmp_path)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r = cli.get(URL)
    assert r.status_code == 200
    for fragmento in ("Busca estadual na web", 'value="busca-web"', 'name="ufs"', 'name="tecnologias"', 'name="perfil"',
                      "Ver a prévia da busca estadual"):
        assert fragmento not in r.text, fragmento


def test_rotulos_vem_das_opcoes_e_dos_nomes_do_painel(demo, tmp_path):
    """A ordem e as chaves vêm das opções; o nome da UF vem de `ctx.ufs` e o da tecnologia de `painel.rotulos.TECNOLOGIAS`; uma
    chave sem nome mostra a própria chave."""
    outra = PC.OpcoesEstadual(bancos=("vies",), ufs=("SP", "ZZ"), tecnologias=("leitura_placas", "tec_nova"),
                              perfis=("geral", "x_novo"))
    cli, contas, ids, _ = _montar(demo, tmp_path, estadual=outra)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    t = cli.get(URL + "?aba=busca&tipo=busca-web").text
    t = t[t.index("<h2>Busca estadual na web</h2>"):]
    t = t[:t.index("</section>")]                                 # só o cartão da busca estadual na web
    ufs = re.findall(r'<input type="checkbox" name="ufs" value="([^"]+)"><span class="ep-termo">[^<]*</span><span>([^<]*)</span>', t)
    tecs = re.findall(r'<input type="checkbox" name="tecnologias" value="([^"]+)"><span>([^<]*)</span>', t)
    perfis = re.findall(r'<input type="radio" name="perfil" value="([^"]*)"[^>]*><span>([^<]*)</span>', t)
    assert ufs == [("SP", "São Paulo"), ("ZZ", "ZZ")]
    assert tecs == [("leitura_placas", "Leitura de placas de veículos"), ("tec_nova", "tec_nova")]
    assert perfis == [("", "Os dois perfis"), ("geral", "Geral"), ("x_novo", "X_novo")]


# ---------------------------------------------------------------- prévia aceita

@pytest.mark.parametrize("campos, args", [
    ([("ufs", "PI"), ("limite", "3")], ["--ufs", "PI", "--limite", "3"]),
    ([("ufs", " PI "), ("limite", " 003 ")], ["--ufs", "PI", "--limite", "3"]),
    ([("ufs", "SP"), ("ufs", "AC"), ("limite", "1")], ["--ufs", "SP", "AC", "--limite", "1"]),          # a ordem do formulário
    ([("ufs", "PI"), ("tecnologias", "leitura_placas"), ("limite", "2")],
     ["--ufs", "PI", "--tecnologias", "leitura_placas", "--limite", "2"]),
    ([("ufs", "PI"), ("tecnologias", "leitura_placas"), ("tecnologias", " reconhecimento_facial "), ("limite", "2")],
     ["--ufs", "PI", "--tecnologias", "leitura_placas", "reconhecimento_facial", "--limite", "2"]),
    ([("ufs", "PI"), ("perfil", "oficial"), ("limite", "2")], ["--ufs", "PI", "--perfil", "oficial", "--limite", "2"]),
    ([("ufs", "PI"), ("perfil", " geral "), ("limite", "2")], ["--ufs", "PI", "--perfil", "geral", "--limite", "2"]),
    ([("ufs", "PI"), ("perfil", ""), ("limite", "2")], ["--ufs", "PI", "--limite", "2"]),                # "Os dois perfis"
    ([("ufs", "PI"), ("perfil", "   "), ("limite", "2")], ["--ufs", "PI", "--limite", "2"]),
    ([("ufs", "PI"), ("limite", "0" * 99 + "1")], ["--ufs", "PI", "--limite", "1"]),
    ([("ufs", "PI"), ("limite", "9223372036854775807")], ["--ufs", "PI", "--limite", "9223372036854775807"]),
    ([("perfil", "geral"), ("limite", "4"), ("tecnologias", "reconhecimento_facial"), ("ufs", "AC"), ("ufs", "SP")],
     ["--ufs", "AC", "SP", "--tecnologias", "reconhecimento_facial", "--perfil", "geral", "--limite", "4"]),
], ids=lambda v: repr(v)[:70])
def test_previa_da_busca_estadual(est, campos, args):
    esperado = BASE + args
    r = _postar(est.cli, [("comando", "busca-web")] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert est.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(est.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (est.ids["maria"], "aguardando_codigo", esperado, 0.015)
    assert f"<strong>{CODIGO}</strong>" in r.text


def test_comando_com_espacos_e_campos_de_outros_comandos_ignorados(est):
    """Na busca estadual só entram ufs, tecnologias, perfil e limite: os campos das outras buscas, banco, de, auditoria,
    retomar e desconhecidos ficam de fora."""
    r = _postar(est.cli, [("comando", " busca-web "), ("ufs", "PI"), ("limite", "2"), ("termos", "ZZ9"), ("paginas", "0"),
                          ("conjunto", "Z"), ("fonte", "web"), ("amostra", "x"), ("lote", "0"), ("max_custo", "y"),
                          ("semente", "-"), ("estratificar", "z"), ("refazer", "z"), ("banco", "real"), ("de", "r1"),
                          ("auditoria", "5"), ("retomar", "x"), ("listar", "1"), ("outro", "1")])
    assert r.status_code == 200 and est.vistos == [BASE + ["--ufs", "PI", "--limite", "2"]]


@pytest.mark.parametrize("comando, campos, args", [
    ("academico", [], ["academico", "--banco", "vies"]),
    ("buscar-literatura", [("conjunto", "A")], ["buscar-literatura", "--banco", "vies", "--conjunto", "A"]),
], ids=["academico", "buscar-literatura"])
def test_campos_estaduais_ignorados_nas_outras_buscas(est, comando, campos, args):
    r = _postar(est.cli, [("comando", comando)] + campos + [("ufs", "XX"), ("tecnologias", "x"), ("perfil", "y")])
    assert r.status_code == 200 and est.vistos == [args]


# ---------------------------------------------------------------- formulário inválido: 400, nada gravado, sem estimativa

@pytest.mark.parametrize("campos, motivos", [
    ([("limite", "3")], [M_UFS_OBRIGATORIO]),
    ([("ufs", "XX"), ("limite", "3")], [M_UF("XX")]),
    ([("ufs", "pi"), ("limite", "3")], [M_UF("pi")]),
    ([("ufs", ""), ("limite", "3")], [M_UF("")]),
    ([("ufs", "  "), ("limite", "3")], [M_UF("")]),
    ([("ufs", "PI"), ("ufs", " PI"), ("limite", "3")], ["--ufs: 'PI' repetida"]),
    ([("ufs", "Piauí"), ("limite", "3")], [M_UF("Piauí")]),
    ([("ufs", "PI"), ("tecnologias", "drones"), ("limite", "3")], [M_TEC("drones")]),
    ([("ufs", "PI"), ("tecnologias", ""), ("limite", "3")], [M_TEC("")]),
    ([("ufs", "PI"), ("tecnologias", "leitura_placas"), ("tecnologias", "leitura_placas"), ("limite", "3")],
     ["--tecnologias: 'leitura_placas' repetida"]),
    ([("ufs", "PI"), ("tecnologias", "Leitura_placas"), ("limite", "3")], [M_TEC("Leitura_placas")]),
    ([("ufs", "PI"), ("perfil", "x"), ("limite", "3")], [M_PERFIL("x")]),
    ([("ufs", "PI"), ("perfil", "Oficial"), ("limite", "3")], [M_PERFIL("Oficial")]),
    ([("ufs", "PI"), ("perfil", "oficial"), ("perfil", " geral "), ("limite", "3")], [M_PERFIL(["oficial", "geral"])]),
    ([("ufs", "PI"), ("perfil", ""), ("perfil", ""), ("limite", "3")], [M_PERFIL(["", ""])]),
    ([("ufs", "PI")], [M_LIMITE_OBRIGATORIO]),
    ([("ufs", "PI"), ("limite", "")], [M_LIMITE_OBRIGATORIO]),
    ([("ufs", "PI"), ("limite", "  ")], [M_LIMITE_OBRIGATORIO]),
    ([("ufs", "PI"), ("limite", "0")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "-1")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "abc")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "1e2")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "2.0")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "２")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "9223372036854775808")], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "9" * 25)], [M_LIMITE]),
    ([("ufs", "PI"), ("limite", "1"), ("limite", "2")], [M_LIMITE]),
    ([], [M_UFS_OBRIGATORIO, M_LIMITE_OBRIGATORIO]),
    ([("ufs", "XX"), ("ufs", "XX"), ("tecnologias", "y"), ("perfil", "z"), ("limite", "0")],
     [M_UF("XX"), M_UF("XX"), "--ufs: 'XX' repetida", M_TEC("y"), M_PERFIL("z"), M_LIMITE]),
], ids=lambda v: repr(v)[:70])
def test_formulario_da_busca_estadual_invalido(est, campos, motivos):
    _recusado(est, _postar(est.cli, [("comando", "busca-web")] + campos), motivos)


@pytest.mark.parametrize("comandos", [["busca-web", "busca-web"], ["busca-web", "academico"], ["Busca-web"], ["busca_web"],
                                      ["pipeline-uf", "busca-web"], ["Baixar"], ["classificar", "busca-web"]], ids=repr)
def test_comando_estadual_invalido(est, comandos):
    campos = [("comando", c) for c in comandos] + [("ufs", "PI"), ("limite", "2")]
    _recusado(est, _postar(est.cli, campos), [T_FORMULARIO_INVALIDO])


def test_sem_opcoes_estaduais_o_comando_e_recusado(demo, tmp_path, monkeypatch):
    vistos = []
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa())
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    chamadas = []
    monkeypatch.setattr(PC, "comando_estadual", lambda *a: chamadas.append(a) or BASE)
    r = _postar(cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")])
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), r, [T_FORMULARIO_INVALIDO])
    assert chamadas == []


@pytest.mark.parametrize("comando", ["busca-web", "academico", "buscar-literatura", "triar-escopo"])
@pytest.mark.parametrize("campo", ["ufs", "tecnologias", "perfil"])
def test_valor_longo_ou_arquivo_nos_campos_estaduais(demo, tmp_path, monkeypatch, comando, campo):
    """Os campos novos têm a mesma regra de tipo e tamanho dos outros, qualquer que seja o comando escolhido."""
    triagem = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
    vistos = []
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa(),
                                      estadual=ESTADUAL, triagem=triagem)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    alvo = SimpleNamespace(copia=copia, vistos=vistos)
    base = [("comando", comando)] + {"busca-web": [("ufs", "PI"), ("limite", "2")], "academico": [],
                                     "buscar-literatura": [("conjunto", "A")],
                                     "triar-escopo": [("fonte", "artigos"), ("amostra", "5")]}[comando]
    longo = [(n, v) for n, v in base if n != campo] + [(campo, "P" + " " * 100)]
    _recusado(alvo, _postar(cli, longo), [T_FORMULARIO_INVALIDO])
    dados = {"csrf": _csrf(cli)}
    for n, v in base:
        if n != campo:
            dados[n] = v
    r = cli.post(URL, data=dados, files={campo: ("x.txt", b"PI", "text/plain")}, follow_redirects=False)
    _recusado(alvo, r, [T_FORMULARIO_INVALIDO])


def test_100_caracteres_ainda_valem_na_busca_estadual(est):
    r = _postar(est.cli, [("comando", "busca-web"), ("ufs", " " * 49 + "PI" + " " * 49), ("tecnologias", " " * 86 + "leitura_placas"),
                          ("perfil", " " * 93 + "oficial"), ("limite", "0" * 99 + "2")])
    assert r.status_code == 200
    assert est.vistos == [BASE + ["--ufs", "PI", "--tecnologias", "leitura_placas", "--perfil", "oficial", "--limite", "2"]]


# ---------------------------------------------------------------- âncoras

def test_usa_o_contrato_estadual_com_as_opcoes_do_contexto(est, monkeypatch):
    chamadas = []
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos: None)   # só as chamadas da rota contam
    original = PC.comando_estadual
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: chamadas.append((cmd, dict(valores), opcoes))
                        or original(cmd, valores, opcoes))
    monkeypatch.setattr(PC, "comando_equivalente", lambda *a: pytest.fail("a busca estadual não passa pelo contrato da geral"))
    monkeypatch.setattr(PC, "comando_triagem", lambda *a: pytest.fail("a busca estadual não passa pelo contrato da triagem"))
    original_previa = SV.preparar_previa
    monkeypatch.setattr(SV, "preparar_previa", lambda repo, **k: chamadas.append(("previa", k["argumentos"]))
                        or original_previa(repo, **k))
    r = _postar(est.cli, [("comando", "busca-web"), ("limite", "4"), ("perfil", "geral"), ("tecnologias", "leitura_placas"),
                          ("ufs", "SP"), ("ufs", "AC")])
    assert r.status_code == 200
    assert chamadas == [("busca-web", {"banco": "vies", "ufs": ["SP", "AC"], "tecnologias": ["leitura_placas"], "perfil": "geral",
                                       "limite": 4}, ESTADUAL),
                        ("previa", BASE + ["--ufs", "SP", "AC", "--tecnologias", "leitura_placas", "--perfil", "geral",
                                           "--limite", "4"])]
    assert list(chamadas[0][1]) == ["banco", "ufs", "tecnologias", "perfil", "limite"]


def test_so_as_chaves_informadas_entram_no_contrato(est, monkeypatch):
    chamadas = []
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos: None)   # só as chamadas da rota contam
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: chamadas.append(dict(valores)) or BASE + ["--ufs", "PI", "--limite", "1"])
    _postar(est.cli, [("comando", "busca-web"), ("perfil", " ")])
    _postar(est.cli, [("comando", "busca-web"), ("ufs", ""), ("tecnologias", " "), ("perfil", "x"), ("limite", "abc")])
    assert chamadas == [{"banco": "vies"}, {"banco": "vies", "ufs": [""], "tecnologias": [""], "perfil": "x", "limite": "abc"}]


def test_o_contrato_decide_os_argumentos(est, monkeypatch):
    """A lista que o contrato devolve é a que vai para a estimativa e para o pedido, sem retoque."""
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: BASE + ["--ufs", "AC", "--limite", "9"])
    r = _postar(est.cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")])
    assert r.status_code == 200 and est.vistos == [BASE + ["--ufs", "AC", "--limite", "9"]]


def test_o_limite_usa_o_leitor_do_formulario(est, monkeypatch):
    lidos = []
    original = ROTA._numero_do_formulario
    monkeypatch.setattr(ROTA, "_numero_do_formulario", lambda form, nome: lidos.append(nome) or original(form, nome))
    assert _postar(est.cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")]).status_code == 200
    assert lidos == ["limite"]


# ---------------------------------------------------------------- main: a regra do pedido pago

def test_busca_web_e_um_comando_executavel_por_pedido():
    assert EP.COMANDOS_EXECUTAVEIS_POR_PEDIDO == ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                                  "baixar", "classificar", "pipeline-uf",
                                                  "matriz-buscar-documentos", "matriz-preencher", "indexar-embeddings")


def test_opcoes_estadual_do_pedido_le_a_configuracao_na_hora(monkeypatch):
    assert main.opcoes_estadual_do_pedido() == PC.OpcoesEstadual(
        bancos=("vies",), ufs=tuple(C.UFS), tecnologias=tuple(V.TECNOLOGIAS), perfis=tuple(C.PERFIS_BUSCA_WEB))
    monkeypatch.setattr(C, "UFS", {"PI": "Piauí", "AC": "Acre"})
    monkeypatch.setattr(V, "TECNOLOGIAS", {"drones": "drones"})
    monkeypatch.setattr(C, "PERFIS_BUSCA_WEB", {"geral": None})
    assert main.opcoes_estadual_do_pedido() == PC.OpcoesEstadual(("vies",), ("PI", "AC"), ("drones",), ("geral",))


@pytest.mark.parametrize("argumentos, valores", [
    (BASE + ["--ufs", "PI", "--limite", "2"], {"banco": "vies", "ufs": ["PI"], "limite": 2}),
    (BASE + ["--ufs", "PI", "SP", "--tecnologias", "drones", "--perfil", "geral", "--limite", "2"],
     {"banco": "vies", "ufs": ["PI", "SP"], "tecnologias": ["drones"], "perfil": "geral", "limite": 2}),
    (["busca-web", "--banco", "real", "--ufs", "PI"], {"banco": "real", "ufs": ["PI"]}),
    (["busca-web", "--banco", "vies"], {"banco": "vies"}),
    (BASE + ["--ufs", "PI", "--limite", "2", "--auditoria", "0"], {"banco": "vies", "ufs": ["PI"], "limite": 2}),
    (BASE + ["--ufs", "PI", "--limite", "2", "--auditoria", "3", "--idioma-resultados", "lang_pt", "--paginas", "1",
             "--termos", "T1", "T2", "--de", "r1"],
     {"banco": "vies", "ufs": ["PI"], "limite": 2, "de": "r1", "termos": ["T1", "T2"], "paginas": 1,
      "idioma_resultados": "lang_pt", "auditoria": 3}),
], ids=["minimo", "completo", "real-sem-limite", "so-banco", "auditoria-zero", "opcoes-de-outras-etapas"])
def test_o_pedido_valida_a_busca_web_pelo_contrato_com_as_opcoes_do_pedido(monkeypatch, argumentos, valores):
    vistos = []
    marcador = PC.OpcoesEstadual(("vies",), ("PI",), ("drones",), ("geral",))
    monkeypatch.setattr(main, "opcoes_estadual_do_pedido", lambda: marcador)
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, v, opcoes: vistos.append((cmd, dict(v), opcoes)) or [])
    try:
        main.validar_argumentos_do_pedido(argumentos)
    except ValueError:
        pass                                                   # o banco é conferido depois do contrato
    assert vistos == [("busca-web", valores, marcador)] and vistos[0][2] is marcador
    assert list(vistos[0][1]) == list(valores)


@pytest.mark.parametrize("argumentos", [
    BASE + ["--ufs", "PI", "--limite", "1"],
    BASE + ["--ufs", "AC", "SP", "--tecnologias", "reconhecimento_facial", "leitura_placas", "--perfil", "oficial", "--limite", "7"],
    BASE + ["--ufs", "PI", "--perfil", "geral", "--limite", "9223372036854775807"],
    BASE + ["--ufs", "PI", "--limite", "1", "--auditoria", "0"],              # o padrão do parser
], ids=repr)
def test_o_pedido_aceita_a_busca_web_valida(argumentos):
    ns = main.validar_argumentos_do_pedido(list(argumentos))
    assert ns.cmd == "busca-web" and ns.banco == "vies"


@pytest.mark.parametrize("argumentos", [
    BASE + ["--limite", "1"],                                                  # sem UF
    BASE + ["--ufs", "PI"],                                                    # sem limite (regra 11)
    BASE + ["--ufs", "XX", "--limite", "1"],
    BASE + ["--ufs", "PI", "PI", "--limite", "1"],
    BASE + ["--ufs", "pi", "--limite", "1"],
    BASE + ["--ufs", "PI", "--tecnologias", "nada", "--limite", "1"],
    BASE + ["--ufs", "PI", "--tecnologias", "outra_ia", "outra_ia", "--limite", "1"],
    BASE + ["--ufs", "PI", "--perfil", "x", "--limite", "1"],
    BASE + ["--ufs", "PI", "--limite", "0"],
    BASE + ["--ufs", "PI", "--limite", "-3"],
    BASE + ["--ufs", "PI", "--limite", "1", "--retomar", "20260101T000000Z-abc"],
    BASE + ["--ufs", "PI", "--limite", "1", "--simulado"],
    BASE + ["--ufs", "PI", "--limite", "1", "--auditoria", "2"],              # o parser aceita, a busca-web não usa
    BASE + ["--ufs", "PI", "--limite", "1", "--de", "20260101T000000Z-abc"],
    BASE + ["--ufs", "PI", "--limite", "1", "--termos", "T1"],
    BASE + ["--ufs", "PI", "--limite", "1", "--paginas", "1"],
    BASE + ["--ufs", "PI", "--limite", "1", "--idioma-resultados", "lang_pt"],
    BASE + ["--ufs", "PI", "--limite", "1", "--pedido", "3"],
    ["busca-web", "--banco", "real", "--ufs", "PI", "--limite", "1"],
    ["busca-web", "--ufs", "PI", "--limite", "1"],                              # sem --banco é o banco real
], ids=repr)
def test_o_pedido_recusa_a_busca_web_invalida(argumentos):
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido(list(argumentos))
    assert str(e.value) == T_ARGS


@pytest.mark.parametrize("cmd", ["matriz-metadados", "tudo"])
def test_os_comandos_fora_do_pedido_continuam_recusados(cmd):
    with pytest.raises(ValueError) as e:
        main.validar_argumentos_do_pedido([cmd, "--banco", "vies", "--ufs", "PI", "--limite", "1"])
    assert str(e.value) == EP.M_COMANDO_NAO_EXECUTADO.format(comando=cmd)


# ---------------------------------------------------------------- estimativa

@pytest.mark.parametrize("n, limite, preco, esperado", [
    (0, None, 0.01, Estimativa(0, 0, 0.0)),
    (0, 5, None, Estimativa(0, 0, None)),
    (3, None, None, Estimativa(3, 0, None)),
    (3, None, 0.1, Estimativa(3, 0, 0.3)),
    (3, 2, 0.005, Estimativa(2, 0, 0.01)),
    (3, 3, 0.005, Estimativa(3, 0, 0.015)),
    (3, 5, 0.005, Estimativa(3, 0, 0.015)),
    (12, 9223372036854775807, 0.005, Estimativa(12, 0, 0.06)),
    (7, 1, 0.0000001, Estimativa(1, 0, 0.0)),
])
def test_estimar_busca_web(n, limite, preco, esperado):
    consultas = [object() for _ in range(n)]
    antes = list(consultas)
    assert estimativa_coleta.estimar_busca_web(consultas, limite, preco_por_chamada_usd=preco) == esperado
    assert consultas == antes


def test_estimar_busca_web_preco_e_limite_sao_opcionais():
    assert estimativa_coleta.estimar_busca_web([object(), object()]) == Estimativa(2, 0, None)


@pytest.fixture
def preco_web(monkeypatch):
    provedor = S.PROVEDORES["busca_web"]
    monkeypatch.setitem(S.OPCOES, provedor, {**S.OPCOES.get(provedor, {}), "preco_por_requisicao_usd": 0.01})
    return provedor


@pytest.mark.parametrize("argumentos, chamadas", [
    (BASE + ["--ufs", "PI", "--limite", "100"], len(C.MODELOS_WEB) * len(V.TECNOLOGIAS)),
    (BASE + ["--ufs", "PI", "--limite", "5"], 5),
    (BASE + ["--ufs", "PI", "SP", "--tecnologias", "reconhecimento_facial", "--perfil", "oficial", "--limite", "100"],
     2 * len([m for m in C.MODELOS_WEB if m.perfil == "oficial"])),
    (BASE + ["--ufs", "AC", "--tecnologias", "leitura_placas", "outra_ia", "--limite", "100"], 2 * len(C.MODELOS_WEB)),
], ids=["uma-uf", "limite", "perfil", "tecnologias"])
def test_estimativa_do_pedido_da_busca_web(preco_web, argumentos, chamadas):
    est = main.estimativa_do_pedido(list(argumentos))
    assert est == Estimativa(chamadas, 0, round(chamadas * 0.01, 6))


def test_estimativa_sem_preco_nao_tem_custo(monkeypatch):
    provedor = S.PROVEDORES["busca_web"]
    monkeypatch.setitem(S.OPCOES, provedor, {**S.OPCOES.get(provedor, {}), "preco_por_requisicao_usd": None})
    assert main.estimativa_do_pedido(BASE + ["--ufs", "PI", "--limite", "3"]) == Estimativa(3, 0, None)


def test_estimativa_recusa_a_busca_web_invalida(preco_web):
    with pytest.raises(ValueError) as e:
        main.estimativa_do_pedido(BASE + ["--ufs", "PI"])
    assert str(e.value) == T_ARGS


def test_estimativa_conta_as_consultas_da_mesma_regra_da_execucao(preco_web, monkeypatch):
    vistos = []
    monkeypatch.setattr(main, "_consultas_busca_web", lambda args: vistos.append((args.ufs, args.tecnologias, args.perfil))
                        or [object()] * 7)
    assert main.estimativa_do_pedido(BASE + ["--ufs", "PI", "--perfil", "geral", "--limite", "100"]) == Estimativa(7, 0, 0.07)
    assert main.estimativa_do_pedido(BASE + ["--ufs", "PI", "--limite", "4"]) == Estimativa(4, 0, 0.04)
    assert vistos == [(["PI"], None, "geral"), (["PI"], None, None)]


def test_consultas_busca_web_e_o_filtro_da_execucao():
    ns = main.construir_parser().parse_args(["busca-web", "--ufs", "SP", "PI", "--tecnologias", "outra_ia", "--perfil", "geral"])
    ids = [c.id for c in main._consultas_busca_web(ns)]
    assert ids == [f"{m.id}-{uf}-outra_ia" for m in C.MODELOS_WEB if m.perfil == "geral" for uf in C.UFS if uf in ("SP", "PI")]
    todas = main.construir_parser().parse_args(["busca-web", "--ufs", "PI"])
    assert len(main._consultas_busca_web(todas)) == len(C.MODELOS_WEB) * len(V.TECNOLOGIAS)


def test_a_execucao_usa_as_mesmas_consultas(ambiente_cli, monkeypatch):
    """A busca-web roda exatamente as consultas de `main._consultas_busca_web`: trocá-la muda o que é buscado."""
    vistos = []
    original = main._consultas_busca_web

    def uma_so(args):
        vistos.append(args.cmd)
        return original(args)[:1]
    monkeypatch.setattr(main, "_consultas_busca_web", uma_so)
    monkeypatch.setattr(sys, "argv", ["main.py", "busca-web", "--simulado", "--ufs", "PI", "--limite", "5"])
    main.main()
    import sqlite3
    conn = sqlite3.connect(ambiente_cli / "data" / "simulado.db")
    try:
        alvos = [r[0] for r in conn.execute("SELECT alvo_id FROM chamadas WHERE etapa='busca_web'")]
    finally:
        conn.close()
    assert vistos == ["busca-web"] and alvos == [f"{C.MODELOS_WEB[0].id}-PI-{next(iter(V.TECNOLOGIAS))}"]


# ---------------------------------------------------------------- no navegador

MEDIR = """() => {
  const cartao = [...document.querySelectorAll('section.ep-cartao')].find(s => s.querySelector('input[value="busca-web"]'));
  const opcoes = [...cartao.querySelectorAll('label.ep-opcao')].map(l => {
    const c = l.querySelector('input');
    const e = getComputedStyle(l);
    return {tipo: c.type, display: e.display, borda: e.borderTopWidth};
  });
  return {opcoes, rolagem: document.documentElement.scrollWidth - document.documentElement.clientWidth};
}"""


@pytest.mark.parametrize("largura", [1280, 390])
def test_cartao_estadual_no_navegador(demo, tmp_path, largura):  # noqa: F811
    """Com as 27 UFs e todas as tecnologias, as opções ficam nos cartões de opção das outras buscas e a página não rola para o
    lado no celular."""
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    reais = PC.OpcoesEstadual(bancos=("vies",), ufs=tuple(C.UFS), tecnologias=tuple(V.TECNOLOGIAS),
                              perfis=tuple(C.PERFIS_BUSCA_WEB))
    cli, contas, ids, _ = _montar(demo, tmp_path, estadual=reais)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r = cli.get(URL + "?aba=busca&tipo=busca-web")
    css = Path("painel/static/painel.css").read_text(encoding="utf-8")
    pagina = re.sub(r'<link[^>]+rel="stylesheet"[^>]*>', "", r.text).replace("</head>", "<style>" + css + "</style></head>", 1)
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": largura, "height": 900})
        pg.set_content(pagina)
        m = pg.evaluate(MEDIR)
        nav.close()
    tipos = [o["tipo"] for o in m["opcoes"]]
    assert tipos == ["checkbox"] * (len(C.UFS) + len(V.TECNOLOGIAS)) + ["radio"] * (1 + len(C.PERFIS_BUSCA_WEB))
    for o in m["opcoes"]:
        assert o["display"] == "flex" and o["borda"] == "1px", o
    assert m["rolagem"] <= 0
