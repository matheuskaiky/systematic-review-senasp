"""Página técnica da execução (UX-57, auditoria): as métricas com nome e unidade e os contadores da etapa.
Funções puras: os números e as moedas vêm de `painel.formatacao`, chamados na hora (para que o formato seja um só)."""
import math

from painel import formatacao as fmt

MAXIMO_CONTAGEM = 10 ** 15


def _contagem(d, chave):
    """Uma contagem válida: inteiro (não booleano) de 0 a 10**15; o resto vira None."""
    v = d.get(chave)
    return v if type(v) is int and 0 <= v <= MAXIMO_CONTAGEM else None


def _numero(d, chave):
    """Um número válido (inteiro ou decimal, não booleano, finito e não negativo); o resto vira None."""
    v = d.get(chave)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v if v >= 0 else None


def _texto_contagem(v):
    return "—" if v is None else fmt.numero(v)


def _segundos(iniciado_em, finalizado_em):
    """Os segundos entre as duas datas; None quando alguma não lê ou elas não são comparáveis."""
    a, b = fmt._data(iniciado_em), fmt._data(finalizado_em)
    if a is None or b is None:
        return None
    try:
        return (b - a).total_seconds()
    except TypeError:
        return None


def metricas(m, iniciado_em, finalizado_em, ver_custos) -> list[tuple[str, str]]:
    """As linhas de Métricas da execução. Valor inválido ou ausente vira "—"; o custo só entra com ver_custos."""
    d = m if isinstance(m, dict) else {}
    chamadas = _contagem(d, "chamadas")
    sucesso = _contagem(d, "sucesso")
    falhas = _contagem(d, "falhas")
    linhas = [
        ("Chamadas", _texto_contagem(chamadas)),
        ("Com sucesso", "—" if sucesso is None or chamadas is None else f"{fmt.numero(sucesso)} ({fmt.pct(sucesso, chamadas)})"),
        ("Com falha", "—" if falhas is None or chamadas is None else f"{fmt.numero(falhas)} ({fmt.pct(falhas, chamadas)})"),
    ]
    if not (_contagem(d, "tokens_entrada") == 0 and _contagem(d, "tokens_saida") == 0):
        linhas.extend([
            ("Tokens de entrada", _texto_contagem(_contagem(d, "tokens_entrada"))),
            ("Tokens de saída", _texto_contagem(_contagem(d, "tokens_saida"))),
        ])
    latencia = _numero(d, "latencia_media_ms")
    linhas.append(("Latência média", "—" if latencia is None else f"{fmt.numero(round(latencia))} ms"))
    linhas.append(("Duração", fmt.duracao(iniciado_em, finalizado_em)))
    segundos = _segundos(iniciado_em, finalizado_em)
    vazao = "—"
    if chamadas is not None and segundos is not None and segundos >= 1:
        vazao = fmt.decimal(chamadas / (segundos / 60), 1)
    linhas.append(("Chamadas por minuto", vazao))
    if ver_custos:
        custo = _numero(d, "custo_usd")
        media = "—" if custo is None or chamadas is None or chamadas < 1 else fmt.moeda_usd(custo / chamadas)
        linhas.append(("Custo", "—" if custo is None else fmt.moeda_usd(custo)))
        linhas.append(("Custo médio por chamada", media))
    return linhas


def contador(valor) -> str:
    """O valor de um contador da etapa: inteiro quando é inteiro, decimal com 2 casas quando não é; o inválido vira "—"."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return "—"
    if isinstance(valor, float) and not math.isfinite(valor):
        return "—"
    if abs(valor) > MAXIMO_CONTAGEM:
        return "—"
    if float(valor).is_integer():
        return fmt.numero(int(valor))
    return fmt.decimal(valor, 2)


def com_tokens(linhas) -> bool:
    """True quando alguma etapa usou tokens: entrada ou saída lida por `_contagem` como inteiro positivo."""
    if not isinstance(linhas, list):
        return False
    for linha in linhas:
        if isinstance(linha, dict) and any((_contagem(linha, c) or 0) > 0 for c in ("tokens_entrada", "tokens_saida")):
            return True
    return False


def contadores(linhas, ver_custos) -> list[tuple[str, str]]:
    """Os contadores da etapa, em ordem de chave; sem ver_custos, saem os que têm "custo" na chave."""
    saida = []
    for linha in linhas or []:
        if not isinstance(linha, dict):
            continue
        chave = linha.get("chave")
        if not isinstance(chave, str) or not chave.strip():
            continue
        if not ver_custos and "custo" in chave:
            continue
        saida.append((chave, contador(linha.get("valor"))))
    return sorted(saida, key=lambda par: par[0])
