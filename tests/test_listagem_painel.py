"""Prévia sem custo de `baixar` e `classificar` pelo painel do banco `vies`: o botão "Ver o que seria feito" dos cartões
"Download das páginas" e "Classificação das páginas" envia o mesmo formulário a POST /nova-execucao/listagem, que monta a
lista de argumentos como a prévia, confere as execuções de entrada pelo mesmo ajudante da prévia e mostra, numa página
própria, o que `Contexto.listar_pedido` (`main.listagem_estadual`) devolve. Nada é gravado, nenhum pedido é criado, nada é
estimado nem gasto, e a concessão não é exigida."""
import dataclasses
import html
import re
import shlex
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
import test_pagina_execucao_paga_nova as TPN
from adaptadores.repositorio_sqlite import RepositorioSQLite
from dominio import autenticacao as A
from dominio import parametros_coleta as PC
from painel.app import Contexto
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import CFG, _conceder, _entrar, _montar, _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import CODIGO, T_FORMULARIO_INVALIDO, _csrf, _estimativa, _pedidos
from test_previa_execucao_paga import _motivos as _motivos_da_previa
from test_formulario_estadual_painel import ESTADUAL, M_LIMITE_OBRIGATORIO, M_UFS_OBRIGATORIO
from test_cartao_pipeline_uf import CARTAO_BUSCA_WEB_COM_CONCESSAO, CARTAO_BUSCA_WEB_SEM_CONCESSAO, TRIAGEM
from test_cartoes_baixar_classificar import (B1, BASE_B, BASE_C, C1, CARTAO_PIPELINE_COM_CONCESSAO,
                                             CARTAO_PIPELINE_SEM_CONCESSAO, H2_BAIXAR, H2_CLASS, M_DE,
                                             M_DE_OBRIGATORIO, M_MAX_CUSTO, P1, S1, U1, W1, X1, _banco_da_pagina, _secao)
from test_listagem_estadual import _modelo_cena, cena  # noqa: F401

URL_NOVA = "/nova-execucao"
URL = "/nova-execucao/listagem"
RAIZ = Path(__file__).resolve().parents[1]
MODELO = RAIZ / "painel" / "templates" / "execucao_paga_listagem.html"

T_H1 = "<h1>O que seria feito</h1>"
T_SUB = '<p class="sub">Prévia sem custo: nada foi baixado, classificado nem gravado.</p>'
T_ROTULO = '<p class="ep-rotulo">Comando equivalente na linha de comando</p>'
T_VAZIO = '<p class="vazio">Nada seria feito com estes parâmetros.</p>'
T_SEM_DESCARTE = "<p>Nenhuma URL descartada na seleção.</p>"
T_VOLTAR_TEXTO = '">Voltar para Nova execução</a></p>'


def _voltar(tipo):
    """O botão de volta da listagem de `tipo`: leva ao cartão do mesmo tipo na aba Busca."""
    return f'<p class="barra-acoes"><a class="botao" href="/nova-execucao?aba=busca&amp;tipo={tipo}">Voltar para Nova execução</a></p>'


T_VOLTAR_MODELO = ('{% if pode_seguir("/nova-execucao") %}<p class="barra-acoes"><a class="botao" href="{{ volta }}">'
                   'Voltar para Nova execução</a></p>{% endif %}')
K_PAGINAS = "Páginas que seriam baixadas"
K_PARES = "Pares URL e UF"
K_CANDIDATOS = "Candidatos depois dos filtros"
K_USAVEIS = "Itens que seriam classificados"
CAB_BAIXAR = ["URL", "UF", "Domínio", "Tentativa anterior"]
CAB_CLASS = ["URL", "UF", "Domínio", "Texto enviado"]


def _botao(d=""):
    return (f' <button type="submit" class="botao secundario" formaction="/nova-execucao/listagem" formnovalidate{d}>'
            "Ver o que seria feito</button>")


def _linha_acoes(primario, d=""):
    return f'    <div class="ep-acoes"><button type="submit" class="botao"{d}>{primario}</button>{_botao(d)}</div>'


# ---------------------------------------------------------------- dados das listagens falsas

LISTAGEM_BAIXAR = {
    "comando": "baixar", "de": [W1], "ufs": ["PI"], "limite": 2,
    "candidatos": 7,
    "descartes": {"robots": 2, "dominio_bloqueado": 1},                 # fora da ordem alfabética: vale a ordem do dicionário
    "paginas": 3,
    "itens": [
        {"url_id": 12, "uf": "PI", "dominio": "pi.gov.br", "tentativa_anterior": "nunca_tentada"},
        {"url_id": 15, "uf": "PI", "dominio": "ssp.pi.gov.br", "tentativa_anterior": "falha:http_404"},
        {"url_id": 15, "uf": "SP", "dominio": "ssp.pi.gov.br", "tentativa_anterior": "falha:http_404"},
        {"url_id": 31, "uf": "PI", "dominio": "<b>&x", "tentativa_anterior": "ok:"},
    ],
}
LINHAS_BAIXAR = [["12", "PI", "pi.gov.br", "Nunca tentada"], ["15", "PI", "ssp.pi.gov.br", "falha:http_404"],
                 ["15", "SP", "ssp.pi.gov.br", "falha:http_404"], ["31", "PI", "<b>&x", "ok:"]]
LISTAGEM_CLASS = {
    "comando": "classificar", "de": [B1], "ufs": ["PI"], "limite": 2,
    "usaveis": 2,
    "itens": [
        {"url_id": 3, "uf": "PI", "dominio": "pi.gov.br", "texto": "pagina"},
        {"url_id": 4, "uf": "PI", "dominio": "sesp.pi.gov.br", "texto": "sem_texto"},
        {"url_id": 9, "uf": "SP", "dominio": "sp.gov.br", "texto": "snippet"},
    ],
}
LINHAS_CLASS = [["3", "PI", "pi.gov.br", "Página"], ["4", "PI", "sesp.pi.gov.br", "Sem texto (seria ignorado)"],
                ["9", "SP", "sp.gov.br", "Trecho da busca"]]

F_BAIXAR = [("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")]
F_CLASS = [("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")]
A_BAIXAR = BASE_B + ["--de", W1, "--ufs", "PI", "--limite", "2"]
A_CLASS = BASE_C + ["--de", B1, "--ufs", "PI", "--limite", "2", "--max-custo", "0.5"]


# ---------------------------------------------------------------- montagem

NENHUMA = object()


def _painel(demo, tmp_path, monkeypatch, listar, *, concessao=True, estadual=ESTADUAL, config=CFG, banco="vies",
            estimar=None, entrar="maria"):
    """O painel da página Nova execução (com as execuções de entrada da página) com `listar` em `Contexto.listar_pedido`
    (`NENHUMA` deixa o campo como vem: None)."""
    if listar is not NENHUMA:
        monkeypatch.setattr(TPN, "Contexto", lambda **k: Contexto(**k, listar_pedido=listar))
    cli, contas, ids, copia = _montar(demo, tmp_path, banco=banco, config=config, estimar=estimar, estadual=estadual,
                                      triagem=TRIAGEM)
    _banco_da_pagina(copia)
    if concessao:
        _conceder(contas, ids["maria"])
    if entrar:
        _entrar(cli, entrar)
    return cli, contas, ids, copia


@pytest.fixture
def lst(demo, tmp_path, monkeypatch):
    chamadas, vistos = [], []
    atual = {"f": lambda argumentos, repo: LISTAGEM_BAIXAR}

    def listar(argumentos, repo):
        chamadas.append((argumentos, repo))
        return atual["f"](argumentos, repo)

    def estimar(argumentos):
        vistos.append(list(argumentos))
        return _estimativa(chamadas=3, custo=0.015)
    cli, contas, ids, copia = _painel(demo, tmp_path, monkeypatch, listar, estimar=estimar)
    monkeypatch.setattr(ROTA, "gerar_codigo", lambda: CODIGO)
    monkeypatch.setattr(ROTA, "gerar_sal", lambda: "0" * 32)
    return SimpleNamespace(cli=cli, contas=contas, ids=ids, copia=copia, chamadas=chamadas, vistos=vistos, atual=atual)


def _postar(cli, campos, csrf=True, url=URL):
    dados = {}
    for nome, valor in ([("csrf", _csrf(cli))] if csrf else []) + list(campos):
        dados.setdefault(nome, []).append(valor)
    return cli.post(url, data=dados, follow_redirects=False)


def _limpo(x):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", x))).strip()


def _motivos(r):
    m = re.search(r'<ul class="aviso" id="motivos-da-listagem">(.*?)</ul>', r.text, re.S)
    if not m:
        return None
    return [_limpo(x) for x in re.findall(r"<li>(.*?)</li>", m.group(1), re.S)]


def _kpis(t):
    return [(_limpo(rot), _limpo(val)) for val, rot in
            re.findall(r'<div class="kpi">\s*<span class="kpi-valor">(.*?)</span>\s*<span class="kpi-rotulo">(.*?)</span>\s*</div>',
                       t, re.S)]


def _tabela(t):
    """(cabeçalhos, linhas) da única tabela da página."""
    assert t.count("<table") == 1 and t.count('<table class="tabela">') == 1
    corpo = t[t.index('<table class="tabela">'):t.index("</table>")]
    cab = [_limpo(x) for x in re.findall(r"<th\b[^>]*>(.*?)</th>", corpo, re.S)]
    linhas = [[_limpo(c) for c in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S)]
              for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", corpo, re.S)]
    return cab, [x for x in linhas if x]


def _comando(r):
    m = re.search(r'<pre class="comando"><code id="comando-equivalente">(.*?)</code></pre>', r.text, re.S)
    return html.unescape(m.group(1)) if m else None


def _sem_listagem(r):
    """Uma página de recusa: só os motivos, sem nenhuma parte da listagem."""
    t = r.text
    for parte in ('id="comando-equivalente"', T_ROTULO, '<div class="kpis ep-numeros">', "<table", T_VAZIO,
                  "Descartadas na seleção", T_SEM_DESCARTE, "Mostrando as primeiras", K_PAGINAS, K_USAVEIS):
        assert parte not in t, parte


def _recusado(lst, r, motivos):
    assert r.status_code == 400 and r.headers["cache-control"] == "no-store"
    assert _motivos(r) == motivos
    assert T_H1 in r.text and T_SUB in r.text and T_VOLTAR_TEXTO in r.text
    _sem_listagem(r)
    assert lst.chamadas == [] and lst.vistos == [] and _pedidos(lst.copia) == []


def _ok(lst):
    """Uma listagem aceita antes da recusa: a recusa vem da linha, não de uma rota que falta."""
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 200 and len(lst.chamadas) == 1
    lst.chamadas.clear()


# ---------------------------------------------------------------- A. o botão nos dois cartões

def _todos_os_tipos(cli):
    """A aba Busca de cada tipo de busca, uma página por tipo, na ordem dos cartões, juntas num texto só."""
    rs = [cli.get(f"{URL_NOVA}?aba=busca&tipo={t}")
          for t in ("academico", "buscar-literatura", "busca-web", "pipeline-uf", "baixar", "classificar")]
    assert [r.status_code for r in rs] == [200] * 6
    return "".join(r.text for r in rs)


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_botao_nos_cartoes_do_download_e_da_classificacao(demo, tmp_path, monkeypatch, concessao):
    cli, *_ = _painel(demo, tmp_path, monkeypatch, lambda a, r: LISTAGEM_BAIXAR, concessao=concessao)
    t = _todos_os_tipos(cli)
    d = "" if concessao else " disabled"
    linhas = t.split("\n")
    for h2, primario in ((H2_BAIXAR, "Ver a prévia do download"), (H2_CLASS, "Ver a prévia da classificação")):
        sec = _secao(t, h2)
        assert _linha_acoes(primario, d) in linhas, h2                 # na mesma linha, logo depois do botão principal
        assert sec.count("Ver o que seria feito") == 1 and sec.count("<button") == 2
    assert t.count("Ver o que seria feito") == 2 and t.count('formaction="/nova-execucao/listagem"') == 2
    assert t.count("formnovalidate") == 2


@pytest.mark.parametrize("concessao", [True, False], ids=["com-concessao", "sem-concessao"])
def test_cartoes_da_busca_estadual_e_do_pipeline_sem_o_botao(demo, tmp_path, monkeypatch, concessao):
    cli, *_ = _painel(demo, tmp_path, monkeypatch, lambda a, r: LISTAGEM_BAIXAR, concessao=concessao)
    t = _todos_os_tipos(cli)
    csrf = _csrf(cli)
    web = CARTAO_BUSCA_WEB_COM_CONCESSAO if concessao else CARTAO_BUSCA_WEB_SEM_CONCESSAO
    pipe = CARTAO_PIPELINE_COM_CONCESSAO if concessao else CARTAO_PIPELINE_SEM_CONCESSAO
    assert web.replace("{csrf}", csrf) in t and pipe.replace("{csrf}", csrf) in t
    assert "Ver o que seria feito" in t                                 # e o botão novo está na página
    for h2 in ("<h2>Busca acadêmica (Google Scholar)</h2>", "<h2>Busca de literatura na web</h2>",
               "<h2>Busca estadual na web</h2>", "<h2>Busca, download e classificação por UF</h2>"):
        assert "Ver o que seria feito" not in _secao(t, h2), h2
    assert "Ver o que seria feito" not in cli.get(URL_NOVA + "?aba=triagem").text


# ---------------------------------------------------------------- B. regra de acesso

def test_regra_da_rota_logo_depois_da_previa():
    regra = ("POST", "/nova-execucao/listagem", A.LOGADO)
    assert A.REGRAS_ROTAS.count(regra) == 1
    assert A.REGRAS_ROTAS.index(regra) == A.REGRAS_ROTAS.index(("POST", "/nova-execucao/", A.LOGADO)) + 1
    assert A.regra_explicita("POST", URL) == regra and A.permissao_exigida("POST", URL) == A.LOGADO


def test_sem_sessao_recusado_como_a_previa(demo, tmp_path, monkeypatch):
    cli, *_ = _painel(demo, tmp_path, monkeypatch, lambda a, r: LISTAGEM_BAIXAR)
    assert _postar(cli, F_BAIXAR).status_code == 200                    # com sessão, a listagem sai
    cli.cookies.clear()
    r_previa = cli.post(URL_NOVA, data=dict(F_BAIXAR), follow_redirects=False)
    r = cli.post(URL, data=dict(F_BAIXAR), follow_redirects=False)
    assert r.status_code == r_previa.status_code and r.status_code in (302, 303, 401, 403), r.status_code
    assert r.headers.get("location", "").split("?")[0] == r_previa.headers.get("location", "").split("?")[0]
    assert "O que seria feito" not in r.text


# ---------------------------------------------------------------- C. a rota: disponibilidade e segurança

@pytest.mark.parametrize("caso", ["sem-configuracao", "banco-real", "banco-simulado", "sem-listar-pedido"])
def test_nao_existe_sem_execucao_paga_ou_sem_listar_pedido(demo, tmp_path, monkeypatch, caso):
    listar = []
    ajustes = {"sem-configuracao": {"config": None}, "banco-real": {"banco": "real"}, "banco-simulado": {"banco": "simulado"},
               "sem-listar-pedido": {}}[caso]
    funcao = NENHUMA if caso == "sem-listar-pedido" else (lambda a, r: listar.append(a) or LISTAGEM_BAIXAR)
    cli, contas, ids, copia = _painel(demo, tmp_path, monkeypatch, funcao, entrar="chefe", **ajustes)
    lidos = []
    monkeypatch.setattr(ROTA, "_valores_do_formulario", lambda *a, **k: lidos.append(1) or pytest.fail("formulário lido"))
    for csrf in (True, False):                                           # o 404 vem antes do token
        r = _postar(cli, F_BAIXAR, csrf=csrf)
        assert r.status_code == 404 and "Página não encontrada" in r.text and r.headers["cache-control"] == "no-store"
    assert lidos == [] and listar == [] and _pedidos(copia) == []


def test_com_listar_pedido_a_rota_existe_para_o_administrador(demo, tmp_path, monkeypatch):
    """O par do 404 acima: com a configuração e a função, o mesmo pedido do administrador sai com a listagem."""
    cli, *_ = _painel(demo, tmp_path, monkeypatch, lambda a, r: LISTAGEM_BAIXAR, entrar="chefe")
    r = _postar(cli, F_BAIXAR)
    assert r.status_code == 200 and T_H1 in r.text


def test_sem_csrf_recusado_sem_listar(lst):
    _ok(lst)
    for campos in (F_BAIXAR, [("comando", "xyz")]):                      # o token vem antes do formulário
        r = _postar(lst.cli, campos, csrf=False)
        assert r.status_code == 403 and "Formulário recusado" in r.text and r.headers["cache-control"] == "no-store"
    r = lst.cli.post(URL, data={**dict(F_BAIXAR), "csrf": "outro"}, follow_redirects=False)
    assert r.status_code == 403 and "Formulário recusado" in r.text
    assert lst.chamadas == [] and lst.vistos == [] and _pedidos(lst.copia) == []


def test_sem_opcoes_estaduais_o_formulario_e_invalido(demo, tmp_path, monkeypatch):
    chamadas = []
    cli, contas, ids, copia = _painel(demo, tmp_path, monkeypatch, lambda a, r: chamadas.append(a) or LISTAGEM_BAIXAR,
                                      estadual=None)
    for campos in (F_BAIXAR, F_CLASS):
        r = _postar(cli, campos)
        assert r.status_code == 400 and _motivos(r) == [T_FORMULARIO_INVALIDO] and r.headers["cache-control"] == "no-store"
    assert chamadas == []


# ---------------------------------------------------------------- C. formulário e contrato

@pytest.mark.parametrize("campos", [
    [("comando", "xyz")],
    [("comando", "baixar"), ("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")],
    [("comando", "Baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")],
    [],
    F_BAIXAR[:1] + [("de", W1 + " " * 100)] + F_BAIXAR[2:],
    F_BAIXAR + [("consultas_livres", "x")],
], ids=["desconhecido", "repetido", "maiuscula", "sem-comando", "campo-longo", "consultas-livres"])
def test_formulario_invalido(lst, campos):
    _ok(lst)
    _recusado(lst, _postar(lst.cli, campos), [T_FORMULARIO_INVALIDO])


def test_arquivo_no_formulario_e_invalido(lst):
    _ok(lst)
    dados = {"csrf": _csrf(lst.cli), "comando": "baixar", "ufs": "PI", "limite": "2"}
    r = lst.cli.post(URL, data=dados, files={"de": ("x.txt", b"x", "text/plain")}, follow_redirects=False)
    _recusado(lst, r, [T_FORMULARIO_INVALIDO])


@pytest.mark.parametrize("campos", [
    [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")],
    [("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")],
    [("comando", "academico"), ("termos", "LA1")],
    [("comando", "buscar-literatura"), ("conjunto", "A")],
    [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")],
], ids=["busca-web", "pipeline-uf", "academico", "buscar-literatura", "triar-escopo"])
def test_outros_comandos_recusados(lst, monkeypatch, campos):
    _ok(lst)
    construidos = []
    for nome in ("comando_estadual", "comando_equivalente", "comando_triagem"):
        monkeypatch.setattr(PC, nome, lambda *a, _n=nome: construidos.append(_n) or ["x"])
    _recusado(lst, _postar(lst.cli, campos), [T_FORMULARIO_INVALIDO])
    assert construidos == []


@pytest.mark.parametrize("campos, motivos", [
    ([("comando", "baixar")], [M_DE_OBRIGATORIO, M_UFS_OBRIGATORIO, M_LIMITE_OBRIGATORIO]),
    ([("comando", "baixar"), ("de", "x"), ("de", "x"), ("ufs", "XX"), ("limite", "0"), ("so_sem_pagina", "x")],
     ["--de: execução inválida: 'x'", "--de: execução inválida: 'x'", "--de: 'x' repetida",
      "--ufs: 'XX' não é uma UF; use uma de: AC, PI, SP", "--limite precisa ser um inteiro de 1 a 9223372036854775807",
      "--so-sem-pagina precisa ser verdadeiro ou falso: 'x'"]),
    ([("comando", "baixar"), ("de", U1), ("ufs", "PI")], [M_LIMITE_OBRIGATORIO]),        # o contrato antes da lista
    ([("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0")], [M_MAX_CUSTO]),
    ([("comando", "classificar"), ("de", U1), ("limite", "2")], [M_UFS_OBRIGATORIO]),
], ids=["vazio", "varios", "contrato-antes-da-lista", "teto-invalido", "classificar-sem-ufs"])
def test_erros_do_contrato(lst, campos, motivos):
    _ok(lst)
    _recusado(lst, _postar(lst.cli, campos), motivos)


@pytest.mark.parametrize("campos, motivos", [
    ([("comando", "baixar"), ("de", U1), ("ufs", "PI"), ("limite", "2")], [M_DE(U1)]),
    ([("comando", "baixar"), ("de", B1), ("ufs", "PI"), ("limite", "2")], [M_DE(B1)]),                 # download não é busca
    ([("comando", "baixar"), ("de", X1), ("de", W1), ("de", U1), ("de", S1), ("ufs", "PI"), ("limite", "2")],
     [M_DE(X1), M_DE(U1), M_DE(S1)]),                                                                   # ordem do formulário
    ([("comando", "classificar"), ("de", W1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")], [M_DE(W1)]),
    ([("comando", "classificar"), ("de", U1), ("de", B1), ("de", C1), ("ufs", "PI"), ("limite", "2")], [M_DE(U1), M_DE(C1)]),
], ids=["ausente", "outro-comando", "varias", "classificar-busca", "classificar-sem-teto"])
def test_execucao_de_entrada_desconhecida(lst, campos, motivos):
    _ok(lst)
    _recusado(lst, _postar(lst.cli, campos), motivos)


def test_classificar_sem_teto_e_listado(lst):
    lst.atual["f"] = lambda a, r: LISTAGEM_CLASS
    r = _postar(lst.cli, F_CLASS[:-1])
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert [a for a, _ in lst.chamadas] == [BASE_C + ["--de", B1, "--ufs", "PI", "--limite", "2"]]
    assert _motivos(r) is None and _tabela(r.text)[1] == LINHAS_CLASS


@pytest.mark.parametrize("campos, args", [
    (F_BAIXAR, A_BAIXAR),
    ([("comando", " baixar "), ("de", P1), ("de", W1), ("ufs", "SP"), ("ufs", "PI"), ("limite", " 003 "),
      ("so_sem_pagina", "1"), ("max_custo", "9"), ("tecnologias", "leitura_placas")],
     BASE_B + ["--de", P1, W1, "--ufs", "SP", "PI", "--limite", "3", "--so-sem-pagina"]),
    (F_CLASS, A_CLASS),
    (F_CLASS + [("so_nao_classificadas", "1")], A_CLASS + ["--so-nao-classificadas"]),
], ids=["baixar", "baixar-completo", "classificar", "classificar-so-nao"])
def test_listar_pedido_recebe_a_lista_do_contrato_e_um_repositorio(lst, monkeypatch, campos, args):
    fechados = []
    original = RepositorioSQLite.fechar
    monkeypatch.setattr(RepositorioSQLite, "fechar", lambda self: fechados.append(id(self)) or original(self))
    no_momento = []
    lst.atual["f"] = lambda a, repo: no_momento.append(list(fechados)) or LISTAGEM_BAIXAR
    r = _postar(lst.cli, campos)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    [(argumentos, repo)] = lst.chamadas
    assert type(argumentos) is list and argumentos == args
    assert isinstance(repo, RepositorioSQLite)
    assert id(repo) not in no_momento[0] and fechados.count(id(repo)) == 1         # aberto durante a listagem, fechado depois
    assert lst.vistos == [] and _pedidos(lst.copia) == []                         # sem estimativa e sem pedido


def test_a_lista_vem_do_contrato_sem_retoque(lst, monkeypatch):
    devolvida = ["baixar", "--banco", "vies", "--de", W1, "--ufs", "AC", "--limite", "9"]
    chamadas = []
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: chamadas.append((cmd, dict(valores), opcoes))
                        or list(devolvida))
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 200 and [a for a, _ in lst.chamadas] == [devolvida]
    assert chamadas == [("baixar", {"banco": "vies", "de": [W1], "ufs": ["PI"], "limite": 2}, ESTADUAL)]
    assert _comando(r) == shlex.join(["python", "main.py", *devolvida, "--listar"])


def test_formulario_lido_sem_triagem_e_com_as_opcoes_estaduais(lst, monkeypatch):
    lidos = []
    original = ROTA._valores_do_formulario
    monkeypatch.setattr(ROTA, "_valores_do_formulario", lambda form, **k: lidos.append(k) or original(form, **k))
    assert _postar(lst.cli, F_BAIXAR).status_code == 200
    assert lidos == [{"aceita_triagem": False, "aceita_estadual": True}]


@pytest.mark.parametrize("excecao, status, motivos", [
    (ValueError("x"), 400, ["x"]),
    (ValueError("Execução indicada em --de não encontrada: <b>"), 400, ["Execução indicada em --de não encontrada: <b>"]),
])
def test_erro_da_listagem(lst, monkeypatch, excecao, status, motivos):
    fechados = []
    original = RepositorioSQLite.fechar
    monkeypatch.setattr(RepositorioSQLite, "fechar", lambda self: fechados.append(id(self)) or original(self))

    def falha(argumentos, repo):
        raise excecao
    lst.atual["f"] = falha
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == status and r.headers["cache-control"] == "no-store"
    assert _motivos(r) == motivos
    assert "não encontrada: <b>" not in r.text                         # o motivo vem escapado
    assert T_H1 in r.text and _voltar("baixar") in r.text
    _sem_listagem(r)
    [(_, repo)] = lst.chamadas
    assert fechados.count(id(repo)) == 1
    assert lst.vistos == [] and _pedidos(lst.copia) == []


def test_outra_excecao_da_listagem_sobe_e_o_repositorio_fecha(lst, monkeypatch):
    fechados = []
    original = RepositorioSQLite.fechar
    monkeypatch.setattr(RepositorioSQLite, "fechar", lambda self: fechados.append(id(self)) or original(self))

    def falha(argumentos, repo):
        raise RuntimeError("quebrou")
    lst.atual["f"] = falha
    with pytest.raises(RuntimeError, match="quebrou"):
        _postar(lst.cli, F_BAIXAR)
    [(_, repo)] = lst.chamadas
    assert fechados.count(id(repo)) == 1


@pytest.mark.parametrize("ajuste", ["sem-concessao", "chave-geral-desligada"])
def test_sem_concessao_a_listagem_sai(demo, tmp_path, monkeypatch, ajuste):
    chamadas = []
    config = dataclasses.replace(CFG, chave_geral=False) if ajuste == "chave-geral-desligada" else CFG
    cli, contas, ids, copia = _painel(demo, tmp_path, monkeypatch, lambda a, r: chamadas.append(a) or LISTAGEM_BAIXAR,
                                      concessao=ajuste != "sem-concessao", config=config)
    assert 'id="execucao-bloqueada"' in cli.get(URL_NOVA).text           # a página bloqueia a prévia paga
    r = _postar(cli, F_BAIXAR)
    assert r.status_code == 200 and chamadas == [A_BAIXAR] and _tabela(r.text)[1] == LINHAS_BAIXAR
    assert _pedidos(copia) == []


def test_nao_consulta_a_concessao(lst, monkeypatch):
    monkeypatch.setattr(ROTA, "situacao_da_concessao", lambda *a, **k: pytest.fail("a listagem não consulta a concessão"))
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 200 and len(lst.chamadas) == 1


def test_usuario_sem_permissoes_lista(lst):
    _entrar(lst.cli, "zeca")
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 200 and len(lst.chamadas) == 1


# ---------------------------------------------------------------- D. o ajudante único das execuções de entrada

def test_ajudante_devolve_um_texto_por_execucao_desconhecida_na_ordem():
    lidos = []
    por_comandos = {ROTA.ENTRADA_BAIXAR: [W1, P1], ROTA.ENTRADA_CLASSIFICAR: [B1, P1]}
    c = SimpleNamespace(leitura=SimpleNamespace(execucoes_de_entrada=lambda comandos: lidos.append(tuple(comandos)) or [
        {"run_id": r, "comando": "x", "finalizado_em": "y"} for r in por_comandos[tuple(comandos)]]))
    ajudante = getattr(ROTA, "_execucoes_desconhecidas", None)
    assert callable(ajudante), "falta o ajudante único das execuções de entrada"
    assert ajudante(c, "baixar", {"de": [X1, W1, U1, P1, S1]}) == [M_DE(X1), M_DE(U1), M_DE(S1)]
    assert ajudante(c, "baixar", {"de": [W1, P1]}) == []
    assert ajudante(c, "classificar", {"de": [P1, W1, B1]}) == [M_DE(W1)]
    assert lidos == [ROTA.ENTRADA_BAIXAR, ROTA.ENTRADA_BAIXAR, ROTA.ENTRADA_CLASSIFICAR]
    assert type(ajudante(c, "baixar", {"de": [W1]})) is list


def _espiar_ajudante(monkeypatch, forcar=None):
    original = getattr(ROTA, "_execucoes_desconhecidas", None)
    assert callable(original), "falta o ajudante único das execuções de entrada"
    chamadas = []

    def espia(c, cmd, valores):
        chamadas.append((cmd, list(valores.get("de", []))))
        r = original(c, cmd, valores)
        return list(forcar) if forcar is not None else r
    monkeypatch.setattr(ROTA, "_execucoes_desconhecidas", espia)
    return chamadas


def test_previa_e_listagem_chamam_o_mesmo_ajudante(lst, monkeypatch):
    chamadas = _espiar_ajudante(monkeypatch)
    assert _postar(lst.cli, F_BAIXAR, url=URL_NOVA).status_code == 200
    assert _postar(lst.cli, F_BAIXAR).status_code == 200
    assert _postar(lst.cli, F_CLASS, url=URL_NOVA).status_code == 200
    assert _postar(lst.cli, F_CLASS).status_code == 200
    assert chamadas == [("baixar", [W1]), ("baixar", [W1]), ("classificar", [B1]), ("classificar", [B1])]


def test_previa_e_listagem_seguem_o_ajudante_forcado(lst, monkeypatch):
    forcados = ["primeiro motivo forçado", "segundo motivo forçado"]
    _espiar_ajudante(monkeypatch, forcar=forcados)
    r = _postar(lst.cli, F_BAIXAR, url=URL_NOVA)
    assert r.status_code == 400 and _motivos_da_previa(r) == forcados
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 400 and _motivos(r) == forcados
    assert lst.chamadas == [] and lst.vistos == [] and _pedidos(lst.copia) == []


def test_previa_e_listagem_aceitam_o_que_o_ajudante_aceita(lst, monkeypatch):
    _espiar_ajudante(monkeypatch, forcar=[])
    campos = [("comando", "baixar"), ("de", U1), ("ufs", "PI"), ("limite", "2")]
    assert _postar(lst.cli, campos, url=URL_NOVA).status_code == 200
    r = _postar(lst.cli, campos)
    assert r.status_code == 200 and [a for a, _ in lst.chamadas] == [BASE_B + ["--de", U1, "--ufs", "PI", "--limite", "2"]]


def test_ajudante_nao_e_chamado_quando_o_contrato_recusa(lst, monkeypatch):
    chamadas = _espiar_ajudante(monkeypatch)
    assert _postar(lst.cli, [("comando", "baixar"), ("de", U1), ("ufs", "PI")]).status_code == 400
    assert _postar(lst.cli, [("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")]).status_code == 400
    assert chamadas == []


# ---------------------------------------------------------------- E. a página

def test_pagina_do_download(lst):
    r = _postar(lst.cli, F_BAIXAR)
    t = r.text
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "<title>O que seria feito · " in t
    assert t.count(T_H1) == 1 and t.count(T_SUB) == 1 and t.count(T_ROTULO) == 1
    assert _comando(r) == shlex.join(["python", "main.py", *A_BAIXAR, "--listar"])
    assert t.count('<div class="kpis ep-numeros">') == 1
    assert _kpis(t) == [(K_PAGINAS, "3"), (K_PARES, "4"), (K_CANDIDATOS, "7")]
    assert "<p>Descartadas na seleção: robots 2, dominio_bloqueado 1</p>" in t and T_SEM_DESCARTE not in t
    assert _tabela(t) == (CAB_BAIXAR, LINHAS_BAIXAR)
    assert "&lt;b&gt;&amp;x" in t and "<b>&x" not in t                   # o domínio vem escapado
    assert _motivos(r) is None and T_VAZIO not in t and "Mostrando as primeiras" not in t
    assert K_USAVEIS not in t and "Texto enviado" not in t
    ordem = [T_H1, T_SUB, T_ROTULO, 'id="comando-equivalente"', '<div class="kpis ep-numeros">', K_PAGINAS, K_PARES,
             K_CANDIDATOS, "Descartadas na seleção", '<table class="tabela">', "</table>", _voltar("baixar")]
    posicoes = [t.find(x) for x in ordem]
    assert -1 not in posicoes and posicoes == sorted(posicoes), list(zip(ordem, posicoes))


def test_pagina_do_download_sem_descartes(lst):
    lst.atual["f"] = lambda a, r: {**LISTAGEM_BAIXAR, "descartes": {}}
    r = _postar(lst.cli, F_BAIXAR)
    t = r.text
    assert r.status_code == 200
    assert t.count(T_SEM_DESCARTE) == 1 and "Descartadas na seleção" not in t
    assert t.find(K_CANDIDATOS) < t.find(T_SEM_DESCARTE) < t.find('<table class="tabela">')


def test_pagina_da_classificacao(lst):
    lst.atual["f"] = lambda a, r: LISTAGEM_CLASS
    r = _postar(lst.cli, F_CLASS)
    t = r.text
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert _comando(r) == shlex.join(["python", "main.py", *A_CLASS, "--listar"])
    assert t.count('<div class="kpis ep-numeros">') == 1 and _kpis(t) == [(K_USAVEIS, "2")]
    assert _tabela(t) == (CAB_CLASS, LINHAS_CLASS)
    for ausente in (K_PAGINAS, K_PARES, K_CANDIDATOS, "Descartadas na seleção", T_SEM_DESCARTE, "Tentativa anterior"):
        assert ausente not in t, ausente
    ordem = [T_H1, T_SUB, T_ROTULO, 'id="comando-equivalente"', K_USAVEIS, '<table class="tabela">', _voltar("classificar")]
    posicoes = [t.find(x) for x in ordem]
    assert -1 not in posicoes and posicoes == sorted(posicoes), list(zip(ordem, posicoes))


def test_comando_com_aspas_e_escapado(lst, monkeypatch):
    devolvida = ["baixar", "--banco", "vies", "--de", "a b", "--ufs", "<PI>"]
    monkeypatch.setattr(PC, "comando_estadual", lambda *a: list(devolvida))
    monkeypatch.setattr(ROTA, "_execucoes_desconhecidas", lambda c, cmd, valores: [], raising=False)
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 200
    assert _comando(r) == "python main.py baixar --banco vies --de 'a b' --ufs '<PI>' --listar"
    assert "<PI>" not in r.text


def _itens_baixar(n):
    return [{"url_id": i + 1, "uf": "PI", "dominio": f"d{i + 1}.gov.br", "tentativa_anterior": "nunca_tentada"}
            for i in range(n)]


@pytest.mark.parametrize("n, mostradas, nota", [
    (201, 200, '<p class="ep-dica">Mostrando as primeiras 200 de 201 linhas.</p>'),
    (450, 200, '<p class="ep-dica">Mostrando as primeiras 200 de 450 linhas.</p>'),
    (200, 200, None),
    (199, 199, None),
    (1, 1, None),
])
def test_no_maximo_200_linhas(lst, n, mostradas, nota):
    assert ROTA.MAX_LINHAS_LISTAGEM == 200
    lst.atual["f"] = lambda a, r: {**LISTAGEM_BAIXAR, "itens": _itens_baixar(n)}
    t = _postar(lst.cli, F_BAIXAR).text
    cab, linhas = _tabela(t)
    assert linhas == [[str(i + 1), "PI", f"d{i + 1}.gov.br", "Nunca tentada"] for i in range(mostradas)]
    assert (K_PARES, str(n)) in _kpis(t)                                   # o número de pares é o da listagem inteira
    if nota:
        assert t.count(nota) == 1 and t.index("</table>") < t.index(nota) < t.index(_voltar("baixar"))
    else:
        assert "Mostrando as primeiras" not in t


def test_no_maximo_200_linhas_na_classificacao(lst):
    itens = [{"url_id": i + 1, "uf": "SP", "dominio": "sp.gov.br", "texto": "pagina"} for i in range(201)]
    lst.atual["f"] = lambda a, r: {**LISTAGEM_CLASS, "usaveis": 201, "itens": itens}
    t = _postar(lst.cli, F_CLASS).text
    assert len(_tabela(t)[1]) == 200
    assert '<p class="ep-dica">Mostrando as primeiras 200 de 201 linhas.</p>' in t


@pytest.mark.parametrize("comando, listagem, kpis", [
    ("baixar", {**LISTAGEM_BAIXAR, "candidatos": 0, "descartes": {}, "paginas": 0, "itens": []},
     [(K_PAGINAS, "0"), (K_PARES, "0"), (K_CANDIDATOS, "0")]),
    ("classificar", {**LISTAGEM_CLASS, "usaveis": 0, "itens": []}, [(K_USAVEIS, "0")]),
])
def test_sem_itens(lst, comando, listagem, kpis):
    lst.atual["f"] = lambda a, r: listagem
    r = _postar(lst.cli, F_BAIXAR if comando == "baixar" else F_CLASS)
    t = r.text
    assert r.status_code == 200
    assert t.count(T_VAZIO) == 1 and "<table" not in t and "Mostrando as primeiras" not in t
    assert _kpis(t) == kpis and _comando(r) is not None
    assert t.index(T_VAZIO) < t.index(_voltar(comando))


def test_sem_itens_com_usaveis_zero_mas_linhas_sem_texto(lst):
    """Itens só sem texto: há linhas para mostrar, então a tabela aparece (o vazio é para nenhuma linha)."""
    itens = [{"url_id": 4, "uf": "PI", "dominio": "pi.gov.br", "texto": "sem_texto"}]
    lst.atual["f"] = lambda a, r: {**LISTAGEM_CLASS, "usaveis": 0, "itens": itens}
    r = _postar(lst.cli, F_CLASS)
    t = r.text
    assert r.status_code == 200
    assert _tabela(t) == (CAB_CLASS, [["4", "PI", "pi.gov.br", "Sem texto (seria ignorado)"]]) and T_VAZIO not in t
    assert _kpis(t) == [(K_USAVEIS, "0")]


def _bloco_da_tabela(t):
    """O trecho da tabela dentro do contêiner que rola, de `<div class="tabela-rolavel">` até o `</div>` que o fecha."""
    ini = t.index('<div class="tabela-rolavel"><table class="tabela">')
    fim = t.index("</table></div>", ini) + len("</table></div>")
    return t[ini:fim]


@pytest.mark.parametrize("comando, listagem, campos", [
    ("baixar", LISTAGEM_BAIXAR, F_BAIXAR),
    ("classificar", LISTAGEM_CLASS, F_CLASS),
])
def test_tabela_no_conteiner_que_rola(lst, comando, listagem, campos):
    lst.atual["f"] = lambda a, r: listagem
    r = _postar(lst.cli, campos)
    t = r.text
    assert r.status_code == 200
    assert t.count('<div class="tabela-rolavel"><table class="tabela">') == 1 and t.count("</table></div>") == 1
    assert t.count("tabela-rolavel") == 1
    bloco = _bloco_da_tabela(t)
    assert bloco.count("<table") == 1 and bloco.endswith("</table></div>")


@pytest.mark.parametrize("comando, listagem, campos", [
    ("baixar", {**LISTAGEM_BAIXAR, "candidatos": 0, "descartes": {}, "paginas": 0, "itens": []}, F_BAIXAR),
    ("classificar", {**LISTAGEM_CLASS, "usaveis": 0, "itens": []}, F_CLASS),
])
def test_sem_itens_nem_conteiner_nem_tabela(lst, comando, listagem, campos):
    lst.atual["f"] = lambda a, r: listagem
    r = _postar(lst.cli, campos)
    assert r.status_code == 200 and T_VAZIO in r.text
    assert "tabela-rolavel" not in r.text and "<table" not in r.text


@pytest.mark.parametrize("valor, escapado", [
    ("http_404:<b>x</b>", "http_404:&lt;b&gt;x&lt;/b&gt;"),
    ("<b>x</b>", "&lt;b&gt;x&lt;/b&gt;"),
    ('"&\'', "&#34;&amp;&#39;"),
], ids=["motivo-com-marcacao", "marcacao", "aspas-e-e-comercial"])
def test_tentativa_anterior_hostil_e_escapada(lst, valor, escapado):
    itens = [{"url_id": 7, "uf": "PI", "dominio": "pi.gov.br", "tentativa_anterior": valor}]
    lst.atual["f"] = lambda a, r: {**LISTAGEM_BAIXAR, "itens": itens}
    r = _postar(lst.cli, F_BAIXAR)
    assert r.status_code == 200
    bloco = _bloco_da_tabela(r.text)
    assert _tabela(r.text)[1] == [["7", "PI", "pi.gov.br", valor]]       # o valor guardado, como está
    assert escapado in bloco and "<b>" not in bloco and valor not in bloco


@pytest.mark.parametrize("valor, escapado", [
    ("<b>x</b>", "&lt;b&gt;x&lt;/b&gt;"),
    ('"&\'', "&#34;&amp;&#39;"),
], ids=["marcacao", "aspas-e-e-comercial"])
def test_texto_desconhecido_e_mostrado_escapado(lst, valor, escapado):
    itens = [{"url_id": 8, "uf": "SP", "dominio": "sp.gov.br", "texto": valor},
             {"url_id": 9, "uf": "SP", "dominio": "sp.gov.br", "texto": "pagina"}]
    lst.atual["f"] = lambda a, r: {**LISTAGEM_CLASS, "usaveis": 1, "itens": itens}
    r = _postar(lst.cli, F_CLASS)
    assert r.status_code == 200
    bloco = _bloco_da_tabela(r.text)
    assert _tabela(r.text)[1] == [["8", "SP", "sp.gov.br", valor], ["9", "SP", "sp.gov.br", "Página"]]
    assert escapado in bloco and "<b>" not in bloco and valor not in bloco


def test_modelo_da_pagina():
    fonte = MODELO.read_text(encoding="utf-8")
    assert fonte.startswith('{% extends "base.html" %}')
    assert "{% block titulo %}O que seria feito{% endblock %}" in fonte
    assert fonte.count(T_VOLTAR_MODELO) == 1
    assert fonte.rstrip().endswith(T_VOLTAR_MODELO + "\n{% endblock %}")


def test_so_classes_que_ja_existem_na_folha(lst):
    css = (RAIZ / "painel" / "static" / "painel.css").read_text(encoding="utf-8")
    fonte = MODELO.read_text(encoding="utf-8")
    classes = {c for v in re.findall(r'class="([^"]*)"', fonte) for c in v.split()}
    assert classes and all(re.search(r"\." + re.escape(c) + r"\b", css) for c in classes), classes


# ---------------------------------------------------------------- F. ponta a ponta com a listagem real

def test_ponta_a_ponta_com_a_listagem_real(cena, demo, tmp_path, monkeypatch):
    """A listagem real (`main.listagem_estadual`) sobre um banco simulado: a página mostra os números e as linhas que ela
    devolve, para o download e para a classificação, sem gravar nada."""
    banco = cena["pasta"] / "data" / "simulado.db"
    conn = sqlite3.connect(banco)
    try:                                                    # as execuções simuladas não servem de entrada no painel
        conn.execute("UPDATE execucoes SET comando = replace(comando, ' [simulado]', '')")
        conn.commit()
    finally:
        conn.close()
    opcoes = main.opcoes_estadual_do_pedido()
    monkeypatch.setattr(TPN, "Contexto", lambda **k: Contexto(**k, listar_pedido=main.listagem_estadual))
    cli, contas, ids, copia = _montar((banco, demo[1]), tmp_path / "painel", estadual=opcoes)
    _entrar(cli, "maria")                                   # sem concessão
    for cmd, de, campos in (("baixar", [cena["a"], cena["b"]], []),
                            ("classificar", [cena["d"]], [("max_custo", "0,5")])):
        args = PC.comando_estadual(cmd, {"banco": "vies", "de": de, "ufs": ["PI"], "limite": 10,
                                         **({"max_custo": 0.5} if cmd == "classificar" else {})}, opcoes)
        repo = RepositorioSQLite(copia)
        try:
            esperado = main.listagem_estadual(args, repo)
        finally:
            repo.fechar()
        assert esperado["itens"], cmd                       # a cena tem o que listar
        r = _postar(cli, [("comando", cmd)] + [("de", d) for d in de] + [("ufs", "PI"), ("limite", "10")] + campos)
        assert r.status_code == 200, _motivos(r)
        assert _comando(r) == shlex.join(["python", "main.py", *args, "--listar"])
        cab, linhas = _tabela(r.text)
        if cmd == "baixar":
            assert _kpis(r.text) == [(K_PAGINAS, str(esperado["paginas"])), (K_PARES, str(len(esperado["itens"]))),
                                     (K_CANDIDATOS, str(esperado["candidatos"]))]
            rot = lambda v: "Nunca tentada" if v == "nunca_tentada" else v
            assert linhas == [[str(i["url_id"]), i["uf"], i["dominio"], rot(i["tentativa_anterior"])] for i in esperado["itens"]]
        else:
            assert _kpis(r.text) == [(K_USAVEIS, str(esperado["usaveis"]))]
            rot = {"pagina": "Página", "snippet": "Trecho da busca", "sem_texto": "Sem texto (seria ignorado)"}
            assert linhas == [[str(i["url_id"]), i["uf"], i["dominio"], rot[i["texto"]]] for i in esperado["itens"]]
    assert _pedidos(copia) == []
