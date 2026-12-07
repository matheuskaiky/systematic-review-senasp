"""Índice semântico pela página Nova execução do banco `vies`: o cartão "Índice semântico dos artigos" fica na aba Triagem,
logo depois do cartão da triagem, com três campos curtos na grade; o formulário leva à prévia de `indexar-embeddings` com a
lista canônica de `comando_indexacao` (lote vazio vale 100), e o pedido criado segue a confirmação de sempre."""
import json
import re
from types import SimpleNamespace

import pytest

import main
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from dominio.parametros_coleta import ErroParametrosColeta
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _motivos, _pedidos, _postar, _recusado, _sem_confirmacao, _texto
from test_formulario_triagem_painel import TRIAGEM, _cartao, tri  # noqa: F401
from test_formulario_estadual_painel import ESTADUAL
from test_confirmacao_execucao_paga import Executor, _pedido
from test_nova_execucao_ux56 import TELAS, ROLAGEM, TIPOS_BUSCA, _html, _medir

URL = "/nova-execucao"
IDX = "indexar-embeddings"
BASE = [IDX, "--banco", "vies"]
MAXI = 9223372036854775807

T_TITULO = "<h2>Índice semântico dos artigos</h2>"
T_EXPLICA = ('<p class="explica">Gera os vetores de título e resumo dos artigos que ainda não os têm com o modelo configurado; '
             'os já indexados são pulados. A prévia mostra o comando equivalente e o custo máximo.</p>')
T_BOTAO = "Ver a prévia da indexação"
M_LIMITE_OU_IDS = "informe --limite ou --ids"
M_LIMITE = f"--limite precisa ser um inteiro de 1 a {MAXI}"
M_LOTE = "--lote precisa ser um inteiro de 1 a 100"
M_MAX_OBRIGATORIO = "--max-custo é obrigatório"
M_MAX_CUSTO = "--max-custo precisa ser um número maior que 0 e no máximo 1000000000"


VALIDO = [("comando", IDX), ("limite", "5"), ("max_custo", "0,5")]


def _recusado_depois_de_um_aceito(tri, campos, motivos):  # noqa: F811
    """Primeiro um formulário válido da indexação chega à prévia (um pedido, uma estimativa); depois `campos` é recusado com
    `motivos` sem gravar outro pedido nem pedir outra estimativa."""
    r = _postar(tri.cli, VALIDO)
    assert r.status_code == 200 and tri.vistos == [BASE + ["--limite", "5", "--lote", "100", "--max-custo", "0.5"]]
    assert len(_pedidos(tri.copia)) == 1
    _recusado_mais_uma_vez(tri, _postar(tri.cli, campos), motivos)


def _recusado_mais_uma_vez(tri, r, motivos):
    assert r.status_code == 400 and r.headers["cache-control"] == "no-store"
    assert _motivos(r) == motivos
    assert "comando-equivalente" not in r.text and "/execucoes-pagas/confirmar" not in r.text
    assert len(tri.vistos) == 1 and len(_pedidos(tri.copia)) == 1


def _cartao_ix(csrf, desativado=False):
    """O cartão do índice semântico exatamente como a página o mostra."""
    d = " disabled" if desativado else ""
    b = " ep-bloqueado" if desativado else ""
    return f"""<section class="cartao ep-cartao{b}">
  {T_TITULO}
  {T_EXPLICA}
  <form method="post" action="/nova-execucao">
    <input type="hidden" name="csrf" value="{csrf}">
    <input type="hidden" name="comando" value="indexar-embeddings">
    <div class="ep-grade">
      <div class="ep-entrada"><label for="ix-limite">Máximo de artigos</label> <input type="number" name="limite" min="1" required id="ix-limite" aria-describedby="ix-limite-ajuda"{d}> <p class="ep-ajuda" id="ix-limite-ajuda">Obrigatório.</p></div>
      <div class="ep-entrada"><label for="ix-lote">Textos por chamada</label> <input type="number" name="lote" min="1" max="100" id="ix-lote" aria-describedby="ix-lote-ajuda"{d}> <p class="ep-ajuda" id="ix-lote-ajuda">De 1 a 100. Vazio vale 100.</p></div>
      <div class="ep-entrada"><label for="ix-custo">Teto de custo (US$)</label> <input type="text" name="max_custo" inputmode="decimal" required id="ix-custo" aria-describedby="ix-custo-ajuda"{d}> <p class="ep-ajuda" id="ix-custo-ajuda">Obrigatório.</p></div>
    </div>
    <div class="ep-acoes"><button type="submit" class="botao"{d}>{T_BOTAO}</button></div>
  </form>
</section>
"""


def _pagina(demo, tmp_path, triagem=TRIAGEM, estadual=None, conceder=True):  # noqa: F811
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=triagem, estadual=estadual,
                                      estimar=lambda a: _estimativa(1, 0.5))
    if conceder:
        _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return cli


def _secao_ix(t):
    """O cartão que contém o formulário da indexação (o trecho entre o `<section` e o `</section>`)."""
    assert t.count('value="indexar-embeddings"') == 1, "o cartão da indexação não está na página"
    i = t.index('value="indexar-embeddings"')
    return t[t.rindex("<section", 0, i):t.index("</section>", i) + len("</section>")]


# ---------------------------------------------------------------- a página

@pytest.mark.parametrize("conceder", [True, False], ids=["com-concessao", "sem-concessao"])
def test_cartao_exato_logo_depois_da_triagem(demo, tmp_path, conceder):  # noqa: F811
    cli = _pagina(demo, tmp_path, conceder=conceder)
    r = cli.get(URL + "?aba=triagem")
    assert r.status_code == 200
    csrf = _csrf(cli)
    assert _cartao(csrf, desativado=not conceder) + "\n" + _cartao_ix(csrf, desativado=not conceder) in r.text
    assert r.text.count(T_TITULO) == 1 and r.text.count('value="indexar-embeddings"') == 1
    depois = r.text.split(_cartao_ix(csrf, desativado=not conceder))[1].split("</main>")[0]
    assert "<section" not in depois and "<form" not in depois                    # o último cartão da aba


@pytest.mark.parametrize("triagem, estadual", [(TRIAGEM, None), (TRIAGEM, ESTADUAL), (None, ESTADUAL), (None, None)])
def test_aba_busca_sem_o_cartao(demo, tmp_path, triagem, estadual):  # noqa: F811
    cli = _pagina(demo, tmp_path, triagem=triagem, estadual=estadual)
    tipos = TIPOS_BUSCA if estadual is not None else TIPOS_BUSCA[:2]
    for consulta in ["", "?aba=busca"] + [f"?aba=busca&tipo={t}" for t in tipos]:
        t = cli.get(URL + consulta).text
        for fragmento in ("Índice semântico dos artigos", 'value="indexar-embeddings"', 'id="ix-', T_BOTAO):
            assert fragmento not in t, (consulta, fragmento)


def test_sem_opcoes_de_triagem_nao_ha_cartao(demo, tmp_path):  # noqa: F811
    cli = _pagina(demo, tmp_path, triagem=None)
    t = cli.get(URL + "?aba=triagem").text
    for fragmento in ("Índice semântico dos artigos", 'value="indexar-embeddings"', 'id="ix-', T_BOTAO):
        assert fragmento not in t, fragmento


def test_rotulo_e_ajuda_do_cartao_apontam_para_o_campo(demo, tmp_path):  # noqa: F811
    cli = _pagina(demo, tmp_path)
    t = cli.get(URL + "?aba=triagem").text
    secao = _secao_ix(t)
    assert secao.count('<div class="ep-grade">') == 1
    blocos = re.findall(r'<div class="ep-entrada">(.*?)</div>', secao)
    vistos = []
    for b in blocos:
        rot = re.search(r'<label for="([^"]+)">', b).group(1)
        campo = re.search(r'<input [^>]*\bid="([^"]+)" aria-describedby="([^"]+)">', b)
        ajuda = re.search(r'<p class="ep-ajuda" id="([^"]+)">', b).group(1)
        assert rot == campo.group(1) and campo.group(2) == ajuda == rot + "-ajuda"
        assert t.count(f'id="{rot}"') == 1 and t.count(f'id="{ajuda}"') == 1
        vistos.append(rot)
    assert vistos == ["ix-limite", "ix-lote", "ix-custo"]
    nomes = re.findall(r'<input[^>]*\bname="([^"]+)"', secao)
    assert nomes == ["csrf", "comando", "limite", "lote", "max_custo"]


def test_sem_concessao_disabled_e_o_ultimo_atributo(demo, tmp_path):  # noqa: F811
    cli = _pagina(demo, tmp_path, conceder=False)
    secao = _secao_ix(cli.get(URL + "?aba=triagem").text)
    controles = re.findall(r"<(?:input|button)[^>]*>", secao)
    visiveis = [c for c in controles if 'type="hidden"' not in c]
    assert len(visiveis) == 4
    for c in visiveis:
        assert c.endswith(" disabled>") and c.count("disabled") == 1, c


# ---------------------------------------------------------------- prévia aceita

@pytest.mark.parametrize("campos, args", [
    ([("limite", "5"), ("lote", ""), ("max_custo", "0,5")], ["--limite", "5", "--lote", "100", "--max-custo", "0.5"]),
    ([("limite", "5"), ("max_custo", "0,5")], ["--limite", "5", "--lote", "100", "--max-custo", "0.5"]),
    ([("limite", "5"), ("lote", "   "), ("max_custo", "0,5")], ["--limite", "5", "--lote", "100", "--max-custo", "0.5"]),
    ([("limite", "5"), ("lote", "1"), ("max_custo", "0,5")], ["--limite", "5", "--lote", "1", "--max-custo", "0.5"]),
    ([("limite", "5"), ("lote", "100"), ("max_custo", "0,5")], ["--limite", "5", "--lote", "100", "--max-custo", "0.5"]),
    ([("limite", "5"), ("lote", "007"), ("max_custo", "0.25")], ["--limite", "5", "--lote", "7", "--max-custo", "0.25"]),
    ([("limite", " 5"), ("max_custo", "2")], ["--limite", "5", "--lote", "100", "--max-custo", "2.0"]),
    ([("limite", " 007 "), ("max_custo", " 1.5 ")], ["--limite", "7", "--lote", "100", "--max-custo", "1.5"]),
    ([("limite", "0" * 99 + "1"), ("max_custo", "0.000001")], ["--limite", "1", "--lote", "100", "--max-custo", "1e-06"]),
    ([("limite", str(MAXI)), ("max_custo", "1000000000")], ["--limite", str(MAXI), "--lote", "100", "--max-custo", "1000000000.0"]),
    ([("limite", "5"), ("max_custo", "0,5"), ("banco", "real"), ("outro", "1"), ("estimar", "1"), ("prompt", "x")],
     ["--limite", "5", "--lote", "100", "--max-custo", "0.5"]),
], ids=lambda v: repr(v)[:70])
def test_previa_da_indexacao(tri, campos, args):  # noqa: F811
    esperado = BASE + args
    r = _postar(tri.cli, [("comando", IDX)] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert tri.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(tri.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (tri.ids["maria"], "aguardando_codigo", esperado, 0.5)
    assert f"<strong>{CODIGO}</strong>" in r.text


def test_linha_de_comando_exata_da_previa(tri):  # noqa: F811
    r = _postar(tri.cli, [("comando", " indexar-embeddings "), ("limite", "12"), ("lote", "50"), ("max_custo", "0,75")])
    assert r.status_code == 200
    assert "python main.py indexar-embeddings --banco vies --limite 12 --lote 50 --max-custo 0.75" in _texto(r)


# ---------------------------------------------------------------- formulário inválido: 400, nada gravado, sem estimativa

@pytest.mark.parametrize("campos, motivos", [
    ([("limite", ""), ("max_custo", "0,5")], [M_LIMITE_OU_IDS]),
    ([("limite", "  "), ("max_custo", "0,5")], [M_LIMITE_OU_IDS]),
    ([("max_custo", "0,5")], [M_LIMITE_OU_IDS]),
    ([("limite", "0"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "-1"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "abc"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "5.0"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "1e2"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "２"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", str(MAXI + 1)), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", str(10 ** 30)), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "9" * 100), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "1"), ("limite", "2"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("limite", "5"), ("lote", "0"), ("max_custo", "0,5")], [M_LOTE]),
    ([("limite", "5"), ("lote", "101"), ("max_custo", "0,5")], [M_LOTE]),
    ([("limite", "5"), ("lote", "x"), ("max_custo", "0,5")], [M_LOTE]),
    ([("limite", "5"), ("lote", "-1"), ("max_custo", "0,5")], [M_LOTE]),
    ([("limite", "5"), ("lote", "1"), ("lote", "1"), ("max_custo", "0,5")], [M_LOTE]),
    ([("limite", "5"), ("max_custo", "")], [M_MAX_OBRIGATORIO]),
    ([("limite", "5"), ("max_custo", "   ")], [M_MAX_OBRIGATORIO]),
    ([("limite", "5")], [M_MAX_OBRIGATORIO]),
    ([("limite", "5"), ("max_custo", "abc")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "0")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "0,0")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "-1")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "nan")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "inf")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "1e999")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "1000000000,000001")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "US$ 1")], [M_MAX_CUSTO]),
    ([("limite", "5"), ("max_custo", "1"), ("max_custo", "1")], [M_MAX_CUSTO]),
    ([("limite", "0"), ("lote", "0"), ("max_custo", "")], [M_LIMITE, M_LOTE, M_MAX_OBRIGATORIO]),
    ([("lote", "101"), ("max_custo", "abc")], [M_LIMITE_OU_IDS, M_LOTE, M_MAX_CUSTO]),
], ids=lambda v: repr(v)[:70])
def test_formulario_da_indexacao_invalido(tri, campos, motivos):  # noqa: F811
    _recusado(tri, _postar(tri.cli, [("comando", IDX)] + campos), motivos)


# os campos que os cartões das buscas e da triagem enviam e a indexação não tem
OUTROS_CAMPOS = ("termos", "paginas", "conjunto", "fonte", "amostra", "semente", "estratificar", "refazer", "ufs", "tecnologias",
                 "perfil", "de", "so_sem_pagina", "so_nao_classificadas", "ids", "doi_aberto", "core", "repetir_falhas",
                 "leitura_api", "consultas_livres")


@pytest.mark.parametrize("valor", ["1", ""], ids=["com-valor", "vazio"])
@pytest.mark.parametrize("campo", OUTROS_CAMPOS)
def test_campo_de_outro_cartao_invalida_o_formulario(tri, campo, valor):  # noqa: F811
    _recusado_depois_de_um_aceito(tri, VALIDO + [(campo, valor)], [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campo", ["limite", "lote", "max_custo"])
def test_valor_longo_ou_arquivo_nos_campos_da_indexacao(tri, campo):  # noqa: F811
    base = [("limite", "5"), ("lote", "3"), ("max_custo", "0,5")]
    longo = [(n, v) for n, v in base if n != campo] + [(campo, "1" + " " * 100)]
    _recusado_depois_de_um_aceito(tri, [("comando", IDX)] + longo, [T_FORMULARIO_INVALIDO])
    dados = {"csrf": _csrf(tri.cli), "comando": IDX}
    for n, v in base:
        if n != campo:
            dados[n] = v
    r = tri.cli.post(URL, data=dados, files={campo: ("x.txt", b"1", "text/plain")}, follow_redirects=False)
    _recusado_mais_uma_vez(tri, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("comandos", [[IDX, IDX], [IDX, "triar-escopo"], ["Indexar-embeddings"], ["indexar_embeddings"]],
                         ids=repr)
def test_comando_da_indexacao_invalido(tri, comandos):  # noqa: F811
    campos = [("comando", c) for c in comandos] + [("limite", "5"), ("max_custo", "0,5")]
    _recusado_depois_de_um_aceito(tri, campos, [T_FORMULARIO_INVALIDO])


def test_sem_opcoes_de_triagem_a_indexacao_e_recusada(demo, tmp_path, monkeypatch):  # noqa: F811
    """Comportamento de hoje mantido: sem opções de triagem não há aba Triagem e o comando é desconhecido."""
    vistos = []
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa())
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    chamadas = []
    monkeypatch.setattr(PC, "comando_indexacao", lambda *a: chamadas.append(a) or BASE)
    r = _postar(cli, [("comando", IDX), ("limite", "5"), ("max_custo", "0,5")])
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), r, [T_FORMULARIO_INVALIDO])
    assert chamadas == []


# ---------------------------------------------------------------- âncoras

def test_usa_o_construtor_canonico_da_indexacao(tri, monkeypatch):  # noqa: F811
    chamadas = []
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos: None)   # só as chamadas da rota contam
    marcador = BASE + ["--limite", "2", "--lote", "3", "--max-custo", "0.25"]
    monkeypatch.setattr(PC, "comando_indexacao", lambda valores: chamadas.append(dict(valores)) or list(marcador))
    for nome in ("comando_triagem", "comando_matriz", "comando_equivalente", "comando_estadual"):
        monkeypatch.setattr(PC, nome, lambda *a, _n=nome: pytest.fail(f"a indexação não passa por {_n}"))
    r = _postar(tri.cli, [("comando", IDX), ("limite", "5"), ("max_custo", "0,5")])
    assert r.status_code == 200
    assert chamadas == [{"banco": "vies", "limite": 5, "lote": 100, "max_custo": 0.5}]
    assert tri.vistos == [marcador]
    assert "python main.py " + " ".join(marcador) in _texto(r)
    [(_, _, _, argumentos, _)] = _pedidos(tri.copia)
    assert json.loads(argumentos) == marcador


def test_erros_do_construtor_viram_os_motivos(tri, monkeypatch):  # noqa: F811
    def recusar(valores):
        raise ErroParametrosColeta(("primeiro motivo", "segundo motivo"))
    monkeypatch.setattr(PC, "comando_indexacao", recusar)
    _recusado(tri, _postar(tri.cli, [("comando", IDX), ("limite", "5"), ("max_custo", "0,5")]),
              ["primeiro motivo", "segundo motivo"])


def test_os_valores_usam_os_leitores_do_formulario(tri, monkeypatch):  # noqa: F811
    lidos = []
    original = ROTA._numero_do_formulario
    monkeypatch.setattr(ROTA, "_numero_do_formulario", lambda form, nome: lidos.append(nome) or original(form, nome))
    original_custo = ROTA._max_custo_do_formulario
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario",
                        lambda form, valores: lidos.append("max_custo") or original_custo(form, valores))
    r = _postar(tri.cli, [("comando", IDX), ("limite", "5"), ("lote", "2"), ("max_custo", "0,5")])
    assert r.status_code == 200
    assert sorted(lidos) == ["limite", "lote", "max_custo"]


# ---------------------------------------------------------------- confirmação: o pedido de sempre

def test_confirmar_o_codigo_dispara_o_pedido_canonico(demo, tmp_path, monkeypatch):  # noqa: F811
    executor = Executor()

    def estimar(argumentos):
        """Confere os argumentos pela regra única do pedido pago e devolve um valor fixo."""
        main.validar_argumentos_do_pedido(list(argumentos))
        return _estimativa(1, 0.5)
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM, executor=executor, estimar=estimar)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    r = _postar(cli, [("comando", IDX), ("limite", "3"), ("max_custo", "0,2")])
    assert r.status_code == 200
    pid = int(re.search(r'name="pedido" value="([0-9]+)"', r.text).group(1))
    r = cli.post("/execucoes-pagas/confirmar", data={"csrf": _csrf(cli), "pedido": str(pid), "codigo": CODIGO},
                 follow_redirects=False)
    assert r.status_code == 200
    assert executor.chamadas == [["executar-pedido", "--pedido", str(pid)]]
    assert _pedido(copia, pid)[0] == "confirmado"
    [(pid2, _, _, argumentos, _)] = _pedidos(copia)
    assert pid2 == pid and json.loads(argumentos) == BASE + ["--limite", "3", "--lote", "100", "--max-custo", "0.2"]


def test_sem_concessao_o_post_direto_e_recusado_e_nada_se_confirma(demo, tmp_path, monkeypatch):  # noqa: F811
    """Quem não tem concessão e envia um formulário válido da indexação direto à rota recebe 403 com o motivo de sempre: a
    estimativa não é pedida, nenhum pedido é gravado e uma confirmação depois não dispara nada."""
    executor, vistos = Executor(), []
    cli, contas, ids, copia = _montar(demo, tmp_path, triagem=TRIAGEM, executor=executor,
                                      estimar=lambda a: vistos.append(list(a)) or _estimativa(1, 0.5))
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    _entrar(cli, "maria")                                                          # sem concessão
    r = _postar(cli, VALIDO)
    assert r.status_code == 403 and r.headers["cache-control"] == "no-store"
    assert _motivos(r) == [EP.M_AUSENTE]
    _sem_confirmacao(r)
    assert "python main.py indexar-embeddings --banco vies --limite 5 --lote 100 --max-custo 0.5" in _texto(r)
    assert vistos == [] and _pedidos(copia) == []
    c = cli.post("/execucoes-pagas/confirmar", data={"csrf": _csrf(cli), "pedido": "1", "codigo": CODIGO},
                 follow_redirects=False)
    assert c.status_code == 403
    assert executor.chamadas == [] and _pedidos(copia) == []


# ---------------------------------------------------------------- no navegador

MEDIR = """() => {
  const cartao = [...document.querySelectorAll('section.ep-cartao')].find(s => s.querySelector('input[value="indexar-embeddings"]'));
  if (!cartao) return null;
  const es = [...cartao.querySelectorAll('.ep-grade > .ep-entrada')];
  return {rolagem: """ + ROLAGEM + """, entradas: es.map(e => {
    const r = e.getBoundingClientRect(), i = e.querySelector('input');
    return {nome: i.name, top: Math.round(r.top), bottom: r.bottom, left: Math.round(r.left), right: r.right, largura: r.width,
            campo: i.getBoundingClientRect().width, sw: e.scrollWidth, cw: e.clientWidth};
  }), cartaoDir: cartao.getBoundingClientRect().right};
}"""


@pytest.mark.parametrize("largura, tema", TELAS)
@pytest.mark.parametrize("conceder", [True, False], ids=["com-concessao", "sem-concessao"])
def test_grade_do_cartao_no_navegador(demo, tmp_path, largura, tema, conceder):  # noqa: F811
    cli = _pagina(demo, tmp_path, conceder=conceder)
    m = _medir(_html(cli, URL + "?aba=triagem"), largura, tema, MEDIR)
    assert m is not None, "o cartão da indexação não está na página"
    assert [e["nome"] for e in m["entradas"]] == ["limite", "lote", "max_custo"], m
    li, lo, cu = m["entradas"]
    if largura == 1366:                                                              # duas colunas: limite | lote, custo abaixo
        assert li["top"] == lo["top"] and li["left"] < lo["left"], m
        assert cu["top"] >= li["bottom"] - 0.5 and cu["left"] == li["left"], m
    else:                                                                            # uma coluna
        assert li["left"] == lo["left"] == cu["left"], m
        assert li["top"] < lo["top"] < cu["top"], m
    for e in m["entradas"]:
        assert e["campo"] >= 0.9 * e["largura"] and e["sw"] <= e["cw"] and e["right"] <= m["cartaoDir"] + 0.5, e
    assert m["rolagem"] <= 0, m
