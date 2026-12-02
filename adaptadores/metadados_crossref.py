"""Adaptador da API REST da Crossref para busca de DOI e resumo pelo título da obra."""
import json

from dominio import metadados
from dominio.documentos import normalizar_doi
from dominio.modelos import RegistroChamada
from infra.http import chamar, extras_http
from infra.util import agora

# TODO(verificar): caminho message.items e campos aceitos em select, na documentação da Crossref


def _extrair_ano_crossref(issued):
    """Extrai o ano inteiro de `issued.date-parts[0][0]` ou devolve `None`."""
    if not isinstance(issued, dict):
        return None
    partes = issued.get("date-parts")
    if not isinstance(partes, list) or not partes:
        return None
    primeira = partes[0]
    if not isinstance(primeira, list) or not primeira:
        return None
    ano = primeira[0]
    return ano if isinstance(ano, int) and not isinstance(ano, bool) else None


class MetadadosCrossref:
    """Consulta `/works` na Crossref pelo título e devolve candidatos padronizados."""

    nome = "crossref"

    def __init__(self, user_agent, email=None, base_url="https://api.crossref.org", timeout=30):
        self._user_agent = user_agent
        self._email = email
        self._base = base_url
        self._timeout = timeout

    def buscar(self, titulo):
        """Consulta `/works` na Crossref e devolve `(obras, RegistroChamada | None)`."""
        if not isinstance(titulo, str):
            return [], None
        q = " ".join(titulo.split())[:300].strip()
        if not q:
            return [], None

        params = {
            "query.bibliographic": q,
            "rows": 5,
            "select": "DOI,title,issued,abstract",
        }
        if isinstance(self._email, str) and self._email.strip():
            params["mailto"] = self._email

        r = chamar(
            "GET",
            f"{self._base}/works",
            params=params,
            headers={"User-Agent": self._user_agent},
            timeout=self._timeout,
        )
        reg = RegistroChamada(
            provedor=self.nome,
            operacao="buscar_metadados",
            parametros=params,
            requisitado_em=agora(),
            http_status=r["http_status"],
            latencia_ms=r["latencia_ms"],
            tentativas=r["tentativas"],
            erro=r["erro"],
        )
        reg.extras.update(extras_http(r))
        if r["resp"] is not None:
            reg.raw = r["resp"].content
        if r["http_status"] == 429:
            reg.extras["cota_esgotada"] = True
        if reg.erro is not None:
            return [], reg

        try:
            d = json.loads(reg.raw.decode("utf-8", errors="replace")) if reg.raw is not None else None
        except (ValueError, TypeError):
            reg.erro = "resposta_inesperada: corpo_invalido"
            return [], reg
        msg = d.get("message") if isinstance(d, dict) else None
        itens = msg.get("items") if isinstance(msg, dict) else None
        if not isinstance(itens, list):
            reg.erro = "resposta_inesperada: corpo_invalido"
            return [], reg

        obras = []
        for item in itens:
            if not isinstance(item, dict):
                continue
            titulos_item = item.get("title")
            titulo_item = (
                titulos_item[0]
                if isinstance(titulos_item, list)
                and titulos_item
                and isinstance(titulos_item[0], str)
                and titulos_item[0] != ""
                else None
            )
            obras.append({
                "titulo": titulo_item,
                "ano": _extrair_ano_crossref(item.get("issued")),
                "doi": normalizar_doi(item.get("DOI")),
                "resumo": metadados.resumo_de_jats(item.get("abstract")),
            })

        reg.extras["n_resultados"] = len(obras)
        return obras, reg
