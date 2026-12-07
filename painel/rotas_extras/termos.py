"""Rotas da página Termos, resultados por termo e edição do cadastro do banco vies."""
from datetime import datetime, timezone

from fastapi import Request
from fastapi.responses import RedirectResponse

from dominio.erros import ErroCadastroTermos


def _checar_vies(c, request: Request):
    if c.contexto.banco != "vies":
        return c.erro(request, 404, "Página não encontrada", "A página Termos existe só no banco vies.")
    return None


def _checar_banco(c, request: Request):
    erro = _checar_vies(c, request)
    if erro is not None:
        return erro
    if not c.leitura.existe():
        return c.sem_banco(request)
    return None


def _usuario(request: Request) -> str:
    return (getattr(request.state, "usuario", None) or {}).get("login") or "painel"


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat()


def _texto_do_termo(c, codigo: str) -> tuple[str | None, bool]:
    termos, _ = c.leitura.cadastro_termos()
    texto = {t.id: t.texto for t in termos}.get(codigo)
    if texto is not None:
        return texto, True
    return c.leitura.termos_temporarios().get(codigo), False


def registrar(c):
    """Registra as rotas de leitura e edição de `/termos` no painel."""

    @c.app.get("/termos")
    def termos_view(request: Request):
        erro = _checar_banco(c, request)
        if erro is not None:
            return erro

        termos, conjuntos = c.leitura.cadastro_termos()
        temporarios = c.leitura.termos_temporarios()
        contagens = c.leitura.contagens_por_termo()
        totais = c.leitura.totais_por_conjunto()
        dispensadas_por_codigo = c.leitura.consultas_dispensadas()
        livres = {cod: texto for cod, texto in temporarios.items() if cod not in dispensadas_por_codigo}
        dispensadas = [
            (cod, texto, dispensadas_por_codigo[cod]) for cod, texto in temporarios.items() if cod in dispensadas_por_codigo
        ]

        por_conjunto: dict[str, list] = {}
        for termo in termos:
            por_conjunto.setdefault(termo.conjunto, []).append(termo)

        return c.pagina(
            request,
            "termos.html",
            conjuntos=conjuntos,
            conjuntos_ativos=[cj for cj in conjuntos if not cj.arquivado],
            por_conjunto=por_conjunto,
            temporarios=temporarios,
            contagens=contagens,
            totais=totais,
            livres=livres,
            dispensadas=dispensadas,
            pode_editar=("editar_termos" in c.perms(request)),
        )

    @c.app.get("/termos/{codigo}")
    def termo_resultados_view(request: Request, codigo: str):
        erro = _checar_banco(c, request)
        if erro is not None:
            return erro

        texto, do_cadastro = _texto_do_termo(c, codigo)
        if texto is None:
            destino = c.leitura.promovido_de(codigo)
            if destino:
                return RedirectResponse(f"/termos/{destino}", status_code=303)
            return c.erro(
                request,
                404,
                "Termo não encontrado",
                "Nenhum termo do cadastro nem consulta livre tem este código.",
            )

        pode_editar = "editar_termos" in c.perms(request)
        pode_corrigir = pode_editar and do_cadastro and c.leitura.consulta_de_origem(codigo) is None
        pode_apagar = "apagar_resultados_termo" in c.perms(request) and not c.contexto.somente_leitura
        historico = c.leitura.historico_cadastro("termo", codigo) if do_cadastro else []
        ver_nomes = "ver_nomes_revisores" in c.perms(request)
        res = c.leitura.resultados_do_termo(codigo)
        return c.pagina(
            request,
            "termo_resultados.html",
            codigo=codigo,
            texto=texto,
            artigos=res["artigos"],
            referencias=res["referencias"],
            pode_editar=pode_editar,
            do_cadastro=do_cadastro,
            pode_corrigir=pode_corrigir,
            pode_apagar=pode_apagar,
            historico=historico,
            ver_nomes=ver_nomes,
        )

    async def _checar_escrita_vies(request: Request):
        erro = _checar_vies(c, request)
        if erro is not None:
            return None, erro
        form = await request.form()
        bloqueio = c.checar_escrita(request, form.get("csrf", ""))
        if bloqueio:
            return None, bloqueio
        if not c.leitura.existe():
            return None, c.sem_banco(request)
        return form, None

    @c.app.post("/termos/novo")
    async def criar_termo_view(request: Request):
        form, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro

        campos = {}
        for nome in ("conjunto", "texto"):
            vs = form.getlist(nome)
            if len(vs) != 1 or not isinstance(vs[0], str) or len(vs[0]) > 1000:
                return c.erro(request, 400, "Formulário inválido.", "Formulário inválido.")
            campos[nome] = vs[0]

        try:
            codigo = c.escrever(
                lambda repo: repo.criar_termo(campos["conjunto"], campos["texto"], _usuario(request), _agora())
            )
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Termo não gravado", str(e))
        return RedirectResponse(f"/termos/{codigo}", status_code=303)

    @c.app.post("/termos/novo-conjunto")
    async def criar_conjunto_view(request: Request):
        form, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro

        vs = form.getlist("descricao")
        if len(vs) != 1 or not isinstance(vs[0], str) or len(vs[0]) > 1000:
            return c.erro(request, 400, "Formulário inválido.", "Formulário inválido.")

        try:
            c.escrever(lambda repo: repo.criar_conjunto(vs[0], _usuario(request), _agora()))
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Conjunto não gravado", str(e))
        return RedirectResponse("/termos", status_code=303)

    async def _alterar_estado(request: Request, codigo: str, acao: str):
        _, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro
        try:
            c.escrever(
                lambda repo: getattr(repo, acao)(codigo, _usuario(request), _agora())
            )
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Termo não gravado", str(e))
        return RedirectResponse("/termos", status_code=303)

    @c.app.post("/termos/{codigo}/arquivar")
    async def arquivar_termo_view(request: Request, codigo: str):
        return await _alterar_estado(request, codigo, "arquivar_termo")

    @c.app.post("/termos/{codigo}/reativar")
    async def reativar_termo_view(request: Request, codigo: str):
        return await _alterar_estado(request, codigo, "reativar_termo")

    @c.app.post("/termos/{codigo}/corrigir")
    async def corrigir_termo_view(request: Request, codigo: str):
        form, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro

        vs = form.getlist("texto")
        if len(vs) != 1 or not isinstance(vs[0], str) or len(vs[0]) > 1000:
            return c.erro(request, 400, "Formulário inválido.", "Formulário inválido.")

        try:
            c.escrever(lambda repo: repo.corrigir_termo(codigo, vs[0], _usuario(request), _agora()))
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Termo não gravado", str(e))
        return RedirectResponse(f"/termos/{codigo}", status_code=303)

    @c.app.post("/termos/conjuntos/{nome}/descricao")
    async def corrigir_conjunto_view(request: Request, nome: str):
        form, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro

        vs = form.getlist("descricao")
        if len(vs) != 1 or not isinstance(vs[0], str) or len(vs[0]) > 1000:
            return c.erro(request, 400, "Formulário inválido.", "Formulário inválido.")

        try:
            c.escrever(lambda repo: repo.corrigir_conjunto(nome, vs[0], _usuario(request), _agora()))
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Conjunto não gravado", str(e))
        return RedirectResponse(f"/termos#conjunto-{nome}", status_code=303)

    async def _alterar_conjunto(request: Request, nome: str, acao: str, destino: str):
        _, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro
        try:
            c.escrever(lambda repo: getattr(repo, acao)(nome, _usuario(request), _agora()))
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Conjunto não gravado", str(e))
        return RedirectResponse(destino, status_code=303)

    @c.app.post("/termos/conjuntos/{nome}/arquivar")
    async def arquivar_conjunto_view(request: Request, nome: str):
        return await _alterar_conjunto(request, nome, "arquivar_conjunto", f"/termos#conjunto-{nome}")

    @c.app.post("/termos/conjuntos/{nome}/reativar")
    async def reativar_conjunto_view(request: Request, nome: str):
        return await _alterar_conjunto(request, nome, "reativar_conjunto", f"/termos#conjunto-{nome}")

    @c.app.post("/termos/conjuntos/{nome}/apagar")
    async def apagar_conjunto_view(request: Request, nome: str):
        return await _alterar_conjunto(request, nome, "apagar_conjunto", "/termos")

    @c.app.post("/termos/livres/{codigo}/dispensar")
    async def dispensar_consulta_view(request: Request, codigo: str):
        _, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro
        try:
            c.escrever(lambda repo: repo.dispensar_consulta(codigo, _usuario(request), _agora()))
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Consulta não gravada", str(e))
        return RedirectResponse("/termos#consultas-livres", status_code=303)

    @c.app.get("/termos/{codigo}/apagar-resultados")
    def apagar_resultados_previa_view(request: Request, codigo: str):
        erro = _checar_banco(c, request)
        if erro is not None:
            return erro
        if c.contexto.somente_leitura:
            return c.erro(
                request,
                403,
                "Modo somente leitura",
                "O painel foi iniciado com --somente-leitura; nenhuma decisão é gravada.",
            )

        repo = c.novo_repositorio()
        try:
            previa = repo.previa_remocao_termo(codigo)
        except ErroCadastroTermos as e:
            return c.erro(request, 404, "Termo não encontrado", str(e))
        finally:
            repo.fechar()

        texto, _ = _texto_do_termo(c, codigo)
        return c.pagina(
            request,
            "termo_apagar.html",
            codigo=codigo,
            texto=texto or "",
            previa=previa,
            promovidas=previa["codigos"][1:],
        )

    @c.app.post("/termos/{codigo}/apagar-resultados")
    async def apagar_resultados_confirmar_view(request: Request, codigo: str):
        form, erro = await _checar_escrita_vies(request)
        if erro is not None:
            return erro

        campos = {}
        for nome in ("assinatura", "confirmacao"):
            vs = form.getlist(nome)
            if len(vs) != 1 or not isinstance(vs[0], str) or len(vs[0]) > 100:
                return c.erro(request, 400, "Formulário inválido.", "Formulário inválido.")
            campos[nome] = vs[0]

        if campos["confirmacao"].strip() != codigo:
            return c.erro(
                request,
                400,
                "Resultados não apagados",
                "O código digitado não confere; nada foi apagado.",
            )

        try:
            c.escrever(
                lambda repo: repo.apagar_resultados_termo(codigo, campos["assinatura"], _usuario(request), _agora())
            )
        except ErroCadastroTermos as e:
            return c.erro(request, 400, "Resultados não apagados", str(e))
        return RedirectResponse(f"/termos/{codigo}", status_code=303)
