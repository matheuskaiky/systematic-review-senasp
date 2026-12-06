"""Busca academica no arXiv (`GET /api/query`, feed Atom), a porta `BuscaAcademica` do dominio.

Manual oficial consultado (06/12/2026): https://info.arxiv.org/help/api/user-manual.html (`search_query` com prefixo de
campo, `start` com base 0, `max_results` de no maximo 2000 por chamada e 30000 resultados no total; a resposta e um feed
Atom 1.0, erros inclusive, que aparecem como uma unica entrada de titulo `Error`; sem chave; o manual pede 3 s entre as
chamadas, e a pausa da etapa, mais a espera das novas tentativas, fica em `infra.http.chamar`).

Leitura so com a biblioteca padrao (`xml.etree.ElementTree`); um corpo com `<!DOCTYPE` ou `<!ENTITY` e recusado antes de
ser lido, sem expansao de entidades.
"""
import re
import xml.etree.ElementTree as ET

from adaptadores.academico_openalex import _inteiro, _preco_valido
from dominio.modelos import ArtigoAcademico, PaginaAcademica, RegistroChamada
from infra.http import chamar, extras_http
from infra.util import agora

_ATOM = "{http://www.w3.org/2005/Atom}"
_OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"
_MAX_POR_PAGINA = 2000
_MAX_RESULTADOS = 30000
_MAX_INT64 = 9223372036854775807
_MAX_TEXTO_ERRO = 200
_ANO = re.compile(r"([0-9]{4})-")
_TOTAL = re.compile(r"0|[1-9][0-9]*")
_ERRO_API = "resposta_inesperada: erro_da_api: "


def _texto(el) -> str:
    """Todo o texto do elemento, filhos inclusive (`None` vale vazio)."""
    return "".join(el.itertext()) if el is not None else ""


def _colapsado(s: str) -> str:
    return " ".join(s.split())


class AcademicoArxiv:
    nome = "arxiv_busca"

    def __init__(self, user_agent, base_url="http://export.arxiv.org/api/query", timeout=30,
                 preco_por_requisicao_usd=None):
        if not _preco_valido(preco_por_requisicao_usd):
            raise ValueError("preco_por_requisicao_usd inválido: use None ou um número maior ou igual a zero")
        self._user_agent = user_agent
        self._base = base_url
        self._timeout = timeout
        self._preco = preco_por_requisicao_usd

    def saldo(self):
        return None

    def buscar_pagina(self, termo, inicio, filtros):
        """Uma pagina de resultados do arXiv. Nunca levanta excecao: problemas vao para `chamada.erro`."""
        reg = RegistroChamada(provedor=self.nome, operacao="buscar_pagina", parametros={}, requisitado_em=agora())
        if filtros.idioma_resultados is not None and filtros.idioma_resultados != "":
            reg.erro = "parametro_nao_suportado: idioma_resultados (só a busca do Scholar aceita)"
            return PaginaAcademica([], None, reg)
        if filtros.ano_inicial is not None or filtros.ano_final is not None:
            reg.erro = "parametro_nao_suportado: ano_inicial/ano_final (o filtro de anos não está ligado ao arXiv)"
            return PaginaAcademica([], None, reg)
        por = filtros.por_pagina
        if not _inteiro(por, 1, _MAX_POR_PAGINA):
            reg.erro = "parametro_nao_suportado: paginação fora do limite do arXiv"
            return PaginaAcademica([], None, reg)
        if not (_inteiro(inicio, 0, _MAX_INT64) and inicio % por == 0 and inicio + por <= _MAX_RESULTADOS):
            reg.erro = "parametro_nao_suportado: paginação fora do limite do arXiv"
            return PaginaAcademica([], None, reg)

        params = {"search_query": "all:" + termo.query, "start": inicio, "max_results": por}
        r = chamar("GET", self._base, params=params, headers={"User-Agent": self._user_agent},
                   timeout=self._timeout, espera_base=3)
        reg = RegistroChamada(
            provedor=self.nome, operacao="buscar_pagina", parametros=params, requisitado_em=agora(),
            http_status=r["http_status"], latencia_ms=r["latencia_ms"], tentativas=r["tentativas"], erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            reg.raw_ext = "xml"
            reg.raw = r["resp"].content
        if r["http_status"] in (429, 503):
            reg.extras["cota_esgotada"] = True
        if reg.erro is not None:
            return PaginaAcademica([], None, reg)

        feed = self._ler_feed(reg.raw)
        if feed is None:
            reg.erro = "resposta_inesperada: corpo_invalido"
            return PaginaAcademica([], None, reg)

        entradas = feed.findall(_ATOM + "entry")
        if len(entradas) == 1 and _colapsado(_texto(entradas[0].find(_ATOM + "title"))) == "Error":
            reg.erro = _ERRO_API + _texto(entradas[0].find(_ATOM + "summary")).strip()[:_MAX_TEXTO_ERRO]
            return PaginaAcademica([], None, reg)

        artigos = []
        for entrada in entradas:
            artigo = self._artigo(entrada, inicio + len(artigos) + 1)
            if artigo is not None:
                artigos.append(artigo)
        total = self._total(feed)
        if self._preco is not None:
            reg.custo_usd = self._preco
            reg.extras["custo_origem"] = "estimado_preco_fixo"
        return PaginaAcademica(artigos, total, reg)

    @staticmethod
    def _ler_feed(corpo):
        """A raiz Atom `feed`, ou None quando o corpo nao e um feed Atom bem formado (ou traz declaracao de entidade)."""
        if corpo is None:
            return None
        try:
            texto = corpo.decode("utf-8")
        except UnicodeDecodeError:
            return None
        if "<!DOCTYPE" in texto or "<!ENTITY" in texto:
            return None
        try:
            raiz = ET.fromstring(texto)
        except (ET.ParseError, ValueError, RecursionError):
            return None
        return raiz if raiz.tag == _ATOM + "feed" else None

    @staticmethod
    def _artigo(entrada, posicao):
        titulo = _colapsado(_texto(entrada.find(_ATOM + "title")))
        if not titulo:
            return None
        id_ = _texto(entrada.find(_ATOM + "id")).strip() or None
        publicado = _texto(entrada.find(_ATOM + "published")).strip()
        casa = _ANO.match(publicado)
        ano = int(casa.group(1)) if casa and 1000 <= int(casa.group(1)) <= 9999 else None
        autores = []
        for autor in entrada.findall(_ATOM + "author"):
            nome = _texto(autor.find(_ATOM + "name")).strip()
            if nome:
                autores.append(nome)
                if len(autores) == 3:
                    break
        autores_publicacao = ", ".join(autores) if autores else None
        if ano is not None:
            autores_publicacao = str(ano) if autores_publicacao is None else f"{autores_publicacao}, {ano}"
        resumo = _colapsado(_texto(entrada.find(_ATOM + "summary")))
        return ArtigoAcademico(
            titulo=titulo,
            link=id_,
            autores_publicacao=autores_publicacao,
            ano=ano,
            snippet=resumo or None,
            citacoes=None,
            posicao=posicao,
        )

    @staticmethod
    def _total(feed):
        texto = _texto(feed.find(_OPENSEARCH + "totalResults"))
        if len(texto) > 19 or not _TOTAL.fullmatch(texto):
            return None
        total = int(texto)
        return total if total <= _MAX_INT64 else None
