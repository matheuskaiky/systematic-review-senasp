"""Adaptador CORE API v3 para busca de artigos em acesso aberto por título."""
import json

from dominio.modelos import RegistroChamada
from dominio.titulos import consulta_titulo_core
from infra.http import chamar, extras_http
from infra.util import agora

# TODO(verificar): significado dos campos e janela do limite na documentação oficial da CORE v3


class FonteCore:
    """Busca obras na API v3 da CORE pelo título do artigo."""

    nome = "core"

    def __init__(self, chave, base_url="https://api.core.ac.uk/v3", limite=5, timeout=30):
        self._chave = chave
        self._base = base_url
        self._limite = limite
        self._timeout = timeout

    def buscar(self, titulo):
        """Consulta `/search/works` pelo título e devolve `(obras, RegistroChamada | None)`."""
        q = consulta_titulo_core(titulo)
        if q is None:
            return [], None
        r = chamar(
            "GET",
            f"{self._base}/search/works",
            params={"q": q, "limit": self._limite},
            headers={"Authorization": f"Bearer {self._chave}"},
            timeout=self._timeout,
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_titulo",
            parametros={"q": q, "limit": self._limite},
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            bruto = r["resp"].content
            if self._chave:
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
            titulo_item = item.get("title")
            doi_item = item.get("doi")
            url_item = item.get("downloadUrl")
            obras.append({
                "titulo": titulo_item if isinstance(titulo_item, str) and titulo_item != "" else None,
                "doi": doi_item if isinstance(doi_item, str) and doi_item != "" else None,
                "download_url": url_item if isinstance(url_item, str) and url_item != "" else None,
            })

        reg.extras["n_resultados"] = len(obras)
        total = d.get("totalHits")
        if not isinstance(total, bool) and isinstance(total, int):
            reg.extras["total_reportado"] = total
        return obras, reg
