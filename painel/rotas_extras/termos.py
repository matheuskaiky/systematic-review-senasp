"""Rota da página Termos do banco vies (somente leitura)."""
from fastapi import Request


def registrar(c):
    """Registra `GET /termos` no painel."""

    @c.app.get("/termos")
    def termos_view(request: Request):
        if c.contexto.banco != "vies":
            return c.erro(request, 404, "Página não encontrada", "A página Termos existe só no banco vies.")
        if not c.leitura.existe():
            return c.sem_banco(request)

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
