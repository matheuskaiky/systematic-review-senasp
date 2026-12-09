"""Rotas do painel para a matriz de revisão de literatura (grade, célula, revisão, colunas, envio de PDF e planilha)."""
from datetime import datetime, timezone
import logging
import re
from urllib.parse import urlencode

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from aplicacao import exportacao, matriz as matriz_app
from aplicacao.matriz import registrar_documento, registrar_lote
from dominio import autenticacao
from dominio.erros import ErroArmazenamento
from dominio.matriz import validar_nova_coluna
from dominio.matriz import localizar_evidencia_matriz
from painel import formatacao as fmt, rotulos
from painel.app import IdDoBanco


def selo_celula(celula):
    """Rótulo único de situação de uma célula, usado na grade, na ficha, na página da célula e na planilha."""
    estado = celula["estado"]
    if estado == "revisada":
        return "Revisada"
    if estado == "rejeitada":
        return "Rejeitada"
    if not celula["valido"]:
        return "Segundo o modelo · conferir"
    if celula["valor"] is None:
        return "Segundo o modelo"
    return f"Segundo o modelo · p. {celula['pagina']}"


def _colunas_exibicao(colunas_db, contexto):
    if colunas_db:
        return colunas_db
    return [
        {
            "coluna_id": col["id"],
            "rotulo": col["rotulo"],
            "instrucao": col["instrucao"],
            "fixa": True,
            "ordem": i,
        }
        for i, col in enumerate(contexto.colunas_matriz_fixas, 1)
    ]


def _revisor_da_requisicao(request):
    usuario = getattr(request.state, "usuario", None)
    return usuario["login"] if usuario else "local"


LIMITE_CORPO_ENVIO = 21_000_000
LIMITE_CORPO_LOTE = 420_000_000
MAX_ARQUIVOS_LOTE = 20


def _motivo_sem_envio_lote(c):
    """Devolve a razão pela qual o envio em lote está indisponível neste painel, ou `None`."""
    if c.contexto.somente_leitura:
        return "O painel foi iniciado com --somente-leitura; nenhum arquivo é gravado."
    if not c.contexto.brutos_aqui:
        return "O envio de PDF só funciona no computador da coleta."
    if c.extrator_pdf is None:
        return "O envio de PDF não está configurado neste painel."
    return None


def _ultimo_param(request, nome, padrao=""):
    vals = request.query_params.getlist(nome)
    return vals[-1] if vals else padrao


def _ler_filtros(request, ver_nomes):
    """Lê os filtros da grade/planilha na consulta (último valor vence; `revisor` só com permissão)."""
    mostrar = "triados" if _ultimo_param(request, "mostrar") == "triados" else "todos"
    incluir_excluidos = _ultimo_param(request, "incluir_excluidos") == "1"
    revisor = _ultimo_param(request, "revisor") if ver_nomes else ""
    return mostrar, incluir_excluidos, revisor


def _filtrar_linhas(linhas, mostrar, incluir_excluidos=False, revisor=""):
    """Filtra as linhas da grade/planilha: excluídos por pessoa, triados por pessoas e revisor."""
    if not incluir_excluidos:
        linhas = [l for l in linhas if l.get("decisao_humana") != "excluir"]
    if mostrar == "triados":
        linhas = [l for l in linhas if l.get("decisao_humana") in ("incluir", "excluir")]
    if revisor:
        linhas = [l for l in linhas if l.get("revisor_triagem") == revisor]
    return linhas


def _query_filtro(mostrar="todos", incluir_excluidos=False, revisor=""):
    """Sufixo de consulta canônico dos filtros ativos (`?mostrar=triados&...` ou `""`)."""
    pares = []
    if mostrar == "triados":
        pares.append(("mostrar", "triados"))
    if incluir_excluidos:
        pares.append(("incluir_excluidos", "1"))
    if revisor:
        pares.append(("revisor", revisor))
    return ("?" + urlencode(pares)) if pares else ""


def registrar(c):
    """Registra as rotas da matriz de revisão no app FastAPI."""
    app, leitura, contexto = c.app, c.leitura, c.contexto

    def _ver_nomes(request):
        return "ver_nomes_revisores" in c.perms(request)

    def _render_celula(request, celula, status=200, erros=(), valor_form=None, ok=""):
        mostrar_evidencia = bool(celula["evidencia"] and celula["pagina"] is not None)
        antes = marcado = depois = ""
        evidencia_localizada = False
        if mostrar_evidencia:
            texto_pag = celula.get("texto_pagina")
            trecho = localizar_evidencia_matriz(celula["evidencia"], texto_pag) if texto_pag is not None else None
            if trecho is not None:
                inicio, fim = trecho
                antes = texto_pag[:inicio]
                marcado = texto_pag[inicio:fim]
                depois = texto_pag[fim:]
                evidencia_localizada = True

        ver_nomes = _ver_nomes(request)
        acoes_txt = {"aceitar": "Aceitou", "editar": "Editou", "rejeitar": "Rejeitou"}
        historico = []
        for h in celula["historico"]:
            quem = (h["revisor"] or "Revisor") if ver_nomes else "Revisor"
            acao_txt = acoes_txt.get(h["acao"], h["acao"])
            if h["acao"] == "editar":
                ant = "Não informado no texto" if h["anterior"]["valor"] is None else h["anterior"]["valor"]
                dep = "Não informado no texto" if h["posterior"]["valor"] is None else h["posterior"]["valor"]
                linha = f"{h['criado_em']} · {quem} · {acao_txt}: {ant} → {dep}"
            else:
                linha = f"{h['criado_em']} · {quem} · {acao_txt}"
            historico.append(linha)

        valor_textarea = (celula["valor"] or "") if valor_form is None else valor_form
        return c.pagina(
            request, "matriz_celula.html", status=status,
            cel=celula, selo=selo_celula(celula),
            mostrar_evidencia=mostrar_evidencia, evidencia_localizada=evidencia_localizada,
            antes=antes, marcado=marcado, depois=depois,
            historico=historico, erros=list(erros), valor_form=valor_textarea, ok=ok,
            q=_query_filtro(*_ler_filtros(request, ver_nomes)),
        )

    def _render_matriz(request, dados, status=200, erros=(), rotulo="", instrucao="", ok=""):
        ver_nomes = _ver_nomes(request)
        mostrar, incluir_excluidos, revisor = _ler_filtros(request, ver_nomes)
        colunas = _colunas_exibicao(dados["colunas"], contexto)
        linhas = _filtrar_linhas(dados["linhas"], mostrar, incluir_excluidos, revisor)
        revisores = sorted(
            {l["revisor_triagem"] for l in dados["linhas"] if l.get("revisor_triagem")},
            key=lambda s: (s.casefold(), s),
        ) if ver_nomes else []
        return c.pagina(
            request, "matriz.html", status=status,
            colunas=colunas, linhas=linhas, selo=selo_celula,
            mostrar=mostrar, incluir_excluidos=incluir_excluidos, revisor=revisor,
            revisores=revisores, ver_nomes=ver_nomes,
            q=_query_filtro(mostrar, incluir_excluidos, revisor),
            q_todos=_query_filtro("todos", incluir_excluidos, revisor),
            q_triados=_query_filtro("triados", incluir_excluidos, revisor),
            n_matriz=len(dados["linhas"]), n_fora=dados["n_fora"], n_sem_tipo=dados["n_sem_tipo"],
            ok=ok, erros=list(erros), rotulo=rotulo, instrucao=instrucao,
        )

    @app.get("/literatura/matriz", response_class=HTMLResponse)
    def matriz(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        return _render_matriz(request, leitura.matriz_literatura(), ok=request.query_params.get("ok", ""))

    @app.get("/literatura/matriz.xlsx")
    def matriz_xlsx(request: Request):
        if not set(autenticacao.EXIGENCIAS_EXPORTACOES["/literatura/matriz.xlsx"]) <= c.perms(request):
            return c.erro(request, 403, "Sem permissão", "Seu grupo não tem permissão para esta página ou ação.")
        if not leitura.existe():
            return c.sem_banco(request)
        dados = leitura.matriz_literatura()
        colunas = _colunas_exibicao(dados["colunas"], contexto)
        ver_nomes = _ver_nomes(request)
        mostrar, incluir_excluidos, revisor = _ler_filtros(request, ver_nomes)
        linhas = _filtrar_linhas(dados["linhas"], mostrar, incluir_excluidos, revisor)
        conteudo = exportacao.planilha_matriz(colunas, linhas, ver_nomes, selo_celula)
        prefixo = "" if contexto.banco == "real" else f"{contexto.banco}_"
        nome = f"{prefixo}matriz_revisao.xlsx"
        return Response(
            conteudo,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{nome}"', "Cache-Control": "no-store"},
        )

    @app.get("/literatura/matriz/celulas/{celula_id}", response_class=HTMLResponse)
    def celula(request: Request, celula_id: IdDoBanco):
        if not leitura.existe():
            return c.sem_banco(request)
        cel = leitura.celula_matriz(celula_id)
        if cel is None:
            return c.erro(request, 404, "Célula não encontrada", f"Não existe a célula nº {celula_id}.")
        return _render_celula(request, cel, ok=request.query_params.get("ok", ""))

    @app.post("/literatura/matriz/celulas/{celula_id}")
    def revisar_celula(request: Request, celula_id: IdDoBanco, acao: str = Form(""),
                       valor: str = Form(""), csrf: str = Form("")):
        bloqueio = c.checar_escrita(request, csrf)
        if bloqueio:
            return bloqueio
        if not leitura.existe():
            return c.sem_banco(request)
        cel = leitura.celula_matriz(celula_id)
        if cel is None:
            return c.erro(request, 404, "Célula não encontrada", f"Não existe a célula nº {celula_id}.")
        revisor = _revisor_da_requisicao(request)
        _, erros = c.escrever(lambda repo: repo.revisar_celula_matriz(celula_id, acao, valor, revisor))
        if erros:
            return _render_celula(request, cel, status=400, erros=erros, valor_form=valor)
        q = _query_filtro(*_ler_filtros(request, _ver_nomes(request)))
        destino = f"/literatura/matriz/celulas/{celula_id}?ok=1&{q[1:]}" if q else f"/literatura/matriz/celulas/{celula_id}?ok=1"
        return RedirectResponse(destino, status_code=303)

    @app.post("/literatura/matriz/colunas")
    def criar_coluna(request: Request, rotulo: str = Form(""), instrucao: str = Form(""), csrf: str = Form("")):
        bloqueio = c.checar_escrita(request, csrf)
        if bloqueio:
            return bloqueio
        if not leitura.existe():
            return c.sem_banco(request)
        revisor = _revisor_da_requisicao(request)

        def _gravar(repo):
            repo.garantir_colunas_fixas(list(contexto.colunas_matriz_fixas))
            existentes = {col["coluna_id"] for col in repo.colunas_matriz(so_ativas=False)}
            cid, erros_val = validar_nova_coluna(rotulo, instrucao, existentes)
            if erros_val:
                return erros_val
            repo.criar_coluna_matriz(cid, rotulo.strip(), instrucao.strip(), revisor)
            return []

        try:
            erros = c.escrever(_gravar)
        except ValueError as exc:
            erros = [str(exc)]
        if erros:
            return _render_matriz(
                request, leitura.matriz_literatura(), status=400,
                erros=erros, rotulo=rotulo, instrucao=instrucao,
            )
        q = _query_filtro(*_ler_filtros(request, _ver_nomes(request)))
        destino = f"/literatura/matriz?ok=coluna&{q[1:]}" if q else "/literatura/matriz?ok=coluna"
        return RedirectResponse(destino, status_code=303)

    @app.post("/literatura/artigos/{artigo_id}/pdf")
    async def enviar_pdf(request: Request, artigo_id: IdDoBanco):
        tam = request.headers.get("content-length", "").strip()
        if not re.fullmatch(r"[0-9]+", tam):
            return c.erro(request, 400, "PDF não registrado", "O envio precisa declarar o tamanho do arquivo.")
        sem_zeros = tam.lstrip("0") or "0"
        if len(sem_zeros) > len(str(LIMITE_CORPO_ENVIO)) or int(sem_zeros) > LIMITE_CORPO_ENVIO:
            return c.erro(request, 400, "PDF não registrado", "O arquivo passa de 20 MB.")
        form = await request.form(max_files=1, max_fields=5)
        raw_csrf = form.get("csrf")
        csrf = raw_csrf if isinstance(raw_csrf, str) else ""
        arquivo = form.get("arquivo")
        bloqueio = c.checar_escrita(request, csrf)
        if bloqueio:
            return bloqueio
        if not leitura.existe():
            return c.sem_banco(request)
        if leitura.artigo(artigo_id) is None:
            return c.erro(request, 404, "Artigo não encontrado", f"Não existe o artigo nº {artigo_id} nas buscas do relatório.")
        if not contexto.brutos_aqui:
            return c.erro(request, 400, "PDF não registrado", "O envio de PDF só funciona no computador da coleta.")
        if c.extrator_pdf is None:
            return c.erro(request, 400, "PDF não registrado", "O envio de PDF não está configurado neste painel.")
        if arquivo is None or not getattr(arquivo, "filename", None):
            return c.erro(request, 400, "PDF não registrado", "Escolha um arquivo PDF.")
        conteudo = arquivo.file.read(20_000_001)
        if not conteudo:
            return c.erro(request, 400, "PDF não registrado", "Escolha um arquivo PDF.")
        if len(conteudo) > 20_000_000:
            return c.erro(request, 400, "PDF não registrado", "O arquivo passa de 20 MB.")

        revisor = _revisor_da_requisicao(request)

        def _gravar(repo):
            repo.garantir_colunas_fixas(list(contexto.colunas_matriz_fixas))
            return registrar_documento(
                repo, c.bruto, c.extrator_pdf, artigo_id, conteudo, "envio", enviado_por=revisor)

        try:
            res = c.escrever(_gravar)
        except ValueError as exc:
            return c.erro(request, 400, "PDF não registrado", str(exc))
        flag = "novo" if res["novo"] else "existente"
        base = c.query_triagem(request)
        qs = f"{base}&documento={flag}" if base else f"documento={flag}"
        return RedirectResponse(f"/literatura/artigos/{artigo_id}?{qs}#matriz", status_code=303)

    @app.post("/literatura/artigos/{artigo_id}/doi")
    async def guardar_doi(request: Request, artigo_id: IdDoBanco):
        form = await request.form(max_fields=5)
        raw_csrf = form.get("csrf")
        csrf = raw_csrf if isinstance(raw_csrf, str) else ""
        bloqueio = c.checar_escrita(request, csrf)
        if bloqueio:
            return bloqueio
        if not leitura.existe():
            return c.sem_banco(request)
        if leitura.artigo(artigo_id) is None:
            return c.erro(request, 404, "Artigo não encontrado", f"Não existe o artigo nº {artigo_id} nas buscas do relatório.")
        agora = datetime.now(timezone.utc).isoformat()
        revisor = _revisor_da_requisicao(request)
        doi = form.get("doi")
        try:
            c.escrever(lambda repo: repo.salvar_doi_informado(artigo_id, doi, revisor, agora))
        except ValueError as exc:
            return c.erro(request, 400, "DOI não registrado", str(exc))
        base = c.query_triagem(request)
        qs = f"{base}&doi=salvo" if base else "doi=salvo"
        return RedirectResponse(f"/literatura/artigos/{artigo_id}?{qs}#matriz", status_code=303)

    @app.get("/literatura/artigos/{artigo_id}/documento.pdf")
    def documento_pdf_antigo(request: Request, artigo_id: IdDoBanco):
        return RedirectResponse(f"/literatura/artigos/{artigo_id}/artigo-{artigo_id}.pdf", status_code=308)

    @app.get("/literatura/artigos/{artigo_id}/artigo-{nome_id}.pdf")
    def documento_pdf_artigo(request: Request, artigo_id: IdDoBanco, nome_id: str):
        aviso = "O arquivo do PDF não está disponível neste painel."
        if nome_id != str(artigo_id):
            return c.erro(request, 404, "PDF não encontrado", "Este artigo não tem PDF registrado.")
        if not leitura.existe():
            return c.sem_banco(request)
        caminho = leitura.pdf_do_artigo(artigo_id)
        if caminho is None:
            return c.erro(request, 404, "PDF não encontrado", "Este artigo não tem PDF registrado.")
        if not isinstance(caminho, str) or not caminho.strip():
            logging.getLogger(__name__).warning("PDF do artigo %s não lido: caminho inválido: %r", artigo_id, caminho)
            return c.erro(request, 404, "PDF não encontrado", aviso)
        try:
            dados = c.bruto.ler(caminho)
        except (OSError, ValueError, ErroArmazenamento) as exc:
            logging.getLogger(__name__).warning(
                "PDF do artigo %s não lido: %s: %s", artigo_id, type(exc).__name__, exc
            )
            return c.erro(request, 404, "PDF não encontrado", aviso)
        return Response(dados, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="artigo-{artigo_id}.pdf"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/literatura/matriz/pdfs", response_class=HTMLResponse)
    def pagina_enviar_pdfs_lote(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        return c.pagina(
            request,
            "matriz_pdfs.html",
            motivo=_motivo_sem_envio_lote(c),
            resultado=None,
        )

    @app.post("/literatura/matriz/pdfs")
    async def enviar_pdfs_lote(request: Request):
        tam = request.headers.get("content-length", "").strip()
        if not re.fullmatch(r"[0-9]+", tam):
            return c.erro(request, 400, "PDFs não registrados", "O envio precisa declarar o tamanho do arquivo.")
        sem_zeros = tam.lstrip("0") or "0"
        if len(sem_zeros) > len(str(LIMITE_CORPO_LOTE)) or int(sem_zeros) > LIMITE_CORPO_LOTE:
            return c.erro(request, 400, "PDFs não registrados", "O lote passa de 400 MB; envie menos arquivos por vez.")
        try:
            form = await request.form(max_files=MAX_ARQUIVOS_LOTE, max_fields=5)
        except StarletteHTTPException:
            return c.erro(
                request,
                400,
                "PDFs não registrados",
                "Não foi possível ler o envio: confira os arquivos e envie no máximo 20 por vez.",
            )
        raw_csrf = form.get("csrf")
        csrf = raw_csrf if isinstance(raw_csrf, str) else ""
        bloqueio = c.checar_escrita(request, csrf)
        if bloqueio:
            return bloqueio
        if not leitura.existe():
            return c.sem_banco(request)
        motivo = _motivo_sem_envio_lote(c)
        if motivo:
            return c.erro(request, 400, "PDFs não registrados", motivo)
        arquivos = [v for v in form.getlist("arquivos") if not isinstance(v, str) and getattr(v, "filename", None)]
        if not arquivos:
            return c.erro(request, 400, "PDFs não registrados", "Escolha ao menos um arquivo PDF.")

        revisor = _revisor_da_requisicao(request)
        itens = [(arq.filename, arq.size, arq.file.read) for arq in arquivos]

        def _gravar(repo):
            repo.garantir_colunas_fixas(list(contexto.colunas_matriz_fixas))
            return registrar_lote(repo, c.bruto, c.extrator_pdf, itens, revisor)

        resultado = c.escrever(_gravar)
        return c.pagina(request, "matriz_pdfs.html", motivo=None, resultado=resultado)

    @app.get("/literatura/matriz/pendentes", response_class=HTMLResponse)
    def pagina_pendentes_matriz(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        brutos = matriz_app.pendentes_de_documento(leitura)
        linhas = []
        for item in brutos:
            aid = item["artigo_id"]
            titulo = item.get("titulo")
            titulo_exibido = (
                fmt.titulo_artigo(titulo.strip())
                if isinstance(titulo, str) and titulo.strip() != ""
                else f"Artigo nº {aid}"
            ) or f"Artigo nº {aid}"
            link = item.get("link")
            fonte = link if isinstance(link, str) and link.lower().startswith(("http://", "https://")) else None
            tentativa = item.get("tentativa")
            data = fmt.data_hora(tentativa.get("requisitado_em")) if tentativa is not None else "—"
            linhas.append({
                "artigo_id": aid,
                "titulo": titulo_exibido,
                "fonte": fonte,
                "data": data,
                "resultado": rotulos.motivo_pendente(tentativa),
            })
        return c.pagina(
            request,
            "matriz_pendentes.html",
            linhas=linhas,
            motivo_envio=_motivo_sem_envio_lote(c),
        )

    @app.get("/literatura/matriz/pendentes.xlsx")
    def matriz_pendentes_xlsx(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        conteudo = exportacao.planilha_pendentes(matriz_app.pendentes_de_documento(leitura))
        prefixo = "" if contexto.banco == "real" else f"{contexto.banco}_"
        nome = f"{prefixo}matriz_pendentes.xlsx"
        return Response(
            conteudo,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{nome}"', "Cache-Control": "no-store"},
        )
