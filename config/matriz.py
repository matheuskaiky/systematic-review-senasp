"""Configuração da matriz de revisão de literatura: colunas fixas, prompts, esquemas e limites."""

PROMPT_MATRIZ_VERSAO = "m3"

COLUNAS_FIXAS = (
    {
        "id": "objetivo",
        "rotulo": "Objetivo",
        "instrucao": "O objetivo ou a pergunta de pesquisa do artigo, como os autores o declaram.",
    },
    {
        "id": "metodo",
        "rotulo": "Método",
        "instrucao": "O desenho do estudo e os métodos de coleta e de análise dos dados.",
    },
    {
        "id": "amostra",
        "rotulo": "Amostra e dados",
        "instrucao": "A população, a amostra, os casos ou as bases de dados estudados, com tamanho e período quando informados.",
    },
    {
        "id": "resultados",
        "rotulo": "Resultados",
        "instrucao": "Os principais resultados que os autores relatam.",
    },
    {
        "id": "conclusoes",
        "rotulo": "Conclusões",
        "instrucao": "As conclusões que os autores tiram do estudo, como as declaram.",
    },
    {
        "id": "limitacoes",
        "rotulo": "Limitações",
        "instrucao": "As limitações que os próprios autores reconhecem.",
    },
)

SISTEMA = (
    "Você extrai informações de um artigo científico para uma matriz de revisão de literatura. Recebe o texto do artigo "
    "dividido em páginas ou seções, cada uma marcada como [página N], e, no fim, uma coluna com a sua instrução. Responda "
    "só sobre essa coluna, com: valor (um resumo fiel em português, de três a oito frases, com os elementos concretos que o "
    "texto trouxer, como números, instrumentos, lugar e período, técnicas e achados, só com o que está no texto), "
    "evidencia (um trecho copiado literalmente do texto, de até 40 palavras, que sustenta o valor) e pagina (o número da "
    "página ou seção de onde o trecho foi copiado). Se o texto não traz a informação, devolva valor e evidencia vazios e "
    "pagina 0, sem explicar a ausência; nunca invente nem complete com conhecimento próprio."
)

ESQUEMA_COLUNA = {
    "type": "object",
    "properties": {
        "valor": {"type": "string"},
        "evidencia": {"type": "string"},
        "pagina": {"type": "integer"},
    },
    "required": ["valor", "evidencia", "pagina"],
}

LIMITE_CARACTERES_TEXTO = 150_000
MAX_TOKENS_SAIDA = 2048
MAX_CUSTO_PADRAO_USD = 0.50
PAUSA_SEGUNDOS = 0.5

TTL_CONTEXTO_SEGUNDOS = 600
# Tabela oficial Gemini (docs/rb44/PIPELINE_ARTIGOS_PDF.md, acesso em 25/11/2026):
# US$ 0,03 / 1M tokens em cache e US$ 1,00 / 1M tokens / hora de armazenamento.
PRECO_CACHE_POR_M = 0.03
PRECO_ARMAZENAMENTO_CACHE_POR_M_HORA = 1.00

PROMPT_LEITURA_PDF_VERSAO = "l1"

INSTRUCAO_LEITURA_PDF = (
    "Transcreva o texto de cada página deste PDF, na ordem, sem resumir, traduzir nem corrigir. Responda só com JSON no "
    "formato {\"paginas\": [{\"numero\": N, \"texto\": \"...\"}]}, uma entrada por página, numerada pela posição da página no "
    "arquivo a partir de 1; uma página sem texto tem texto vazio."
)

ESQUEMA_LEITURA_PDF = {
    "type": "object",
    "properties": {
        "paginas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "numero": {"type": "integer"},
                    "texto": {"type": "string"},
                },
                "required": ["numero", "texto"],
            },
        }
    },
    "required": ["paginas"],
}

MAX_TOKENS_SAIDA_LEITURA_PDF = 65536  # TODO(verificar): limite de saída do modelo configurado (documentação do Gemini)

FRACAO_MINIMA_TEXTO = 0.5
MIN_CARACTERES_HTML = 8000
