"""Página e JSON de acompanhamento em tempo real de um pedido de execução paga."""

from fastapi import Request
from fastapi.responses import JSONResponse

from painel import formatacao
from painel.rotas_extras import execucao_paga_nova

ROTULOS_ESTADO = {
    "aguardando_codigo": "Aguardando o código de confirmação",
    "confirmado": "Confirmada, esperando o início",
    "em_execucao": "Em execução",
    "concluido": "Concluída",
    "falhou": "Falhou",
    "expirado": "Expirada",
    "recusado": "Recusada",
}

_EM_ANDAMENTO = frozenset({"aguardando_codigo", "confirmado", "em_execucao"})
_INTERVALO_POLL_S = 5


def _nao_encontrada(c, request: Request):
    return execucao_paga_nova._sem_cache(
        c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel.")
    )


def _carregar_andamento(c, request: Request, pedido_id: str):
    if not c.contexto.tem_execucao_paga():
        return None, _nao_encontrada(c, request)

    pid = execucao_paga_nova._inteiro_canonico(pedido_id)
    if pid is None:
        return None, _nao_encontrada(c, request)

    repo = c.novo_repositorio()
    try:
        pedido = repo.pedido_execucao_paga(pid)
    finally:
        repo.fechar()

    if pedido is None:
        return None, _nao_encontrada(c, request)

    usuario = request.state.usuario
    perms = c.perms(request)
    eh_dono = pedido["usuario_id"] == usuario["usuario_id"]
    if not eh_dono and "ver_chamadas" not in perms:
        return None, _nao_encontrada(c, request)

    agregado = c.leitura.andamento_da_execucao(pedido["run_id"])
    ver_custo = eh_dono or "ver_custos" in perms
    estado = pedido["estado"]
    terminado = estado not in _EM_ANDAMENTO
    dados = {
        "estado": estado,
        "estado_rotulo": ROTULOS_ESTADO.get(estado, estado),
        "terminado": terminado,
        "chamadas": agregado["chamadas"],
        "com_erro": agregado["com_erro"],
        "custo_usd": agregado["custo_usd"] if ver_custo else None,
        "ultima_chamada_em": agregado["ultima_chamada_em"],
        "proxima_em_s": None if terminado else _INTERVALO_POLL_S,
        "custo_texto": formatacao.moeda_usd(agregado["custo_usd"]) if ver_custo else None,
        "ultima_chamada_texto": formatacao.data_hora(agregado["ultima_chamada_em"]),
    }
    return (pid, dados, pedido["run_id"]), None


def registrar(c) -> None:
    if not c.contexto.autenticacao:
        return

    @c.app.get("/execucoes-pagas/pedidos/{pedido_id}")
    def execucao_paga_andamento_pagina(request: Request, pedido_id: str):
        resultado, erro = _carregar_andamento(c, request, pedido_id)
        if erro is not None:
            return erro
        pid, dados, run_id = resultado
        return execucao_paga_nova._sem_cache(
            c.pagina(
                request,
                "execucao_paga_andamento.html",
                pedido_id=pid,
                run_id=run_id,
                ver_custos_do_pedido=(dados["custo_usd"] is not None),
                **dados,
            )
        )

    @c.app.get("/execucoes-pagas/pedidos/{pedido_id}/andamento")
    def execucao_paga_andamento_json(request: Request, pedido_id: str):
        resultado, erro = _carregar_andamento(c, request, pedido_id)
        if erro is not None:
            return erro
        _, dados, _ = resultado
        return execucao_paga_nova._sem_cache(JSONResponse(dados))
