"""Rotas da página Termos e dos resultados por termo do banco vies (somente leitura)."""
from fastapi import Request


def _checar_banco(c, request: Request):
    if c.contexto.banco != "vies":
        return c.erro(request, 404, "Página não encontrada", "A página Termos existe só no banco vies.")
    if not c.leitura.existe():
        return c.sem_banco(request)
    return None


def registrar(c):
    """Registra `GET /termos` e `GET /termos/{codigo}` no painel."""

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
            por_conjunto=por_conjunto,
            temporarios=temporarios,
            contagens=contagens,
        )

    @c.app.get("/termos/{codigo}")
    def termo_resultados_view(request: Request, codigo: str):
        erro = _checar_banco(c, request)
        if erro is not None:
            return erro

        termos, _ = c.leitura.cadastro_termos()
        texto = {t.id: t.texto for t in termos}.get(codigo)
        if texto is None:
            texto = c.leitura.termos_temporarios().get(codigo)
        if texto is None:
            return c.erro(
                request,
                404,
                "Termo não encontrado",
                "Nenhum termo do cadastro nem consulta livre tem este código.",
            )

        res = c.leitura.resultados_do_termo(codigo)
        return c.pagina(
            request,
            "termo_resultados.html",
            codigo=codigo,
            texto=texto,
            artigos=res["artigos"],
            referencias=res["referencias"],
        )
