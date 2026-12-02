"""Página "Custos das execuções pagas": resumo mensal por pessoa e lista dos pedidos do mês."""

from datetime import datetime, timezone

from fastapi import Request

from dominio import autenticacao, execucao_paga

_MESES = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
_ESTADOS_ROTULOS = {
    "confirmado": "Confirmado",
    "em_execucao": "Em execução",
    "concluido": "Concluído",
    "falhou": "Falhou",
}


def _sem_cache(resposta):
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


def registrar(c) -> None:
    if not c.contexto.autenticacao:
        return

    @c.app.get("/execucoes-pagas/custos")
    def custos_execucao_paga_view(request: Request):
        if c.contexto.banco != "vies":
            return _sem_cache(c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel."))

        usuario = request.state.usuario
        admin = usuario["grupo"] == autenticacao.GRUPO_ADMIN
        agora_dt = datetime.now(timezone.utc)
        agora_iso = agora_dt.isoformat()
        local = agora_dt.astimezone(execucao_paga.FUSO_DO_MES)
        mes_texto = f"{_MESES[local.month - 1]} de {local.year}"

        repo = c.novo_repositorio()
        try:
            resumo = repo.resumo_mensal_execucao_paga(banco="vies", agora=agora_iso)
            pedidos = repo.pedidos_do_mes_execucao_paga(
                banco="vies",
                agora=agora_iso,
                usuario_id=None if admin else usuario["usuario_id"],
            )
        except ValueError:
            return _sem_cache(
                c.erro(
                    request,
                    500,
                    "Custos indisponíveis",
                    "Há um valor de custo fora do formato no banco de dados; nada foi somado.",
                )
            )
        finally:
            repo.fechar()

        if not admin:
            resumo = [r for r in resumo if r["usuario_id"] == usuario["usuario_id"]]

        resumo_linhas = []
        for r in resumo:
            try:
                concessao = c.contas.concessao_execucao_paga(r["usuario_id"], "vies")
            except autenticacao.ContasOcupadas:
                return _sem_cache(c.contas_ocupadas(request))
            limite = (
                execucao_paga.formatar_usd(concessao["limite_mensal_usd"])
                if (concessao is not None and concessao["revogada_em"] is None)
                else "—"
            )
            resumo_linhas.append(
                {
                    "login": r["login"],
                    "pedidos": r["pedidos"],
                    "reservado": execucao_paga.formatar_usd(r["reservado_usd"]),
                    "real": execucao_paga.formatar_usd(r["real_usd"]),
                    "limite": limite,
                    "sem_custo_real": r["sem_custo_real"],
                    "acima_da_estimativa": r["acima_da_estimativa"],
                }
            )

        pedidos_linhas = [
            {
                "pedido_id": p["pedido_id"],
                "login": p["login"],
                "situacao": _ESTADOS_ROTULOS.get(p["estado"], p["estado"]),
                "confirmado_em": p["confirmado_em"],
                "estimativa": execucao_paga.formatar_usd(p["estimativa_usd"]),
                "custo_real": (
                    execucao_paga.formatar_usd(p["custo_real_usd"])
                    if p["custo_real_usd"] is not None
                    else "—"
                ),
                "alerta": "Custo real acima da estimativa" if p["acima_da_estimativa"] else "",
            }
            for p in pedidos
        ]

        return _sem_cache(
            c.pagina(
                request,
                "custos_execucao_paga.html",
                mes_texto=mes_texto,
                admin=admin,
                resumo=resumo_linhas,
                pedidos=pedidos_linhas,
            )
        )
