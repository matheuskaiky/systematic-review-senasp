"""Adaptador Anthropic Messages API para leitura de PDF por API (documento inteiro em base64)."""
import base64
import hashlib

from adaptadores import leitor_pdf_gemini
from adaptadores.classificador_anthropic import ClassificadorAnthropic
from dominio.modelos import Instrucoes

# TODO(verificar): bloco document base64 sem texto do usuário e limite de tamanho do PDF na API Messages (confirmar no piloto pago)


class LeitorPdfAnthropic(ClassificadorAnthropic):
    """Lê páginas de um PDF enviando-o em base64 à API Messages da Anthropic."""

    def __init__(self, chave, modelo, versao, instrucao, esquema, max_tokens_saida=4096, esforco="low",
                 precos_por_m=None, precos_por_m_prompt_longo=None, limite_prompt_longo=100000,
                 timeout=180, base_url="https://api.anthropic.com/v1", versao_api="2026-10-21"):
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
        self._versao = versao
        self._instrucao = instrucao
        self._esquema = esquema
        self.nome = f"anthropic:{modelo}:pdf"

    def ler(self, conteudo):
        """Envia o PDF em base64 e devolve `(lista[(numero, texto)] | None, RegistroChamada)`."""
        instr = Instrucoes(versao=self._versao, sistema=self._instrucao, usuario="", esquema=self._esquema)
        parametros = {
            "pdf_sha256": hashlib.sha256(conteudo).hexdigest(),
            "pdf_bytes": len(conteudo),
        }
        conteudo_usuario = [{
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(conteudo).decode("ascii"),
            },
        }]
        texto, reg = self._executar(instr, "ler_pdf", parametros, conteudo_usuario=conteudo_usuario)
        if reg.erro is not None:
            return None, reg
        paginas = leitor_pdf_gemini._interpretar_paginas(texto)
        if paginas is None:
            reg.erro = "resposta_json_invalida"
            return None, reg
        return paginas, reg
