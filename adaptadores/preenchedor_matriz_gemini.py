"""Adaptador Gemini para preenchimento da matriz de revisão, com suporte a contexto em cache."""
import hashlib
import json

from adaptadores.triador_gemini import TriadorEscopoGemini
from dominio.modelos import RegistroChamada, ResultadoTriagemLote
from infra.http import chamar, cota_diaria_esgotada, extras_http
from infra.util import agora


def _int_nao_negativo(valor):
    return None if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0 else valor


def _extrair_texto(dados):
    partes = dados["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in partes if not p.get("thought"))


class PreenchedorMatrizGemini(TriadorEscopoGemini):
    """Preenche uma coluna da matriz reutilizando `TriadorEscopoGemini` ou um `cachedContent` por artigo."""

    def __init__(self, chave, modelo, temperatura=0.0, max_tokens_saida=8192, preco_entrada_por_m=None,
                 preco_saida_por_m=None, timeout=180, base_url="https://generativelanguage.googleapis.com/v1beta",
                 formato_esquema="responseSchema", preco_cache_por_m=None, ttl_contexto=600,
                 preco_armazenamento_por_m_hora=None):
        super().__init__(chave, modelo, temperatura=temperatura, max_tokens_saida=max_tokens_saida,
                         preco_entrada_por_m=preco_entrada_por_m, preco_saida_por_m=preco_saida_por_m,
                         timeout=timeout, base_url=base_url, formato_esquema=formato_esquema)
        self._pcache = preco_cache_por_m
        self._ttl_contexto = ttl_contexto
        self._parmaz = preco_armazenamento_por_m_hora

    def _marcar_cota(self, reg, r):
        if r["resp"] is None:
            return
        reg.raw = r["resp"].content
        if r["http_status"] == 429:
            diaria, renova = cota_diaria_esgotada(r["resp"].text)
            if diaria:
                reg.extras["cota_diaria_esgotada"] = True
                reg.extras["cota_renova_em_s"] = renova
        elif r["http_status"] == 402:
            reg.extras["cota_diaria_esgotada"] = True
            reg.extras["cota_motivo"] = "saldo"

    def _custo_com_cache(self, t_in, t_out, t_cache):
        if self._pin is None or self._pout is None or t_in is None:
            return None
        p_cache = self._pcache if self._pcache is not None else self._pin
        nao_cache = max(0, t_in - t_cache)
        return (nao_cache * self._pin + t_cache * p_cache + (t_out or 0) * self._pout) / 1_000_000

    def _aplicar_contagens(self, reg, uso, chars_enviados):
        uso = uso if isinstance(uso, dict) else {}
        t_cache = _int_nao_negativo(uso.get("cachedContentTokenCount")) or 0
        t_in = _int_nao_negativo(uso.get("promptTokenCount"))
        estimado = False
        if t_in is None:
            t_in = (chars_enviados // 3) + t_cache
            estimado = True
        else:
            t_cache = min(t_cache, t_in)

        t_cand = _int_nao_negativo(uso.get("candidatesTokenCount"))
        if t_cand is None:
            t_out = self._max
            estimado = True
        else:
            t_out = t_cand + (_int_nao_negativo(uso.get("thoughtsTokenCount")) or 0)

        reg.tokens_entrada = t_in
        reg.tokens_saida = t_out
        if "cachedContentTokenCount" in uso or t_cache > 0 or reg.parametros.get("contexto") is not None:
            reg.extras["tokens_cache"] = t_cache
        if estimado:
            reg.extras["tokens_estimados"] = True
        else:
            reg.extras.pop("tokens_estimados", None)
        reg.custo_usd = self._custo_com_cache(t_in, t_out, t_cache)
        if reg.custo_usd is not None:
            reg.extras["custo_origem"] = "calculado_por_tokens"

    def criar_contexto(self, sistema, texto):
        """Cria um contexto em cache no Gemini para o texto do artigo."""
        corpo = {
            "model": f"models/{self._modelo}",
            "systemInstruction": {"parts": [{"text": sistema}]},
            "contents": [{"role": "user", "parts": [{"text": texto}]}],
            "ttl": f"{self._ttl_contexto}s",
        }
        r = chamar(
            "POST",
            f"{self._base}/cachedContents",
            json_body=corpo,
            timeout=self._timeout,
            headers={"x-goog-api-key": self._chave, "Content-Type": "application/json"},
            nao_repetir=lambda resp: cota_diaria_esgotada(resp.text)[0],
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="criar_contexto",
            parametros={
                "modelo": self._modelo,
                "ttl_segundos": self._ttl_contexto,
                "sistema_sha256": hashlib.sha256(sistema.encode()).hexdigest(),
                "entrada_sha256": hashlib.sha256(texto.encode()).hexdigest(),
            },
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        self._marcar_cota(reg, r)
        if reg.erro is not None:
            return None, reg
        d = None
        nome = None
        try:
            d = json.loads(r["resp"].text) if r["resp"] is not None else None
        except (ValueError, TypeError):
            reg.erro = "resposta_json_invalida"
        if reg.erro is None:
            if not isinstance(d, dict) or not isinstance(d.get("name"), str) or not d["name"].strip():
                reg.erro = "sem_nome_de_contexto"
            else:
                nome = d["name"]

        uso = d.get("usageMetadata") if isinstance(d, dict) and isinstance(d.get("usageMetadata"), dict) else {}
        total = _int_nao_negativo(uso.get("totalTokenCount"))
        if total is None:
            tokens = (len(sistema) + len(texto)) // 3
            reg.extras["tokens_estimados"] = True
        else:
            tokens = total
        reg.tokens_entrada = tokens
        reg.extras["tokens_contexto"] = tokens
        reg.extras["ttl_segundos"] = self._ttl_contexto
        # TODO(verificar): confirmar se a criação do cache explícito no Gemini é cobrada como tokens de entrada
        if self._pin is not None:
            custo = tokens * self._pin / 1_000_000
            if self._parmaz is not None:
                armaz = tokens * self._parmaz * self._ttl_contexto / 3600 / 1_000_000
                reg.extras["custo_armazenamento_estimado_usd"] = armaz
                custo += armaz
            reg.custo_usd = custo
            reg.extras["custo_origem"] = "calculado_por_tokens"
        return (None, reg) if reg.erro is not None else (nome, reg)

    def apagar_contexto(self, nome):
        """Apaga o contexto no provedor; ignora qualquer falha."""
        if not nome:
            return
        try:
            chamar(
                "DELETE",
                f"{self._base}/{nome}",
                timeout=self._timeout,
                headers={"x-goog-api-key": self._chave},
            )
        except Exception:
            pass

    def _preencher_com_contexto(self, instr, coluna, paginas, contexto):
        corpo = {
            "cachedContent": contexto,
            "contents": [{"role": "user", "parts": [{"text": instr.usuario}]}],
            "generationConfig": {
                "temperature": self._temp,
                "maxOutputTokens": self._max,
                **self._config_esquema(instr.esquema),
            },
        }
        r = chamar(
            "POST",
            f"{self._base}/models/{self._modelo}:generateContent",
            json_body=corpo,
            timeout=self._timeout,
            headers={"x-goog-api-key": self._chave, "Content-Type": "application/json"},
            nao_repetir=lambda resp: cota_diaria_esgotada(resp.text)[0],
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="preencher_matriz",
            parametros={
                "modelo": self._modelo,
                "temperatura": self._temp,
                "max_tokens_saida": self._max,
                "formato_esquema": self._formato,
                "prompt_versao": instr.versao,
                "entrada_sha256": hashlib.sha256(instr.usuario.encode()).hexdigest(),
                "sistema_sha256": hashlib.sha256(instr.sistema.encode()).hexdigest(),
                "coluna": coluna["coluna_id"],
                "paginas": [n for n, _ in paginas],
                "contexto": contexto,
            },
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        self._marcar_cota(reg, r)
        texto = ""
        if reg.erro is None:
            uso = None
            try:
                raw_texto = r["resp"].text
                meta = self.metadados(raw_texto)
                reg.extras.update({
                    k: v for k, v in meta.items()
                    if v is not None and v is not False and k not in ("tokens_entrada", "tokens_saida")
                })
                reg.id_externo = meta.get("response_id")
                bruto = json.loads(raw_texto)
                uso = bruto.get("usageMetadata") if isinstance(bruto, dict) else None
                if meta.get("sem_candidatos") or meta.get("sem_conteudo"):
                    if meta.get("sem_candidatos"):
                        reg.extras["custo_cobranca_incerta"] = True
                        reg.erro = f"sem_candidatos: {meta.get('bloqueio') or 'sem_motivo'}"
                    else:
                        reg.erro = f"sem_conteudo: {meta.get('finish_reason') or 'sem_motivo'}"
                else:
                    texto = _extrair_texto(bruto)
                    if meta.get("finish_reason") == "MAX_TOKENS":
                        reg.erro = "resposta_truncada: MAX_TOKENS"
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                reg.erro = f"resposta_inesperada: {e!r}"
            finally:
                self._aplicar_contagens(reg, uso, len(instr.usuario))
        return ResultadoTriagemLote(texto, reg)

    def preencher(self, instr, coluna, paginas, contexto=None):
        """Preenche uma coluna usando `cachedContent` quando `contexto` é informado, ou `self.triar` caso contrário."""
        if contexto is not None:
            return self._preencher_com_contexto(instr, coluna, paginas, contexto)
        res = self.triar([], instr)
        reg = res.chamada
        texto = res.texto_resposta
        reg.operacao = "preencher_matriz"
        params = {k: v for k, v in reg.parametros.items() if k not in ("n_itens", "itens")}
        params["coluna"] = coluna["coluna_id"]
        params["paginas"] = [n for n, _ in paginas]
        reg.parametros = params
        if reg.raw is not None and (reg.http_status == 200 or reg.erro is None):
            uso = None
            try:
                raw_texto = reg.raw.decode("utf-8") if isinstance(reg.raw, bytes) else reg.raw
                bruto = json.loads(raw_texto)
                uso = bruto.get("usageMetadata") if isinstance(bruto, dict) else None
                if reg.erro and reg.erro.startswith("resposta_inesperada"):
                    meta = self.metadados(raw_texto)
                    if not meta.get("sem_candidatos") and not meta.get("sem_conteudo"):
                        texto = _extrair_texto(bruto)
                        reg.erro = "resposta_truncada: MAX_TOKENS" if meta.get("finish_reason") == "MAX_TOKENS" else None
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                pass
            self._aplicar_contagens(reg, uso, len(instr.sistema) + len(instr.usuario))
        return ResultadoTriagemLote(texto, reg)
