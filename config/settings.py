import json
import hashlib
from dataclasses import asdict, is_dataclass
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DATA_DIR = RAIZ / "data"
LOG_DIR = RAIZ / "logs"
OUT_DIR = RAIZ / "outputs"

# >>> TO SWAP A PIECE, CHANGE THE NAME HERE (and register the adapter, see section 12)
PROVEDORES = {
    "busca_web": "perplexity_search",       # alternative: "serpapi_google"
    "academico": "serpapi_scholar",
    "fetcher": "requests",
    "extrator": "padrao",
    "classificador": "gemini",              # alternatives: "openai_compat", "anthropic"
    "armazenamento": "sqlite",
    "bruto": "local",
    "exportador": "excel",
    "texto_aberto": "core",                 # texto completo aberto por titulo (rota CORE, RB45)
    "executor": "processo_local",           # disparo de coleta pelo painel (processo_local ou cloud_run)
    "embeddings": "gemini_embeddings",
}

# Perplexity Search API: US$ 5,00 por 1.000 requisicoes, cobradas por requisicao bem-sucedida e sem custo por token
# (docs.perplexity.ai/docs/getting-started/pricing, consultado em 14/10/2026). O modo `search_type: "fast"`
# custa US$ 1,00 por 1.000; para usa-lo, corpo_extra={"search_type": "fast"} e preco 0.001 (decisao do pesquisador).
PRECO_BUSCA_WEB_USD = 0.005     # per request

# Options per adapter (never put API keys here)
OPCOES = {
    "perplexity_search": {
        # TODO(verificar): demais campos extras aceitos pela API Perplexity Search (pais, idioma, datas); `search_type` existe
        "corpo_extra": {},   # extra fields accepted by the API (country, language, dates...). Check the documentation.
        "preco_por_requisicao_usd": PRECO_BUSCA_WEB_USD,   # gravado em chamadas.custo_usd a cada requisicao aceita
    },
    "serpapi_google": {"pais": "br"},
    # Decisão 69 (D176, 02/12/2026): plano gratuito da SerpApi, 250 buscas por mês;
    # preço por busca US$ 0 e o limite prático é a cota mensal.
    "serpapi_scholar": {"preco_por_requisicao_usd": 0.0},
    # D217: preço vazio até o pesquisador preenchê-lo; a busca do OpenAlex custa US$ 1 por 1.000 chamadas
    # (https://help.openalex.org/api-entities/works/search-works).
    "openalex_busca": {
        "user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})",
        "base_url": "https://api.openalex.org",
        "timeout": 30,
        "preco_por_requisicao_usd": None,
    },
    # D217: arXiv, sem chave; preço vazio até o pesquisador preenchê-lo; o manual pede 3 s entre as chamadas
    # (https://info.arxiv.org/help/api/user-manual.html).
    "arxiv_busca": {
        "user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})",
        "base_url": "http://export.arxiv.org/api/query",
        "timeout": 30,
        "preco_por_requisicao_usd": None,
    },
    "requests": {
        # Decisão 67 revista (D178, 02/12/2026): como o volume é baixo, o crawler se apresenta como um navegador
        # comum (sem nome de robô nem contato); proibições explícitas no robots.txt continuam sendo obedecidas.
        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "timeout": 30,
        "max_bytes": 8_000_000,
        "respeitar_robots": True,
        "tempo_maximo": 120,                  # prazo total por download, em segundos (timeout vale por leitura)
        "max_redirecionamentos": 5,
        # Decisão 67 revista (D178, 02/12/2026): quando o robots.txt não pode ser lido (5xx, TLS, rede), permite o download.
        "robots_se_inacessivel": "permitir",
    },
    "padrao": {"min_chars": 200},
    "gemini": {
        # Identificador e precos conferidos na documentacao oficial em 14/10/2026 (ai.google.dev): modelo
        # gemini-3.5-flash-lite; US$ 0,30 por 1M tokens de entrada e US$ 2,50 de saida (raciocinio conta como saida).
        # O raciocinio vem ligado em nivel minimo por padrao, e max_output_tokens inclui os tokens de raciocinio.
        "modelo": "gemini-3.5-flash-lite",
        "temperatura": 0.0,
        "max_tokens_saida": 4096,
        "preco_entrada_por_m": 0.3,   # US$ per 1M tokens
        "preco_saida_por_m": 2.5,
        # Formato do esquema: o guia oficial de saida estruturada (consultado em 14/10/2026) documenta
        # generationConfig.responseFormat.text.{mimeType, schema} com JSON Schema; decisao do pesquisador: seguir a
        # documentacao. Na referencia REST o mimeType e um enum (APPLICATION_JSON): a 1a chamada real, com o texto
        # "application/json" do exemplo do guia, recebeu HTTP 400. Alternativas: "responseSchema" (formato da
        # especificacao) e "responseJsonSchema".
        # TODO(verificar): aceitacao de APPLICATION_JSON pelo modelo, confirmada so por uma chamada real bem-sucedida.
        # A documentacao rotula o generateContent como "Legacy" (a API nova e a Interactions API).
        "formato_esquema": "responseFormat",
    },
    "openai_compat": {
        "url": "https://api.openai.com/v1/chat/completions",
        "modelo": "PREENCHA",
        "temperatura": 0.0,
        "max_tokens": 4096,
        # C14: alguns modelos rejeitam `max_tokens` (esperam "max_completion_tokens") ou qualquer temperatura
        # (use temperatura None para omitir o campo). TODO(verificar): o que cada provedor aceita.
        "campo_max_tokens": "max_tokens",
        "usar_response_format": False,
        "preco_entrada_por_m": None,
        "preco_saida_por_m": None,
    },
    # Claude Haiku 5.5 pela API Messages da Anthropic (versao 2026-10-21). Precos conferidos em 26/11/2026 em platform.claude.com/docs/en/about-claude/pricing: ate 100.000 tokens de prompt (entrada + leitura + escrita de cache), US$ 0,10 de entrada, 0,50 de saida, 0,01 de leitura e 0,125 de escrita de cache (5 min) por 1M; acima disso, 0,50 / 2,50 / 0,05 / 0,625. O raciocinio conta como saida. A API rejeita temperature: nenhum campo de amostragem e enviado.
    "anthropic": {
        "modelo": "claude-haiku-5-5",
        "max_tokens_saida": 4096,
        "esforco": "low",
        "precos_por_m": {"entrada": 0.10, "saida": 0.50, "cache_leitura": 0.01, "cache_escrita": 0.125},
        "precos_por_m_prompt_longo": {"entrada": 0.50, "saida": 2.50, "cache_leitura": 0.05, "cache_escrita": 0.625},
        "limite_prompt_longo": 100_000,
    },
    "sqlite": {"caminho": DATA_DIR / "busca.db"},
    "local": {"raiz": DATA_DIR / "raw"},
    # Cloud Storage para execuções na nuvem (o bucket é preenchido na implantação, OS-RI40-04; PROVEDORES["bruto"] continua "local").
    "gcs": {"bucket": "", "prefixo": ""},
    "excel": {"pasta": OUT_DIR},
    "core": {"base_url": "https://api.core.ac.uk/v3", "limite": 5, "timeout": 30},
    "crossref": {"user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})"},
    "openalex": {"user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})"},
    # Embeddings (D183): gemini-embedding-2, 768 dimensões; US$ 0,20 por 1M tokens de entrada (preço da documentação oficial, consultada em 02/12/2026)
    # TODO(verificar): preço do gemini-embedding-2 na página de preços (a leitura de 02/12/2026 veio de um resumo do trecho)
    "gemini_embeddings": {"modelo": "gemini-embedding-2", "dimensao": 768, "preco_entrada_por_m": 0.2},
    "unpaywall": {"user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})"},
    "semantic_scholar": {"user_agent": "AcademicResearch-AIPublicSecurity/1.0 (contact: {email})"},
    # Execucao da coleta pelo painel: processo em segundo plano no computador (`processo_local` nao colide
    # com `local` do bruto) ou Job no Cloud Run (preenchido na implantacao).
    "cloud_run": {"projeto": "", "regiao": "", "job": ""},
    "processo_local": {},
}

# adapter name -> environment variable holding the key
SEGREDOS = {
    "perplexity_search": "PERPLEXITY_API_KEY",
    "serpapi_google": "SERPAPI_KEY",
    "serpapi_scholar": "SERPAPI_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai_compat": "LLM_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "core": "CORE_API_KEY",
    "openalex": "OPENALEX_API_KEY",
    "semantic_scholar": "SEMANTIC_SCHOLAR_API_KEY",
    "gemini_embeddings": "GEMINI_API_KEY",
}

# buscas pagas por sentido por pessoa e por dia (RB48-06c); fica fora do snapshot da configuração
BUSCA_SENTIDO_LIMITE_DIARIO = 200

FONTES_METADADOS = ("crossref", "openalex")
FONTES_TEXTO_ABERTO_DOI = ("openalex", "unpaywall", "semantic_scholar")

# modelos autorizados pelo pesquisador por provedor (26/11/2026: so o Haiku 5.5); provedor ausente aqui nao e conferido
MODELOS_AUTORIZADOS = {"anthropic": ("claude-haiku-5-5",)}

# variavel de ambiente com o e-mail de contato do pesquisador (entra no User-Agent apenas quando ha o marcador {email})
EMAIL_PESQUISADOR_ENV = "RESEARCHER_EMAIL"

PAUSAS = {"busca_academica": 1.0, "busca_web": 0.5, "download": 1.0, "classificacao": 0.5}

# max_falhas_por_item: apos N chamadas com falha para o mesmo item na mesma execucao, o item e abandonado (evita pagar
# de novo, a cada --retomar, uma resposta que falha sempre igual, como a truncada por MAX_TOKENS)
CLASSIFICACAO = {"max_chars_texto": 60_000, "usar_snippet_se_falhar": True, "max_falhas_por_item": 3}

# max_falhas_por_pagina: apos N chamadas de download com falha para a mesma pagina na mesma execucao, a pagina e abandonada
# nas retomadas (--retomar), sem insistir indefinidamente em um site fora do ar ou que recusa sempre.
# Entra em `snapshot_config()`: muda o hash de configuracao das execucoes NOVAS; as execucoes antigas ja terminaram e
# guardam o hash que tinham (nao ha retomada delas com esta versao).
DOWNLOAD = {"max_falhas_por_pagina": 3}


def _plano(obj):
    """Serializa o que o json nao conhece; caminhos saem relativos a RAIZ (C12)."""
    if is_dataclass(obj):
        return asdict(obj)
    if isinstance(obj, Path):
        try:
            return obj.relative_to(RAIZ).as_posix()
        except ValueError:
            return str(obj)
    return str(obj)


# Bancos da pesquisa (D111): o de sempre e o da busca de vies algoritmico. Um banco que nao e o real fica todo em pastas
# proprias (data/<banco>, outputs/<banco>, logs/<banco>), com os mesmos nomes de arquivo; a escolha e a opcao --banco.
BANCOS = ("real", "vies")
# esquema do PostgreSQL de cada banco: um banco só na nuvem, um esquema por banco; as contas ficam sempre no public
ESQUEMAS_POSTGRES = {"real": "public", "vies": "vies"}


def termos_do_banco(banco="real"):
    """Os termos academicos de cada banco: no real, os da Tarefa 2; no de vies, as consultas dos conjuntos A e B."""
    from config import consultas as c
    if banco not in BANCOS:
        raise ValueError(f"banco desconhecido: {banco!r}")
    if banco == "real":
        return c.TERMOS + c.TERMOS_COMPOSTOS
    return [t for ts in c.CONJUNTOS_LITERATURA.values() for t in ts]


def snapshot_config(banco="real", cadastro=None):
    """Full snapshot of this run's configuration, with a hash. No banco real o registro e o de sempre (mesmo hash); nos
    outros, os termos sao os do banco e a chave `banco` diz qual."""
    from config import consultas as c, prompts as p, vocabulario as v
    conteudo = {
        "provedores": PROVEDORES,
        "opcoes": OPCOES,
        "termos": termos_do_banco(banco), "filtros_academicos": c.FILTROS_ACADEMICOS,
        "max_paginas_academico": c.MAX_PAGINAS_ACADEMICO,
        "modelos_web": c.MODELOS_WEB, "perfis_busca_web": c.PERFIS_BUSCA_WEB,
        "conjuntos_literatura": c.CONJUNTOS_LITERATURA, "filtros_literatura_web": c.FILTROS_LITERATURA_WEB,
        "modelos_web_municipais": c.MODELOS_WEB_MUNICIPAIS, "municipios": c.MUNICIPIOS,
        "politica_download": c.POLITICA_DOWNLOAD, "ufs": c.UFS,
        "tecnologias": v.TECNOLOGIAS, "status": v.STATUS,
        "prompt_versao": p.PROMPT_VERSAO, "prompt_sistema": p.SYSTEM_PROMPT,
        "prompt_usuario": p.USER_PROMPT, "classificacao": CLASSIFICACAO,
        "download": DOWNLOAD,
    }
    if banco != "real":
        conteudo["banco"] = banco
    if banco == "vies" and cadastro is not None:
        termos, conjuntos, versao = cadastro
        conteudo["termos"] = termos
        conteudo["conjuntos_literatura"] = conjuntos
        conteudo["versao_cadastro"] = versao
    texto = json.dumps(conteudo, sort_keys=True, ensure_ascii=False, default=_plano)
    return {"json": texto, "hash": hashlib.sha256(texto.encode()).hexdigest()[:12]}
