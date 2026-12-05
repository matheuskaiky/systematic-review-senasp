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
            pode_editar=("editar_termos" in c.perms(request)),
        )

    @c.app.get("/termos/{codigo}")
    def termo_resultados_view(request: Request, codigo: str):
        erro = _checar_banco(c, request)
        if erro is not None:
            return erro

        termos, _ = c.leitura.cadastro_termos()
        texto = {t.id: t.texto for t in termos}.get(codigo)
        do_cadastro = texto is not None
        if not do_cadastro:
            texto = c.leitura.termos_temporarios().get(codigo)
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
