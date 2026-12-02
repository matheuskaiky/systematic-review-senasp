"""Adaptador da API REST do OpenAlex para busca de localização aberta pelo DOI."""
from urllib.parse import quote

from adaptadores import texto_aberto_comum as C
from dominio.modelos import RegistroChamada
from infra.http import chamar, extras_http
from infra.util import agora


class TextoAbertoOpenAlex:
    """Consulta `/works/doi:{doi}` no OpenAlex e devolve o melhor local aberto."""

    nome = "openalex"

    def __init__(self, user_agent, chave=None, base_url="https://api.openalex.org", timeout=30):
        self._user_agent = user_agent
        self._chave = C.texto_aparado(chave)
        self._base = base_url
        self._timeout = timeout

    def buscar_por_doi(self, doi):
        """Consulta `/works/doi:{doi}` no OpenAlex e devolve `(local, RegistroChamada | None)`."""
        doi_norm = C.doi_seguro(doi)
        if doi_norm is None:
            return None, None

        params = {"select": "best_oa_location"}
        if self._chave:
            params["api_key"] = self._chave

        r = chamar(
            "GET",
            f"{self._base}/works/doi:{quote(doi_norm, safe='/')}",
            params=params,
            headers={"User-Agent": self._user_agent},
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

        loc = d.get("best_oa_location")
        pdf_url = C.url_http(loc.get("pdf_url")) if isinstance(loc, dict) else None
        if not isinstance(loc, dict) or pdf_url is None:
            reg.extras["sem_local_aberto"] = True
            return None, reg

        return {
            "pdf_url": pdf_url,
            "licenca": C.texto_aparado(loc.get("license")),
            "versao": C.texto_aparado(loc.get("version")),
            "pagina": C.url_http(loc.get("landing_page_url")),
        }, reg
