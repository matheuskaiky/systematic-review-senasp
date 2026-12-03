"""Adaptador da API de embeddings do Gemini (batchEmbedContents) para gerar vetores de textos."""
import hashlib
import json
import math

from dominio import embeddings as DE
from dominio.modelos import RegistroChamada
from infra.http import chamar, cota_diaria_esgotada, extras_http
from infra.util import agora

# TODO(verificar): posição de outputDimensionality em cada item de batchEmbedContents (raiz vs embedContentConfig), formato embeddings[].values da resposta e limite de 100 textos por chamada na documentação oficial


class EmbeddingsGemini:
    """Gera vetores de embeddings em lote pela API `batchEmbedContents` do Gemini."""

    nome = "gemini_embeddings"

    def __init__(
        self,
        chave,
        modelo="gemini-embedding-2",
        dimensao=768,
        preco_entrada_por_m=None,
        timeout=60,
        base_url="https://generativelanguage.googleapis.com/v1beta",
    ):
        self._chave = chave
        self.modelo = modelo
        self.dimensao = DE.conferir_dimensao(dimensao)
        self._preco = preco_entrada_por_m
        self._timeout = timeout
        self._base = base_url

    @staticmethod
    def _validar_e_formatar(entradas, tarefa):
        if tarefa not in ("documento", "consulta"):
            raise ValueError(f"tarefa inválida: {tarefa!r} (use 'documento' ou 'consulta')")
        if not isinstance(entradas, list):
            raise ValueError("entradas deve ser uma lista de pares (título, texto)")
        n = len(entradas)
        if n > 100:
            raise ValueError(f"no máximo 100 textos por chamada (recebidos {n})")
        if n == 0:
            return []

        textos = []
        for i, item in enumerate(entradas):
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise ValueError(f"entrada inválida na posição {i} (esperado par (título, texto))")
            titulo, texto = item
            if not isinstance(texto, str) or not texto.strip():
                raise ValueError(f"texto vazio ou inválido na posição {i}")
            if tarefa == "consulta":
                if titulo is not None:
                    raise ValueError(f"consulta não leva título (posição {i})")
                textos.append(f"task: search result | query: {texto}")
            else:
                if titulo is not None and (not isinstance(titulo, str) or not titulo.strip()):
                    raise ValueError(f"título inválido na posição {i}")
                rotulo = "none" if titulo is None else titulo
                textos.append(f"title: {rotulo} | text: {texto}")
        return textos

    def _aplicar_uso_e_custo(self, reg, obj, textos_enviados):
        uso = obj.get("usageMetadata") if isinstance(obj, dict) else None
        t_in = uso.get("promptTokenCount") if isinstance(uso, dict) else None
        if isinstance(t_in, bool) or not isinstance(t_in, int) or t_in < 0:
            t_in = max(1, sum(len(t) for t in textos_enviados) // 4)
            reg.extras["tokens_estimados"] = True
        reg.tokens_entrada = t_in
        reg.tokens_saida = 0
        if self._preco is not None:
            reg.custo_usd = t_in * self._preco / 1_000_000
            reg.extras["custo_origem"] = "calculado_por_tokens"

    def _interpretar_vetores(self, obj, n):
        if not isinstance(obj, dict):
            return None, "resposta_inesperada: corpo não é objeto"
        embs = obj.get("embeddings")
        if not isinstance(embs, list):
            return None, "resposta_inesperada: sem embeddings"
        if len(embs) != n:
            return None, f"resposta_inesperada: {len(embs)} vetores para {n} textos"

        vetores = []
        for i, item in enumerate(embs):
            if not isinstance(item, dict) or not isinstance(item.get("values"), list):
                return None, f"resposta_inesperada: vetor {i} sem valores"
            vals = item["values"]
            if len(vals) != self.dimensao:
                return None, f"resposta_inesperada: vetor {i} com {len(vals)} dimensões (esperadas {self.dimensao})"
            vetor = []
            for v in vals:
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    return None, f"resposta_inesperada: vetor {i} com valor não numérico"
                try:
                    f = float(v)
                except OverflowError:
                    return None, f"resposta_inesperada: vetor {i} com valor não finito"
                if not math.isfinite(f):
                    return None, f"resposta_inesperada: vetor {i} com valor não finito"
                vetor.append(f)
            vetores.append(vetor)
        return vetores, None

    def gerar(self, entradas, tarefa):
        """Gera vetores para `entradas` (lista de `(título, texto)`) e devolve `(vetores | None, RegistroChamada | None)`."""
        textos = self._validar_e_formatar(entradas, tarefa)
        if not textos:
            return [], None

        corpo = {
            "requests": [
                {
                    "model": f"models/{self.modelo}",
                    "content": {"parts": [{"text": t}]},
                    "outputDimensionality": self.dimensao,
                }
                for t in textos
            ]
        }
        r = chamar(
            "POST",
            f"{self._base}/models/{self.modelo}:batchEmbedContents",
            json_body=corpo,
            timeout=self._timeout,
            headers={"x-goog-api-key": self._chave, "Content-Type": "application/json"},
            nao_repetir=lambda resp: cota_diaria_esgotada(resp.text)[0],
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="embeddings",
            parametros={
                "modelo": self.modelo,
                "dimensao": self.dimensao,
                "tarefa": tarefa,
                "quantidade": len(textos),
                "textos_sha256": [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in textos],
            },
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
            raw_ext="json",
        )
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            reg.raw = r["resp"].content
            if r["http_status"] == 429:
                diaria, renova = cota_diaria_esgotada(r["resp"].text)
                if diaria:
                    reg.extras["cota_diaria_esgotada"] = True
                    reg.extras["cota_renova_em_s"] = renova
        if reg.erro is not None:
            return None, reg

        try:
            obj = json.loads(reg.raw.decode("utf-8", errors="replace")) if reg.raw is not None else None
        except (ValueError, TypeError):
            self._aplicar_uso_e_custo(reg, None, textos)
            reg.erro = "resposta_json_invalida"
            return None, reg

        self._aplicar_uso_e_custo(reg, obj, textos)
        vetores, erro = self._interpretar_vetores(obj, len(textos))
        if erro is not None:
            reg.erro = erro
            return None, reg
        return vetores, reg
