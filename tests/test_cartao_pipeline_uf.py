"""Busca, download e classificação por UF (`pipeline-uf`) pela página Nova execução do banco `vies`: o cartão logo depois
do da busca estadual na web, com os mesmos campos de UFs, tecnologias e perfil, o limite por etapa e o teto de custo da
classificação; a leitura do formulário, a lista de argumentos montada pelo contrato único da busca estadual, o teto
obrigatório e o leitor único do teto de custo, o mesmo da triagem."""
import json
import re
from types import SimpleNamespace

import pytest
from starlette.datastructures import FormData, UploadFile

import main
from aplicacao import execucao_paga_painel as SV
from dominio import execucao_paga as EP
from dominio import parametros_coleta as PC
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import (CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos, _postar, _recusado,
                                       _texto)
from test_formulario_estadual_painel import ESTADUAL, M_LIMITE, M_LIMITE_OBRIGATORIO, M_PERFIL, M_TEC, M_UF, M_UFS_OBRIGATORIO

URL = "/nova-execucao"
TRIAGEM = PC.OpcoesTriagem(fontes=("artigos", "referencias"), lote_maximo=25, lote_padrao=10, max_custo_padrao_usd=0.5)
BASE = ["pipeline-uf", "--banco", "vies"]
H2_WEB = "<h2>Busca estadual na web</h2>"
H2 = "<h2>Busca, download e classificação por UF</h2>"
M_MAX_CUSTO_OBRIGATORIO = "--max-custo é obrigatório"
M_MAX_CUSTO = f"--max-custo precisa ser um número maior que 0 e no máximo {EP.MAX_VALOR_USD}"
SENTINELA = object()

# O cartão da busca estadual na web exatamente como a página o mostrava antes do cartão novo (com as opções `ESTADUAL`),
# linhas só de espaços incluídas; `{csrf}` é o token da sessão.
CARTAO_BUSCA_WEB_COM_CONCESSAO = "\n".join((
    '<section class="cartao ep-cartao">',
    '  <h2>Busca estadual na web</h2>',
    '  <form method="post" action="/nova-execucao">',
    '    <input type="hidden" name="csrf" value="{csrf}">',
    '    <input type="hidden" name="comando" value="busca-web">',
    '    <fieldset class="ep-opcoes" data-escolha>',
    '      <legend>UFs (marque ao menos uma; enquanto não houver protocolo final de busca, poucas por vez)</legend>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="ufs" value="AC"><span class="ep-termo">AC</span><span>Acre</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="ufs" value="PI"><span class="ep-termo">PI</span><span>Piauí</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="ufs" value="SP"><span class="ep-termo">SP</span><span>São Paulo</span></label>',
    '      ',
    '    </fieldset>',
    '    <fieldset class="ep-opcoes">',
    '      <legend>Tecnologias (sem nenhuma marcada, valem todas)</legend>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="tecnologias" value="reconhecimento_facial"><span>Reconhecimento facial</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="tecnologias" value="leitura_placas"><span>Leitura de placas de veículos</span></label>',
    '      ',
    '    </fieldset>',
    '    <fieldset class="ep-opcoes">',
    '      <legend>Perfil das consultas</legend>',
    '      <label class="ep-opcao"><input type="radio" name="perfil" value="" checked><span>Os dois perfis</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="radio" name="perfil" value="oficial"><span>Oficial</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="radio" name="perfil" value="geral"><span>Geral</span></label>',
    '      ',
    '    </fieldset>',
    '    <div class="ep-grade">',
    '      <div class="ep-entrada"><label for="bw-limite">Máximo de consultas</label> <input type="number" name="limite" min="1" required id="bw-limite" aria-describedby="bw-limite-ajuda"> <p class="ep-ajuda" id="bw-limite-ajuda">Obrigatório.</p></div>',
    '    </div>',
    '    <div class="ep-acoes"><button type="submit" class="botao">Ver a prévia da busca estadual</button></div>',
    '  </form>',
    '</section>',
))

CARTAO_BUSCA_WEB_SEM_CONCESSAO = "\n".join((
    '<section class="cartao ep-cartao ep-bloqueado">',
    '  <h2>Busca estadual na web</h2>',
    '  <form method="post" action="/nova-execucao">',
    '    <input type="hidden" name="csrf" value="{csrf}">',
    '    <input type="hidden" name="comando" value="busca-web">',
    '    <fieldset class="ep-opcoes" data-escolha>',
    '      <legend>UFs (marque ao menos uma; enquanto não houver protocolo final de busca, poucas por vez)</legend>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="ufs" value="AC" disabled><span class="ep-termo">AC</span><span>Acre</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="ufs" value="PI" disabled><span class="ep-termo">PI</span><span>Piauí</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="ufs" value="SP" disabled><span class="ep-termo">SP</span><span>São Paulo</span></label>',
    '      ',
    '    </fieldset>',
    '    <fieldset class="ep-opcoes">',
    '      <legend>Tecnologias (sem nenhuma marcada, valem todas)</legend>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="tecnologias" value="reconhecimento_facial" disabled><span>Reconhecimento facial</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="checkbox" name="tecnologias" value="leitura_placas" disabled><span>Leitura de placas de veículos</span></label>',
    '      ',
    '    </fieldset>',
    '    <fieldset class="ep-opcoes">',
    '      <legend>Perfil das consultas</legend>',
    '      <label class="ep-opcao"><input type="radio" name="perfil" value="" checked disabled><span>Os dois perfis</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="radio" name="perfil" value="oficial" disabled><span>Oficial</span></label>',
    '      ',
    '      <label class="ep-opcao"><input type="radio" name="perfil" value="geral" disabled><span>Geral</span></label>',
    '      ',
    '    </fieldset>',
    '    <div class="ep-grade">',
    '      <div class="ep-entrada"><label for="bw-limite">Máximo de consultas</label> <input type="number" name="limite" min="1" required id="bw-limite" aria-describedby="bw-limite-ajuda" disabled> <p class="ep-ajuda" id="bw-limite-ajuda">Obrigatório.</p></div>',
    '    </div>',
    '    <div class="ep-acoes"><button type="submit" class="botao" disabled>Ver a prévia da busca estadual</button></div>',
    '  </form>',
    '</section>',
))


def _secao(t, h2):
    """A seção `<section class="cartao ep-cartao">` (com ` ep-bloqueado` sem concessão) cujo título é `h2`, de `<section`
    até o `</section>` dela."""
    m = re.search(r'<section class="cartao ep-cartao(?: ep-bloqueado)?">\s*' + re.escape(h2), t)
    assert m, h2
    return t[m.start():t.index("</section>", m.start()) + len("</section>")]


def _fieldsets(secao):
    return re.findall(r'<fieldset class="ep-opcoes"(?: data-escolha)?>.*?</fieldset>', secao, re.S)


def _l_limite(d=""):
    return ('<div class="ep-entrada"><label for="pu-limite">Máximo de itens por etapa</label> '
            f'<input type="number" name="limite" min="1" required id="pu-limite" aria-describedby="pu-limite-ajuda"{d}> '
            '<p class="ep-ajuda" id="pu-limite-ajuda">Obrigatório.</p></div>')


def _l_teto(d=""):
    return ('<div class="ep-entrada"><label for="pu-custo">Teto de custo da classificação (US$)</label> '
            f'<input type="text" name="max_custo" inputmode="decimal" required id="pu-custo" aria-describedby="pu-custo-ajuda"{d}> '
            '<p class="ep-ajuda" id="pu-custo-ajuda">Obrigatório.</p></div>')


def _botao(d=""):
    return (f'<div class="ep-acoes"><button type="submit" class="botao"{d}>Ver a prévia da busca com download e classificação'
            '</button></div>')


def _ambos(demo, tmp_path, estimar=None, concessao=True, triagem=TRIAGEM, estadual=ESTADUAL):
    cli, contas, ids, copia = _montar(demo, tmp_path, estimar=estimar, estadual=estadual, triagem=triagem)
    if concessao:
        _conceder(contas, ids["maria"])
    _entrar(cli, "maria")
    return cli, contas, ids, copia


def _paginas(cli):
    """A aba Busca com a busca estadual na web escolhida e, depois, com a busca com download e classificação."""
    rs = [cli.get(URL + "?aba=busca&tipo=busca-web"), cli.get(URL + "?aba=busca&tipo=pipeline-uf")]
    assert [r.status_code for r in rs] == [200, 200]
    return rs[0].text, rs[1].text


@pytest.fixture
def pip(demo, tmp_path, monkeypatch):
    vistos = []

    def estimar(argumentos):
        """Confere os argumentos pela regra única do pedido pago (como a estimativa real) e devolve um valor fixo."""
        vistos.append(list(argumentos))
        main.validar_argumentos_do_pedido(list(argumentos))
        return _estimativa(chamadas=3, custo=0.015)
    cli, contas, ids, copia = _ambos(demo, tmp_path, estimar=estimar)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, vistos=vistos)


# ---------------------------------------------------------------- a página

def test_cartao_logo_depois_da_busca_estadual(demo, tmp_path):
    cli, *_ = _ambos(demo, tmp_path)
    t_web, t = _paginas(cli)
    csrf = _csrf(cli)
    web, novo = _secao(t_web, H2_WEB), _secao(t, H2)
    # na navegação dos tipos, o cartão desta busca vem logo depois do da busca estadual na web
    assert re.search(r'tipo=busca-web"><strong>[^\n]*</a>\n  <a href="/nova-execucao\?aba=busca&amp;tipo=pipeline-uf"', t)
    assert t.count(H2) == 1 and t.count('value="pipeline-uf"') == 1
    assert novo.count('<form method="post" action="/nova-execucao">') == 1 and novo.count("</form>") == 1
    pecas = ['<form method="post" action="/nova-execucao">', f'<input type="hidden" name="csrf" value="{csrf}">',
             '<input type="hidden" name="comando" value="pipeline-uf">', '<fieldset class="ep-opcoes" data-escolha>', _l_limite(),
             _l_teto(), _botao(), "</form>"]
    posicoes = [novo.find(p) for p in pecas]
    assert -1 not in posicoes and posicoes == sorted(posicoes), list(zip(pecas, posicoes))
    for p in pecas[1:3] + pecas[4:7]:
        assert novo.count(p) == 1, p
    assert len(_fieldsets(novo)) == 3 and _fieldsets(novo) == _fieldsets(web)    # mesmas UFs, tecnologias e perfis
    assert re.findall(r"<(?:input|button)\b[^>]*>", novo) == (
        re.findall(r"<(?:input|button)\b[^>]*>", novo.split("<fieldset")[0])
        + re.findall(r"<(?:input|button)\b[^>]*>", "".join(_fieldsets(web)))
        + ['<input type="number" name="limite" min="1" required id="pu-limite" aria-describedby="pu-limite-ajuda">',
           '<input type="text" name="max_custo" inputmode="decimal" required id="pu-custo" aria-describedby="pu-custo-ajuda">',
           '<button type="submit" class="botao">'])
    assert "disabled" not in novo


def test_cartao_so_com_classes_que_ja_existem(demo, tmp_path):
    cli, *_ = _ambos(demo, tmp_path)
    t_web, t = _paginas(cli)
    classes = lambda s: set(c for v in re.findall(r'class="([^"]*)"', s) for c in v.split())
    assert classes(_secao(t, H2)) <= classes(_secao(t_web, H2_WEB))


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_cartao_da_busca_estadual_continua_identico(demo, tmp_path, concessao):
    cli, *_ = _ambos(demo, tmp_path, concessao=concessao)
    t_web, t = _paginas(cli)
    esperado = CARTAO_BUSCA_WEB_COM_CONCESSAO if concessao else CARTAO_BUSCA_WEB_SEM_CONCESSAO
    assert ('id="execucao-bloqueada"' in t_web) is (not concessao)
    assert esperado.replace("{csrf}", _csrf(cli)) in t_web
    assert _secao(t, H2)                                                        # e o cartão novo está no seu tipo


def test_sem_concessao_o_cartao_vem_todo_desativado(demo, tmp_path):
    cli, *_ = _ambos(demo, tmp_path, concessao=False)
    t_web, t = _paginas(cli)
    assert 'id="execucao-bloqueada"' in t and 'id="execucao-bloqueada"' in t_web
    web, novo = _secao(t_web, H2_WEB), _secao(t, H2)
    for p in (_l_limite(" disabled"), _l_teto(" disabled"), _botao(" disabled"),
              '<input type="hidden" name="comando" value="pipeline-uf">'):
        assert novo.count(p) == 1, p
    assert _fieldsets(novo) == _fieldsets(web) and len(_fieldsets(novo)) == 3
    visiveis = [c for c in re.findall(r"<(?:input|button)\b[^>]*>", novo) if 'type="hidden"' not in c]
    assert len(visiveis) == 3 + 2 + 3 + 2 + 1 and all(c.endswith(" disabled>") for c in visiveis), visiveis


@pytest.mark.parametrize("triagem", [TRIAGEM, None], ids=["com-triagem", "sem-triagem"])
def test_sem_opcoes_estaduais_nenhum_dos_dois_cartoes(demo, tmp_path, triagem):
    cli, *_ = _ambos(demo, tmp_path, triagem=triagem, estadual=None)
    t = cli.get(URL).text
    for fragmento in ("Busca estadual na web", "Busca, download e classificação por UF", 'value="busca-web"',
                      'value="pipeline-uf"', 'name="max_custo"', "Ver a prévia da busca com download e classificação",
                      "Máximo de itens por etapa"):
        assert fragmento not in t, fragmento


def test_na_aba_triagem_o_cartao_nao_aparece(demo, tmp_path):
    cli, *_ = _ambos(demo, tmp_path)
    t = cli.get(URL + "?aba=triagem").text
    assert "<h2>Triagem de escopo</h2>" in t
    for fragmento in ("Busca, download e classificação por UF", 'value="pipeline-uf"', "Máximo de itens por etapa",
                      "Teto de custo da classificação", "Ver a prévia da busca com download e classificação"):
        assert fragmento not in t, fragmento
    assert t.count('name="max_custo"') == 2                                     # o da triagem e o do índice semântico


# ---------------------------------------------------------------- prévia aceita

@pytest.mark.parametrize("campos, args", [
    ([("ufs", "PI"), ("ufs", "SP"), ("tecnologias", "leitura_placas"), ("perfil", "oficial"), ("limite", "2"),
      ("max_custo", "0,5")],
     ["--ufs", "PI", "SP", "--tecnologias", "leitura_placas", "--perfil", "oficial", "--limite", "2", "--max-custo", "0.5"]),
    ([("ufs", "PI"), ("ufs", "SP"), ("tecnologias", "leitura_placas"), ("perfil", "oficial"), ("limite", "2"),
      ("max_custo", "0.5")],
     ["--ufs", "PI", "SP", "--tecnologias", "leitura_placas", "--perfil", "oficial", "--limite", "2", "--max-custo", "0.5"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", " 1.5 ")], ["--ufs", "PI", "--limite", "2", "--max-custo", "1.5"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", "2")], ["--ufs", "PI", "--limite", "2", "--max-custo", "2.0"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", "0010")], ["--ufs", "PI", "--limite", "2", "--max-custo", "10.0"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", "0.000001")], ["--ufs", "PI", "--limite", "2", "--max-custo", "1e-06"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", "999999999,999999")],
     ["--ufs", "PI", "--limite", "2", "--max-custo", "999999999.999999"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", "1000000000")],
     ["--ufs", "PI", "--limite", "2", "--max-custo", "1000000000.0"]),
    ([("ufs", "PI"), ("limite", "2"), ("max_custo", " " * 96 + "0,25")], ["--ufs", "PI", "--limite", "2", "--max-custo", "0.25"]),
    ([("ufs", " PI "), ("limite", " 003 "), ("perfil", ""), ("max_custo", "1")],
     ["--ufs", "PI", "--limite", "3", "--max-custo", "1.0"]),                    # "Os dois perfis"
    ([("max_custo", "0,5"), ("perfil", "geral"), ("limite", "4"), ("tecnologias", "reconhecimento_facial"), ("ufs", "AC"),
      ("ufs", "SP")],
     ["--ufs", "AC", "SP", "--tecnologias", "reconhecimento_facial", "--perfil", "geral", "--limite", "4", "--max-custo", "0.5"]),
], ids=lambda v: repr(v)[:70])
def test_previa_da_busca_com_download_e_classificacao(pip, campos, args):
    esperado = BASE + args
    r = _postar(pip.cli, [("comando", "pipeline-uf")] + campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert pip.vistos == [esperado]
    assert "python main.py " + " ".join(esperado) in _texto(r)
    [(pid, uid, estado, argumentos, estimativa)] = _pedidos(pip.copia)
    assert (uid, estado, json.loads(argumentos), estimativa) == (pip.ids["maria"], "aguardando_codigo", esperado, 0.015)
    assert f"<strong>{CODIGO}</strong>" in r.text


def test_comando_com_espacos_e_campos_de_outros_comandos_ignorados(pip):
    """Entram só ufs, tecnologias, perfil, limite e max_custo: os campos das outras buscas, banco, de, auditoria, retomar e
    desconhecidos ficam de fora."""
    r = _postar(pip.cli, [("comando", " pipeline-uf "), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5"), ("termos", "ZZ9"),
                          ("paginas", "0"), ("conjunto", "Z"), ("fonte", "web"), ("amostra", "x"), ("lote", "0"),
                          ("semente", "-"), ("estratificar", "z"), ("refazer", "z"), ("banco", "real"), ("de", "r1"),
                          ("auditoria", "5"), ("retomar", "x"), ("listar", "1"), ("outro", "1")])
    assert r.status_code == 200 and pip.vistos == [BASE + ["--ufs", "PI", "--limite", "2", "--max-custo", "0.5"]]


def test_a_busca_estadual_na_web_continua_sem_teto(pip):
    r = _postar(pip.cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")])
    assert r.status_code == 200 and pip.vistos == [["busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "2"]]


# ---------------------------------------------------------------- formulário inválido: 400, nada gravado, sem estimativa

def _pipeline_aceito():
    """O mesmo formulário com um comando válido é aceito: a recusa vem do que a linha muda, não da falta do comando."""
    form = FormData([("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")])
    try:
        cmd, _ = ROTA._valores_do_formulario(form, aceita_estadual=True)
    except ValueError as e:
        pytest.fail(f"pipeline-uf recusado: {e}")
    assert cmd == "pipeline-uf"


OK = [("ufs", "PI"), ("limite", "2")]


@pytest.mark.parametrize("campos, motivos", [
    (OK, [M_MAX_CUSTO_OBRIGATORIO]),
    (OK + [("max_custo", "")], [M_MAX_CUSTO_OBRIGATORIO]),
    (OK + [("max_custo", "   ")], [M_MAX_CUSTO_OBRIGATORIO]),
    (OK + [("max_custo", "0")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "0,0")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "-1")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "abc")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "1e3")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "nan")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "inf")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "1,2,3")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "1.5.0")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "1.")], [M_MAX_CUSTO]),
    (OK + [("max_custo", ".5")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "0.1234567")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "1000000000,000001")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "10000000000")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "0" * 11)], [M_MAX_CUSTO]),
    (OK + [("max_custo", "US$ 1")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "１")], [M_MAX_CUSTO]),
    (OK + [("max_custo", "1"), ("max_custo", "1")], [M_MAX_CUSTO]),           # repetido vira lista
    (OK + [("max_custo", ""), ("max_custo", "")], [M_MAX_CUSTO]),
    ([("limite", "2"), ("max_custo", "0,5")], [M_UFS_OBRIGATORIO]),
    ([("limite", "2")], [M_UFS_OBRIGATORIO]),                                  # o contrato estadual responde antes do teto
    ([("limite", "2"), ("max_custo", "0")], [M_UFS_OBRIGATORIO, M_MAX_CUSTO]),
    ([("ufs", "PI"), ("max_custo", "0,5")], [M_LIMITE_OBRIGATORIO]),
    ([("ufs", "PI")], [M_LIMITE_OBRIGATORIO]),
    ([("ufs", "PI"), ("limite", "0"), ("max_custo", "0,5")], [M_LIMITE]),
    ([("ufs", "XX"), ("limite", "2"), ("max_custo", "0,5")], [M_UF("XX")]),
    ([("ufs", "PI"), ("tecnologias", "drones"), ("limite", "2"), ("max_custo", "0,5")], [M_TEC("drones")]),
    ([("ufs", "PI"), ("perfil", "x"), ("limite", "2"), ("max_custo", "0,5")], [M_PERFIL("x")]),
    ([], [M_UFS_OBRIGATORIO, M_LIMITE_OBRIGATORIO]),
    ([("ufs", "XX"), ("ufs", "XX"), ("tecnologias", "y"), ("perfil", "z"), ("limite", "0"), ("max_custo", "0")],
     [M_UF("XX"), M_UF("XX"), "--ufs: 'XX' repetida", M_TEC("y"), M_PERFIL("z"), M_LIMITE, M_MAX_CUSTO]),
], ids=lambda v: repr(v)[:70])
def test_formulario_da_busca_com_download_e_classificacao_invalido(pip, campos, motivos):
    _recusado(pip, _postar(pip.cli, [("comando", "pipeline-uf")] + campos), motivos)


def test_teto_ausente_responde_antes_da_concessao(demo, tmp_path):
    vistos = []
    cli, contas, ids, copia = _ambos(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa(), concessao=False)
    alvo = SimpleNamespace(copia=copia, vistos=vistos)
    _recusado(alvo, _postar(cli, [("comando", "pipeline-uf")] + OK), [M_MAX_CUSTO_OBRIGATORIO])
    r = _postar(cli, [("comando", "pipeline-uf")] + OK + [("max_custo", "0,5")])
    assert r.status_code == 403 and vistos == [] and _pedidos(copia) == []    # com teto, vale a regra da concessão


@pytest.mark.parametrize("comandos", [["pipeline-uf", "pipeline-uf"], ["pipeline-uf", "busca-web"], ["Pipeline-uf"],
                                      ["pipeline_uf"], ["pipeline-uf x"]], ids=repr)
def test_comando_invalido(pip, comandos):
    _pipeline_aceito()
    campos = [("comando", c) for c in comandos] + OK + [("max_custo", "0,5")]
    _recusado(pip, _postar(pip.cli, campos), [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("livre", ["x", ""], ids=["texto", "vazio"])
def test_consultas_livres_nao_valem(pip, livre):
    _pipeline_aceito()
    campos = [("comando", "pipeline-uf")] + OK + [("max_custo", "0,5"), ("consultas_livres", livre)]
    _recusado(pip, _postar(pip.cli, campos), [T_FORMULARIO_INVALIDO])


def test_teto_longo_ou_arquivo(pip):
    _pipeline_aceito()
    _recusado(pip, _postar(pip.cli, [("comando", "pipeline-uf")] + OK + [("max_custo", " " * 97 + "0,25")]),
              [T_FORMULARIO_INVALIDO])
    dados = {"csrf": _csrf(pip.cli), "comando": "pipeline-uf", "ufs": "PI", "limite": "2"}
    r = pip.cli.post(URL, data=dados, files={"max_custo": ("x.txt", b"0.5", "text/plain")}, follow_redirects=False)
    _recusado(pip, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("triagem", [TRIAGEM, None], ids=["com-triagem", "sem-triagem"])
def test_sem_opcoes_estaduais_o_comando_e_recusado(demo, tmp_path, monkeypatch, triagem):
    _pipeline_aceito()
    vistos = []
    cli, contas, ids, copia = _ambos(demo, tmp_path, estimar=lambda a: vistos.append(a) or _estimativa(), triagem=triagem,
                                     estadual=None)
    chamadas = []
    monkeypatch.setattr(PC, "comando_estadual", lambda *a: chamadas.append(a) or BASE)
    r = _postar(cli, [("comando", "pipeline-uf")] + OK + [("max_custo", "0,5")])
    _recusado(SimpleNamespace(copia=copia, vistos=vistos), r, [T_FORMULARIO_INVALIDO])
    assert chamadas == []


@pytest.mark.parametrize("estadual", [True, False])
def test_leitura_do_formulario_aceita_o_comando_so_com_as_opcoes_estaduais(estadual):
    form = FormData([("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")])
    if estadual:
        try:
            lido = ROTA._valores_do_formulario(form, aceita_estadual=True)
        except ValueError as e:
            pytest.fail(f"pipeline-uf recusado: {e}")
        assert lido == ("pipeline-uf", {"banco": "vies", "ufs": ["PI"], "limite": 2, "max_custo": 0.5})
    else:
        with pytest.raises(ValueError) as e:
            ROTA._valores_do_formulario(form, aceita_triagem=True)
        assert str(e.value) == T_FORMULARIO_INVALIDO


# ---------------------------------------------------------------- âncoras

def test_usa_o_contrato_estadual_com_as_opcoes_do_contexto(pip, monkeypatch):
    chamadas = []
    monkeypatch.setattr(main, "validar_argumentos_do_pedido", lambda argumentos: None)   # só as chamadas da rota contam
    original = PC.comando_estadual
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: chamadas.append((cmd, dict(valores), opcoes))
                        or original(cmd, valores, opcoes))
    monkeypatch.setattr(PC, "comando_equivalente", lambda *a: pytest.fail("não passa pelo contrato da busca geral"))
    monkeypatch.setattr(PC, "comando_triagem", lambda *a: pytest.fail("não passa pelo contrato da triagem"))
    original_previa = SV.preparar_previa
    monkeypatch.setattr(SV, "preparar_previa", lambda repo, **k: chamadas.append(("previa", k["argumentos"]))
                        or original_previa(repo, **k))
    r = _postar(pip.cli, [("comando", "pipeline-uf"), ("max_custo", "0,5"), ("limite", "4"), ("perfil", "geral"),
                          ("tecnologias", "leitura_placas"), ("ufs", "SP"), ("ufs", "AC")])
    assert r.status_code == 200
    assert chamadas == [("pipeline-uf", {"banco": "vies", "ufs": ["SP", "AC"], "tecnologias": ["leitura_placas"],
                                         "perfil": "geral", "limite": 4, "max_custo": 0.5}, ESTADUAL),
                        ("previa", BASE + ["--ufs", "SP", "AC", "--tecnologias", "leitura_placas", "--perfil", "geral",
                                           "--limite", "4", "--max-custo", "0.5"])]


def test_o_contrato_decide_os_argumentos(pip, monkeypatch):
    """A lista que o contrato devolve é a que vai para a estimativa e para o pedido, sem retoque."""
    monkeypatch.setattr(PC, "comando_estadual",
                        lambda cmd, valores, opcoes: BASE + ["--ufs", "AC", "--limite", "9", "--max-custo", "0.25"])
    r = _postar(pip.cli, [("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")])
    assert r.status_code == 200 and pip.vistos == [BASE + ["--ufs", "AC", "--limite", "9", "--max-custo", "0.25"]]


def test_o_limite_usa_o_leitor_do_formulario(pip, monkeypatch):
    lidos = []
    original = ROTA._numero_do_formulario
    monkeypatch.setattr(ROTA, "_numero_do_formulario", lambda form, nome: lidos.append(nome) or original(form, nome))
    r = _postar(pip.cli, [("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")])
    assert r.status_code == 200 and lidos == ["limite"]


def _leitor():
    leitor = getattr(ROTA, "_max_custo_do_formulario", None)
    assert callable(leitor), "falta o leitor único do teto de custo do formulário"
    return leitor


@pytest.mark.parametrize("campos, antes, depois", [
    ([], {}, {}),
    ([("max_custo", "")], {}, {}),
    ([("max_custo", "   ")], {}, {}),
    ([("max_custo", "0,5")], {}, {"max_custo": 0.5}),
    ([("max_custo", "0.5")], {}, {"max_custo": 0.5}),
    ([("max_custo", " 1,25 ")], {}, {"max_custo": 1.25}),
    ([("max_custo", "2")], {}, {"max_custo": 2.0}),
    ([("max_custo", "0")], {}, {"max_custo": 0.0}),
    ([("max_custo", "1" * 10 + ",123456")], {}, {"max_custo": 1111111111.123456}),
    ([("max_custo", " abc ")], {}, {"max_custo": " abc "}),                     # o valor cru, sem aparar
    ([("max_custo", "1e3")], {}, {"max_custo": "1e3"}),
    ([("max_custo", "-1")], {}, {"max_custo": "-1"}),
    ([("max_custo", "1" * 11)], {}, {"max_custo": "1" * 11}),
    ([("max_custo", "1,1234567")], {}, {"max_custo": "1,1234567"}),
    ([("max_custo", "1"), ("max_custo", " 2 ")], {}, {"max_custo": ["1", " 2 "]}),   # repetido: a lista crua
    ([("max_custo", ""), ("max_custo", "")], {}, {"max_custo": ["", ""]}),
    ([("max_custo", "0,5")], {"banco": "vies", "limite": 2}, {"banco": "vies", "limite": 2, "max_custo": 0.5}),
    ([("max_custo", "")], {"banco": "vies"}, {"banco": "vies"}),
], ids=lambda v: repr(v)[:50])
def test_leitor_do_teto(campos, antes, depois):
    valores = dict(antes)
    assert _leitor()(FormData(campos), valores) is None             # atualiza `valores` no lugar
    assert valores == depois
    assert all(type(v) is type(depois[k]) for k, v in valores.items())


def _espiao(monkeypatch):
    """Troca o leitor do teto por um que registra a chamada, delega ao original e depois põe o teto 0,75."""
    original = _leitor()
    chamadas = []

    def leitor(form, valores):
        chamadas.append(sorted(form.getlist("max_custo")))
        r = original(form, valores)
        valores["max_custo"] = 0.75
        return r
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario", leitor)
    return chamadas


def test_triagem_e_pipeline_usam_o_mesmo_leitor_do_teto(demo, tmp_path, monkeypatch):
    espiao = _espiao(monkeypatch)
    vistos = []
    cli, contas, ids, copia = _ambos(demo, tmp_path, estimar=lambda a: vistos.append(list(a)) or _estimativa())
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    assert _postar(cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5"), ("max_custo", "0,25")]
                   ).status_code == 200
    assert _postar(cli, [("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")]).status_code == 200
    assert _postar(cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")]).status_code == 200
    assert _postar(cli, [("comando", "academico"), ("max_custo", "0,5")]).status_code == 200
    assert espiao == [["0,25"], ["0,5"]]                                       # só a triagem e o pipeline leem o teto
    assert vistos == [["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "5", "--max-custo", "0.75"],
                      BASE + ["--ufs", "PI", "--limite", "2", "--max-custo", "0.75"],
                      ["busca-web", "--banco", "vies", "--ufs", "PI", "--limite", "2"],
                      ["academico", "--banco", "vies"]]


def test_teto_vazio_passa_pelo_leitor_antes_de_ser_obrigatorio(demo, tmp_path, monkeypatch):
    """O teto ausente é decidido pelo que o leitor deixou nos valores: um leitor que sempre põe o teto faz a prévia seguir."""
    original = _leitor()

    def sempre_com_teto(form, valores):
        r = original(form, valores)
        valores["max_custo"] = 0.75
        return r
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario", sempre_com_teto)
    vistos = []
    cli, *_ = _ambos(demo, tmp_path, estimar=lambda a: vistos.append(list(a)) or _estimativa())
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    assert _postar(cli, [("comando", "pipeline-uf")] + OK).status_code == 200
    assert vistos == [BASE + ["--ufs", "PI", "--limite", "2", "--max-custo", "0.75"]]


@pytest.mark.parametrize("valor, esperado", [("0,25", "0.25"), (" 1.5 ", "1.5"), ("0010", "10.0")])
def test_triagem_com_o_leitor_espionado_nao_muda(demo, tmp_path, monkeypatch, valor, esperado):
    """O leitor que só registra e delega deixa a triagem como era."""
    original = _leitor()
    chamadas = []
    monkeypatch.setattr(ROTA, "_max_custo_do_formulario", lambda form, valores: chamadas.append(1) or original(form, valores))
    vistos = []
    cli, *_ = _ambos(demo, tmp_path, estimar=lambda a: vistos.append(list(a)) or _estimativa())
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    r = _postar(cli, [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5"), ("max_custo", valor)])
    assert r.status_code == 200 and chamadas == [1]
    assert vistos == [["triar-escopo", "--banco", "vies", "--fonte", "artigos", "--amostra", "5", "--max-custo", esperado]]
