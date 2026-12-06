"""Busca academica no OpenAlex (`GET /works?search=`), a porta `BuscaAcademica` do dominio.

Documentacao oficial consultada (06/12/2026):
- https://help.openalex.org/api-entities/works/search-works (busca por `search`; sem operador = E; `AND`, `OR` e `NOT`
  em maiusculas; a busca custa US$ 1 por 1.000 chamadas)
- https://help.openalex.org/how-to-use-the-api/get-lists-of-entities/paging (`page` e `per_page`, no maximo 100 por
  pagina; `page * per_page` nao passa de 10.000)
- https://help.openalex.org/how-to-use-the-api/rate-limits-and-authentication (chave opcional, enviada no parametro
  `api_key`; orcamento diario esgotado responde HTTP 429)

Nada aqui abre a rede no import; cada chamada passa por `infra.http.chamar`, que nunca levanta excecao de rede.
"""
import json
import math
from urllib.parse import quote, quote_plus

from dominio import metadados as M
from dominio.modelos import ArtigoAcademico, PaginaAcademica, RegistroChamada
from infra.http import chamar, extras_http
from infra.util import agora

# TODO(verificar): results na documentação do OpenAlex
# TODO(verificar): meta.count na documentação do OpenAlex
# TODO(verificar): id na documentação do OpenAlex
# TODO(verificar): doi na documentação do OpenAlex
# TODO(verificar): display_name na documentação do OpenAlex
# TODO(verificar): publication_year na documentação do OpenAlex
# TODO(verificar): authorships[].author.display_name na documentação do OpenAlex
# TODO(verificar): primary_location.source.display_name na documentação do OpenAlex
# TODO(verificar): cited_by_count na documentação do OpenAlex
# TODO(verificar): abstract_inverted_index na documentação do OpenAlex
# TODO(verificar): select na documentação do OpenAlex
# TODO(verificar): filtro de anos (publication_year) na documentação do OpenAlex

_SELECT = "id,doi,display_name,publication_year,authorships,primary_location,cited_by_count,abstract_inverted_index"
_MAX_POR_PAGINA = 100
_MAX_RESULTADOS = 10000
_MASCARA = b"***"
_MAX_ANO = 9999                       # ano de publicação: cabe na coluna de anos
_MAX_INT64 = 9223372036854775807     # contagens: cabem em inteiros de 64 bits do banco


def _inteiro(v, minimo, maximo) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and minimo <= v <= maximo


def _preco_valido(p) -> bool:
    if p is None:
        return True
    if isinstance(p, bool) or not isinstance(p, (int, float)):
        return False
    return p >= 0 if isinstance(p, int) else math.isfinite(p) and p >= 0


def _texto(v):
    """Texto aparado, ou None quando nao e texto ou fica vazio."""
    if not isinstance(v, str):
        return None
    t = v.strip()
    return t or None


def _autores_publicacao(item, ano):
    autores = []
    lista = item.get("authorships")
    for entrada in lista if isinstance(lista, list) else []:
        autor = entrada.get("author") if isinstance(entrada, dict) else None
        nome = _texto(autor.get("display_name")) if isinstance(autor, dict) else None
        if nome is not None:
            autores.append(nome)
            if len(autores) == 3:
                break
    local = item.get("primary_location")
    fonte = _texto(local.get("source", {}).get("display_name")) if isinstance(local, dict) and isinstance(
        local.get("source"), dict) else None
    texto = ", ".join(autores) if autores else None
    if fonte is not None:
        texto = fonte if texto is None else f"{texto} - {fonte}"
    if ano is not None:
        texto = str(ano) if texto is None else f"{texto}, {ano}"
    return texto


def _artigo(item, posicao):
    titulo = _texto(item.get("display_name"))
    if titulo is None:
        return None
    link = _texto(item.get("doi")) or _texto(item.get("id"))
    ano = item.get("publication_year")
    ano = ano if _inteiro(ano, 0, _MAX_ANO) else None
    citacoes = item.get("cited_by_count")
    return ArtigoAcademico(
        titulo=titulo,
        link=link,
        autores_publicacao=_autores_publicacao(item, ano),
        ano=ano,
        snippet=M.resumo_de_indice_invertido(item.get("abstract_inverted_index")),
        citacoes=citacoes if _inteiro(citacoes, 0, _MAX_INT64) else None,
        posicao=posicao,
    )


class AcademicoOpenAlex:
    nome = "openalex_busca"

    def __init__(self, user_agent, chave=None, base_url="https://api.openalex.org", timeout=30,
                 preco_por_requisicao_usd=None):
        if not _preco_valido(preco_por_requisicao_usd):
            raise ValueError("preco_por_requisicao_usd inválido: use None ou um número maior ou igual a zero")
        self._user_agent = user_agent
        self._chave = chave if isinstance(chave, str) and chave.strip() else None
        self._base = base_url
        self._timeout = timeout
        self._preco = preco_por_requisicao_usd

    def saldo(self):
        return None

    def _mascaras(self):
        """As formas em que a chave pode voltar no corpo: a literal, a codificada em URL e a codificada com `+`."""
        if self._chave is None:
            return []
        formas = {self._chave, quote(self._chave, safe=""), quote_plus(self._chave)}
        return [f.encode("utf-8") for f in sorted(formas, key=len, reverse=True)]

    def _mascarar(self, bruto):
        if bruto is None:
            return None
        for forma in self._mascaras():
            bruto = bruto.replace(forma, _MASCARA)
        return bruto

    def buscar_pagina(self, termo, inicio, filtros):
        """Uma pagina de resultados do OpenAlex. Nunca levanta excecao: problemas vao para `chamada.erro`."""
        params = {"search": termo.query}
        reg = RegistroChamada(provedor=self.nome, operacao="buscar_pagina", parametros=dict(params),
                              requisitado_em=agora())
        if filtros.idioma_resultados:
            reg.erro = "parametro_nao_suportado: idioma_resultados (só a busca do Scholar aceita)"
            return PaginaAcademica([], None, reg)
        por = filtros.por_pagina
        if not _inteiro(por, 1, _MAX_POR_PAGINA):
            reg.erro = "parametro_nao_suportado: paginação fora do limite do OpenAlex"
            return PaginaAcademica([], None, reg)
        if not (_inteiro(inicio, 0, _MAX_INT64) and inicio % por == 0):
            reg.erro = "parametro_nao_suportado: paginação fora do limite do OpenAlex"
            return PaginaAcademica([], None, reg)
        pagina = inicio // por + 1
        if pagina * por > _MAX_RESULTADOS:
            reg.erro = "parametro_nao_suportado: paginação fora do limite do OpenAlex"
            return PaginaAcademica([], None, reg)

        params = {"search": termo.query, "per_page": por, "page": pagina, "select": _SELECT}
        envio = dict(params)
        if self._chave is not None:
            envio["api_key"] = self._chave
        r = chamar("GET", f"{self._base}/works", params=envio, headers={"User-Agent": self._user_agent},
                   timeout=self._timeout)
        reg = RegistroChamada(
            provedor=self.nome, operacao="buscar_pagina", parametros=params, requisitado_em=agora(),
            http_status=r["http_status"], latencia_ms=r["latencia_ms"], tentativas=r["tentativas"], erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            reg.raw = self._mascarar(r["resp"].content)
        if r["http_status"] == 429:
            reg.extras["cota_esgotada"] = True
        if reg.erro is not None:
            return PaginaAcademica([], None, reg)

        try:
            d = json.loads(reg.raw.decode("utf-8", errors="replace")) if reg.raw is not None else None
        except (ValueError, TypeError, RecursionError):
            d = None
        if not isinstance(d, dict) or not isinstance(d.get("results"), list):
            reg.erro = "resposta_inesperada: corpo_invalido"
            return PaginaAcademica([], None, reg)

        artigos = []
        for item in d["results"]:
            if not isinstance(item, dict):
                continue
            artigo = _artigo(item, inicio + len(artigos) + 1)
            if artigo is not None:
                artigos.append(artigo)
        meta = d.get("meta")
        contagem = meta.get("count") if isinstance(meta, dict) else None
        total = contagem if _inteiro(contagem, 0, _MAX_INT64) else None
        # o preco e por busca bem-sucedida: as novas tentativas dentro de `chamar` nao cobram de novo (`reg.tentativas`)
        if self._preco is not None:
            reg.custo_usd = self._preco
            reg.extras["custo_origem"] = "estimado_preco_fixo"
        return PaginaAcademica(artigos, total, reg)
