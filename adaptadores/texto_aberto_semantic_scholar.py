"""Adaptador da API REST do Semantic Scholar para busca de PDF aberto pelo DOI."""
from urllib.parse import quote

from adaptadores import texto_aberto_comum as C
from dominio.modelos import RegistroChamada
from infra.http import chamar, extras_http
from infra.util import agora

# TODO(verificar): caminho /graph/v1/paper/DOI:{doi}, campo openAccessPdf e cabeçalho x-api-key na documentação do Semantic Scholar


class TextoAbertoSemanticScholar:
    """Consulta `/graph/v1/paper/DOI:{doi}` no Semantic Scholar e devolve o PDF aberto."""

    nome = "semantic_scholar"

    def __init__(self, user_agent, chave=None, base_url="https://api.semanticscholar.org", timeout=30):
        self._user_agent = user_agent
        self._chave = C.texto_aparado(chave)
        self._base = base_url
        self._timeout = timeout

    def buscar_por_doi(self, doi):
        """Consulta `/graph/v1/paper/DOI:{doi}` no Semantic Scholar e devolve `(local, RegistroChamada | None)`."""
        doi_norm = C.doi_seguro(doi)
        if doi_norm is None:
            return None, None

        headers = {"User-Agent": self._user_agent}
        if self._chave:
            headers["x-api-key"] = self._chave

        r = chamar(
            "GET",
            f"{self._base}/graph/v1/paper/DOI:{quote(doi_norm, safe='/')}",
            params={"fields": "openAccessPdf"},
            headers=headers,
            timeout=self._timeout,
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_texto_aberto",
            parametros={"doi": doi_norm},
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        C.mascarar_registro(reg, self._chave, r["resp"])
        if r["http_status"] == 404:
            reg.extras["nao_encontrado"] = True
        if r["http_status"] == 429:
            reg.extras["cota_esgotada"] = True
        if reg.erro is not None:
            return None, reg

        d = C.ler_corpo_objeto(reg)
        if d is None:
            return None, reg

        loc = d.get("openAccessPdf")
        pdf_url = C.url_http(loc.get("url")) if isinstance(loc, dict) else None
        if not isinstance(loc, dict) or pdf_url is None:
            reg.extras["sem_local_aberto"] = True
            return None, reg

        return {
            "pdf_url": pdf_url,
            "licenca": C.texto_aparado(loc.get("license")),
            "versao": None,
            "pagina": None,
        }, reg
