"""Página "Nova execução paga": formulários da busca acadêmica e de literatura, tetos e motivo de bloqueio."""

from datetime import datetime, timezone

from fastapi import Request

from aplicacao.execucao_paga_painel import limite_mensal_efetivo
from dominio import autenticacao, execucao_paga


def _sem_cache(resposta):
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


def _formatar_teto(valor) -> str:
    return execucao_paga.formatar_usd(valor) if execucao_paga.valor_usd_valido(valor) else "não configurado"


def registrar(c) -> None:
    if not c.contexto.autenticacao:
        return

    @c.app.get("/execucoes-pagas/nova")
    def execucao_paga_nova_view(request: Request):
        if c.contexto.banco != "vies" or c.contexto.execucao_paga is None:
            return _sem_cache(c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel."))

        cfg = c.contexto.execucao_paga
        usuario = request.state.usuario
        agora = datetime.now(timezone.utc)

        if cfg.chave_geral is not True:
            motivo = execucao_paga.M_DESLIGADO
            limite = None
        else:
            try:
                concessao = c.contas.concessao_execucao_paga(usuario["usuario_id"], "vies")
            except autenticacao.ContasOcupadas:
                return _sem_cache(c.contas_ocupadas(request))
            estado = execucao_paga.estado_concessao(concessao, True, agora)
            motivo = execucao_paga.motivo_da_concessao(estado)
            limite = (
                limite_mensal_efetivo(concessao["limite_mensal_usd"], cfg.teto_mensal_por_pessoa_usd)
                if motivo is None
                else None
            )

        opcoes = c.contexto.opcoes_busca_geral
        contagem_conj: dict[str, int] = {}
        for k_conj in c.contexto.conjunto_da_consulta.values():
            contagem_conj[k_conj] = contagem_conj.get(k_conj, 0) + 1
        conjuntos = [
            {"codigo": k, "n": contagem_conj.get(k, 0)}
            for k in (opcoes.conjuntos if opcoes is not None else ())
        ]
        termos_ids = opcoes.termos_por_banco.get("vies", ()) if opcoes is not None else ()
        max_paginas = opcoes.max_paginas if opcoes is not None else 0

        return _sem_cache(
            c.pagina(
                request,
                "execucao_paga_nova.html",
                motivo=motivo,
                teto_execucao=_formatar_teto(cfg.teto_execucao_usd),
                teto_mensal=_formatar_teto(cfg.teto_mensal_global_usd),
                limite_texto=execucao_paga.formatar_usd(limite) if limite is not None else None,
                termos_ids=termos_ids,
                max_paginas=max_paginas,
                conjuntos=conjuntos,
            )
        )
