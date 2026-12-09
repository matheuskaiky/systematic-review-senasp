"""Operadores da busca por palavras (pedido do pesquisador): aspas para frase exata, sinal de menos para excluir (também
antes de aspas) e OR entre duas alternativas. Sem operadores, a busca é a de sempre: as palavras seguidas formam um trecho."""
import pytest

from dominio import busca_base as B
from dominio import solucoes as S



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
    ('-"reconhecimento facial"', [2, 3]),                                              # só exclusão: todas as obras sem o termo, por número
    ("-polícia -câmeras", [4]),
    ("-xyzinexistente", [1, 2, 3, 4]),
    ("-polícia -drones -câmeras -reconhecimento", []),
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


def test_so_exclusao_nao_conta_ocorrencias_nem_marca():
    r = B.buscar_palavras("-polícia", list(OBRAS), [], True)["obras"]
    assert [(o["artigo_id"], o["n_ocorrencias"], o["campos"]) for o in r] == [(3, 0, []), (4, 0, [])]
    assert all([m for _, m in o["titulo_marcado"]] == [False] for o in r)


def test_so_exclusao_nao_lista_paginas():
    paginas = [_pag(3, 1, "texto qualquer"), _pag(4, 1, "outro")]
    assert B.buscar_palavras("-polícia", list(OBRAS), paginas, True)["paginas"] == []


def test_exclusao_tambem_em_modo_so_exclusao_vale_nos_tres_campos():
    obras = [_obra(1, "Polícia", snippet="com drones"), _obra(2, "Polícia"), _obra(3, "Outra", autores="Fulano drones")]
    assert [o["artigo_id"] for o in B.buscar_palavras("-drones", obras, [], True)["obras"]] == [2]


@pytest.mark.parametrize("q, texto", [
    ('-"reconhecimento facial"', "2 obras não citam “reconhecimento facial” no título, nos autores nem no trecho."),
    ("-polícia -câmeras", "1 obra não cita “polícia” nem “câmeras” no título, nos autores nem no trecho."),
    ("-polícia -drones -câmeras", "1 obra não cita “polícia”, “drones” nem “câmeras” no título, nos autores nem no trecho."),
])
def test_frase_da_contagem(q, texto):
    from painel.rotas_extras import busca_literatura as BL
    assert BL.frase_so_exclusao(B.interpretar_consulta(q)["excluir"], 1 if texto.startswith("1 ") else 2) == texto


def test_marcar_varios():
    pedacos = S.marcar_ocorrencias_varias("Drones e câmeras", ["câmeras", "drones"], True)
    assert pedacos == [("Drones", True), (" e ", False), ("câmeras", True)]
    assert S.marcar_ocorrencias_varias("abc", [], True) == [("abc", False)]
    assert S.marcar_ocorrencias_varias("Drones", ["drones"], True) == S.marcar_ocorrencias("Drones", "drones", True)



# ---------------------------------------------------------------- página: o endereço do pesquisador
from test_pagina_busca_literatura import amb, demo  # noqa: E402,F401


def test_pagina_so_exclusao_lista_as_obras_sem_o_termo(amb):  # noqa: F811
    import re
    cli = amb[0]
    t = cli.get('/literatura/buscar?q=-"zebraquântica"')
    assert t.status_code == 200 and "Inclua ao menos" not in t.text
    obras = lambda h: set(re.findall(r'<td class="quebra"><a href="/literatura/artigos/(\d+)">', h.split('id="h-paginas"')[0]))  # noqa: E731
    com = cli.get("/literatura/buscar?q=zebraquântica").text
    assert obras(t.text) and not (obras(t.text) & obras(com))        # só a tabela de obras de cada página
    assert re.search(r"\d+ obras? não cit(?:a|am) “zebraquântica” no título, nos autores nem no trecho\.", t.text)
    assert "Uma busca só de exclusão não lista o texto integral dos documentos." in t.text
    assert 'id="h-paginas"' in t.text


def test_so_exclusao_esconde_as_colunas_vazias(amb):  # noqa: F811
    """Sem item para procurar, "Onde" e "Ocorrências" não têm o que mostrar: a tabela só tem Obra e Ano; a busca com item positivo
    mantém as quatro colunas."""
    import re
    cli = amb[0]
    ex = cli.get('/literatura/buscar?q=-"zebraquântica"').text.split('id="h-paginas"')[0]
    cab = re.search(r"<thead>(.*?)</thead>", ex, re.S).group(1)
    assert cab == '<tr><th scope="col">Obra</th><th scope="col">Ano</th></tr>'
    linhas = re.findall(r"<tr>\s*<td class=\"quebra\">.*?</tr>", ex, re.S)
    assert linhas and all(len(re.findall(r"<td[ >]", l)) == 2 for l in linhas)
    pos = cli.get("/literatura/buscar?q=zebraquântica").text.split('id="h-paginas"')[0]
    assert re.search(r"<thead>(.*?)</thead>", pos, re.S).group(1) == (
        '<tr><th scope="col">Obra</th><th scope="col">Ano</th><th scope="col">Onde</th>'
        '<th scope="col" class="num">Ocorrências</th></tr>')
