"""Botão de volta da prévia (POST /nova-execucao) e da listagem sem custo (POST /nova-execucao/listagem): leva de volta ao
mesmo tipo de busca (`/nova-execucao?aba=busca&tipo=<comando>`) ou à aba Triagem (`/nova-execucao?aba=triagem`) de onde a
pessoa veio, pela regra única `endereco_de_volta`; um comando que não passou pela conferência do formulário, ou que não é
de nenhuma das abas, volta a `/nova-execucao`. O comando é o primeiro argumento quando há argumentos; senão, o do
formulário já conferido. A condição, a classe e o texto dos botões não mudam."""
from pathlib import Path

import pytest

from dominio import parametros_coleta as PC
from painel import navegacao
from painel.rotas_extras import execucao_paga_nova as ROTA
from test_painel import demo  # noqa: F401
from test_pagina_execucao_paga_nova import _nunca_abre_o_data_real  # noqa: F401
from test_previa_execucao_paga import _postar
from test_cartoes_baixar_classificar import B1, U1, W1, _pagina, pag  # noqa: F401
from test_listagem_painel import F_BAIXAR, F_CLASS, lst  # noqa: F401
from test_listagem_painel import _postar as _postar_lista
from test_prompt_execucao_painel import ALTERADO, CAMPOS as CAMPOS_PROMPT, trp  # noqa: F401
from test_buscar_pdf_artigo import _sem_documento

RAIZ = Path(__file__).resolve().parents[1]
T_PREVIA = "Voltar à nova execução paga"
T_LISTA = "Voltar para Nova execução"
PADRAO = "/nova-execucao"
TRIAGEM_ABA = "/nova-execucao?aba=triagem"


def _busca(tipo):
    return f"/nova-execucao?aba=busca&tipo={tipo}"


def _link_previa(endereco):
    """O parágrafo exato do botão de volta da prévia, com o `&` do endereço escapado como `&amp;`."""
    return (f'<p class="ep-acoes"><a href="{endereco.replace("&", "&amp;")}" class="botao secundario">'
            f"{T_PREVIA}</a></p>")


def _link_lista(endereco):
    return f'<p class="barra-acoes"><a class="botao" href="{endereco.replace("&", "&amp;")}">{T_LISTA}</a></p>'


def _confere_previa(r, endereco):
    t = r.text
    assert t.count(T_PREVIA) == 1, t.count(T_PREVIA)
    assert t.count(_link_previa(endereco)) == 1, [x for x in t.splitlines() if T_PREVIA in x]


def _confere_lista(r, endereco):
    t = r.text
    assert t.count(T_LISTA) == 1, t.count(T_LISTA)
    assert t.count(_link_lista(endereco)) == 1, [x for x in t.splitlines() if T_LISTA in x]


# ---------------------------------------------------------------- 1. a regra

@pytest.mark.parametrize("cmd, esperado", [
    ("academico", "/nova-execucao?aba=busca&tipo=academico"),
    ("buscar-literatura", "/nova-execucao?aba=busca&tipo=buscar-literatura"),
    ("busca-web", "/nova-execucao?aba=busca&tipo=busca-web"),
    ("pipeline-uf", "/nova-execucao?aba=busca&tipo=pipeline-uf"),
    ("baixar", "/nova-execucao?aba=busca&tipo=baixar"),
    ("classificar", "/nova-execucao?aba=busca&tipo=classificar"),
    ("triar-escopo", "/nova-execucao?aba=triagem"),
    ("indexar-embeddings", "/nova-execucao?aba=triagem"),
    (None, "/nova-execucao"),
    ("matriz-buscar-documentos", "/nova-execucao"),
    ("", "/nova-execucao"),
    (" academico", "/nova-execucao"),
    ("ACADEMICO", "/nova-execucao"),
    (1, "/nova-execucao"),
    ([], "/nova-execucao"),
    ({}, "/nova-execucao"),
], ids=repr)
def test_endereco_de_volta(cmd, esperado):
    assert ROTA.endereco_de_volta(cmd) == esperado


class _IgualATudo:
    """Objeto que não é texto mas se diz igual a qualquer valor (e a qualquer comando)."""

    def __eq__(self, outro):
        return True

    def __hash__(self):
        return hash("academico")


@pytest.mark.parametrize("cmd", [_IgualATudo(), b"academico", ("academico",)], ids=repr)
def test_so_texto_escolhe_um_tipo(cmd):
    """Só um texto escolhe um tipo; o que não é texto volta à página inicial, mesmo que se diga igual a um comando."""
    assert ROTA.endereco_de_volta(cmd) == "/nova-execucao"


def test_a_regra_le_os_tipos_da_aba_busca(monkeypatch):
    """Um tipo novo na lista dos cartões passa a voltar para ele; nenhuma segunda lista."""
    monkeypatch.setattr(ROTA, "TIPOS_BUSCA", ROTA.TIPOS_BUSCA + (("tipo-novo", "Tipo novo", "Descrição."),))
    assert ROTA.endereco_de_volta("tipo-novo") == "/nova-execucao?aba=busca&tipo=tipo-novo"


def test_tipo_tirado_da_lista_volta_ao_padrao(monkeypatch):
    monkeypatch.setattr(ROTA, "TIPOS_BUSCA", tuple(t for t in ROTA.TIPOS_BUSCA if t[0] != "baixar"))
    assert ROTA.endereco_de_volta("baixar") == "/nova-execucao"
    assert ROTA.endereco_de_volta("classificar") == "/nova-execucao?aba=busca&tipo=classificar"


# ---------------------------------------------------------------- 2. a prévia aceita

@pytest.mark.parametrize("campos, endereco", [
    ([("comando", "academico")], _busca("academico")),
    ([("comando", "buscar-literatura"), ("conjunto", "A")], _busca("buscar-literatura")),
    ([("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")], _busca("busca-web")),
    ([("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")], _busca("pipeline-uf")),
    ([("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")], _busca("baixar")),
    ([("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")], _busca("classificar")),
    ([("comando", " baixar "), ("de", W1), ("ufs", "PI"), ("limite", "2")], _busca("baixar")),    # o comando aparado
    ([("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")], TRIAGEM_ABA),
    ([("comando", "indexar-embeddings"), ("limite", "5"), ("max_custo", "0,5")], TRIAGEM_ABA),
], ids=lambda v: repr(v)[:60])
def test_previa_aceita_volta_ao_tipo(pag, campos, endereco):  # noqa: F811
    r = _postar(pag.cli, campos)
    assert r.status_code == 200 and len(pag.vistos) == 1 and "codigo-de-confirmacao" in r.text
    _confere_previa(r, endereco)


def test_previa_da_busca_do_pdf_volta_ao_padrao(pag):  # noqa: F811
    aid = _sem_documento(pag.copia)
    r = _postar(pag.cli, [("comando", "matriz-buscar-documentos"), ("ids", str(aid)), ("doi_aberto", "1"), ("core", "1"),
                          ("repetir_falhas", "1")])
    assert r.status_code == 200 and "codigo-de-confirmacao" in r.text
    _confere_previa(r, PADRAO)


def test_previa_usa_o_primeiro_argumento(pag, monkeypatch):  # noqa: F811
    """Com argumentos, vale o primeiro deles, não o comando do formulário."""
    monkeypatch.setattr(PC, "comando_equivalente",
                        lambda cmd, valores, opcoes: ["buscar-literatura", "--banco", "vies", "--conjunto", "A"])
    r = _postar(pag.cli, [("comando", "academico")])
    assert r.status_code == 200 and pag.vistos == [["buscar-literatura", "--banco", "vies", "--conjunto", "A"]]
    _confere_previa(r, _busca("buscar-literatura"))


# ---------------------------------------------------------------- 3. a prévia recusada

@pytest.mark.parametrize("campos", [
    [],
    [("comando", "")],
    [("comando", "   ")],
    [("comando", "xyz")],
    [("comando", "Baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")],
    [("comando", "academico"), ("comando", "academico")],
    [("comando", "baixar"), ("comando", "classificar")],
    [("comando", "triagem")],
], ids=lambda v: repr(v)[:60])
def test_comando_que_nao_passa_a_conferencia_volta_ao_padrao(pag, campos):  # noqa: F811
    r = _postar(pag.cli, campos)
    assert r.status_code == 400
    _confere_previa(r, PADRAO)


@pytest.mark.parametrize("campos", [
    [("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2"), ("consultas_livres", "x")],
    [("comando", "indexar-embeddings"), ("limite", "5"), ("max_custo", "0,5"), ("termos", "LA1")],
    [("comando", "matriz-buscar-documentos"), ("ids", "abc")],
], ids=["baixar-com-consultas-livres", "indexacao-com-campo-de-outro-cartao", "matriz-ids-invalidos"])
def test_formulario_recusado_na_leitura_volta_ao_padrao(pag, campos):  # noqa: F811
    """Recusado dentro da leitura do formulário: o comando não chega a sair dela, e o bruto não é usado."""
    r = _postar(pag.cli, campos)
    assert r.status_code == 400
    _confere_previa(r, PADRAO)


@pytest.mark.parametrize("campos, endereco", [
    ([("comando", "academico"), ("paginas", "0")], _busca("academico")),
    ([("comando", "buscar-literatura")], _busca("buscar-literatura")),
    ([("comando", "busca-web")], _busca("busca-web")),
    ([("comando", "pipeline-uf"), ("ufs", "XX"), ("limite", "2"), ("max_custo", "0,5")], _busca("pipeline-uf")),
    ([("comando", "baixar")], _busca("baixar")),
    ([("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0")], _busca("classificar")),
    ([("comando", "triar-escopo"), ("fonte", "artigos")], TRIAGEM_ABA),
    ([("comando", "indexar-embeddings"), ("max_custo", "0,5")], TRIAGEM_ABA),
    ([("comando", "matriz-buscar-documentos")], PADRAO),
], ids=lambda v: repr(v)[:60])
def test_erro_do_contrato_volta_ao_tipo(pag, campos, endereco):  # noqa: F811
    r = _postar(pag.cli, campos)
    assert r.status_code == 400 and "comando-equivalente" not in r.text and pag.vistos == []
    _confere_previa(r, endereco)


@pytest.mark.parametrize("campos, endereco", [
    ([("comando", "pipeline-uf"), ("ufs", "PI"), ("limite", "2")], _busca("pipeline-uf")),
    ([("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "2")], _busca("classificar")),
], ids=["pipeline-uf", "classificar"])
def test_sem_teto_volta_ao_tipo(pag, campos, endereco):  # noqa: F811
    r = _postar(pag.cli, campos)
    assert r.status_code == 400 and "--max-custo é obrigatório" in r.text
    _confere_previa(r, endereco)


@pytest.mark.parametrize("campos, endereco", [
    ([("comando", "baixar"), ("de", U1), ("ufs", "PI"), ("limite", "2")], _busca("baixar")),
    ([("comando", "classificar"), ("de", W1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0,5")], _busca("classificar")),
], ids=["baixar", "classificar"])
def test_execucao_de_entrada_desconhecida_volta_ao_tipo(pag, campos, endereco):  # noqa: F811
    r = _postar(pag.cli, campos)
    assert r.status_code == 400 and "não é uma execução concluída que sirva de entrada" in r.text
    _confere_previa(r, endereco)


def test_entrada_desconhecida_usa_o_primeiro_argumento(pag, monkeypatch):  # noqa: F811
    """Com argumentos já montados, a recusa por entrada desconhecida volta ao tipo do primeiro argumento."""
    devolvida = ["classificar", "--banco", "vies", "--de", U1, "--ufs", "PI", "--limite", "2", "--max-custo", "0.5"]
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: list(devolvida))
    r = _postar(pag.cli, [("comando", "baixar"), ("de", U1), ("ufs", "PI"), ("limite", "2")])
    assert r.status_code == 400 and "não é uma execução concluída que sirva de entrada" in r.text
    _confere_previa(r, _busca("classificar"))


def test_consultas_livres_sem_permissao_volta_ao_tipo(pag):  # noqa: F811
    r = _postar(pag.cli, [("comando", "academico"), ("consultas_livres", "algo")])
    assert r.status_code == 403
    _confere_previa(r, _busca("academico"))


@pytest.mark.parametrize("campos, endereco", [
    ([("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")], _busca("baixar")),
    ([("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")], _busca("busca-web")),
    ([("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")], TRIAGEM_ABA),
    ([("comando", "indexar-embeddings"), ("limite", "5"), ("max_custo", "0,5")], TRIAGEM_ABA),
], ids=["baixar", "busca-web", "triar-escopo", "indexar-embeddings"])
def test_sem_concessao_volta_ao_tipo(demo, tmp_path, campos, endereco):  # noqa: F811
    cli, contas, ids, copia = _pagina(demo, tmp_path, concessao=False)
    r = _postar(cli, campos)
    assert r.status_code == 403 and "comando-equivalente" in r.text
    _confere_previa(r, endereco)


@pytest.mark.parametrize("extra", [
    [("prompt", ALTERADO), ("prompt", ALTERADO)],            # recusado na leitura do prompt, depois do comando conferido
    [("prompt", "")],                                        # recusado pelas regras do prompt, depois da concessão
], ids=["dois-prompts", "prompt-vazio"])
def test_prompt_recusado_volta_a_triagem(trp, extra):  # noqa: F811
    r = _postar(trp.cli, CAMPOS_PROMPT + extra)
    assert r.status_code == 400 and "codigo-de-confirmacao" not in r.text
    _confere_previa(r, TRIAGEM_ABA)


# ---------------------------------------------------------------- 4. a listagem

@pytest.mark.parametrize("campos, listagem, endereco", [
    (F_BAIXAR, "LISTAGEM_BAIXAR", _busca("baixar")),
    (F_CLASS, "LISTAGEM_CLASS", _busca("classificar")),
], ids=["baixar", "classificar"])
def test_listagem_aceita_volta_ao_tipo(lst, campos, listagem, endereco):  # noqa: F811
    import test_listagem_painel as TL
    lst.atual["f"] = lambda a, repo: getattr(TL, listagem)
    r = _postar_lista(lst.cli, campos)
    assert r.status_code == 200 and len(lst.chamadas) == 1
    _confere_lista(r, endereco)


def test_listagem_usa_o_primeiro_argumento(lst, monkeypatch):  # noqa: F811
    devolvida = ["classificar", "--banco", "vies", "--de", B1, "--ufs", "PI", "--limite", "2"]
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: list(devolvida))
    r = _postar_lista(lst.cli, F_BAIXAR)
    assert r.status_code == 200 and [a for a, _ in lst.chamadas] == [devolvida]
    _confere_lista(r, _busca("classificar"))


def test_listagem_recusada_usa_o_primeiro_argumento(lst, monkeypatch):  # noqa: F811
    """Com argumentos já montados, a recusa da listagem por entrada desconhecida volta ao tipo do primeiro argumento."""
    devolvida = ["classificar", "--banco", "vies", "--de", U1, "--ufs", "PI", "--limite", "2"]
    monkeypatch.setattr(PC, "comando_estadual", lambda cmd, valores, opcoes: list(devolvida))
    r = _postar_lista(lst.cli, [("comando", "baixar"), ("de", U1), ("ufs", "PI"), ("limite", "2")])
    assert r.status_code == 400 and lst.chamadas == []
    _confere_lista(r, _busca("classificar"))


@pytest.mark.parametrize("campos, endereco", [
    ([("comando", "xyz")], PADRAO),
    ([], PADRAO),
    ([("comando", "")], PADRAO),
    ([("comando", "baixar"), ("comando", "baixar")] + F_BAIXAR[1:], PADRAO),
    ([("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")], PADRAO),   # a listagem não aceita a triagem
    (F_BAIXAR + [("consultas_livres", "x")], PADRAO),                                   # recusado na leitura
    ([("comando", "academico"), ("termos", "LA1")], _busca("academico")),              # conferido, mas não listável
    ([("comando", "busca-web"), ("ufs", "PI"), ("limite", "2")], _busca("busca-web")),
    ([("comando", "baixar")], _busca("baixar")),                                        # erro do contrato
    ([("comando", "classificar"), ("de", B1), ("ufs", "PI"), ("limite", "2"), ("max_custo", "0")], _busca("classificar")),
    ([("comando", "baixar"), ("de", U1), ("ufs", "PI"), ("limite", "2")], _busca("baixar")),     # entrada desconhecida
    ([("comando", "classificar"), ("de", W1), ("ufs", "PI"), ("limite", "2")], _busca("classificar")),
], ids=lambda v: repr(v)[:60])
def test_listagem_recusada(lst, campos, endereco):  # noqa: F811
    r = _postar_lista(lst.cli, campos)
    assert r.status_code == 400 and lst.chamadas == []
    _confere_lista(r, endereco)


def test_erro_da_listagem_volta_ao_tipo(lst):  # noqa: F811
    def falha(argumentos, repo):
        raise ValueError("x")
    lst.atual["f"] = falha
    r = _postar_lista(lst.cli, F_CLASS)
    assert r.status_code == 400 and len(lst.chamadas) == 1
    _confere_lista(r, _busca("classificar"))


# ---------------------------------------------------------------- 5. quem não pode seguir, e a confirmação

def _sem_seguir_a_pagina(monkeypatch):
    """Nega só o endereço exato `/nova-execucao`: a condição do botão continua sendo ele, não o endereço de volta."""
    real = navegacao.pode_seguir
    monkeypatch.setattr(navegacao, "pode_seguir", lambda href, pode: False if href == "/nova-execucao" else real(href, pode))


def test_sem_seguir_a_previa_nao_tem_o_botao(pag, monkeypatch):  # noqa: F811
    _sem_seguir_a_pagina(monkeypatch)
    for campos in ([("comando", "baixar"), ("de", W1), ("ufs", "PI"), ("limite", "2")],
                   [("comando", "triar-escopo"), ("fonte", "artigos"), ("amostra", "5")], [("comando", "xyz")]):
        r = _postar(pag.cli, campos)
        assert r.status_code in (200, 400) and T_PREVIA not in r.text and 'class="ep-acoes"><a' not in r.text, campos


def test_sem_seguir_a_listagem_nao_tem_o_botao(lst, monkeypatch):  # noqa: F811
    _sem_seguir_a_pagina(monkeypatch)
    for campos in (F_BAIXAR, [("comando", "baixar")], [("comando", "xyz")]):
        r = _postar_lista(lst.cli, campos)
        assert r.status_code in (200, 400) and T_LISTA not in r.text and 'class="barra-acoes"><a' not in r.text, campos


def test_confirmacao_continua_com_o_endereco_padrao():
    fonte = (RAIZ / "painel" / "templates" / "execucao_paga_confirmacao.html").read_text(encoding="utf-8")
    assert fonte.count('<a href="/nova-execucao" class="botao secundario">Gerar uma nova prévia</a>') == 1
    assert "volta" not in fonte
