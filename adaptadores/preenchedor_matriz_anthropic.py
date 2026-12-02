"""Adaptador Anthropic Messages API para preenchimento da matriz de revisão (Claude Haiku 5.5)."""
import hashlib
import json

from adaptadores.classificador_anthropic import ClassificadorAnthropic
from dominio.modelos import RegistroChamada, ResultadoTriagemLote
from infra.util import agora


class PreenchedorMatrizAnthropic(ClassificadorAnthropic):
    """Preenche uma coluna da matriz pela API Messages da Anthropic, uma chamada por coluna e sem cache."""

    def __init__(self, chave, modelo, max_tokens_saida=2048, esforco="low", precos_por_m=None,
                 precos_por_m_prompt_longo=None, limite_prompt_longo=100000, timeout=120,
                 base_url="https://api.anthropic.com/v1", versao_api="2026-10-21",
                 preco_cache_por_m=None, ttl_contexto=None, preco_armazenamento_por_m_hora=None,
                 modo="json"):
        if not (isinstance(modo, str) and (modo == "json" or modo == "citacoes")):
            raise ValueError(f"modo deve ser 'json' ou 'citacoes', nao {modo!r}")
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
        self.modo = modo
        if modo == "citacoes":
            self.nome = f"{self.nome}:citacoes"

    @staticmethod
    def _extrair_com_citacoes(conteudo, paginas):
        """Extrai o texto da resposta e a primeira citação utilizável, devolvendo JSON de coluna."""
        if not isinstance(conteudo, list):
            return None, "resposta_inesperada: conteudo_nao_e_lista"
        for bloco in conteudo:
            if not isinstance(bloco, dict):
                return None, "resposta_inesperada: bloco_nao_e_objeto"
            if bloco.get("type") == "text":
                if not isinstance(bloco.get("text"), str):
                    return None, "resposta_inesperada: texto_nao_e_string"
                if "citations" in bloco and not isinstance(bloco["citations"], list):
                    return None, "citacao_invalida: citacoes_nao_e_lista"
        texto, erro = ClassificadorAnthropic._extrair_conteudo(conteudo)
        if erro is not None:
            return None, erro
        escolhida = None
        for bloco in conteudo:
            if bloco.get("type") != "text":
                continue
            for cit in bloco.get("citations") or ():
                if (
                    isinstance(cit, dict)
                    and cit.get("type") == "content_block_location"
                    and type(cit.get("document_index")) is int
                    and cit.get("document_index") == 0
                ):
                    escolhida = cit
                    break
            if escolhida is not None:
                break
        if escolhida is None:
            return None, "sem_citacao"
        idx = escolhida.get("start_block_index")
        if type(idx) is not int or idx < 0 or idx >= len(paginas):
            return None, "citacao_invalida: bloco_inexistente"
        trecho = escolhida.get("cited_text")
        if not isinstance(trecho, str) or not trecho.strip():
            return None, "citacao_invalida: sem_trecho"
        return json.dumps(
            {"valor": texto.strip(), "evidencia": trecho, "pagina": paginas[idx][0]},
            ensure_ascii=False,
        ), None

    def preencher(self, instr, coluna, paginas, contexto=None):
        """Envia a coluna e o texto do artigo à API Messages e devolve `ResultadoTriagemLote(texto, reg)`."""
        if contexto is not None:
            raise ValueError("Este provedor não usa contexto em cache.")
        if self.modo == "json":
            texto, reg = self._executar(
                instr,
                "preencher_matriz",
                {"coluna": coluna["coluna_id"], "paginas": [n for n, _ in paginas]},
            )
            return ResultadoTriagemLote(texto, reg)

        doc_sha = hashlib.sha256(json.dumps([t for _, t in paginas], ensure_ascii=False).encode()).hexdigest()
        params_comuns = {
            "coluna": coluna["coluna_id"],
            "paginas": [n for n, _ in paginas],
            "modo": "citacoes",
            "documento_sha256": doc_sha,
        }
        if not paginas or all(not isinstance(t, str) or not t.strip() for _, t in paginas):
            reg = RegistroChamada(
                provedor=self.nome,
                operacao="preencher_matriz",
                parametros={
                    "modelo": self._modelo,
                    "max_tokens_saida": self._max,
                    "esforco": self._esforco,
                    "versao_api": self._versao_api,
                    "prompt_versao": instr.versao,
                    **params_comuns,
                    "entrada_sha256": hashlib.sha256(instr.usuario.encode()).hexdigest(),
                    "sistema_sha256": hashlib.sha256(instr.sistema.encode()).hexdigest(),
                },
                requisitado_em=agora(),
                http_status=None,
                latencia_ms=0,
                tentativas=0,
                erro="sem_paginas",
            )
            return ResultadoTriagemLote("", reg)

        # TODO(verificar): confirmar no piloto pago o formato exato de documento de conteúdo próprio na API Messages
        # TODO(verificar): confirmar no piloto pago se cache_control é aceito em blocos de documento de conteúdo próprio
        conteudo_usuario = [
            {
                "type": "document",
                "source": {
                    "type": "content",
                    "content": [{"type": "text", "text": texto} for _, texto in paginas],
                },
                "title": "Artigo",
                "citations": {"enabled": True},
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text", "text": instr.usuario},
        ]
        texto, reg = self._executar(
            instr,
            "preencher_matriz",
            {"coluna": coluna["coluna_id"], "paginas": [n for n, _ in paginas]},
            conteudo_usuario=conteudo_usuario,
            usar_formato=False,
            extrair_conteudo=lambda c: self._extrair_com_citacoes(c, paginas),
            parametros_extras={"modo": "citacoes", "documento_sha256": doc_sha},
        )
        return ResultadoTriagemLote(texto, reg)
