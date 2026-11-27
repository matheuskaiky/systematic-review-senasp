"""Adaptador Anthropic Messages API para preenchimento da matriz de revisão (Claude Haiku 5.5)."""
from adaptadores.classificador_anthropic import ClassificadorAnthropic
from dominio.modelos import ResultadoTriagemLote


class PreenchedorMatrizAnthropic(ClassificadorAnthropic):
    """Preenche uma coluna da matriz pela API Messages da Anthropic, uma chamada por coluna e sem cache."""

    def __init__(self, chave, modelo, max_tokens_saida=2048, esforco="low", precos_por_m=None,
                 precos_por_m_prompt_longo=None, limite_prompt_longo=100000, timeout=120,
                 base_url="https://api.anthropic.com/v1", versao_api="2026-10-21",
                 preco_cache_por_m=None, ttl_contexto=None, preco_armazenamento_por_m_hora=None):
        super().__init__(
            chave,
            modelo,
            max_tokens_saida=max_tokens_saida,
            esforco=esforco,
            precos_por_m=precos_por_m,
            precos_por_m_prompt_longo=precos_por_m_prompt_longo,
            limite_prompt_longo=limite_prompt_longo,
            timeout=timeout,
            base_url=base_url,
            versao_api=versao_api,
        )

    def preencher(self, instr, coluna, paginas, contexto=None):
        """Envia a coluna e o texto do artigo à API Messages e devolve `ResultadoTriagemLote(texto, reg)`."""
        if contexto is not None:
            raise ValueError("Este provedor não usa contexto em cache.")
        texto, reg = self._executar(
            instr,
            "preencher_matriz",
            {"coluna": coluna["coluna_id"], "paginas": [n for n, _ in paginas]},
        )
        return ResultadoTriagemLote(texto, reg)
