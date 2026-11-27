"""Adaptador Anthropic Messages API para triagem de escopo em lote (Claude Haiku 5.5)."""
from adaptadores.classificador_anthropic import ClassificadorAnthropic
from dominio.modelos import ResultadoTriagemLote
from dominio.triagem_escopo import chave_item


class TriadorEscopoAnthropic(ClassificadorAnthropic):
    """Triagem de escopo em lote pela API Messages da Anthropic. Reaproveita `_executar` do classificador e
    devolve o texto bruto ao domínio (`validar_resposta`)."""

    def __init__(self, chave, modelo, max_tokens_saida=8192, esforco="low", precos_por_m=None,
                 precos_por_m_prompt_longo=None, limite_prompt_longo=100000, timeout=120,
                 base_url="https://api.anthropic.com/v1", versao_api="2026-10-21"):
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

    def triar(self, itens, instr):
        """Envia o lote de itens à API Messages e devolve `ResultadoTriagemLote(texto, reg)`."""
        texto, reg = self._executar(
            instr,
            "triar_escopo",
            {"n_itens": len(itens), "itens": [chave_item(i) for i in itens]},
        )
        return ResultadoTriagemLote(texto, reg)
