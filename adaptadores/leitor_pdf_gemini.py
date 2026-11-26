"""Adaptador Gemini para leitura de PDF por API (envio inline quando o PDF local não tem texto)."""
import base64
import hashlib
import json

from adaptadores.preenchedor_matriz_gemini import _int_nao_negativo
from adaptadores.triador_gemini import TriadorEscopoGemini
from dominio.modelos import RegistroChamada
from infra.http import chamar, cota_diaria_esgotada, extras_http
from infra.util import agora


def _interpretar_paginas(texto):
    """Valida e ordena `{"paginas": [{"numero": int>=1, "texto": str}]}`. Devolve `None` se inválido."""
    try:
        obj = json.loads(texto)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    paginas = obj.get("paginas")
    if not isinstance(paginas, list):
        return None
    vistos = set()
    saida = []
    for item in paginas:
        if not isinstance(item, dict):
            return None
        if "numero" not in item or "texto" not in item:
            return None
        num = item["numero"]
        txt = item["texto"]
        if isinstance(num, bool) or not isinstance(num, int) or num < 1 or num in vistos:
            return None
        if not isinstance(txt, str):
            return None
        vistos.add(num)
        saida.append((num, txt))
    saida.sort(key=lambda par: par[0])
    return saida


class LeitorPdfGemini(TriadorEscopoGemini):
    """Lê páginas de um PDF enviando-o inline à API `generateContent` do Gemini."""

    nome_leitor = "gemini_pdf"

    def __init__(self, chave, modelo, versao, instrucao, esquema, temperatura=0.0, max_tokens_saida=8192,
                 preco_entrada_por_m=None, preco_saida_por_m=None, timeout=180,
                 base_url="https://generativelanguage.googleapis.com/v1beta", formato_esquema="responseSchema"):
        super().__init__(chave, modelo, temperatura=temperatura, max_tokens_saida=max_tokens_saida,
                         preco_entrada_por_m=preco_entrada_por_m, preco_saida_por_m=preco_saida_por_m,
                         timeout=timeout, base_url=base_url, formato_esquema=formato_esquema)
        self._versao = versao
        self._instrucao = instrucao
        self._esquema = esquema
        self.nome = self.nome_leitor

    def _aplicar_contagens(self, reg, uso, pdf_bytes_len, paginas):
        t_in = _int_nao_negativo(uso.get("promptTokenCount"))
        t_out = _int_nao_negativo(uso.get("candidatesTokenCount"))
        estimado = False
        if t_in is None:
            if paginas:
                t_in = 258 * len(paginas)  # TODO(verificar): tokens por página de PDF na documentação do Gemini
            else:
                t_in = pdf_bytes_len // 4
            estimado = True
        if t_out is None:
            t_out = self._max
            estimado = True
        reg.tokens_entrada = t_in
        reg.tokens_saida = t_out
        if estimado:
            reg.extras["tokens_estimados"] = True
        else:
            reg.extras.pop("tokens_estimados", None)
        reg.custo_usd = self._custo(t_in, t_out)
        if reg.custo_usd is not None:
            reg.extras["custo_origem"] = "calculado_por_tokens"

    def ler(self, conteudo):
        """Envia o PDF inline e devolve `(lista[(numero, texto)] | None, RegistroChamada)`."""
        pdf_b64 = base64.b64encode(conteudo).decode("ascii")
        # TODO(verificar): formato inline_data do generateContent (documentação do Gemini)
        corpo = {
            "contents": [{
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": "application/pdf", "data": pdf_b64}},
                    {"text": self._instrucao},
                ],
            }],
            "generationConfig": {
                "temperature": self._temp,
                "maxOutputTokens": self._max,
                **self._config_esquema(self._esquema),
            },
        }
        r = chamar("POST", f"{self._base}/models/{self._modelo}:generateContent", json_body=corpo,
                   timeout=self._timeout,
                   headers={"x-goog-api-key": self._chave, "Content-Type": "application/json"},
                   nao_repetir=lambda resp: cota_diaria_esgotada(resp.text)[0])
        reg = RegistroChamada(
            provedor=self.nome, operacao="ler_pdf",
            parametros={
                "modelo": self._modelo, "temperatura": self._temp, "max_tokens_saida": self._max,
                "formato_esquema": self._formato, "prompt_versao": self._versao,
                "pdf_sha256": hashlib.sha256(conteudo).hexdigest(), "pdf_bytes": len(conteudo),
            },
            requisitado_em=agora(), http_status=r["http_status"], latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"], erro=r["erro"], raw_ext="json")
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            reg.raw = r["resp"].content
            if r["http_status"] == 429:
                diaria, renova = cota_diaria_esgotada(r["resp"].text)
                if diaria:
                    reg.extras["cota_diaria_esgotada"] = True
                    reg.extras["cota_renova_em_s"] = renova
            elif r["http_status"] == 402:
                reg.extras["cota_diaria_esgotada"] = True
                reg.extras["cota_motivo"] = "saldo"

        if reg.erro is not None:
            return None, reg

        raw_texto = r["resp"].text if r["resp"] is not None else ""
        try:
            bruto = json.loads(raw_texto)
            uso = bruto.get("usageMetadata") if isinstance(bruto, dict) else {}
            if not isinstance(uso, dict):
                uso = {}
        except (ValueError, TypeError):
            uso = {}

        paginas = None
        try:
            meta = self.metadados(raw_texto)
            reg.extras.update({k: v for k, v in meta.items()
                               if v is not None and v is not False and k not in ("tokens_entrada", "tokens_saida")})
            reg.id_externo = meta.get("response_id")
            if meta.get("sem_candidatos") or meta.get("sem_conteudo"):
                if meta.get("sem_candidatos"):
                    reg.extras["custo_cobranca_incerta"] = True
                    reg.erro = f"sem_candidatos: {meta.get('bloqueio') or 'sem_motivo'}"
                else:
                    reg.erro = f"sem_conteudo: {meta.get('finish_reason') or 'sem_motivo'}"
            else:
                texto, _, _ = self.interpretar(raw_texto)
                if meta.get("finish_reason") == "MAX_TOKENS":
                    reg.erro = "resposta_truncada: MAX_TOKENS"
                else:
                    paginas = _interpretar_paginas(texto)
                    if paginas is None:
                        reg.erro = "resposta_json_invalida"
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            reg.erro = f"resposta_inesperada: {exc!r}"

        self._aplicar_contagens(reg, uso, len(conteudo), paginas)
        if reg.erro is not None:
            return None, reg
        return paginas, reg
