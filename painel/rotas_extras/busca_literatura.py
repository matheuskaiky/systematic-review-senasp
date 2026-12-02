"""Página /literatura/buscar: busca por palavras nas obras e no texto integral dos documentos."""
from contextlib import asynccontextmanager
import logging
import threading

from fastapi import Request
from fastapi.responses import HTMLResponse

from dominio import busca_base
from dominio import solucoes as dom
from painel.rotas_extras import solucoes

MAX_OBRAS = 50
MAX_PAGINAS = 100
ORCAMENTO_CACHE = 150_000_000


class CacheDePaginasLiteratura:
    """Guarda em memória `(numero, texto, texto_norm)` por `documento_id` dentro do orçamento."""

    def __init__(self):
        self._itens, self._tamanho = {}, 0
        self._trava = threading.Lock()

    def obter(self, leitura):
        """Devolve `(obras, documentos, {documento_id: [(numero, texto, norm), ...]})`."""
        dados = leitura.obras_busca_literatura()
        obras = dados["obras"]
        documentos = dados["documentos"]
        doc_ids = list(dict.fromkeys(d["documento_id"] for d in documentos))
        with self._trava:
            if self._tamanho > ORCAMENTO_CACHE:
                self._itens, self._tamanho = {}, 0
            faltam = [did for did in doc_ids if did not in self._itens]
            if faltam:
                lidas = leitura.paginas_busca_literatura(faltam)
                agrupadas = {did: [] for did in faltam}
                for p in lidas:
                    texto = p["texto"]
                    agrupadas[p["documento_id"]].append((p["numero"], texto, dom.normalizar(texto)))
                    self._tamanho += 2 * len(texto)
                for did, lista in agrupadas.items():
                    self._itens[did] = lista
            por_doc = {did: self._itens[did] for did in doc_ids}
        return obras, documentos, por_doc


def registrar(c):
    """Registra o aquecimento do cache e a rota `GET /literatura/buscar`."""
    app, leitura = c.app, c.leitura
    cache = CacheDePaginasLiteratura()

    def aquecer():
        try:
            if leitura.existe():
                cache.obter(leitura)
        except Exception:                               # noqa: BLE001 - otimizacao de partida
            logging.warning(
                "[painel] aquecimento do cache da busca na literatura falhou; a primeira busca sera mais lenta",
                exc_info=True,
            )

    def iniciar_aquecimento():
        t = threading.Thread(target=aquecer, name="aquecer-busca-literatura", daemon=True)
        app.state.aquecimento_busca_literatura = t
        t.start()

    ciclo_original = app.router.lifespan_context

    @asynccontextmanager
    async def ciclo(aplicacao):
        iniciar_aquecimento()
        async with ciclo_original(aplicacao) as estado:
            yield estado

    app.router.lifespan_context = ciclo

    @app.get("/literatura/buscar", response_class=HTMLResponse)
    def buscar_literatura(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        q = (request.query_params.get("q") or "").strip()
        inteira = (request.query_params.get("inteira") or "") in ("1", "on", "true")
        aviso = solucoes.aviso_da_busca(q)
        base = {
            "q": q,
            "inteira": inteira,
            "q_min": solucoes.Q_MIN,
            "q_max": solucoes.Q_MAX,
            "aviso": aviso,
            "buscou": False,
        }
        if aviso is not None:
            return c.pagina(request, "busca_literatura.html", status=400, **base)
        if not q:
            return c.pagina(request, "busca_literatura.html", **base)

        obras, documentos, por_doc = cache.obter(leitura)
        paginas_busca = []
        texto_por_pag = {}
        for d in documentos:
            aid, did = d["artigo_id"], d["documento_id"]
            for numero, texto, norm in por_doc.get(did, ()):
                paginas_busca.append({"artigo_id": aid, "documento_id": did, "numero": numero, "norm": norm})
                texto_por_pag[(did, numero)] = (texto, norm)

        r = busca_base.buscar_palavras(q, obras, paginas_busca, inteira)
        obras_mostradas = r["obras"][:MAX_OBRAS]
        paginas_mostradas = [
            {
                **p,
                "trechos": dom.trechos_marcados(
                    *texto_por_pag[(p["documento_id"], p["numero"])][:1],
                    q,
                    inteira,
                    solucoes.LARGURA_TRECHO,
                    solucoes.MAX_TRECHOS,
                    texto_por_pag[(p["documento_id"], p["numero"])][1],
                ),
            }
            for p in r["paginas"][:MAX_PAGINAS]
        ]
        return c.pagina(
            request,
            "busca_literatura.html",
            **{
                **base,
                "buscou": True,
                "total_obras": len(obras),
                "total_paginas": len(paginas_busca),
                "n_obras": len(r["obras"]),
                "n_paginas": len(r["paginas"]),
                "obras": obras_mostradas,
                "paginas": paginas_mostradas,
                "max_obras": MAX_OBRAS,
                "max_paginas": MAX_PAGINAS,
            },
        )
