"""Regras puras das execuções pagas iniciadas pelo painel."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import hmac
import json
import math

from dominio.autenticacao import ler_instante

M_DESLIGADO = "As execuções pagas pelo painel estão desligadas na configuração."
M_BANCO = "Execuções pagas pelo painel não existem neste banco."
M_AUSENTE = "Você não tem permissão para executar chamadas pagas. Peça a um Administrador."
M_REVOGADA = "Sua permissão para executar chamadas pagas foi revogada."
M_VENCIDA = "Sua permissão para executar chamadas pagas venceu. Peça a um Administrador para renová-la."
M_INATIVO = "Esta conta está desativada."
M_TETO_NAO_CONFIGURADO = "Teto de gasto não configurado: nenhuma execução paga pode rodar."
M_SEM_ESTIMATIVA = "Não foi possível estimar o custo desta execução (preço não informado); nada foi executado."
M_VALOR_INVALIDO = "Valor de custo inválido; nada foi executado."
M_EM_ANDAMENTO = "Já há uma execução paga em andamento neste banco; espere ela terminar."
M_PEDIDO_INVALIDO = "Pedido inválido: use o número do pedido."
M_PEDIDO_INDISPONIVEL = "Este pedido não está confirmado para execução (ou já foi executado)."
M_COMANDO_ALTERADO = "O comando guardado no pedido não confere com o que foi confirmado; nada foi executado."
M_COMANDO_NAO_EXECUTADO = "O painel ainda não executa o comando {comando}; nada foi executado."
M_ARGUMENTOS_RECUSADOS = "Os argumentos do pedido não são aceitos pela linha de comando; nada foi executado."
M_NUVEM_SEM_PEDIDO = "No Job da nuvem só roda executar-pedido --pedido <n> (ou um comando com --simulado)."
M_CADASTRO_MUDOU = "O cadastro de termos mudou depois da prévia; gere uma nova prévia."
# Job administrativo do Cloud Run (D205): JOB_ADMINISTRATIVO com este valor exato libera so este comando no Job.
COMANDO_JOB_ADMINISTRATIVO = "pg-migrar"
M_JOB_ADMIN_SO_MIGRAR = "Este Job administrativo só roda pg-migrar; nada foi executado."
M_JOB_ADMIN_INVALIDO = "JOB_ADMINISTRATIVO inválido: o único valor aceito é pg-migrar; nada foi executado."
M_EXECUCAO_TERMINOU = "A execução terminou com o estado {estado}; o pedido foi marcado como falhou."
M_SEM_EXECUCAO = "Nenhuma execução foi criada; o pedido foi marcado como falhou."
M_CUSTO_ILEGIVEL = "Custo das chamadas ilegível no banco: vale a estimativa."
M_DISPARO_FALHOU = "Não foi possível iniciar a execução; o pedido foi marcado como falhou e nada foi executado."
M_DISPARO_INCERTO = "Não deu para saber se a execução começou; confira a página Execuções antes de fazer outro pedido."
M_TETO_PESQUISA = "A execução passaria do teto mensal da pesquisa."
PREFIXO_TETO_PESQUISA = "A execução passaria do teto mensal da pesquisa:"
COMANDOS_EXECUTAVEIS_POR_PEDIDO = ("academico", "buscar-literatura", "triar-escopo", "busca-web",
                                   "baixar", "classificar", "pipeline-uf", "matriz-buscar-documentos",
                                   "matriz-preencher", "indexar-embeddings")

ALFABETO_CODIGO = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
TAMANHO_CODIGO = 8
MAX_TENTATIVAS_CODIGO = 5
MINUTOS_VALIDADE_CODIGO = 10
MAX_VALOR_USD = 10 ** 9
FUSO_DO_MES = timezone(timedelta(hours=-3))
ESTADOS_COM_RESERVA = ("confirmado", "em_execucao")
ESTADOS_TERMINADOS = ("concluido", "falhou")

MENSAGENS_CODIGO = {
    "indisponivel": "Esta prévia não aceita mais código. Gere uma nova prévia.",
    "tentativas_esgotadas": "Tentativas esgotadas para esta prévia. Gere uma nova prévia.",
    "expirado": "O código expirou. Gere uma nova prévia.",
    "invalido": "Código incorreto.",
}

_BANCO_PERMITIDO = "vies"
_ESTADOS_PERMITIDOS = frozenset({"vigente", "vigente_sem_validade"})
_MENSAGEM_POR_ESTADO = {
    "revogada": M_REVOGADA,
    "vencida": M_VENCIDA,
    "usuario_inativo": M_INATIVO,
}
_CHAVES_CONCESSAO = ("banco", "valida_ate", "revogada_em")
_CHAVES_PEDIDO = ("estado", "codigo_sal", "codigo_sha256", "expira_em", "tentativas")
_HEX_MINUSCULO = frozenset("0123456789abcdef")


def _exigir_agora_com_fuso(agora) -> None:
    if not isinstance(agora, datetime) or agora.utcoffset() is None:
        raise ValueError("agora precisa ter fuso horário")


def valor_usd_valido(valor) -> bool:
    if isinstance(valor, bool):
        return False
    if isinstance(valor, int):
        return 0 <= valor <= MAX_VALOR_USD
    if isinstance(valor, float):
        return math.isfinite(valor) and 0 <= valor <= MAX_VALOR_USD
    return False


@dataclass(frozen=True)
class Avaliacao:
    """Resultado da avaliação de um pedido de execução paga."""

    permitido: bool
    motivos: tuple[str, ...]


def estado_concessao(concessao, usuario_ativo, agora) -> str:
    """Determina o estado da concessão individual de um usuário no instante informado."""
    _exigir_agora_com_fuso(agora)
    if usuario_ativo is not True:
        return "usuario_inativo"
    if not isinstance(concessao, dict) or not all(k in concessao for k in _CHAVES_CONCESSAO):
        return "ausente"
    if concessao["revogada_em"] is not None:
        return "revogada"
    if concessao["banco"] != _BANCO_PERMITIDO:
        return "ausente"
    valida_ate = concessao["valida_ate"]
    if valida_ate is None:
        return "vigente_sem_validade"
    if not isinstance(valida_ate, str):
        return "vencida"
    dt = ler_instante(valida_ate)
    if dt is None or dt.utcoffset() is None or dt <= agora:
        return "vencida"
    return "vigente"


def concessao_permite(estado) -> bool:
    """Indica se o estado da concessão autoriza execuções pagas."""
    return isinstance(estado, str) and estado in _ESTADOS_PERMITIDOS


def motivo_da_concessao(estado) -> str | None:
    """Devolve o motivo da recusa da concessão ou `None` quando ela autoriza execuções pagas."""
    if type(estado) is not str:
        return M_AUSENTE
    if concessao_permite(estado):
        return None
    return _MENSAGEM_POR_ESTADO.get(estado, M_AUSENTE)


def formatar_usd(valor) -> str:
    """Formata um valor numérico em dólares com quatro casas decimais e vírgula."""
    if not valor_usd_valido(valor):
        raise ValueError("valor de custo inválido")
    return "US$ " + format(Decimal(str(valor)), ".4f").replace(".", ",")


def avaliar_pedido(
    *,
    chave_geral,
    banco,
    estado,
    estimativa_usd,
    teto_execucao_usd,
    limite_mensal_usuario_usd,
    teto_mensal_global_usd,
    usado_mes_usuario_usd,
    usado_mes_global_usd,
    execucao_em_andamento,
) -> Avaliacao:
    """Avalia se um pedido de execução paga pode prosseguir segundo configuração, concessão e tetos."""
    if chave_geral is not True:
        return Avaliacao(False, (M_DESLIGADO,))
    if banco != _BANCO_PERMITIDO:
        return Avaliacao(False, (M_BANCO,))
    motivo = motivo_da_concessao(estado)
    if motivo is not None:
        return Avaliacao(False, (motivo,))
    if (
        teto_execucao_usd is None
        or limite_mensal_usuario_usd is None
        or teto_mensal_global_usd is None
    ):
        return Avaliacao(False, (M_TETO_NAO_CONFIGURADO,))
    if estimativa_usd is None:
        return Avaliacao(False, (M_SEM_ESTIMATIVA,))

    valores_monetarios = (
        estimativa_usd,
        teto_execucao_usd,
        limite_mensal_usuario_usd,
        teto_mensal_global_usd,
        usado_mes_usuario_usd,
        usado_mes_global_usd,
    )
    if not all(valor_usd_valido(v) for v in valores_monetarios):
        return Avaliacao(False, (M_VALOR_INVALIDO,))

    est = Decimal(str(estimativa_usd))
    teto_exec = Decimal(str(teto_execucao_usd))
    lim_usuario = Decimal(str(limite_mensal_usuario_usd))
    teto_global = Decimal(str(teto_mensal_global_usd))
    usado_usuario = Decimal(str(usado_mes_usuario_usd))
    usado_global = Decimal(str(usado_mes_global_usd))

    motivos: list[str] = []
    if est > teto_exec:
        motivos.append(
            f"A estimativa ({formatar_usd(estimativa_usd)}) passa do teto por execução ({formatar_usd(teto_execucao_usd)})."
        )
    if usado_usuario + est > lim_usuario:
        motivos.append(
            f"A execução passaria do seu teto mensal: já usado {formatar_usd(usado_mes_usuario_usd)} "
            f"de {formatar_usd(limite_mensal_usuario_usd)}; esta execução pode custar até {formatar_usd(estimativa_usd)}."
        )
    if usado_global + est > teto_global:
        motivos.append(
            f"{PREFIXO_TETO_PESQUISA} já usado {formatar_usd(usado_mes_global_usd)} "
            f"de {formatar_usd(teto_mensal_global_usd)}; esta execução pode custar até {formatar_usd(estimativa_usd)}."
        )
    if execucao_em_andamento is not False:
        motivos.append(M_EM_ANDAMENTO)

    resultado = tuple(motivos)
    return Avaliacao(permitido=(resultado == ()), motivos=resultado)


def motivos_para_quem_ve(motivos, ver_custos) -> tuple:
    """Oculta os valores do teto mensal da pesquisa para quem não tem a permissão `ver_custos`."""
    if ver_custos is True:
        return tuple(motivos)
    prefixo = PREFIXO_TETO_PESQUISA
    return tuple(M_TETO_PESQUISA if isinstance(m, str) and m.startswith(prefixo) else m for m in motivos)


def normalizar_codigo(texto) -> str | None:
    """Normaliza o código digitado removendo espaços e hífens e validando o alfabeto permitido."""
    if not isinstance(texto, str):
        return None
    limpo = texto.replace(" ", "").replace("-", "").strip()
    if not limpo.isascii():
        return None
    limpo = limpo.upper()
    if len(limpo) != TAMANHO_CODIGO or any(c not in ALFABETO_CODIGO for c in limpo):
        return None
    return limpo


def sha256_codigo(codigo: str, sal: str) -> str:
    """Calcula o resumo SHA-256 hexadecimal do código com o sal."""
    return hashlib.sha256(f"{sal}:{codigo}".encode("utf-8")).hexdigest()


def verificar_codigo(pedido, digitado, agora) -> str:
    """Verifica o código de confirmação de um pedido sem alterar o estado recebido."""
    _exigir_agora_com_fuso(agora)
    if not isinstance(pedido, dict) or not all(k in pedido for k in _CHAVES_PEDIDO):
        return "indisponivel"
    if pedido["estado"] != "aguardando_codigo":
        return "indisponivel"

    tentativas = pedido["tentativas"]
    if isinstance(tentativas, bool) or not isinstance(tentativas, int) or tentativas < 0 or tentativas >= MAX_TENTATIVAS_CODIGO:
        return "tentativas_esgotadas"

    expira_em = pedido["expira_em"]
    if not isinstance(expira_em, str):
        return "expirado"
    dt_exp = ler_instante(expira_em)
    if dt_exp is None or dt_exp.utcoffset() is None or agora >= dt_exp:
        return "expirado"

    codigo = normalizar_codigo(digitado)
    if codigo is None:
        return "invalido"

    sal = pedido["codigo_sal"]
    if not isinstance(sal, str) or sal == "" or not sal.isascii():
        return "invalido"

    sha_armazenado = pedido["codigo_sha256"]
    if (
        not isinstance(sha_armazenado, str)
        or len(sha_armazenado) != 64
        or not (set(sha_armazenado) <= _HEX_MINUSCULO)
    ):
        return "invalido"

    calculado = sha256_codigo(codigo, sal)
    return "ok" if hmac.compare_digest(calculado, sha_armazenado) else "invalido"


def limites_do_mes(agora) -> tuple[str, str]:
    """Retorna (início, fim) em UTC ISO-8601 do mês calendário de `agora` no fuso de Brasília (UTC-3)."""
    _exigir_agora_com_fuso(agora)
    try:
        local = agora.astimezone(FUSO_DO_MES)
    except OverflowError:
        raise ValueError("agora fora do intervalo suportado") from None
    if not (2000 <= local.year <= 9998):
        raise ValueError("agora fora do intervalo suportado")
    inicio_local = datetime(local.year, local.month, 1, tzinfo=FUSO_DO_MES)
    if local.month == 12:
        fim_local = datetime(local.year + 1, 1, 1, tzinfo=FUSO_DO_MES)
    else:
        fim_local = datetime(local.year, local.month + 1, 1, tzinfo=FUSO_DO_MES)
    return (
        inicio_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
        fim_local.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def comando_sha256(argumentos) -> str:
    """Calcula o resumo SHA-256 da lista exata de argumentos de um comando."""
    if not isinstance(argumentos, list) or not argumentos or not all(isinstance(a, str) for a in argumentos):
        raise ValueError("argumentos precisa ser uma lista não vazia de textos")
    if any("\x00" in a for a in argumentos):
        raise ValueError("argumentos precisa ser uma lista não vazia de textos")
    try:
        bruto = json.dumps(argumentos, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("argumentos precisa ser uma lista não vazia de textos") from None
    return hashlib.sha256(bruto).hexdigest()
