"""Serviço da página Executar: prévia, criação de pedido pago e confirmação com disparo."""
from dataclasses import dataclass

from dominio import autenticacao, execucao_paga
from dominio.erros import ErroDisparo


@dataclass(frozen=True)
class ConfigExecucaoPaga:
    """Limites e chave geral configurados para execuções pagas pelo painel."""

    chave_geral: object
    teto_execucao_usd: object
    teto_mensal_global_usd: object
    teto_mensal_por_pessoa_usd: object


@dataclass(frozen=True)
class Previa:
    """Resultado da avaliação de um pedido pago antes da confirmação por código."""

    argumentos: tuple[str, ...]
    chamadas_maximas: int | None
    estimativa_usd: float | None
    limite_usuario_usd: float | None
    uso_usuario_usd: float | None
    uso_pesquisa_usd: float | None
    motivos: tuple[str, ...]
    pedido_id: int | None
    codigo: str | None


@dataclass(frozen=True)
class Confirmacao:
    """Resultado da confirmação por código e disparo da coleta."""

    resultado: str
    motivos: tuple[str, ...]
    operacao: str | None


def limite_mensal_efetivo(limite_concessao_usd, teto_mensal_por_pessoa_usd):
    """Menor valor entre a concessão individual e o teto por pessoa, ou `None` se algum for inválido."""
    if not (
        execucao_paga.valor_usd_valido(limite_concessao_usd)
        and execucao_paga.valor_usd_valido(teto_mensal_por_pessoa_usd)
    ):
        return None
    return min(limite_concessao_usd, teto_mensal_por_pessoa_usd)


def preparar_previa(
    repo,
    *,
    argumentos,
    estimar,
    config: ConfigExecucaoPaga,
    usuario_id,
    login,
    estado_concessao,
    limite_concessao_usd,
    agora,
    gerar_codigo,
    gerar_sal,
    versao_cadastro=None,
) -> Previa:
    """Avalia uma coleta paga e cria o pedido com código apenas quando todas as regras permitem."""
    if autenticacao.ler_instante(agora) is None:
        raise ValueError("agora precisa ter fuso horário")
    if isinstance(usuario_id, bool) or not isinstance(usuario_id, int) or not (1 <= usuario_id <= 9223372036854775807):
        raise ValueError("usuario_id inválido")

    args_copia = list(argumentos)
    args_tupla = tuple(args_copia)
    limite = limite_mensal_efetivo(limite_concessao_usd, config.teto_mensal_por_pessoa_usd)
    try:
        estimativa = estimar(args_copia)
    except ValueError as e:
        return Previa(
            argumentos=args_tupla,
            chamadas_maximas=None,
            estimativa_usd=None,
            limite_usuario_usd=limite,
            uso_usuario_usd=None,
            uso_pesquisa_usd=None,
            motivos=(str(e),),
            pedido_id=None,
            codigo=None,
        )

    try:
        uso = repo.uso_mensal_execucao_paga(banco="vies", usuario_id=usuario_id, agora=agora)
    except ValueError:
        return Previa(
            argumentos=args_tupla,
            chamadas_maximas=estimativa.chamadas_maximas,
            estimativa_usd=estimativa.custo_maximo_usd,
            limite_usuario_usd=limite,
            uso_usuario_usd=None,
            uso_pesquisa_usd=None,
            motivos=(execucao_paga.M_VALOR_INVALIDO,),
            pedido_id=None,
            codigo=None,
        )

    andamento = repo.execucao_paga_em_andamento(banco="vies")
    av = execucao_paga.avaliar_pedido(
        chave_geral=config.chave_geral,
        banco="vies",
        estado=estado_concessao,
        estimativa_usd=estimativa.custo_maximo_usd,
        teto_execucao_usd=config.teto_execucao_usd,
        limite_mensal_usuario_usd=limite,
        teto_mensal_global_usd=config.teto_mensal_global_usd,
        usado_mes_usuario_usd=uso["usuario_usd"],
        usado_mes_global_usd=uso["pesquisa_usd"],
        execucao_em_andamento=andamento,
    )
    if not av.permitido:
        return Previa(
            argumentos=args_tupla,
            chamadas_maximas=estimativa.chamadas_maximas,
            estimativa_usd=estimativa.custo_maximo_usd,
            limite_usuario_usd=limite,
            uso_usuario_usd=uso["usuario_usd"],
            uso_pesquisa_usd=uso["pesquisa_usd"],
            motivos=av.motivos,
            pedido_id=None,
            codigo=None,
        )

    codigo = gerar_codigo()
    sal = gerar_sal()
    pedido_id = repo.criar_pedido_execucao_paga(
        usuario_id=usuario_id,
        login=login,
        banco="vies",
        argumentos=list(args_tupla),
        estimativa_usd=estimativa.custo_maximo_usd,
        codigo=codigo,
        codigo_sal=sal,
        agora=agora,
        versao_cadastro=versao_cadastro,
    )
    return Previa(
        argumentos=args_tupla,
        chamadas_maximas=estimativa.chamadas_maximas,
        estimativa_usd=estimativa.custo_maximo_usd,
        limite_usuario_usd=limite,
        uso_usuario_usd=uso["usuario_usd"],
        uso_pesquisa_usd=uso["pesquisa_usd"],
        motivos=(),
        pedido_id=pedido_id,
        codigo=codigo,
    )


def confirmar_e_disparar(
    repo,
    executor,
    *,
    pedido_id,
    usuario_id,
    digitado,
    agora,
    config: ConfigExecucaoPaga,
    estado_concessao,
    limite_concessao_usd,
) -> Confirmacao:
    """Confirma o pedido pelo código e dispara `executar-pedido` quando autorizado."""
    r = repo.confirmar_pedido_execucao_paga(
        pedido_id=pedido_id,
        usuario_id=usuario_id,
        digitado=digitado,
        agora=agora,
        chave_geral=config.chave_geral,
        estado_concessao=estado_concessao,
        teto_execucao_usd=config.teto_execucao_usd,
        limite_mensal_usuario_usd=limite_mensal_efetivo(
            limite_concessao_usd, config.teto_mensal_por_pessoa_usd
        ),
        teto_mensal_global_usd=config.teto_mensal_global_usd,
    )
    if r["resultado"] != "confirmado":
        return Confirmacao(r["resultado"], tuple(r["motivos"]), None)

    try:
        operacao = executor.disparar(["executar-pedido", "--pedido", str(pedido_id)])
    except ErroDisparo as e:
        if e.talvez_iniciado:
            return Confirmacao("incerto", (execucao_paga.M_DISPARO_INCERTO,), None)
        texto = str(e)
        detalhe = texto if texto.strip() else type(e).__name__
        try:
            repo.falhar_pedido_confirmado_execucao_paga(
                pedido_id=pedido_id, detalhe=detalhe, agora=agora
            )
        except BaseException:
            raise e from None
        return Confirmacao("falhou", (execucao_paga.M_DISPARO_FALHOU,), None)
    return Confirmacao("disparado", (), operacao)
