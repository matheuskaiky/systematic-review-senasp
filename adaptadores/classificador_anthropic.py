"""Adaptador Anthropic Messages API para classificação de artigos (Claude Haiku 5.5)."""
import copy
import hashlib
import json

from dominio.modelos import RegistroChamada, ResultadoClassificacao
from dominio.precos import preco_valido
from dominio.servicos import interpretar_json_classificacao
from infra.http import chamar, extras_http
from infra.util import agora, int_nao_negativo

ESFORCOS = ("low", "medium", "high", "xhigh", "max")
_CHAVES_PRECO = ("entrada", "saida", "cache_leitura", "cache_escrita")


def _aplicar_estrito(no):
    if not isinstance(no, dict):
        return
    if no.get("type") == "object":
        no["additionalProperties"] = False
    props = no.get("properties")
    if isinstance(props, dict):
        for v in props.values():
            _aplicar_estrito(v)
    if "items" in no:
        _aplicar_estrito(no["items"])


def esquema_estrito(esquema):
    """Devolve uma cópia profunda do esquema com `additionalProperties: False` em todo objeto."""
    copia = copy.deepcopy(esquema)
    _aplicar_estrito(copia)
    return copia


def _tabela_precos_valida(tabela):
    return isinstance(tabela, dict) and all(k in tabela and preco_valido(tabela[k]) for k in _CHAVES_PRECO)


class ClassificadorAnthropic:
    """Classifica um artigo pela API Messages da Anthropic com saída estruturada JSON."""

    def __init__(self, chave, modelo, max_tokens_saida=4096, esforco="low", precos_por_m=None,
                 precos_por_m_prompt_longo=None, limite_prompt_longo=100000, timeout=120,
                 base_url="https://api.anthropic.com/v1", versao_api="2026-10-21"):
        if esforco not in ESFORCOS:
            raise ValueError(f"esforco deve ser um de {ESFORCOS}, nao {esforco!r}")
        self._chave = chave
        self._modelo = modelo
        self._max = max_tokens_saida
        self._esforco = esforco
        self._precos = precos_por_m
        self._precos_longo = precos_por_m_prompt_longo
        self._limite_prompt_longo = limite_prompt_longo
        self._timeout = timeout
        self._base = base_url
        self._versao_api = versao_api
        self.nome = f"anthropic:{modelo}"

    def _aplicar_uso_e_custo(self, reg, uso):
        if not isinstance(uso, dict):
            return
        e = int_nao_negativo(uso.get("input_tokens"))
        s = int_nao_negativo(uso.get("output_tokens"))
        cl = int_nao_negativo(uso.get("cache_read_input_tokens")) or 0
        ce = int_nao_negativo(uso.get("cache_creation_input_tokens")) or 0
        reg.extras["tokens_cache_leitura"] = cl
        reg.extras["tokens_cache_escrita"] = ce
        reg.tokens_entrada = (e + cl + ce) if e is not None else None
        reg.tokens_saida = s
        if reg.tokens_entrada is not None:
            faixa = "longa" if reg.tokens_entrada > self._limite_prompt_longo else "curta"
            reg.extras["faixa_preco"] = faixa
            tabela = self._precos_longo if faixa == "longa" else self._precos
            if s is not None and _tabela_precos_valida(tabela):
                reg.custo_usd = (
                    e * tabela["entrada"]
                    + s * tabela["saida"]
                    + cl * tabela["cache_leitura"]
                    + ce * tabela["cache_escrita"]
                ) / 1_000_000
                reg.extras["custo_origem"] = "calculado_por_tokens"

    @staticmethod
    def _extrair_conteudo(conteudo):
        if not isinstance(conteudo, list):
            return None, "resposta_inesperada: conteudo_nao_e_lista"
        partes = []
        for bloco in conteudo:
            if not isinstance(bloco, dict):
                return None, "resposta_inesperada: bloco_nao_e_objeto"
            if bloco.get("type") == "text":
                txt = bloco.get("text")
                if not isinstance(txt, str):
                    return None, "resposta_inesperada: texto_nao_e_string"
                partes.append(txt)
        texto = "".join(partes)
        if not texto.strip():
            return None, "sem_conteudo: end_turn"
        return texto, None

    def _executar(self, instr, operacao, parametros, conteudo_usuario=None, usar_formato=True,
                 extrair_conteudo=None, parametros_extras=None):
        """Envia a requisição à API Messages, aplica o mascaramento e lê a resposta."""
        saida_cfg = {"effort": self._esforco}
        if usar_formato:
            saida_cfg["format"] = {"type": "json_schema", "schema": esquema_estrito(instr.esquema)}
        corpo = {
            "model": self._modelo,
            "max_tokens": self._max,
            "system": instr.sistema,
            "messages": [{"role": "user", "content": instr.usuario if conteudo_usuario is None else conteudo_usuario}],
            "output_config": saida_cfg,
        }
        r = chamar(
            "POST",
            f"{self._base}/messages",
            json_body=corpo,
            timeout=self._timeout,
            headers={
                "x-api-key": self._chave,
                "anthropic-version": self._versao_api,
                "content-type": "application/json",
            },
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao=operacao,
            parametros={
                "modelo": self._modelo,
                "max_tokens_saida": self._max,
                "esforco": self._esforco,
                "versao_api": self._versao_api,
                "prompt_versao": instr.versao,
                **parametros,
                **(parametros_extras or {}),
                "entrada_sha256": hashlib.sha256(instr.usuario.encode()).hexdigest(),
                "sistema_sha256": hashlib.sha256(instr.sistema.encode()).hexdigest(),
            },
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        texto = ""
        if r["resp"] is not None:
            bruto = r["resp"].content
            if self._chave:
                bruto = bruto.replace(self._chave.encode(), b"***")
            reg.raw = bruto
        if reg.erro is None:
            try:
                d = json.loads(reg.raw.decode("utf-8", errors="replace"))
                if not isinstance(d, dict):
                    reg.erro = "resposta_inesperada: corpo_nao_e_objeto"
                    return texto, reg
                reg.id_externo = d.get("id")
                if isinstance(d.get("model"), str) and d["model"]:
                    reg.extras["modelo_versao"] = d["model"]
                self._aplicar_uso_e_custo(reg, d.get("usage"))
                sr = d.get("stop_reason")
                if isinstance(sr, str) and sr:
                    reg.extras["stop_reason"] = sr
                motivo = sr if isinstance(sr, str) and sr else "sem_motivo"
                if sr == "max_tokens":
                    reg.erro = "resposta_truncada: max_tokens"
                elif sr == "refusal":
                    det = d.get("stop_details")
                    cat = det.get("category") if isinstance(det, dict) else None
                    cat = cat if isinstance(cat, str) and cat else "sem_categoria"
                    reg.extras["categoria_recusa"] = cat
                    reg.erro = f"recusa: {cat}"
                elif sr != "end_turn":
                    reg.erro = f"fim_inesperado: {motivo}"
                else:
                    extrator = self._extrair_conteudo if extrair_conteudo is None else extrair_conteudo
                    texto_extraido, erro_conteudo = extrator(d.get("content"))
                    if erro_conteudo is not None:
                        reg.erro = erro_conteudo
                    else:
                        texto = texto_extraido
            except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                reg.erro = f"resposta_inesperada: {e!r}"
        return texto, reg

    def classificar(self, entrada, instr):
        """Envia o artigo à API Messages e devolve `ResultadoClassificacao`."""
        texto, reg = self._executar(
            instr,
            "classificar",
            {"uf": entrada.uf, "url": entrada.url, "n_chars": len(entrada.texto)},
        )
        relevante, achados, valido = interpretar_json_classificacao(texto) if reg.erro is None else (False, [], False)
        return ResultadoClassificacao(relevante, achados, valido, texto, reg)
