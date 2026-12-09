"""Operadores da busca por palavras (pedido do pesquisador): aspas para frase exata, sinal de menos para excluir (também
antes de aspas) e OR entre duas alternativas. Sem operadores, a busca é a de sempre: as palavras seguidas formam um trecho."""
import pytest

from dominio import busca_base as B
from dominio import solucoes as S

T_SO_EXCLUSAO = "Inclua ao menos uma palavra ou frase que deva aparecer: o sinal de menos só exclui."


def _obra(i, titulo="", autores=None, snippet=None):
    return {"artigo_id": i, "titulo": titulo, "ano": 2020, "autores_publicacao": autores, "snippet": snippet}


def _pag(i, numero, texto):
    return {"artigo_id": i, "documento_id": 100 + i, "numero": numero, "norm": S.normalizar(texto)}


# ---------------------------------------------------------------- interpretação
@pytest.mark.parametrize("q, grupos, excluir", [
    ("reconhecimento facial", [["reconhecimento facial"]], []),                       # sem operador: um trecho só, como hoje
    ('"reconhecimento facial"', [["reconhecimento facial"]], []),
    ('-"reconhecimento facial"', [], ["reconhecimento facial"]),
    ("câmeras -drones", [["câmeras"]], ["drones"]),
    ('policia -"reconhecimento facial" -drones', [["policia"]], ["reconhecimento facial", "drones"]),
    ("câmeras OR drones", [["câmeras", "drones"]], []),
    ('"câmeras corporais" OR drones', [["câmeras corporais", "drones"]], []),
    ("a OR b OR c", [["a", "b", "c"]], []),
    ('"câmeras" "polícia"', [["câmeras"], ["polícia"]], []),                         # dois itens: os dois têm de aparecer
    ("câmeras or drones", [["câmeras or drones"]], []),                               # só OR maiúsculo é operador
    ("OR drones", [["or drones"]], []),                                                # OR sem item antes: palavra comum
    ("drones OR", [["drones or"]], []),
    ("bo-fácil", [["bo-fácil"]], []),                                                  # hífen no meio da palavra não exclui
    ("- drones", [["drones"]], []),                                                    # menos solto não exclui
    ('"frase sem fim', [["frase sem fim"]], []),                                       # aspas sem fechar: até o fim
    ('""', [], []),
    ("-", [], []),
    ('-""', [], []),
])
def test_interpretar(q, grupos, excluir):
    c = B.interpretar_consulta(q)
    assert c == {"grupos": grupos, "excluir": excluir}


# ---------------------------------------------------------------- resultados
OBRAS = [_obra(1, "Reconhecimento facial na polícia"), _obra(2, "Câmeras corporais na polícia"),
         _obra(3, "Drones e câmeras"), _obra(4, "Policiamento preditivo", snippet="usa reconhecimento facial")]


def _ids(q, inteira=True, obras=OBRAS, paginas=()):
    return [o["artigo_id"] for o in B.buscar_palavras(q, list(obras), list(paginas), inteira)["obras"]]


@pytest.mark.parametrize("q, esperado", [
    ("polícia", [1, 2]),
    ('polícia -"reconhecimento facial"', [2]),                                         # o pedido do pesquisador
    ('-"reconhecimento facial"', []),                                                  # só exclusão: nada (a página avisa)
    ("câmeras OR drones", [3, 2]),                                                     # mais ocorrências primeiro
    ('"câmeras" "polícia"', [2]),
    ("câmeras -drones", [2]),
    ("reconhecimento facial", [1, 4]),                                                 # como hoje
    ('"reconhecimento facial" -preditivo', [1]),
])
def test_obras(q, esperado):
    assert _ids(q) == esperado


def test_exclusao_vale_em_qualquer_campo_da_obra():
    obras = [_obra(1, "Polícia", autores="Fulano - Revista de drones"), _obra(2, "Polícia")]
    assert _ids("polícia -drones", obras=obras) == [2]


def test_paginas_tambem():
    paginas = [_pag(1, 1, "a polícia usa reconhecimento facial"), _pag(2, 1, "a polícia usa câmeras")]
    r = B.buscar_palavras('polícia -"reconhecimento facial"', list(OBRAS), paginas, True)
    assert [(p["artigo_id"], p["numero"]) for p in r["paginas"]] == [(2, 1)]


def test_ocorrencias_somam_os_itens_positivos():
    r = B.buscar_palavras("câmeras OR drones", [_obra(3, "Drones e câmeras e drones")], [], True)
    assert r["obras"][0]["n_ocorrencias"] == 3


def test_marcas_de_todos_os_itens():
    r = B.buscar_palavras("câmeras OR drones", [_obra(3, "Drones e câmeras")], [], True)
    assert [p for p, m in r["obras"][0]["titulo_marcado"] if m] == ["Drones", "câmeras"]


def test_palavra_inteira_vale_para_cada_item():
    obras = [_obra(1, "espiando a polícia"), _obra(2, "SPIA na polícia")]
    assert _ids("polícia -spia", inteira=True, obras=obras) == [1]
    assert _ids("polícia -spia", inteira=False, obras=obras) == []                     # sem palavra inteira, "espiando" também


@pytest.mark.parametrize("q, aviso", [
    ('-"reconhecimento facial"', T_SO_EXCLUSAO),
    ("-drones", T_SO_EXCLUSAO),
    ("polícia -drones", None),
])
def test_aviso_so_exclusao(q, aviso):
    from painel.rotas_extras import busca_literatura as BL
    assert BL.aviso_da_consulta(q) == aviso


def test_aviso_de_tamanho_continua_primeiro():
    from painel.rotas_extras import busca_literatura as BL
    from painel.rotas_extras import solucoes as PS
    assert BL.aviso_da_consulta("-a") == PS.aviso_da_busca("-a")                  # curta demais: o aviso de sempre


def test_marcar_varios():
    pedacos = S.marcar_ocorrencias_varias("Drones e câmeras", ["câmeras", "drones"], True)
    assert pedacos == [("Drones", True), (" e ", False), ("câmeras", True)]
    assert S.marcar_ocorrencias_varias("abc", [], True) == [("abc", False)]
    assert S.marcar_ocorrencias_varias("Drones", ["drones"], True) == S.marcar_ocorrencias("Drones", "drones", True)


# ---------------------------------------------------------------- página: o endereço do pesquisador
from test_pagina_busca_literatura import amb, demo  # noqa: E402,F401


def test_pagina_exclui_e_avisa(amb):  # noqa: F811
    cli = amb[0]
    t = cli.get('/literatura/buscar?q=-"reconhecimento+facial"')
    assert t.status_code == 400 and T_SO_EXCLUSAO in t.text
    com = cli.get("/literatura/buscar?q=zebraquântica").text
    sem = cli.get('/literatura/buscar?q=zebraquântica+-"aqui+a"').text
    import re
    n = lambda h: len(re.findall(r'<td class="quebra"><a href="/literatura/artigos/\d+">', h.split("</main>")[0]))  # noqa: E731
    assert n(sem) < n(com)
