"""Vocabulário único do painel (UX-67): uma palavra por conceito, definida uma vez em `painel/vocabulario.py` (só dados e uma
função pura)."""
import ast
import pathlib

import pytest

from painel import vocabulario as V

RAIZ = pathlib.Path(__file__).resolve().parent.parent


def test_niveis_de_relevancia():
    assert V.NIVEIS_DE_RELEVANCIA == {"alta": "Alta", "media": "Média", "baixa": "Baixa", "fora_do_escopo": "Fora do escopo"}
    assert list(V.NIVEIS_DE_RELEVANCIA) == ["alta", "media", "baixa", "fora_do_escopo"]


def test_agrupamentos_do_banco_vies():
    assert V.RELEVANTE == "Relevante" and V.DENTRO_DO_ESCOPO == "Dentro do escopo" and V.FORA_DO_ESCOPO == "Fora do escopo"
    assert V.NIVEIS_RELEVANTES == ("alta", "media") and V.NIVEIS_DENTRO_DO_ESCOPO == ("alta", "media", "baixa")
    assert V.DEFINICAO_RELEVANTE == "Relevante: o modelo deu relevância alta ou média."
    assert V.DEFINICAO_DENTRO_DO_ESCOPO == "Dentro do escopo: o modelo deu relevância alta, média ou baixa; só “fora do escopo” fica de fora."


def test_estados_da_triagem_de_escopo_da_tarefa_1():
    assert V.ESTADOS_DA_TRIAGEM_DE_ESCOPO == {"elegivel": "Relevante", "quarentena": "Em dúvida", "excluido": "Fora do escopo"}


@pytest.mark.parametrize("nome, valor", [
    ("EIXO", "Eixo"), ("ANGULO", "Ângulo"), ("TIPO_DE_FONTE", "Tipo de fonte"), ("GRUPO_DE_FONTE", "Grupo de fonte"),
    ("REFERENCIA_DA_WEB", "Referência da web"), ("ARTIGO_DO_SCHOLAR", "Artigo do Scholar"), ("ACHADO", "Achado"),
    ("VERIFICACAO_HUMANA", "Verificação humana"), ("TRIAGEM_HUMANA", "Triagem humana"),
    ("CONFERENCIA_AUTOMATICA", "Conferência automática"), ("CONSULTA", "Consulta"), ("TERMO", "Termo"),
    ("CONJUNTO_DE_CONSULTAS", "Conjunto de consultas"), ("COMBINACAO_DE_CONJUNTOS", "Combinação de conjuntos"),
    ("MODELO_DE_IA", "Modelo de IA"), ("DE_ONDE_VEM", "De onde vêm estes números"), ("QUALIDADE_DO_MODELO", "Qualidade do modelo"),
])
def test_palavras_do_vocabulario(nome, valor):
    assert getattr(V, nome) == valor


@pytest.mark.parametrize("o_que, esperado", [
    ("achados verificados", "Ainda não há dados: achados verificados."),
    ("  achados  ", "Ainda não há dados: achados."),
    ("", "Ainda não há dados."), ("   ", "Ainda não há dados."), (None, "Ainda não há dados."), (5, "Ainda não há dados."),
    ("fim.", "Ainda não há dados: fim."),
])
def test_sem_dados(o_que, esperado):
    assert V.sem_dados(o_que) == esperado


def test_o_modulo_e_so_dados_e_nao_importa_do_projeto():
    arvore = ast.parse((RAIZ / "painel" / "vocabulario.py").read_text(encoding="utf-8"))
    importados = {n.module for n in ast.walk(arvore) if isinstance(n, ast.ImportFrom) and n.module} | \
                 {a.name for n in ast.walk(arvore) if isinstance(n, ast.Import) for a in n.names}
    assert not any(m.split(".")[0] in ("config", "adaptadores", "aplicacao", "dominio", "painel") for m in importados)



def test_frase_do_cruzamento_sem_dados():
    assert V.INTERSECAO_SEM_DADOS == (
        "Interseção entre viés e aplicações: ainda não há dados. A triagem atual dá um só ângulo por obra, então não dá para "
        "cruzar os dois.")
