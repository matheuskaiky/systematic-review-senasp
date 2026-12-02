"""Adaptador da API REST do OpenAlex para busca de DOI e resumo pelo título da obra."""
import json

from dominio import metadados
from dominio.documentos import normalizar_doi
from dominio.modelos import RegistroChamada
from infra.http import chamar, extras_http
from infra.util import agora

# TODO(verificar): chave results, formato do campo doi e select na documentação do OpenAlex


class MetadadosOpenAlex:
    """Consulta `/works` no OpenAlex pelo título e devolve candidatos padronizados."""

    nome = "openalex"

    def __init__(self, user_agent, chave=None, base_url="https://api.openalex.org", timeout=30):
        self._user_agent = user_agent
        self._chave = chave
        self._base = base_url
        self._timeout = timeout

    def buscar(self, titulo):
        """Consulta `/works` no OpenAlex e devolve `(obras, RegistroChamada | None)`."""
        if not isinstance(titulo, str):
            return [], None
        q = " ".join(titulo.split())[:300].strip()
        if not q:
            return [], None

        params_registro = {
            "search.title": q,
            "per_page": 5,
            "select": "doi,display_name,publication_year,abstract_inverted_index",
        }
        params_envio = dict(params_registro)
        tem_chave = isinstance(self._chave, str) and bool(self._chave.strip())
        if tem_chave:
            params_envio["api_key"] = self._chave

        r = chamar(
            "GET",
            f"{self._base}/works",
            params=params_envio,
            headers={"User-Agent": self._user_agent},
            timeout=self._timeout,
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_metadados",
            parametros=params_registro,
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            bruto = r["resp"].content
            if tem_chave:
                bruto = bruto.replace(self._chave.encode(), b"***")
            reg.raw = bruto
        if r["http_status"] == 429:
            reg.extras["cota_esgotada"] = True
        if reg.erro is not None:
            return [], reg

        try:
            d = json.loads(reg.raw.decode("utf-8", errors="replace")) if reg.raw is not None else None
        except (ValueError, TypeError):
            reg.erro = "resposta_inesperada: corpo_invalido"
            return [], reg
        if not isinstance(d, dict) or not isinstance(d.get("results"), list):
            reg.erro = "resposta_inesperada: corpo_invalido"
            return [], reg

        obras = []
        for item in d["results"]:
            if not isinstance(item, dict):
                continue
            dn = item.get("display_name")
            titulo_item = dn if isinstance(dn, str) and dn != "" else None
            py = item.get("publication_year")
            ano_item = py if isinstance(py, int) and not isinstance(py, bool) else None
            obras.append({
                "titulo": titulo_item,
                "ano": ano_item,
                "doi": normalizar_doi(item.get("doi")),
                "resumo": metadados.resumo_de_indice_invertido(item.get("abstract_inverted_index")),
            })

        reg.extras["n_resultados"] = len(obras)
        return obras, reg
