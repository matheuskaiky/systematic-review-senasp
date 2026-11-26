"""Regras puras da matriz de revisão de literatura: colunas personalizadas, texto por página enviado ao modelo,
conferência da resposta do modelo (uma célula por coluna, com evidência literal na página citada) e revisão humana."""
import json

import pytest

from dominio import matriz as M
from dominio import servicos

COLUNAS = [{"id": "objetivo", "rotulo": "Objetivo", "instrucao": "x"},
           {"id": "metodo", "rotulo": "Método", "instrucao": "y"}]
PAGINAS = {1: "Este estudo analisa o reconhecimento facial na polícia.", 2: "Usamos entrevistas com 30 policiais."}


# ---------------------------------------------------------------- colunas personalizadas
@pytest.mark.parametrize("rotulo, instrucao, existentes, esperado", [
    ("Pergunta de pesquisa", "Qual a pergunta?", [], ("pergunta_de_pesquisa", [])),
    ("  Lacunas  ", "  Liste as lacunas.  ", [], ("lacunas", [])),
    ("Área Geográfica", "Onde?", [], ("area_geografica", [])),
    ("Amostra/N", "Quantos?", [], ("amostra_n", [])),
    ("", "Qual?", [], (None, ["Informe o nome da coluna."])),
    ("   ", "Qual?", [], (None, ["Informe o nome da coluna."])),
    ("x" * 61, "Qual?", [], (None, ["O nome da coluna tem no máximo 60 caracteres."])),
    ("x" * 60, "Qual?", [], ("x" * 40, [])),
    ("a" * 39 + " bcd", "Qual?", [], ("a" * 39, [])),
    ("a" * 39 + "  ", "Qual?", [], ("a" * 39, [])),
    ("!!!", "Qual?", [], (None, ["O nome da coluna precisa ter letras ou números."])),
    ("Οδός", "Qual?", [], (None, ["O nome da coluna precisa ter letras ou números."])),
    ("Lacunas", "", [], (None, ["Informe a instrução para o modelo."])),
    ("Lacunas", " \n ", [], (None, ["Informe a instrução para o modelo."])),
    ("Lacunas", "y" * 601, [], (None, ["A instrução tem no máximo 600 caracteres."])),
    ("Lacunas", "y" * 600, [], ("lacunas", [])),
    ("Lacunas", "Liste.", ["lacunas"], (None, ["Já existe uma coluna com esse nome."])),
    ("LACUNAS!", "Liste.", ["lacunas"], (None, ["Já existe uma coluna com esse nome."])),
    ("", "", [], (None, ["Informe o nome da coluna.", "Informe a instrução para o modelo."])),
    ("!!!", "", ["x"], (None, ["O nome da coluna precisa ter letras ou números.", "Informe a instrução para o modelo."])),
    ("Lacunas", "", ["lacunas"], (None, ["Informe a instrução para o modelo.", "Já existe uma coluna com esse nome."])),
    (None, "Liste.", [], (None, ["Informe o nome da coluna."])),
    ("Lacunas", None, [], (None, ["Informe a instrução para o modelo."])),
    (7, "Liste.", [], (None, ["Informe o nome da coluna."])),
])
def test_validar_nova_coluna(rotulo, instrucao, existentes, esperado):
    assert M.validar_nova_coluna(rotulo, instrucao, existentes) == esperado


# ---------------------------------------------------------------- texto por página
@pytest.mark.parametrize("paginas, limite, esperado", [
    ([], 1000, ("", [])),
    ([(1, "   "), (2, "")], 1000, ("", [])),
    ([(1, "Alfa"), (2, "Beta")], 1000, ("[página 1]\nAlfa\n\n[página 2]\nBeta\n", [1, 2])),
    ([(1, "  Alfa  "), (2, " "), (3, "Gama")], 1000, ("[página 1]\nAlfa\n\n[página 3]\nGama\n", [1, 3])),
    ([(1, "Alfa"), (2, "Beta")], len("[página 1]\nAlfa\n"), ("[página 1]\nAlfa\n", [1])),
    ([(1, "Alfa"), (2, "Beta")], len("[página 1]\nAlfa\n\n[página 2]\nBeta\n") - 1, ("[página 1]\nAlfa\n", [1])),
    ([(1, "Alfa"), (2, "Beta")], len("[página 1]\nAlfa\n\n[página 2]\nBeta\n"), ("[página 1]\nAlfa\n\n[página 2]\nBeta\n", [1, 2])),
    ([(1, "A" * 50)], 20, ("[página 1]\n" + "A" * 9, [1])),
    ([(2, " "), (3, "B" * 50), (4, "C")], 20, ("[página 3]\n" + "B" * 9, [3])),
])
def test_montar_texto_paginas(paginas, limite, esperado):
    assert M.montar_texto_paginas(paginas, limite) == esperado


@pytest.mark.parametrize("limite", [0, -1, 1.5, True, None, "100"])
def test_montar_texto_paginas_recusa_limite_que_nao_e_inteiro_positivo(limite):
    with pytest.raises(ValueError, match="^O limite de caracteres deve ser um inteiro positivo.$"):
        M.montar_texto_paginas([(1, "Alfa")], limite)


def test_limite_invalido_e_conferido_antes_das_paginas():
    with pytest.raises(ValueError, match="^O limite de caracteres deve ser um inteiro positivo.$"):
        M.montar_texto_paginas(None, 0)


def test_montar_texto_paginas_com_limite_1_corta_o_primeiro_bloco():
    assert M.montar_texto_paginas([(1, "Alfa")], 1) == ("[", [1])


# ---------------------------------------------------------------- resposta do modelo
def _resp(*celulas, raiz="celulas"):
    return json.dumps({raiz: list(celulas)} if raiz else list(celulas))


def _ok(coluna, valor, evidencia, pagina):
    return {"coluna": coluna, "valor": valor, "evidencia": evidencia, "pagina": pagina}


def test_resposta_valida_com_evidencia_literal_e_nao_informado():
    r = _resp(_ok("objetivo", "Analisar reconhecimento facial", "analisa o reconhecimento facial", 1),
              _ok("metodo", None, None, None))
    celulas, extras = M.validar_resposta_matriz(COLUNAS, PAGINAS, r)
    assert celulas == [
        {"coluna_id": "objetivo", "valor": "Analisar reconhecimento facial", "evidencia": "analisa o reconhecimento facial",
         "pagina": 1, "evidencia_confere": True, "valido": True, "problemas": []},
        {"coluna_id": "metodo", "valor": None, "evidencia": None, "pagina": None, "evidencia_confere": False,
         "valido": True, "problemas": []}]
    assert extras == {"json_valido": True, "colunas_ausentes": [], "colunas_duplicadas": [], "colunas_desconhecidas": []}


@pytest.mark.parametrize("resposta", ["não é json", b"{", json.dumps({"outra": []}), json.dumps("texto"), json.dumps(7),
                                      None, json.dumps({"celulas": {"a": 1}})])
def test_resposta_invalida_vira_celulas_invalidas_na_ordem_das_colunas(resposta):
    celulas, extras = M.validar_resposta_matriz(COLUNAS, PAGINAS, resposta)
    assert [c["coluna_id"] for c in celulas] == ["objetivo", "metodo"]
    assert all(c["valido"] is False and c["problemas"] == ["resposta_json_invalida"] and c["valor"] is None for c in celulas)
    assert extras["json_valido"] is False and extras["colunas_ausentes"] == ["objetivo", "metodo"]


def test_lista_na_raiz_e_objeto_ja_lido_sao_aceitos():
    obj = [_ok("objetivo", "A", "Usamos entrevistas com 30 policiais", 2), _ok("metodo", None, "", None)]
    for r in (json.dumps(obj), obj, {"celulas": obj}):
        celulas, extras = M.validar_resposta_matriz(COLUNAS, PAGINAS, r)
        assert extras["json_valido"] and [c["valido"] for c in celulas] == [True, True]


def test_coluna_ausente_desconhecida_duplicada_e_item_que_nao_e_objeto():
    r = _resp(_ok("objetivo", "A", "Este estudo analisa o reconhecimento", 1), _ok("objetivo", "B", "Este estudo analisa o reconhecimento", 1), _ok("extra", "C", "x", 1), "lixo", 3)
    celulas, extras = M.validar_resposta_matriz(COLUNAS, PAGINAS, r)
    assert celulas[0]["valor"] == "A" and celulas[0]["valido"] is False and celulas[0]["problemas"] == ["coluna_duplicada_na_resposta"]
    assert celulas[1]["problemas"] == ["coluna_ausente_na_resposta"] and celulas[1]["valido"] is False
    assert extras == {"json_valido": True, "colunas_ausentes": ["metodo"], "colunas_duplicadas": ["objetivo"],
                      "colunas_desconhecidas": ["extra"]}


def test_identificador_da_coluna_com_espacos_e_sem_texto():
    r = _resp(_ok(" objetivo ", "A", "Este estudo analisa o reconhecimento", 1), {"valor": "B"}, _ok(None, "C", "x", 1), _ok(5, "D", "x", 1))
    celulas, extras = M.validar_resposta_matriz(COLUNAS, PAGINAS, r)
    assert celulas[0]["valido"] is True
    assert extras["colunas_desconhecidas"] == ["", "", "5"]


@pytest.mark.parametrize("valor, evidencia, pagina, problemas, valor_esperado, confere", [
    ("A", "analisa o reconhecimento", 1, [], "A", True),
    ("  A  ", "ANALISA   o Reconhecimento", 1, [], "A", True),
    ("A", "análisa o reconhecimento", 1, [], "A", True),
    ("A", "texto inventado", 1, ["evidencia_nao_literal"], "A", False),
    ("A", "analisa o reconhecimento", 2, ["evidencia_nao_literal"], "A", False),
    ("A", "Este estudo analisa o reconhecimento", 3, ["pagina_invalida"], "A", False),
    ("A", "Este estudo analisa o reconhecimento", 0, ["pagina_invalida"], "A", False),
    ("A", "Este estudo analisa o reconhecimento", "1", ["pagina_invalida"], "A", False),
    ("A", "Este estudo analisa o reconhecimento", 1.0, ["pagina_invalida"], "A", False),
    ("A", "Este estudo analisa o reconhecimento", True, ["pagina_invalida"], "A", False),
    ("A", "Este estudo analisa o reconhecimento", None, ["pagina_invalida"], "A", False),
    ("A", "", 1, ["evidencia_ausente"], "A", False),
    ("A", None, 1, ["evidencia_ausente"], "A", False),
    ("A", "   ", 1, ["evidencia_ausente"], "A", False),
    ("A", 7, 1, ["evidencia_ausente"], "A", False),
    ("A", None, None, ["evidencia_ausente", "pagina_invalida"], "A", False),
    ("A", "a" * 401, 1, ["evidencia_longa"], "A", False),
    ("x" * 2001, "Este estudo analisa o reconhecimento", 1, ["valor_longo"], "x" * 2001, True),
    ("x" * 2000, "Este estudo analisa o reconhecimento", 1, [], "x" * 2000, True),
    (None, None, None, [], None, False),
    ("", "", None, [], None, False),
    ("   ", None, None, [], None, False),
    ("null", None, None, [], None, False),
    ("None", None, None, [], None, False),
    (None, "Este estudo analisa o reconhecimento", 1, ["evidencia_sem_valor"], None, False),
    (None, None, 1, ["evidencia_sem_valor"], None, False),
    (7, "Este estudo analisa o reconhecimento", 1, ["valor_tipo_invalido"], None, False),
    (["A"], "Este estudo analisa o reconhecimento", 1, ["valor_tipo_invalido"], None, False),
    ({"a": 1}, "Este estudo analisa o reconhecimento", 1, ["valor_tipo_invalido"], None, False),
    (True, "Este estudo analisa o reconhecimento", 1, ["valor_tipo_invalido"], None, False),
])
def test_conferencia_de_cada_celula(valor, evidencia, pagina, problemas, valor_esperado, confere):
    r = _resp(_ok("objetivo", valor, evidencia, pagina), _ok("metodo", None, None, None))
    c = M.validar_resposta_matriz(COLUNAS, PAGINAS, r)[0][0]
    assert c["problemas"] == problemas
    assert c["valido"] is (not problemas)
    assert c["valor"] == valor_esperado
    assert c["evidencia_confere"] is confere


def test_evidencia_conferida_pela_funcao_do_dominio(monkeypatch):
    chamadas = []
    monkeypatch.setattr(servicos, "evidencia_confere", lambda e, t: chamadas.append((e, t)) or True)
    r = _resp(_ok("objetivo", "A", "qualquer coisa citada pelo modelo", 2), _ok("metodo", None, None, None))
    c = M.validar_resposta_matriz(COLUNAS, PAGINAS, r)[0][0]
    assert chamadas == [("qualquer coisa citada pelo modelo", PAGINAS[2])] and c["evidencia_confere"] is True and c["valido"] is True


def test_sem_colunas_devolve_vazio():
    assert M.validar_resposta_matriz([], PAGINAS, _resp()) == (
        [], {"json_valido": True, "colunas_ausentes": [], "colunas_duplicadas": [], "colunas_desconhecidas": []})


# ---------------------------------------------------------------- revisão humana
BASE = {"valor": "Analisar", "estado": "ia"}


@pytest.mark.parametrize("celula, acao, valor, esperado", [
    (BASE, "aceitar", None, ({"valor": "Analisar", "estado": "revisada"}, [])),
    ({"valor": None, "estado": "ia"}, "aceitar", None, ({"valor": None, "estado": "revisada"}, [])),
    (BASE, "rejeitar", None, ({"valor": "Analisar", "estado": "rejeitada"}, [])),
    ({"valor": "X", "estado": "rejeitada"}, "aceitar", None, ({"valor": "X", "estado": "revisada"}, [])),
    (BASE, "editar", "  Novo valor  ", ({"valor": "Novo valor", "estado": "revisada"}, [])),
    (BASE, "editar", "", (None, ["Escreva o novo valor da célula."])),
    (BASE, "editar", "   ", (None, ["Escreva o novo valor da célula."])),
    (BASE, "editar", None, (None, ["Escreva o novo valor da célula."])),
    (BASE, "editar", "z" * 2001, (None, ["O valor tem no máximo 2000 caracteres."])),
    (BASE, "editar", "z" * 2000, ({"valor": "z" * 2000, "estado": "revisada"}, [])),
    (BASE, "apagar", None, (None, ["Ação desconhecida."])),
    (BASE, "", None, (None, ["Ação desconhecida."])),
    (BASE, None, None, (None, ["Ação desconhecida."])),
])
def test_aplicar_revisao(celula, acao, valor, esperado):
    antes = dict(celula)
    assert M.aplicar_revisao(celula, acao, valor) == esperado
    assert celula == antes


def test_aplicar_revisao_preserva_os_outros_campos():
    c = {"valor": "A", "estado": "ia", "evidencia": "e", "pagina": 2, "coluna_id": "objetivo"}
    nova, erros = M.aplicar_revisao(c, "editar", "B")
    assert erros == [] and nova == {**c, "valor": "B", "estado": "revisada"}


def test_estados():
    assert M.ESTADOS == ("ia", "revisada", "rejeitada")
