"""Página /literatura/buscar: busca por palavras nas obras e no texto integral dos documentos."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import math
import re
import statistics
import threading
import unicodedata
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from aplicacao import busca_sentido as AB
from dominio import busca_base
from dominio import busca_sentido as DB
from dominio import solucoes as dom
from dominio import vitrine_rsl
from dominio.autenticacao import ler_instante
from dominio.erros import ErroBuscaSentido
from painel import formatacao as fmt
from painel.rotas_extras import solucoes

MAX_OBRAS = 50
MAX_PAGINAS = 100
ORCAMENTO_CACHE = 150_000_000
ABA_SENTIDO = "sentido"
OBRAS_PROXIMAS = None
CHAVE_DO_CACHE = re.compile(r"[0-9a-f]{64}")
T_INDISP = "A busca por sentido não está disponível neste painel."
T_SEM_INDICE = "Nenhuma obra tem índice semântico ainda; indexe pela Nova execução."
T_SUMIU = "Esta busca não está mais disponível; faça a busca de novo."
T_NAO_BUSCADA = "Esta frase ainda não foi buscada; clique em Buscar por sentido."
T_FORM = "Formulário inválido."
T_VAZIO = "Nenhuma obra próxima encontrada."
AJUDA_SENTIDO = ("A busca por sentido acha obras de assunto parecido mesmo sem as mesmas palavras. Cada frase nova é uma chamada "
                 "paga ao modelo de embeddings; a mesma frase de novo vem da memória e não conta no limite de {limite} por dia.")


CORRESPONDEU = {
    "titulo": "Correspondeu ao título",
    "resumo": "Correspondeu ao resumo",
    "trecho": "Correspondeu ao trecho do resultado de busca",
    "ficha": "Correspondeu ao título e resumo (ou trecho) juntos",
}
ROTULO_DO_CAMPO = {
    "titulo": "título",
    "resumo": "resumo",
    "trecho": "trecho do resultado de busca",
    "ficha": "título e resumo (ou trecho) juntos",
}
LINHAS_SEMELHANCA_BUSCA = [
    "Mede o quanto o sentido da sua busca se aproxima do título e do resumo de cada obra.",
    "Cada texto vira uma lista de números (um vetor). Antes de comparar, desconta-se o que todos os textos do banco têm em comum; "
    "a semelhança é o cosseno do ângulo entre o que sobra.",
    "O cosseno vai de −1 a 1; aqui aparece de 0% a 100%, e os raros valores negativos aparecem como 0%.",
    "Quanto mais perto de 100%, mais próximo o sentido. Serve para comparar as obras desta lista; não é a chance de a obra "
    "ser relevante.",
    "O texto marcado em azul (o título ou o resumo) é o que ficou mais perto da busca.",
]
LINHAS_SEMELHANCA_PARECIDAS = [
    "Mede o quanto o sentido desta obra se aproxima do de cada obra da lista.",
    LINHAS_SEMELHANCA_BUSCA[1], LINHAS_SEMELHANCA_BUSCA[2],
    LINHAS_SEMELHANCA_BUSCA[3],
]


def semelhanca_em_pct(x):
    """Semelhança (cosseno) em porcentagem com uma casa; valor negativo mostra 0%."""
    return fmt.pct(max(0.0, x), 1)


def itens_obras_parecidas(brutos):
    """Itens de `obras_parecidas` e de `obras_por_vetor` para o template: título com a regra de sempre, semelhança em
    porcentagem, o campo que correspondeu (só na busca por sentido) e as outras semelhanças entre parênteses."""
    itens = []
    for item in brutos:
        campo = item.get("campo")
        notas = item.get("notas")
        outras = ", ".join(
            f"{ROTULO_DO_CAMPO[c]}: {semelhanca_em_pct(v)}" for c, v in (notas or {}).items() if c != campo
        )
        itens.append({
            "artigo_id": item["artigo_id"],
            "titulo": fmt.titulo_artigo((item.get("titulo") or "").strip()) or f"Artigo nº {item['artigo_id']}",
            "similaridade": semelhanca_em_pct(item["similaridade"]),
            "correspondeu": CORRESPONDEU[campo] if campo is not None else None,
            "outras": outras or None,
        })
    return itens


MAX_CARACTERES_REGIAO = 600
ORDENS = [("semelhanca", "Maior semelhança"), ("semelhanca_menor", "Menor semelhança"),
          ("recentes", "Publicação mais recente"), ("antigas", "Publicação mais antiga"),
          ("encontradas_recentes", "Encontrada há menos tempo"), ("encontradas_antigas", "Encontrada há mais tempo"),
          ("citacoes", "Mais citadas"), ("titulo", "Título (A–Z)")]
ORDENS_VALORES = {valor for valor, _ in ORDENS}
ORDEM_PADRAO = "semelhanca"
POR_PAGINA = (10, 20, 50, 100)
POR_PAGINA_PADRAO = 20
_RE_FAIXA = re.compile(r"0|[1-9][0-9]?|100")
_RE_PAGINA = re.compile(r"[1-9][0-9]{0,6}")


def _texto_util(valor):
    """O texto sem as pontas; None quando não é texto ou é só espaço."""
    if not isinstance(valor, str) or valor.strip() == "":
        return None
    return valor.strip()


def _cortar(texto):
    if len(texto) <= MAX_CARACTERES_REGIAO:
        return texto
    return texto[:MAX_CARACTERES_REGIAO].rstrip() + "…"


def texto_e_marcas(campo, detalhes):
    """Texto que a tabela mostra da obra e o que fica em azul: `(texto | None, marcar_titulo, marcar_texto)`."""
    resumo = _texto_util(detalhes.get("resumo"))
    trecho = _texto_util(detalhes.get("trecho"))
    if campo == "resumo" and resumo is not None:
        texto, marcar_texto = resumo, True
    elif campo == "trecho" and trecho is not None:
        texto, marcar_texto = trecho, True
    else:
        texto = resumo if resumo is not None else trecho
        marcar_texto = campo == "ficha" and texto is not None
    if texto is not None:
        texto = _cortar(texto)
    return texto, campo in ("titulo", "ficha"), marcar_texto


def itens_busca_sentido(brutos, detalhes):
    """Itens da busca por sentido: título e semelhança de `itens_obras_parecidas`, mais autores, ano, citações, data em que
    a obra entrou e o texto em azul."""
    saida = []
    for bruto, item in zip(brutos, itens_obras_parecidas(brutos)):
        det = detalhes.get(item["artigo_id"], {})
        texto, marcar_titulo, marcar_texto = texto_e_marcas(bruto.get("campo"), det)
        saida.append({
            "artigo_id": item["artigo_id"],
            "titulo": item["titulo"],
            "similaridade": item["similaridade"],
            "pct": int(item["similaridade"][:-1]),
            "autores": _texto_util(det.get("autores")),
            "ano": det.get("ano"),
            "citacoes": det.get("citacoes"),
            "encontrada_em": det.get("encontrada_em"),
            "texto": texto,
            "marcar_titulo": marcar_titulo,
            "marcar_texto": marcar_texto,
        })
    return saida


def _sem_acento(texto):
    return "".join(ch for ch in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(ch))


def _inteiro_real(valor):
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else None


def _chave_da_ordem(item, ordem):
    pct, aid = item["pct"], item["artigo_id"]
    if ordem == "semelhanca":
        return (-pct, aid)
    if ordem == "semelhanca_menor":
        return (pct, aid)
    if ordem in ("recentes", "antigas"):
        ano = _inteiro_real(item["ano"])
        if ano is None:
            return (1, 0, -pct, aid)
        return (0, -ano if ordem == "recentes" else ano, -pct, aid)
    if ordem in ("encontradas_recentes", "encontradas_antigas"):
        instante = ler_instante(item["encontrada_em"])
        if instante is None:
            return (1, 0, -pct, aid)
        marca = instante.timestamp()
        return (0, -marca if ordem == "encontradas_recentes" else marca, -pct, aid)
    if ordem == "citacoes":
        citacoes = _inteiro_real(item["citacoes"])
        if citacoes is None:
            return (1, 0, -pct, aid)
        return (0, -citacoes, -pct, aid)
    return (_sem_acento(item["titulo"]).casefold(), aid)


def ordenar_obras(itens, ordem):
    """Nova lista ordenada pela opção `ordem` (desconhecida: a padrão); empates pela semelhança e pelo número da obra."""
    if ordem not in ORDENS_VALORES:
        ordem = ORDEM_PADRAO
    return sorted(itens, key=lambda item: _chave_da_ordem(item, ordem))


def _faixa(valor):
    return int(valor) if isinstance(valor, str) and _RE_FAIXA.fullmatch(valor) else None


def opcoes_da_lista(params):
    """`(ordem, por_pagina, pagina, de, ate)` da query da lista; o que não é válido volta ao padrão."""
    ordem = params.get("ordem")
    ordem = ordem if ordem in ORDENS_VALORES else ORDEM_PADRAO
    por_pagina = params.get("por_pagina")
    por_pagina = int(por_pagina) if por_pagina in {str(p) for p in POR_PAGINA} else POR_PAGINA_PADRAO
    pagina = params.get("pagina")
    pagina = int(pagina) if isinstance(pagina, str) and _RE_PAGINA.fullmatch(pagina) and int(pagina) <= 10**6 else 1
    return ordem, por_pagina, pagina, _faixa(params.get("de")), _faixa(params.get("ate"))


def texto_da_distribuicao(pcts):
    """Frase sobre a distribuição das semelhanças de todas as obras (antes do filtro): a maior e, se há mais de uma, a mediana."""
    maior = max(pcts)
    if len(pcts) == 1:
        return f"A maior semelhança foi {maior}%."
    return f"A maior semelhança foi {maior}%; metade das obras tem até {statistics.median_low(pcts)}%."


def lista_de_obras(itens, params, acao, fixos):
    """Lista de obras (faixa, ordenação e página) usada pela busca por sentido e por Obras parecidas.

    `acao` é o endereço do formulário e dos links de página; `fixos` são os pares (nome, valor) que o formulário
    leva como campos ocultos e os links levam antes das escolhas. Devolve as variáveis do template `_lista_obras.html`.
    """
    ordem, por_pagina, pagina, de, ate = opcoes_da_lista(params)
    pcts = [item["pct"] for item in itens]
    lo, hi = min(pcts), max(pcts)
    de = lo if de is None else min(max(de, lo), hi)
    ate = hi if ate is None else min(max(ate, lo), hi)
    if de > ate:
        ate = de
    filtradas = [item for item in itens if de <= item["pct"] <= ate]
    ordenadas = ordenar_obras(filtradas, ordem)
    n = len(filtradas)
    paginas = max(1, math.ceil(n / por_pagina))
    pagina = min(pagina, paginas)
    inicio = (pagina - 1) * por_pagina
    mostradas = ordenadas[inicio:inicio + por_pagina]
    i, j, total = inicio + 1, inicio + len(mostradas), len(itens)
    if de == lo and ate == hi:
        contagem = "1 obra." if total == 1 else f"Obras {i} a {j} de {total}."
    elif n == 0:
        contagem = f"Nenhuma obra na faixa de {de}% a {ate}% (a busca achou {total})."
    elif n == 1:
        contagem = f"1 obra na faixa de {de}% a {ate}% (a busca achou {total})."
    else:
        contagem = f"Obras {i} a {j} de {n} na faixa de {de}% a {ate}% (a busca achou {total})."
    return {
        "obras_proximas": mostradas, "lista_visivel": True, "acao": acao, "fixos": fixos, "ordens": ORDENS, "ordem": ordem,
        "por_pagina_opcoes": POR_PAGINA, "por_pagina": por_pagina, "lo": lo, "hi": hi, "de": de, "ate": ate,
        "contagem": contagem, "distribuicao": texto_da_distribuicao(pcts), "pagina": pagina, "paginas": paginas,
        "nav_base": urlencode([*fixos, ("ordem", ordem), ("por_pagina", por_pagina), ("de", de), ("ate", ate)]),
    }


def frase_so_exclusao(itens, n):
    """Frase da contagem de uma busca só de exclusão: as obras que não citam os termos excluídos."""
    aspas = [f"“{t}”" for t in itens]
    lista = aspas[0] if len(aspas) == 1 else ", ".join(aspas[:-1]) + " nem " + aspas[-1]
    verbo = "obra não cita" if n == 1 else "obras não citam"
    return f"{n} {verbo} {lista} no título, nos autores nem no trecho."


def _abas_visiveis(c, request):
    """As abas só existem com login e com a permissão de buscar por sentido; sem elas, a página é a de sempre."""
    return bool(c.contexto.autenticacao) and "buscar_por_sentido" in c.perms(request)


def _campos(c, abas, sentido=False, **extra):
    """Variáveis da página Buscar (as da busca por palavras e as da aba Por sentido)."""
    return {
        "q": "", "inteira": False, "q_min": solucoes.Q_MIN, "q_max": solucoes.Q_MAX, "aviso": None, "buscou": False,
        "abas": abas, "aba": ABA_SENTIDO if sentido else "palavras", "sentido": sentido,
        "sem_gerador": c.gerador_embeddings is None,
        "ajuda_sentido": AJUDA_SENTIDO.format(limite=c.contexto.busca_sentido_limite),
        "alerta_sentido": None, "resultado_sentido": False, "obras_proximas": [], "vazio_sentido": None,
        "linhas_semelhanca": LINHAS_SEMELHANCA_BUSCA,
        **extra,
    }


def _sentido(c, request, status=200, alerta=None, obras=None, vazio=None, resultado=False, **extra):
    """Página Buscar na aba Por sentido: formulário, aviso (se houver) e resultado."""
    return c.pagina(request, "busca_literatura.html", status=status,
                    **_campos(c, True, sentido=True, alerta_sentido=alerta, resultado_sentido=resultado,
                              obras_proximas=obras or [], vazio_sentido=vazio, **extra))


def _status_do_erro(texto):
    if texto == DB.T_FRASE:
        return 400
    if texto.startswith("Você já fez "):
        return 429
    if texto == AB.T_FALHA:
        return 502
    return 400


def _resposta_sentido_get(c, request):
    """Mostra o resultado de uma busca já feita (pela frase no endereço `q=` ou pela chave `c=`). Nunca chama o provedor."""
    if c.gerador_embeddings is None:
        return _sentido(c, request)
    gerador = c.gerador_embeddings
    q = request.query_params.get("q")
    if q is not None:
        try:
            normalizada = DB.limpar_frase(q)
        except ErroBuscaSentido as erro:
            return _sentido(c, request, 400, alerta=str(erro), q=q)
        chave = DB.chave_consulta(normalizada, gerador.nome, gerador.modelo, gerador.dimensao)
        fixos = [("aba", ABA_SENTIDO), ("q", q)]
    else:
        chave = request.query_params.get("c")
        if chave is None:
            return _sentido(c, request)
        if not CHAVE_DO_CACHE.fullmatch(chave):
            return _sentido(c, request, 404, alerta=T_SUMIU)
        fixos = [("aba", ABA_SENTIDO), ("c", chave)]
    repo = c.novo_repositorio()
    try:
        vetor = repo.vetor_em_cache(chave, gerador.nome, gerador.modelo, gerador.dimensao)
    finally:
        repo.fechar()
    if vetor is None:
        if q is not None:
            return _sentido(c, request, 200, alerta=T_NAO_BUSCADA, q=q)
        return _sentido(c, request, 404, alerta=T_SUMIU)
    brutos = c.leitura.obras_por_vetor(vetor, gerador.modelo, gerador.dimensao, OBRAS_PROXIMAS)
    if brutos is None:
        return _sentido(c, request, 503, alerta=T_INDISP)
    if not brutos:
        return _sentido(c, request, resultado=True, vazio=T_VAZIO)
    detalhes = c.leitura.detalhes_das_obras([b["artigo_id"] for b in brutos])
    itens = itens_busca_sentido(brutos, detalhes)
    lista = lista_de_obras(itens, request.query_params, "/literatura/buscar", fixos)
    return _sentido(c, request, resultado=True, obras=lista.pop("obras_proximas"), q=q, **lista)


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
        if c.contexto.aquecer_busca_literatura:
            iniciar_aquecimento()
        async with ciclo_original(aplicacao) as estado:
            yield estado

    app.router.lifespan_context = ciclo

    @app.get("/literatura/buscar", response_class=HTMLResponse)
    def buscar_literatura(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        abas = _abas_visiveis(c, request)
        if abas and request.query_params.get("aba") == ABA_SENTIDO:
            return _resposta_sentido_get(c, request)
        q = (request.query_params.get("q") or "").strip()
        inteira = (request.query_params.get("inteira") or "") in ("1", "on", "true")
        aviso = solucoes.aviso_da_busca(q)
        base = {**_campos(c, abas), "q": q, "inteira": inteira, "aviso": aviso}
        if aviso is not None:
            return c.pagina(request, "busca_literatura.html", status=400, **base)
        if not q:
            return c.pagina(request, "busca_literatura.html", **base)

        consulta = busca_base.interpretar_consulta(q)
        so_exclusao = not consulta["grupos"] and bool(consulta["excluir"])
        obras, documentos, por_doc = cache.obter(leitura)
        paginas_busca = []
        texto_por_pag = {}
        for d in documentos:
            aid, did = d["artigo_id"], d["documento_id"]
            for numero, texto, norm in por_doc.get(did, ()):
                paginas_busca.append({"artigo_id": aid, "documento_id": did, "numero": numero, "norm": norm})
                texto_por_pag[(did, numero)] = (texto, norm)

        r = busca_base.buscar_palavras(q, obras, paginas_busca, inteira)
        frase_exclusao = frase_so_exclusao(consulta["excluir"], len(r["obras"])) if so_exclusao else None
        obras_mostradas = r["obras"][:MAX_OBRAS]
        paginas_mostradas = [
            {
                **p,
                "trechos": busca_base.trechos_da_consulta(
                    texto_por_pag[(p["documento_id"], p["numero"])][0],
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
                "frase_exclusao": frase_exclusao,
                "obras": obras_mostradas,
                "paginas": paginas_mostradas,
                "max_obras": MAX_OBRAS,
                "max_paginas": MAX_PAGINAS,
            },
        )

    @app.post("/literatura/buscar/sentido", response_class=HTMLResponse)
    async def buscar_por_sentido(request: Request):
        if not c.contexto.autenticacao:
            return c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel.")
        usuario = getattr(request.state, "usuario", None)
        vitrine = bool(getattr(request.state, "vitrine", False))
        if vitrine and not usuario:
            usuario = {"usuario_id": vitrine_rsl.id_do_visitante(getattr(request.state, "csrf", ""))}
        if not usuario or "buscar_por_sentido" not in c.perms(request):
            return c.erro(request, 403, "Sem permissão", "Seu grupo não tem permissão para esta página ou ação.")
        form = await request.form()
        bloqueio = c.checar_escrita(request, form.get("csrf", ""))
        if bloqueio is not None:
            return bloqueio
        if not leitura.existe():
            return c.sem_banco(request)
        gerador = c.gerador_embeddings
        if gerador is None or c.contexto.busca_sentido_config is None:
            return _sentido(c, request, 503, alerta=T_INDISP)
        valores = form.getlist("frase")
        if len(valores) != 1 or not isinstance(valores[0], str) or len(valores[0]) > (vitrine_rsl.FRASE_MAXIMA if vitrine else 1000):
            return _sentido(c, request, 400, alerta=T_FORM)
        frase = valores[0]
        if not leitura.tem_indice_semantico(gerador.modelo, gerador.dimensao):
            return _sentido(c, request, 200, alerta=T_SEM_INDICE)
        agora = datetime.now(timezone.utc).isoformat()
        hash_config, texto_config = c.contexto.busca_sentido_config
        limite = c.contexto.busca_sentido_limite
        if vitrine and not getattr(request.state, "usuario", None):
            limite = vitrine_rsl.LIMITE_POR_VISITANTE
            if c.escrever(lambda repo: repo.reservar_busca_sentido(vitrine_rsl.ID_GLOBAL, agora, vitrine_rsl.LIMITE_GLOBAL_DIA)) is None:
                return _sentido(c, request, 429, alerta="A busca por sentido da vitrine chegou ao limite de hoje; ela volta amanhã.")
        try:
            c.escrever(lambda repo: AB.vetor_da_frase(repo, c.bruto, gerador, frase, usuario["usuario_id"], agora,
                                                      limite, hash_config, texto_config))
        except ErroBuscaSentido as erro:
            return _sentido(c, request, _status_do_erro(str(erro)), alerta=str(erro))
        chave = DB.chave_consulta(DB.limpar_frase(frase), gerador.nome, gerador.modelo, gerador.dimensao)
        return RedirectResponse("/literatura/buscar?" + urlencode([("aba", ABA_SENTIDO), ("q", " ".join(frase.split()))]),
                                status_code=303)
