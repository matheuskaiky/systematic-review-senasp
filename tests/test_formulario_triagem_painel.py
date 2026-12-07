"""Triagem de escopo pela página Nova execução do banco `vies`: o cartão do formulário, a leitura dos campos, a lista de
argumentos de `triar-escopo` montada pelo contrato único da triagem e a prévia do pedido, como nas buscas."""
import dataclasses
import json
import re
from types import SimpleNamespace

import pytest

import main
from aplicacao import execucao_paga_painel as SV
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import (CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos, _postar, _recusado,
                                       _texto)

URL = "/nova-execucao"
TRIAGEM = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
BASE = ["triar-escopo", "--banco", "vies"]

M_FONTE_OBRIGATORIA = "--fonte é obrigatório"
M_AMOSTRA = "--amostra precisa ser um inteiro de 1 a 9223372036854775807"
M_LOTE = "--lote precisa ser um inteiro de 1 a 25"
M_MAX_CUSTO = "--max-custo precisa ser um número maior que 0 e no máximo 1000000000"
M_AMOSTRA_OBRIGATORIA = ("Informe --amostra, --limite ou --tudo: enquanto não houver protocolo final de busca, a triagem "
                         "roda só sobre uma amostra.")
M_ESTRATIFICAR_REF = "--estratificar não vale com --fonte referencias (as referências não têm estratos)."


def _cartao(csrf, desativado=False):
    """O cartão da triagem exatamente como a página o mostra."""
    d = " disabled" if desativado else ""
    b = " ep-bloqueado" if desativado else ""
    return f"""<section class="cartao ep-cartao{b}">
  <h2>Triagem de escopo</h2>
  <form method="post" action="/nova-execucao">
    <input type="hidden" name="csrf" value="{csrf}">
    <input type="hidden" name="comando" value="triar-escopo">
    <fieldset class="ep-opcoes">
      <legend>Fonte</legend>
      <label class="ep-opcao"><input type="radio" name="fonte" value="artigos" checked{d}><span>Artigos</span></label>
      <label class="ep-opcao"><input type="radio" name="fonte" value="referencias"{d}><span>Referências da busca na web</span></label>
    </fieldset>
    <div class="ep-grade">
      <div class="ep-entrada"><label for="tr-amostra">Tamanho da amostra</label> <input type="number" name="amostra" min="1" required id="tr-amostra" aria-describedby="tr-amostra-ajuda"{d}> <p class="ep-ajuda" id="tr-amostra-ajuda">Obrigatório. Quantos itens a triagem sorteia e avalia.</p></div>
      <div class="ep-entrada"><label for="tr-semente">Semente da amostra</label> <input type="text" name="semente" maxlength="64" id="tr-semente" aria-describedby="tr-semente-ajuda"{d}> <p class="ep-ajuda" id="tr-semente-ajuda">Vazio usa a semente padrão. A mesma semente repete a mesma amostra.</p></div>
      <div class="ep-entrada"><label for="tr-lote">Itens por chamada</label> <input type="number" name="lote" min="1" max="25" id="tr-lote" aria-describedby="tr-lote-ajuda"{d}> <p class="ep-ajuda" id="tr-lote-ajuda">De 1 a 25. Vazio vale 10.</p></div>
      <div class="ep-entrada"><label for="tr-custo">Custo máximo (US$)</label> <input type="text" name="max_custo" inputmode="decimal" id="tr-custo" aria-describedby="tr-custo-ajuda"{d}> <p class="ep-ajuda" id="tr-custo-ajuda">Vazio vale US$ 0,5000.</p></div>
    </div>
    <fieldset class="ep-opcoes">
      <legend>Opções</legend>
      <label class="ep-opcao"><input type="checkbox" name="estratificar" value="1"{d}><span>Estratificar a amostra por relevância e termo (só com artigos)</span></label>
      <label class="ep-opcao"><input type="checkbox" name="refazer" value="1"{d}><span>Triar de novo os itens que já têm triagem com este prompt</span></label>
    </fieldset>
    <div class="ep-acoes"><button type="submit" class="botao"{d}>Ver a prévia da triagem</button></div>
  </form>
</section>"""


@pytest.fixture
def tri(demo, tmp_path, monkeypatch):
    vistos = []

    def estimar(argumentos):
        """Confere os argumentos pela regra única do pedido pago (como a estimativa real) e devolve um valor fixo."""
        vistos.append(list(argumentos))
        main.validar_argumentos_do_pedido(list(argumentos))
        return _estimativa(chamadas=1, custo=0.5)
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar, triagem=TRIAGEM)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, vistos=vistos)


# ---------------------------------------------------------------- a página

def test_cartao_da_triagem_depois_das_buscas(tri):
    r = tri.cli.get(URL + "?aba=triagem")
    assert r.status_code == 200
    assert _cartao(_csrf(tri.cli)) in r.text
    assert "<h2>Triagem de escopo</h2>" in r.text                             # a aba Triagem só tem o cartão da triagem
    assert "<h2>Busca acadêmica (Google Scholar)</h2>" not in r.text and "<h2>Busca de literatura na web</h2>" not in r.text
    assert r.text.count('value="triar-escopo"') == 1


def test_sem_concessao_o_cartao_vem_todo_desativado(demo, tmp_path):
    cli, contas, ids, _ = _montar(demo, tmp_path, triagem=TRIAGEM)
    _entrar(cli, "maria")                                     # sem concessão: a página mostra o motivo
    r = cli.get(URL + "?aba=triagem")
    assert r.status_code == 200 and 'id="execucao-bloqueada"' in r.text
    assert _cartao(_csrf(cli), desativado=True) in r.text


def test_sem_opcoes_de_triagem_nao_ha_cartao(demo, tmp_path):
    cli, contas, ids, _ = _montar(demo, tmp_path)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r = cli.get(URL + "?aba=triagem")
    assert r.status_code == 200
    for fragmento in ("Triagem de escopo", "triar-escopo", 'name="fonte"', 'name="amostra"', "Ver a prévia da triagem"):
        assert fragmento not in r.text, fragmento


def test_os_padroes_do_cartao_vem_das_opcoes(demo, tmp_path):
    outra = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=7, lote_padrao=3, max_custo_padrao_usd=1.25)
    cli, contas, ids, _ = _montar(demo, tmp_path, triagem=outra)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    t = cli.get(URL + "?aba=triagem").text
    assert ('<div class="ep-entrada"><label for="tr-lote">Itens por chamada</label> <input type="number" name="lote" min="1" '
            'max="7" id="tr-lote" aria-describedby="tr-lote-ajuda"> <p class="ep-ajuda" id="tr-lote-ajuda">De 1 a 7. Vazio vale '
            '3.</p></div>') in t
    assert ('<div class="ep-entrada"><label for="tr-custo">Custo máximo (US$)</label> <input type="text" name="max_custo" '
            'inputmode="decimal" id="tr-custo" aria-describedby="tr-custo-ajuda"> <p class="ep-ajuda" id="tr-custo-ajuda">Vazio '
            'vale US$ 1,2500.</p></div>') in t


# ---------------------------------------------------------------- prévia aceita

@pytest.mark.parametrize("campos, args", [
    ([("fonte", "artigos"), ("amostra", "5")], ["--fonte", "artigos", "--amostra", "5"]),
    ([("fonte", " referencias "), ("amostra", " 007 ")], ["--fonte", "referencias", "--amostra", "7"]),
    ([("fonte", "artigos"), ("amostra", "0" * 99 + "1")], ["--fonte", "artigos", "--amostra", "1"]),
    ([("fonte", "artigos"), ("amostra", "100000")], ["--fonte", "artigos", "--amostra", "100000"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", ""), ("lote", " "), ("max_custo", ""), ("estratificar", ""),
      ("refazer", "  ")], None),
    ([("fonte", "artigos"), ("amostra", "5"), ("estratificar", "1")], ["--fonte", "artigos", "--amostra", "5", "--estratificar"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("estratificar", " 1 ")], ["--fonte", "artigos", "--amostra", "5", "--estratificar"]),
    ([("fonte", "referencias"), ("amostra", "5"), ("refazer", "1")], ["--fonte", "referencias", "--amostra", "5", "--refazer"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", " rodada-2 ")],
     ["--fonte", "artigos", "--amostra", "5", "--semente", "rodada-2"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", "a" * 64)],
     ["--fonte", "artigos", "--amostra", "5", "--semente", "a" * 64]),
    ([("fonte", "artigos"), ("amostra", "5"), ("lote", "25")], ["--fonte", "artigos", "--amostra", "5", "--lote", "25"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("lote", "001")], ["--fonte", "artigos", "--amostra", "5", "--lote", "1"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0,25")], ["--fonte", "artigos", "--amostra", "5", "--max-custo", "0.25"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", " 1.5 ")], ["--fonte", "artigos", "--amostra", "5", "--max-custo", "1.5"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "2")], ["--fonte", "artigos", "--amostra", "5", "--max-custo", "2.0"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0.000001")],
     ["--fonte", "artigos", "--amostra", "5", "--max-custo", "1e-06"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "999999999,999999")],
     ["--fonte", "artigos", "--amostra", "5", "--max-custo", "999999999.999999"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1000000000")],
     ["--fonte", "artigos", "--amostra", "5", "--max-custo", "1000000000.0"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0010")], ["--fonte", "artigos", "--amostra", "5", "--max-custo", "10.0"]),
    ([("fonte", "artigos"), ("amostra", "30"), ("estratificar", "1"), ("semente", "s1"), ("lote", "3"), ("max_custo", "0.3"),
      ("refazer", "1")],
     ["--fonte", "artigos", "--amostra", "30", "--estratificar", "--semente", "s1", "--lote", "3", "--max-custo", "0.3",
      "--refazer"]),
], ids=lambda v: repr(v)[:70])
def test_previa_da_triagem(tri, campos, args):
    esperado = BASE + (args if args is not None else ["--fonte", "artigos", "--amostra", "5"])
    r = _postar(tri.cli, [("comando", "triar-escopo")] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert tri.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(tri.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (tri.ids["maria"], "aguardando_codigo", esperado, 0.5)
    assert f"<strong>{CODIGO}</strong>" in r.text


def test_comando_com_espacos_e_campos_de_outros_comandos_ignorados(tri):
    """Na triagem, só os campos dela entram: termos, páginas, conjunto, limite, tudo, retomar, banco e desconhecidos ficam de fora."""
    r = _postar(tri.cli, [("comando", " triar-escopo "), ("fonte", "artigos"), ("amostra", "5"), ("termos", "ZZ9"),
                          ("paginas", "0"), ("conjunto", "Z"), ("limite", "3"), ("tudo", "1"), ("retomar", "x"),
                          ("banco", "real"), ("curta", "1"), ("estimar", "1"), ("outro", "1")])
    assert r.status_code == 200 and tri.vistos == [BASE + ["--fonte", "artigos", "--amostra", "5"]]


def test_campos_da_triagem_ignorados_nas_buscas(tri):
    r = _postar(tri.cli, [("comando", "academico"), ("fonte", "web"), ("amostra", "x"), ("lote", "0"), ("max_custo", "y"),
                          ("semente", "-"), ("estratificar", "z"), ("refazer", "z")])
    assert r.status_code == 200 and tri.vistos == [["academico", "--banco", "vies"]]


# ---------------------------------------------------------------- formulário inválido: 400, nada gravado, sem estimativa

@pytest.mark.parametrize("campos, motivos", [
    ([("amostra", "5")], [M_FONTE_OBRIGATORIA]),
    ([("fonte", ""), ("amostra", "5")], [M_FONTE_OBRIGATORIA]),
    ([("fonte", "  "), ("amostra", "5")], [M_FONTE_OBRIGATORIA]),
    ([("fonte", "web"), ("amostra", "5")], ["--fonte inválido: 'web'; use um de: artigos, referencias"]),
    ([("fonte", "Artigos"), ("amostra", "5")], ["--fonte inválido: 'Artigos'; use um de: artigos, referencias"]),
    ([("fonte", "artigos"), ("fonte", " artigos "), ("amostra", "5")],
     ["--fonte inválido: ['artigos', 'artigos']; use um de: artigos, referencias"]),
    ([("fonte", "artigos")], [M_AMOSTRA_OBRIGATORIA]),
    ([("fonte", "artigos"), ("amostra", "")], [M_AMOSTRA_OBRIGATORIA]),
    ([("fonte", "artigos"), ("amostra", " ")], [M_AMOSTRA_OBRIGATORIA]),
    ([("fonte", "artigos"), ("amostra", "0")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "-1")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "abc")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "1e2")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "5.0")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "２")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "9223372036854775808")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "9" * 25)], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "1"), ("amostra", "2")], [M_AMOSTRA]),
    ([("fonte", "artigos"), ("amostra", "5"), ("lote", "0")], [M_LOTE]),
    ([("fonte", "artigos"), ("amostra", "5"), ("lote", "26")], [M_LOTE]),
    ([("fonte", "artigos"), ("amostra", "5"), ("lote", "x")], [M_LOTE]),
    ([("fonte", "artigos"), ("amostra", "5"), ("lote", "1"), ("lote", "1")], [M_LOTE]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0,0")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "-1")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "abc")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1e3")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "nan")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "inf")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1,5,0")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1.5.0")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1.")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", ".5")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0.1234567")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1000000000,000001")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "10000000000")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0" * 11)], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "US$ 1")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "１")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("max_custo", "1"), ("max_custo", "1")], [M_MAX_CUSTO]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", "-x")], ["--semente inválida: '-x'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", "a b")], ["--semente inválida: 'a b'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", "a" * 65)], ["--semente inválida: '" + "a" * 65 + "'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("semente", "s1"), ("semente", "s2")], ["--semente inválida: ['s1', 's2']"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("estratificar", "sim")],
     ["--estratificar precisa ser verdadeiro ou falso: 'sim'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("estratificar", "1"), ("estratificar", "1")],
     ["--estratificar precisa ser verdadeiro ou falso: ['1', '1']"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("refazer", "0")], ["--refazer precisa ser verdadeiro ou falso: '0'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("refazer", "true")], ["--refazer precisa ser verdadeiro ou falso: 'true'"]),
    ([("fonte", "artigos"), ("amostra", "5"), ("refazer", "1"), ("refazer", " 1")],
     ["--refazer precisa ser verdadeiro ou falso: ['1', '1']"]),
    ([("fonte", "referencias"), ("amostra", "5"), ("estratificar", "1")], [M_ESTRATIFICAR_REF]),
    ([("fonte", "web"), ("amostra", "0"), ("semente", "-"), ("lote", "99"), ("max_custo", "0"), ("estratificar", "x"),
      ("refazer", "x")],
     ["--fonte inválido: 'web'; use um de: artigos, referencias", M_AMOSTRA, "--estratificar precisa ser verdadeiro ou falso: 'x'",
      "--semente inválida: '-'", M_LOTE, M_MAX_CUSTO, "--refazer precisa ser verdadeiro ou falso: 'x'"]),
    ([("lote", "0")], [M_FONTE_OBRIGATORIA, M_LOTE, M_AMOSTRA_OBRIGATORIA]),
], ids=lambda v: repr(v)[:70])
def test_formulario_da_triagem_invalido(tri, campos, motivos):
    _recusado(tri, _postar(tri.cli, [("comando", "triar-escopo")] + campos), motivos)


@pytest.mark.parametrize("comandos", [["triar-escopo", "triar-escopo"], ["triar-escopo", "academico"], ["Triar-escopo"],
                                      ["triar_escopo"]], ids=repr)
def test_comando_da_triagem_invalido(tri, comandos):
    campos = [("comando", c) for c in comandos] + [("fonte", "artigos"), ("amostra", "5")]
    _recusado(tri, _postar(tri.cli, campos), [T_FORMULARIO_INVALIDO])


def test_amostra_acima_do_limite_do_pedido_nao_grava(tri):
    """O limite de 100000 da amostra é da regra do pedido pago, conferida na estimativa: a prévia mostra o motivo e nada é gravado."""
    r = _postar(tri.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "100001")])
    assert r.status_code == 200 and tri.vistos == [BASE + ["--fonte", "artigos", "--amostra", "100001"]]
    assert _pedidos(tri.copia) == [] and CODIGO not in r.text and EP.M_ARGUMENTOS_RECUSADOS in _texto(r)


def test_sem_opcoes_de_triagem_o_comando_e_recusado(demo, tmp_path, monkeypatch):
    vistos = []
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa())
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    chamadas = []
    monkeypatch.setattr(PC, "comando_triagem", lambda *a: chamadas.append(a) or BASE)
    r = _postar(cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")])
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), r, [T_FORMULARIO_INVALIDO])
    assert chamadas == []


@pytest.mark.parametrize("comando", ["triar-escopo", "academico", "buscar-literatura"])
@pytest.mark.parametrize("campo", ["fonte", "amostra", "semente", "lote", "max_custo", "estratificar", "refazer"])
def test_valor_longo_ou_arquivo_nos_campos_da_triagem(tri, comando, campo):
    """Os campos novos têm a mesma regra de tipo e tamanho dos outros, qualquer que seja o comando escolhido."""
    base = [("comando", comando)] + {"triar-escopo": [("fonte", "artigos"), ("amostra", "5")], "academico": [],
                                     "buscar-literatura": [("conjunto", "A")]}[comando]
    longo = [(n, v) for n, v in base if n != campo] + [(campo, "1" + " " * 100)]
    _recusado(tri, _postar(tri.cli, longo), [T_FORMULARIO_INVALIDO])
    dados = {"csrf": _csrf(tri.cli)}
    for n, v in base:
        if n != campo:
            dados[n] = v
    r = tri.cli.post(URL, data=dados, files={campo: ("x.txt", b"1", "text/plain")}, follow_redirects=False)
    _recusado(tri, r, [T_FORMULARIO_INVALIDO])


def test_100_caracteres_ainda_valem_na_triagem(tri):
    r = _postar(tri.cli, [("comando", "triar-escopo"), ("fonte", " " * 45 + "artigos" + " " * 48), ("amostra", "0" * 99 + "5"),
                          ("lote", "0" * 99 + "3"), ("max_custo", " " * 96 + "0,25"), ("estratificar", " " * 99 + "1")])
    assert r.status_code == 200
    assert tri.vistos == [BASE + ["--fonte", "artigos", "--amostra", "5", "--estratificar", "--lote", "3", "--max-custo", "0.25"]]


# ---------------------------------------------------------------- âncoras

def test_usa_o_contrato_da_triagem_com_as_opcoes_do_contexto(tri, monkeypatch):
    chamadas = []
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos: None)   # só as chamadas da rota contam
    original = PC.comando_triagem
    monkeypatch.setattr(PC, "comando_triagem", lambda valores, opcoes: chamadas.append((dict(valores), opcoes))
                        or original(valores, opcoes))
    monkeypatch.setattr(PC, "comando_equivalente", lambda *a: pytest.fail("a triagem não passa pelo contrato das buscas"))
    original_previa = SV.preparar_previa
    monkeypatch.setattr(SV, "preparar_previa", lambda repo, **k: chamadas.append(("previa", k["argumentos"]))
                        or original_previa(repo, **k))
    r = _postar(tri.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5"), ("lote", "3"),
                          ("max_custo", "0,5"), ("estratificar", "1"), ("semente", "s")])
    assert r.status_code == 200
    assert chamadas == [({"fonte": "artigos", "amostra": 5, "lote": 3, "max_custo": 0.5, "estratificar": True, "semente": "s"},
                         TRIAGEM),
                        ("previa", BASE + ["--fonte", "artigos", "--amostra", "5", "--estratificar", "--semente", "s",
                                           "--lote", "3", "--max-custo", "0.5"])]
    assert chamadas[0][1] is not None


def test_o_contrato_decide_os_argumentos(tri, monkeypatch):
    """A lista que o contrato devolve é a que vai para a estimativa e para o pedido, sem retoque."""
    monkeypatch.setattr(PC, "comando_triagem", lambda valores, opcoes: BASE + ["--fonte", "referencias", "--amostra", "2"])
    r = _postar(tri.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")])
    assert r.status_code == 200 and tri.vistos == [BASE + ["--fonte", "referencias", "--amostra", "2"]]


def test_os_numeros_usam_o_leitor_do_formulario(tri, monkeypatch):
    lidos = []
    original = ROTA._numero_do_formulario
    monkeypatch.setattr(ROTA, "_numero_do_formulario", lambda form, nome: lidos.append(nome) or original(form, nome))
    assert _postar(tri.cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5"), ("lote", "2")]).status_code == 200
    assert sorted(lidos) == ["amostra", "lote"]


# ---------------------------------------------------------------- main: uma regra só para o painel e o pedido

def test_opcoes_triagem_do_pedido_le_a_configuracao_na_hora(monkeypatch):
    import main
    from config import triagem_escopo as TE
    assert main.opcoes_triagem_do_pedido() == PC.OpcoesTriagem(
        fontes=("artigos", "referencias"), lote_maximo=TE.LOTE_MAXIMO_VIES, lote_padrao=TE.LOTE_PADRAO_VIES,
        max_custo_padrao_usd=TE.MAX_CUSTO_PADRAO_VIES_USD, config_prompt=TE.config_vies(main.EIXOS_EXPLORACAO))
    monkeypatch.setattr(TE, "LOTE_MAXIMO_VIES", 9)
    monkeypatch.setattr(TE, "LOTE_PADRAO_VIES", 4)
    monkeypatch.setattr(TE, "MAX_CUSTO_PADRAO_VIES_USD", 0.75)
    assert main.opcoes_triagem_do_pedido() == PC.OpcoesTriagem(("artigos", "referencias"), 9, 4, 0.75,
                                                                  TE.config_vies(main.EIXOS_EXPLORACAO))


def test_o_pedido_valida_com_as_mesmas_opcoes(monkeypatch):
    import main
    vistos = []
    marcador = PC.OpcoesTriagem(("artigos",), 2, 1, 0.1)
    monkeypatch.setattr(main, "opcoes_triagem_do_pedido", lambda: marcador)
    monkeypatch.setattr(PC, "comando_triagem", lambda valores, opcoes: vistos.append(opcoes) or [])
    main.validar_argumentos_do_pedido(["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "5"])
    assert vistos == [marcador] and vistos[0] is marcador


def test_opcoes_triagem_exige_os_quatro_campos():
    assert [f.name for f in dataclasses.fields(PC.OpcoesTriagem)] == ["fontes", "lote_maximo", "lote_padrao",
                                                                      "max_custo_padrao_usd", "config_prompt"]
    with pytest.raises(TypeError):
        PC.OpcoesTriagem(("artigos",), 5)
    with pytest.raises(TypeError):
        PC.OpcoesTriagem(("artigos",), 5, 1)


# ---------------------------------------------------------------- no navegador

MEDIR = """() => {
  const cartao = [...document.querySelectorAll('section.ep-cartao')].find(s => s.querySelector('input[value="triar-escopo"]'));
  const opcoes = [...cartao.querySelectorAll('label.ep-opcao')].map(l => {
    const c = l.querySelector('input');
    const a = l.getBoundingClientRect(), b = c.getBoundingClientRect(), e = getComputedStyle(l);
    return {tipo: c.type, topo: b.top - a.top - parseFloat(e.paddingTop) - parseFloat(e.borderTopWidth), display: e.display,
            borda: e.borderTopWidth};
  });
  return {opcoes, rolagem: document.documentElement.scrollWidth - document.documentElement.clientWidth};
}"""


@pytest.mark.parametrize("largura", [1280, 390])
def test_opcoes_da_triagem_em_cartoes_no_navegador(demo, tmp_path, largura):  # noqa: F811
    """Os botões de rádio da fonte e as caixas de marcar das opções ficam no mesmo cartão de opção das buscas, com o controle no
    alto, e a página não rola para o lado no celular."""
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    cli, contas, ids, _ = _montar(demo, tmp_path, triagem=TRIAGEM)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r = cli.get(URL + "?aba=triagem")
    css = Path("painel/static/painel.css").read_text(encoding="utf-8")
    pagina = re.sub(r'<link[^>]+rel="stylesheet"[^>]*>', "", r.text).replace("</head>", "<style>" + css + "</style></head>", 1)
    with sync_playwright() as p:
        nav = p.chromium.launch()
        pg = nav.new_page(viewport={"width": largura, "height": 900})
        pg.set_content(pagina)
        m = pg.evaluate(MEDIR)
        nav.close()
    assert [o["tipo"] for o in m["opcoes"]] == ["radio", "radio", "checkbox", "checkbox"]
    for o in m["opcoes"]:
        assert o["display"] == "flex" and o["borda"] == "1px" and 0 <= o["topo"] <= 8, o
    assert m["rolagem"] <= 0
