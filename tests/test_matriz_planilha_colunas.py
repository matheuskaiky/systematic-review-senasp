"""Planilha e nomes de coluna da matriz (revisão de 26/11): a aba Matriz não mostra como dado comum o que ainda não foi
conferido ou foi rejeitado; nomes de coluna reservados, com caracteres de controle ou que viram fórmula são recusados."""
import io

import openpyxl
import pytest

from adaptadores.repositorio_sqlite import RepositorioSQLite
from aplicacao import exportacao as EX
from dominio import matriz as DM
from test_matriz_painel import _post, mat  # noqa: F401
from test_painel import demo  # noqa: F401


# ---------------------------------------------------------------- B6/P3/P4: nomes de coluna
@pytest.mark.parametrize("rotulo, erro", [
    ("titulo", "Esse nome é reservado pela planilha da matriz."),
    ("Título", "Esse nome é reservado pela planilha da matriz."),
    (" artigo_id ", "Esse nome é reservado pela planilha da matriz."),
    ("Artigo ID", "Esse nome é reservado pela planilha da matriz."),
    ("Resumo (abstract)", "Esse nome é reservado pela planilha da matriz."),
    ("resumo abstract", "Esse nome é reservado pela planilha da matriz."),
    ("=1+1", "O nome da coluna não pode começar com =, +, - ou @."),
    ("+soma", "O nome da coluna não pode começar com =, +, - ou @."),
    ("-x", "O nome da coluna não pode começar com =, +, - ou @."),
    ("@cel", "O nome da coluna não pode começar com =, +, - ou @."),
    ("ab\x01c", "O nome da coluna não pode ter caracteres de controle."),
    ("ab​c", "O nome da coluna não pode ter caracteres de controle."),
    ("linha\nnova", "O nome da coluna não pode ter caracteres de controle."),
])
def test_nomes_recusados(rotulo, erro):
    cid, erros = DM.validar_nova_coluna(rotulo, "Instrução", set())
    assert cid is None and erros == [erro]


CONTROLE = "O nome da coluna não pode ter caracteres de controle."
PREFIXO = "O nome da coluna não pode começar com =, +, - ou @."
RESERVADO = "Esse nome é reservado pela planilha da matriz."


@pytest.mark.parametrize("rotulo, erros", [
    ("=ab\x01", [CONTROLE, PREFIXO]),
    ("=titulo", [PREFIXO, RESERVADO]),                        # o slug de "=titulo" é "titulo"
    ("ab\x7f", [CONTROLE]),                                  # DEL (Cc)
    ("ab\u202ec", [CONTROLE]),                               # RIGHT-TO-LEFT OVERRIDE (Cf)
    ("titulo\u200b", [CONTROLE, RESERVADO]),
])
def test_lista_completa_e_ordem_dos_erros(rotulo, erros):
    assert DM.validar_nova_coluna(rotulo, "Instrução", set())[1] == erros


@pytest.mark.parametrize("rotulo, slug", [("Lacunas", "lacunas"), ("Título do estudo", "titulo_do_estudo"),
                                          ("Resumo crítico", "resumo_critico"), ("Custo (R$)", "custo_r")])
def test_nomes_aceitos(rotulo, slug):
    assert DM.validar_nova_coluna(rotulo, "Instrução", set()) == (slug, [])


def test_rota_mostra_o_erro_do_nome_reservado(mat):
    r = _post(mat["cli"]["Revisor"], "/literatura/matriz/colunas", {"rotulo": "titulo", "instrucao": "x"})
    assert r.status_code == 400 and "Esse nome é reservado pela planilha da matriz." in r.text


def test_coluna_antiga_com_nome_perigoso_nao_quebra_a_planilha(mat):
    """Uma coluna gravada antes da regra (direto no banco) não derruba a exportação nem vira fórmula."""
    repo = RepositorioSQLite(mat["banco"])
    repo.conn.execute("INSERT INTO matriz_colunas (coluna_id, rotulo, instrucao, fixa, ordem, ativa, criado_em) "
                      "VALUES ('x', '=1+1\x01', 'i', 0, 99, 1, 't')")
    repo.conn.commit()
    repo.conn.close()
    r = mat["cli"]["Revisor"].get("/literatura/matriz.xlsx")
    assert r.status_code == 200
    cab = [c.value for c in openpyxl.load_workbook(io.BytesIO(r.content))["Matriz"][1]]
    assert " =1+1" in cab and all(not (isinstance(v, str) and v.startswith("=")) for v in cab)
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert [c.value for c in wb["Celulas"][1]][2] == "coluna"                 # cabeçalhos fixos; o nome vai como valor


# ---------------------------------------------------------------- B5: a aba Matriz marca o que não foi conferido
def _celulas_por_coluna(mat):
    repo = RepositorioSQLite(mat["banco"])
    cels = {c["coluna_id"]: c for c in repo.celulas_matriz([mat["aid"]])}
    repo.conn.close()
    return cels


def _linha_matriz(mat):
    r = mat["cli"]["Revisor"].get("/literatura/matriz.xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    cab = [c.value for c in wb["Matriz"][1]]
    for row in wb["Matriz"].iter_rows(min_row=2):
        if row[0].value == mat["aid"]:
            return dict(zip(cab, [c.value for c in row])), wb


def test_valor_nao_conferido_marcado_e_rejeitado_vazio(mat):
    linha, wb = _linha_matriz(mat)
    assert linha["Objetivo"] == "Analisar o reconhecimento facial"            # válida, segundo o modelo
    assert linha["Método"] == "[conferir] Questionário"                       # inválida (evidência não literal)
    repo = RepositorioSQLite(mat["banco"])
    repo.revisar_celula_matriz(mat["cels"]["metodo"], "rejeitar", None, "ana")
    repo.conn.close()
    linha, wb = _linha_matriz(mat)
    assert linha["Método"] is None or linha["Método"] == ""
    celulas = [[c.value for c in row] for row in wb["Celulas"].iter_rows(min_row=2)]
    metodo = next(c for c in celulas if c[2] == "Método")
    assert metodo[4] == "Rejeitada" and metodo[3] == "Questionário"            # a aba Celulas mantém tudo


def test_evidencia_localizada_depois_da_revisao(mat):
    repo = RepositorioSQLite(mat["banco"])
    repo.revisar_celula_matriz(mat["cels"]["objetivo"], "editar", "Avaliar o uso policial", "ana")
    repo.conn.close()
    _, wb = _linha_matriz(mat)
    cab = [c.value for c in wb["Celulas"][1]]
    objetivo = next(dict(zip(cab, [c.value for c in row])) for row in wb["Celulas"].iter_rows(min_row=2)
                    if row[2].value == "Objetivo")
    assert objetivo["valor"] == "Avaliar o uso policial" and objetivo["evidencia_localizada"] == "revisada por pessoa"


def test_planilha_pura_marca_os_estados():
    colunas = [{"coluna_id": "a", "rotulo": "A"}, {"coluna_id": "b", "rotulo": "B"}, {"coluna_id": "c", "rotulo": "C"},
               {"coluna_id": "d", "rotulo": "D"}]

    def cel(valor, valido, estado):
        return {"valor": valor, "valido": valido, "estado": estado, "evidencia": "e", "evidencia_confere": valido,
                "pagina": 1, "problemas": [], "revisor": None, "prompt_versao": "m3"}
    colunas += [{"coluna_id": "e", "rotulo": "E"}, {"coluna_id": "f", "rotulo": "F"}, {"coluna_id": "g", "rotulo": "G"}]
    linhas = [{"artigo_id": 1, "titulo": "T", "documento": {"resumo": None},
               "celulas": {"a": cel("ok", True, "ia"), "b": cel("ruim", False, "ia"), "c": cel("rej", True, "rejeitada"),
                           "d": cel("rev", False, "revisada"), "e": cel(None, True, "ia"), "f": cel(None, False, "ia"),
                           "g": cel(None, False, "rejeitada")}}]
    wb = openpyxl.load_workbook(io.BytesIO(EX.planilha_matriz(colunas, linhas, False, lambda c: c["estado"])))
    valores = [c.value for c in wb["Matriz"][2]]
    assert valores[3:] == ["ok", "[conferir] ruim", None, "rev", "Não informado no texto",
                           "[conferir] Não informado no texto", None]          # rejeitada vence: vazia
    cab = [c.value for c in wb["Celulas"][1]]
    loc = {row[2].value: dict(zip(cab, [c.value for c in row]))["evidencia_localizada"] for row in wb["Celulas"].iter_rows(min_row=2)}
    assert loc == {"A": "sim", "B": "não", "C": "revisada por pessoa", "D": "revisada por pessoa", "E": "sim", "F": "não",
                   "G": "revisada por pessoa"}


# ---------------------------------------------------------------- retrabalho R1
def test_coluna_antiga_com_nome_reservado_nao_apaga_dado_fixo():
    colunas = [{"coluna_id": "titulo_x", "rotulo": "titulo"}, {"coluna_id": "aid", "rotulo": "artigo_id"},
               {"coluna_id": "a", "rotulo": "Lacunas"}, {"coluna_id": "b", "rotulo": "Lacunas"}]

    def cel(valor):
        return {"valor": valor, "valido": True, "estado": "ia", "evidencia": "e", "evidencia_confere": True, "pagina": 1,
                "problemas": [], "revisor": None, "prompt_versao": "m3"}
    linhas = [{"artigo_id": 7, "titulo": "Artigo original", "documento": {"resumo": None},
               "celulas": {"titulo_x": cel("Valor personalizado"), "aid": cel("99"), "a": cel("L1"), "b": cel("L2")}}]
    wb = openpyxl.load_workbook(io.BytesIO(EX.planilha_matriz(colunas, linhas, False, lambda c: c["estado"])))
    cab = [c.value for c in wb["Matriz"][1]]
    assert cab == ["artigo_id", "titulo", "Resumo (abstract)", "titulo [titulo_x]", "artigo_id [aid]", "Lacunas", "Lacunas [b]"]
    assert [c.value for c in wb["Matriz"][2]] == [7, "Artigo original", "Resumo não localizado no documento",
                                                   "Valor personalizado", "99", "L1", "L2"]


def test_cabecalho_com_sufixo_que_tambem_colide_ganha_numero():
    colunas = [{"coluna_id": "first", "rotulo": "titulo [titulo_x]"}, {"coluna_id": "titulo_x", "rotulo": "titulo"},
               {"coluna_id": "y", "rotulo": "titulo [titulo_x] (2)"}, {"coluna_id": "titulo_x2", "rotulo": "titulo"}]

    def cel(valor):
        return {"valor": valor, "valido": True, "estado": "ia", "evidencia": "e", "evidencia_confere": True, "pagina": 1,
                "problemas": [], "revisor": None, "prompt_versao": "m3"}
    linhas = [{"artigo_id": 7, "titulo": "Artigo original", "documento": {"resumo": None},
               "celulas": {"first": cel("um"), "titulo_x": cel("dois"), "y": cel("tres"), "titulo_x2": cel("quatro")}}]
    wb = openpyxl.load_workbook(io.BytesIO(EX.planilha_matriz(colunas, linhas, False, lambda c: c["estado"])))
    cab = [c.value for c in wb["Matriz"][1]]
    assert cab == ["artigo_id", "titulo", "Resumo (abstract)", "titulo [titulo_x]", "titulo [titulo_x] (2)",
                   "titulo [titulo_x] (2) [y]", "titulo [titulo_x2]"]                # da esquerda para a direita
    assert len(set(cab)) == len(cab)
    assert [c.value for c in wb["Matriz"][2]][3:] == ["um", "dois", "tres", "quatro"]
