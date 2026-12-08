"""Regras de domínio dos vetores de embeddings."""
import hashlib
import json
import math

TOKENS_PREFIXO_POR_TEXTO = 8
# TODO(verificar): limite de tokens de entrada por texto do gemini-embedding-2 na documentação oficial
MAX_CARACTERES_TITULO = 500
MAX_CARACTERES_TEXTO = 6000
CAMPOS_DE_EMBEDDING = ("ficha", "titulo", "resumo", "trecho")
ORDEM_DOS_CAMPOS = ("resumo", "trecho", "titulo", "ficha")


def conferir_dimensao(dimensao):
    """Confere se `dimensao` é inteiro positivo (não booleano) e a devolve; caso contrário, lança `ValueError`."""
    if isinstance(dimensao, bool) or not isinstance(dimensao, int) or dimensao < 1:
        raise ValueError(f"dimensão inválida: {dimensao!r} (use um inteiro positivo)")
    return dimensao


def textos_por_campo(artigo: dict) -> list[tuple[str, str]]:
    """Devolve `(campo, texto)` do artigo: sempre o título e, se houver, um resumo (ou trecho da busca) diferente dele."""
    bruto_titulo = artigo.get("titulo")
    if not isinstance(bruto_titulo, str) or bruto_titulo.strip() == "":
        raise ValueError("artigo sem título")
    titulo = bruto_titulo.strip()[:MAX_CARACTERES_TITULO]
    textos = [("titulo", titulo)]
    for campo, chave in (("resumo", "resumo"), ("trecho", "snippet")):
        candidato = artigo.get(chave)
        if isinstance(candidato, str) and candidato.strip() != "":
            texto = candidato.strip()[:MAX_CARACTERES_TEXTO]
            if texto != titulo:
                textos.append((campo, texto))
            break
    return textos


def sha256_do_campo(campo: str, texto: str) -> str:
    """Devolve o hash SHA-256 hexadecimal do texto de um campo, serializado em JSON com o nome do campo."""
    return hashlib.sha256(json.dumps({"campo": campo, "texto": texto}, ensure_ascii=False).encode("utf-8")).hexdigest()


def tokens_estimados(entradas, caracteres_por_token) -> int:
    """Estima o total de tokens das entradas `(titulo, texto)` incluindo o prefixo por texto; título ausente conta zero."""
    return sum(
        math.ceil((len(titulo or "") + len(texto)) / caracteres_por_token) + TOKENS_PREFIXO_POR_TEXTO
        for titulo, texto in entradas
    )


def custo_estimado_usd(tokens: int, preco_por_m: float) -> float:
    """Calcula o custo estimado em dólares a partir do total de tokens e do preço por milhão."""
    return tokens * preco_por_m / 1_000_000


def modelo_embedding_valido(modelo) -> bool:
    """Confere se `modelo` é uma string não vazia, sem espaços nas pontas, sem NUL, <= 200 chars e UTF-8 válida."""
    if not isinstance(modelo, str) or not modelo or modelo != modelo.strip() or "\x00" in modelo or len(modelo) > 200:
        return False
    try:
        modelo.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def floats_do_vetor(seq, dimensao, msg) -> list[float]:
    """Converte `seq` em lista de `dimensao` floats finitos (recusando booleanos) ou lança `ValueError(msg)`."""
    if len(seq) != dimensao:
        raise ValueError(msg)
    out = []
    for x in seq:
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise ValueError(msg)
        try:
            f = float(x)
        except OverflowError:
            raise ValueError(msg) from None
        if not math.isfinite(f):
            raise ValueError(msg)
        out.append(f)
    return out


def _recusar_constante(c):
    raise ValueError(c)


def vetor_gravado(texto, dimensao) -> tuple[float, ...]:
    """Valida e decodifica o JSON de um vetor gravado no banco para tupla de `dimensao` floats."""
    msg = "vetor gravado inválido"
    if not isinstance(texto, str) or len(texto) > 32 * dimensao + 2:
        raise ValueError(msg)
    try:
        obj = json.loads(texto, parse_constant=_recusar_constante)
    except (ValueError, TypeError, RecursionError):
        raise ValueError(msg) from None
    if not isinstance(obj, list):
        raise ValueError(msg)
    return tuple(floats_do_vetor(obj, dimensao, msg))


def similaridade_cosseno(a, b) -> float | None:
    """Calcula a semelhança de cosseno entre `a` e `b`, escalando pelo máximo absoluto antes de somar."""
    if len(a) != len(b) or not a:
        return None
    ma = max(abs(x) for x in a)
    mb = max(abs(y) for y in b)
    if ma == 0.0 or mb == 0.0:
        return None
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        sx = x / ma
        sy = y / mb
        dot += sx * sy
        na += sx * sx
        nb += sy * sy
    den = math.sqrt(na) * math.sqrt(nb)
    if den == 0.0:
        return None
    cos = dot / den
    return max(-1.0, min(1.0, cos))


MIN_TEXTOS_CENTRO = 20


def centro(vetores):
    """Vetor médio, componente a componente, dos vetores dados (lidos uma vez); `None` se não há nenhum."""
    soma, n = None, 0
    for v in vetores:
        soma = list(v) if soma is None else [a + b for a, b in zip(soma, v)]
        n += 1
    if n == 0:
        return None
    return tuple(x / n for x in soma)


def menos(v, c):
    """Diferença componente a componente `v - c`."""
    return tuple(a - b for a, b in zip(v, c))


def vizinhos(alvo_id, alvo, candidatos, k, centro=None) -> list[tuple[int, float]]:
    """Seleciona até `k` vizinhos (`k` None: todos) de `alvo`, por cosseno decrescente e `artigo_id` crescente.

    Com `centro`, alvo e candidatos são descontados dele antes do cosseno, e um cosseno não calculável vale 0.0.
    """
    if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
        raise ValueError("k inválido")
    if centro is not None:
        alvo = menos(alvo, centro)
    pares = []
    for cid, vetor in candidatos:
        if cid == alvo_id:
            continue
        if centro is None:
            sim = similaridade_cosseno(alvo, vetor)
            if sim is not None:
                pares.append((cid, sim))
        else:
            sim = similaridade_cosseno(alvo, menos(vetor, centro))
            pares.append((cid, 0.0 if sim is None else sim))
    pares.sort(key=lambda p: (-p[1], p[0]))
    return pares if k is None else pares[:k]


def vetor_representativo(campos):
    """Vetor de um artigo para comparar com outros: o do primeiro campo de `ORDEM_DOS_CAMPOS` que ele tem; `None` se não tiver."""
    for campo in ORDEM_DOS_CAMPOS:
        if campo in campos:
            return campos[campo]
    return None


def vizinhos_por_campo(alvo, candidatos, k, centro=None) -> list[tuple[int, float, str, dict]]:
    """Seleciona artigos pelo melhor campo de cada um (`k` None: todos); devolve `(artigo_id, nota, campo, notas)` por cosseno decrescente."""
    if k is not None and (isinstance(k, bool) or not isinstance(k, int) or k < 1):
        raise ValueError("k inválido")
    if centro is not None:
        alvo = menos(alvo, centro)
    pares = []
    for cid, campos in candidatos:
        presentes = [c for c in ORDEM_DOS_CAMPOS if c in campos]
        if any(c != "ficha" for c in presentes):
            presentes = [c for c in presentes if c != "ficha"]
        if "resumo" in presentes:
            presentes = [c for c in presentes if c != "trecho"]
        notas = {}
        for campo in presentes:
            if centro is None:
                sim = similaridade_cosseno(alvo, campos[campo])
                if sim is not None:
                    notas[campo] = sim
            else:
                sim = similaridade_cosseno(alvo, menos(campos[campo], centro))
                notas[campo] = 0.0 if sim is None else sim
        if not notas:
            continue
        nota = max(notas.values())
        campo = next(c for c, valor in notas.items() if valor == nota)
        pares.append((cid, nota, campo, notas))
    pares.sort(key=lambda p: (-p[1], p[0]))
    return pares if k is None else pares[:k]
