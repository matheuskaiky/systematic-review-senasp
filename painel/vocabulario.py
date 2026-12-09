"""Vocabulário único do painel (UX-67): uma palavra por conceito, definida uma vez em `painel/vocabulario.py` (só dados e uma
função pura)."""

NIVEIS_DE_RELEVANCIA = {"alta": "Alta", "media": "Média", "baixa": "Baixa", "fora_do_escopo": "Fora do escopo"}

RELEVANTE = "Relevante"
DENTRO_DO_ESCOPO = "Dentro do escopo"
FORA_DO_ESCOPO = "Fora do escopo"
NIVEIS_RELEVANTES = ("alta", "media")
NIVEIS_DENTRO_DO_ESCOPO = ("alta", "media", "baixa")
DEFINICAO_RELEVANTE = "Relevante: o modelo deu relevância alta ou média."
DEFINICAO_DENTRO_DO_ESCOPO = "Dentro do escopo: o modelo deu relevância alta, média ou baixa; só “fora do escopo” fica de fora."
INTERSECAO_SEM_DADOS = ("Interseção entre viés e aplicações: ainda não há dados. A triagem atual dá um só ângulo por obra, "
                        "então não dá para cruzar os dois.")

ESTADOS_DA_TRIAGEM_DE_ESCOPO = {"elegivel": "Relevante", "quarentena": "Em dúvida", "excluido": "Fora do escopo"}

EIXO = "Eixo"
ANGULO = "Ângulo"
TIPO_DE_FONTE = "Tipo de fonte"
GRUPO_DE_FONTE = "Grupo de fonte"
REFERENCIA_DA_WEB = "Referência da web"
ARTIGO_DO_SCHOLAR = "Artigo do Scholar"
ACHADO = "Achado"
VERIFICACAO_HUMANA = "Verificação humana"
TRIAGEM_HUMANA = "Triagem humana"
CONFERENCIA_AUTOMATICA = "Conferência automática"
CONSULTA = "Consulta"
TERMO = "Termo"
CONJUNTO_DE_CONSULTAS = "Conjunto de consultas"
COMBINACAO_DE_CONJUNTOS = "Combinação de conjuntos"
MODELO_DE_IA = "Modelo de IA"
DE_ONDE_VEM = "De onde vêm estes números"
QUALIDADE_DO_MODELO = "Qualidade do modelo"


def sem_dados(o_que=None):
    """Frase de "ainda não há dados" para o que falta; sem texto útil, a frase genérica."""
    if not isinstance(o_que, str) or o_que.strip() == "":
        return "Ainda não há dados."
    texto = o_que.strip()
    return f"Ainda não há dados: {texto}" + ("" if texto.endswith(".") else ".")
