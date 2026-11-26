"""Rotas do painel para a matriz de revisão de literatura (grade, célula, revisão, colunas, envio de PDF e planilha)."""
import re

from fastapi import Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from aplicacao import exportacao
from aplicacao.matriz import registrar_documento
from dominio import autenticacao
from dominio.matriz import validar_nova_coluna
from dominio.matriz import localizar_evidencia_matriz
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


def _filtrar_linhas(linhas, mostrar):
    """Filtra as linhas da grade/planilha entre todos os artigos ou só os triados por pessoas."""
    if mostrar == "triados":
        return "triados", [l for l in linhas if l.get("decisao_humana") in ("incluir", "excluir")]
    return "todos", linhas


def _query_filtro(request):
    """Sufixo de consulta do filtro ativo (`?mostrar=triados` ou `""`)."""
    mostrar, _ = _filtrar_linhas((), request.query_params.get("mostrar"))
    return "?mostrar=triados" if mostrar == "triados" else ""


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
            q=_query_filtro(request),
        )

    @app.get("/literatura/matriz", response_class=HTMLResponse)
    def matriz(request: Request):
        if not leitura.existe():
            return c.sem_banco(request)
        dados = leitura.matriz_literatura()
        colunas = _colunas_exibicao(dados["colunas"], contexto)
        mostrar, linhas = _filtrar_linhas(dados["linhas"], request.query_params.get("mostrar"))
        return c.pagina(
            request, "matriz.html",
            colunas=colunas, linhas=linhas, selo=selo_celula,
            mostrar=mostrar, q=_query_filtro(request), n_matriz=len(dados["linhas"]),
            n_fora=dados["n_fora"], n_sem_tipo=dados["n_sem_tipo"],
            ok=request.query_params.get("ok", ""), erros=[], rotulo="", instrucao="",
        )

    @app.get("/literatura/matriz.xlsx")
    def matriz_xlsx(request: Request):
        if not set(autenticacao.EXIGENCIAS_EXPORTACOES["/literatura/matriz.xlsx"]) <= c.perms(request):
            return c.erro(request, 403, "Sem permissão", "Seu grupo não tem permissão para esta página ou ação.")
        if not leitura.existe():
            return c.sem_banco(request)
        dados = leitura.matriz_literatura()
        colunas = _colunas_exibicao(dados["colunas"], contexto)
        _, linhas = _filtrar_linhas(dados["linhas"], request.query_params.get("mostrar"))
        conteudo = exportacao.planilha_matriz(colunas, linhas, _ver_nomes(request), selo_celula)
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
        q = _query_filtro(request)
        destino = f"/literatura/matriz/celulas/{celula_id}?ok=1&mostrar=triados" if q else f"/literatura/matriz/celulas/{celula_id}?ok=1"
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
            dados = leitura.matriz_literatura()
            colunas = _colunas_exibicao(dados["colunas"], contexto)
            mostrar, linhas = _filtrar_linhas(dados["linhas"], request.query_params.get("mostrar"))
            return c.pagina(
                request, "matriz.html", status=400,
                colunas=colunas, linhas=linhas, selo=selo_celula,
                mostrar=mostrar, q=_query_filtro(request), n_matriz=len(dados["linhas"]),
                n_fora=dados["n_fora"], n_sem_tipo=dados["n_sem_tipo"],
                ok="", erros=erros, rotulo=rotulo, instrucao=instrucao,
            )
        q = _query_filtro(request)
        destino = "/literatura/matriz?ok=coluna&mostrar=triados" if q else "/literatura/matriz?ok=coluna"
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
