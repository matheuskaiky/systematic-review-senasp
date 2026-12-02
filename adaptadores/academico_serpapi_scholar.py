import json
from dominio.modelos import RegistroChamada, ArtigoAcademico, PaginaAcademica
from dominio.servicos import ano_do_resumo
from infra.http import chamar, extras_http
from infra.util import agora


class AcademicoSerpApiScholar:
    nome = "serpapi_scholar"
    URL = "https://serpapi.com/search.json"
    URL_CONTA = "https://serpapi.com/account"

    def __init__(self, chave, timeout=60, preco_por_requisicao_usd=None):
        self._chave, self._timeout = chave, timeout
        self._preco = preco_por_requisicao_usd

    def saldo(self):
        """Buscas restantes. O endpoint de conta e gratuito e nao conta na cota (documentacao da SerpApi, 14/10/2026).
        Nunca levanta: sem resposta, com erro ou com corpo ilegivel, devolve None."""
        r = chamar("GET", self.URL_CONTA, params={"api_key": self._chave}, timeout=self._timeout)
        if r["resp"] is None or not r["resp"].ok:
            return None
        try:
            d = r["resp"].json()
            # TODO(verificar): diferenca entre total_searches_left e plan_searches_left (a documentacao so mostra valores
            # iguais; o saldo de 250 antes e 249 depois de uma busca bateu com o consumo de 1 credito)
            return d.get("total_searches_left", d.get("plan_searches_left"))
        except (ValueError, AttributeError):
            return None

    @staticmethod
    def interpretar(raw_texto, inicio):
        d = json.loads(raw_texto)
        artigos = []
        for i, item in enumerate(d.get("organic_results") or []):
            titulo = (item.get("title") or "").strip()
            if not titulo:
                continue
            pub = item.get("publication_info") or {}
            citado = (item.get("inline_links") or {}).get("cited_by") or {}
            # Verificado em 15/10/2026 com resposta real: position tem base 1 (1 a 20 na primeira pagina) e reinicia a cada
            # pagina; somado ao deslocamento da pagina (start) ele da a posicao global (21 a 40 na segunda).
            artigos.append(ArtigoAcademico(
                titulo=titulo, link=item.get("link"), autores_publicacao=pub.get("summary"),
                ano=ano_do_resumo(pub.get("summary")), snippet=item.get("snippet"),
                citacoes=citado.get("total"), posicao=inicio + int(item.get("position", i) or 0)))
        # search_metadata traz id, status e total_time_taken (verificado em 15/10/2026 com resposta real)
        meta, info = d.get("search_metadata") or {}, d.get("search_information") or {}
        return artigos, info.get("total_results"), meta.get("id"), meta.get("total_time_taken"), d.get("error")

    def buscar_pagina(self, termo, inicio, filtros):
        params = {"engine": "google_scholar", "q": termo.query, "hl": termo.idioma,
                  "num": filtros.por_pagina, "start": inicio}
        if filtros.ano_inicial:
            params["as_ylo"] = filtros.ano_inicial
        if filtros.ano_final:
            params["as_yhi"] = filtros.ano_final
        # Confirmado em chamada real em 17/10/2026 (execucao 20261017_192037_9b607d): SerpApi ecoa lr: lang_pt em search_parameters
        if filtros.idioma_resultados:
            params["lr"] = filtros.idioma_resultados
        r = chamar("GET", self.URL, params={**params, "api_key": self._chave}, timeout=self._timeout)
        reg = RegistroChamada(provedor=self.nome, operacao="buscar_pagina", parametros=params,
                              requisitado_em=agora(), http_status=r["http_status"],
                              latencia_ms=r["latencia_ms"], tentativas=r["tentativas"], erro=r["erro"])
        reg.extras.update(extras_http(r))
        artigos, total = [], None
        if r["resp"] is not None:
            reg.raw = r["resp"].content
        if reg.erro is None:
            try:
                artigos, total, reg.id_externo, tempo, erro_api = self.interpretar(r["resp"].text, inicio)
                reg.extras["tempo_servidor_s"] = tempo
                # SerpApi may return 200 + "error" when there are no results
                # TODO(verificar): o texto exato dessa mensagem e o status HTTP (a documentacao nao traz exemplo de busca vazia)
                if erro_api and "hasn't returned any results" not in erro_api:
                    reg.erro = erro_api
            except (ValueError, KeyError, TypeError, AttributeError) as e:     # AttributeError: item que nao e objeto
                reg.erro = f"resposta_inesperada: {e!r}"
        if reg.erro is None:
            # Preço: estimativa fixa por busca bem-sucedida (a chamada com erro não grava custo).
            # TODO(verificar): se a SerpApi cobra a busca que devolve erro da API
            reg.custo_usd = self._preco        # None se o preço não foi configurado
            if self._preco is not None:
                reg.extras["custo_origem"] = "estimado_preco_fixo"      # não é o valor cobrado de fato
        return PaginaAcademica(artigos, total, reg)
