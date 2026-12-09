"""Busca por palavras sobre o catálogo da literatura e as páginas dos documentos.

Operadores (RB48-12): aspas para frase exata; `-` antes de uma palavra ou de aspas exclui; `OR` maiúsculo entre dois itens
positivos junta-os (basta um dos dois). Sem operador, a consulta é um trecho só, como sempre.
"""
from dominio import solucoes as S
from dominio.siglas import expansao_do_item

_CAMPOS_OBRA = ("titulo", "autores_publicacao", "snippet")


def _tokens(q):
    """Divide a consulta em `(tipo, texto)`: `word`, `quoted`, `neg_word` ou `neg_quoted`, na ordem em que aparecem."""
    tokens = []
    i, n = 0, len(q)
    while i < n:
        if q[i].isspace():
            i += 1
            continue
        inicio = i == 0 or q[i - 1].isspace()
        if q[i] == '"':
            j = q.find('"', i + 1)
            j = n if j < 0 else j
            tokens.append(("quoted", q[i + 1:j]))
            i = j + 1
        elif q[i] == "-" and inicio and i + 1 < n and not q[i + 1].isspace():
            if q[i + 1] == '"':
                j = q.find('"', i + 2)
                j = n if j < 0 else j
                tokens.append(("neg_quoted", q[i + 2:j]))
                i = j + 1
            else:
                j = i + 1
                while j < n and not q[j].isspace() and q[j] != '"':
                    j += 1
                tokens.append(("neg_word", q[i + 1:j]))
                i = j
        else:
            j = i
            while j < n and not q[j].isspace() and q[j] != '"':
                j += 1
            tokens.append(("word", q[i:j]))
            i = j
    return tokens


def _positivo(tipo, texto):
    return tipo in ("word", "quoted") and S.normalizar(texto).strip() != "" and not (tipo == "word" and texto == "OR")


def _interpretar(q):
    """Como `interpretar_consulta`, mas cada item positivo vem como `(texto, citado)`: `citado` é True entre aspas."""
    tokens = _tokens(str(q or ""))
    operadores = {
        k for k, (tipo, texto) in enumerate(tokens)
        if tipo == "word" and texto == "OR" and 0 < k < len(tokens) - 1
        and _positivo(*tokens[k - 1]) and _positivo(*tokens[k + 1])
    }
    itens, aberto, junta = [], None, False
    for k, (tipo, texto) in enumerate(tokens):
        if k in operadores:
            aberto, junta = None, True
        elif tipo == "word":
            palavra = "or" if texto == "OR" else texto
            if S.normalizar(palavra).strip() == "":
                continue
            if aberto is None:
                aberto = {"texto": palavra, "neg": False, "junta": junta, "citado": False}
                itens.append(aberto)
                junta = False
            else:
                aberto["texto"] += " " + palavra
        else:
            aberto = None
            texto = texto.strip()
            if S.normalizar(texto).strip() == "":
                continue
            itens.append({"texto": texto, "neg": tipo.startswith("neg"), "junta": junta, "citado": tipo == "quoted"})
            junta = False
    grupos, excluir = [], []
    for item in itens:
        if item["neg"]:
            excluir.append(item["texto"])
        elif item["junta"] and grupos:
            grupos[-1].append((item["texto"], item["citado"]))
        else:
            grupos.append([(item["texto"], item["citado"])])
    return {"grupos": grupos, "excluir": excluir}


def interpretar_consulta(q):
    """`{"grupos": [[item, ...], ...], "excluir": [item, ...]}`: cada grupo tem de casar em algum item; nenhum excluído pode casar.

    Itens são os textos como foram digitados (sem as pontas). Um item cujo texto normalizado é vazio some. `OR` é operador só
    entre dois itens positivos; em outro lugar é uma palavra comum e vai em minúsculas.
    """
    consulta = _interpretar(q)
    return {"grupos": [[texto for texto, _ in g] for g in consulta["grupos"]], "excluir": consulta["excluir"]}


def _termo(texto, inteira):
    norm = S.normalizar(texto)
    return norm if inteira else norm.strip()


def _casa(textos, grupos, excluir):
    """`(ocorrências, campos)` se o texto casa com a consulta; `None` se não casa (um grupo sem item ou um item excluído)."""
    if any(S.contar_ocorrencias(norm, t) for norm in textos.values() for t in excluir):
        return None
    if any(not any(S.contar_ocorrencias(norm, t) for norm in textos.values() for t in g) for g in grupos):
        return None
    total, campos = 0, []
    for campo, norm in textos.items():
        n = sum(S.contar_ocorrencias(norm, t) for g in grupos for t in g)
        if n:
            campos.append(campo)
            total += n
    return total, campos


def buscar_palavras(q, obras, paginas, inteira, siglas=None):
    """Ranqueia obras e páginas pelas ocorrências dos itens de `q` (ver `interpretar_consulta`), pela regra de casamento de `dominio.solucoes`.

    `siglas` (uma tabela de `dominio.siglas.tabela`): cada item positivo sem aspas que é sigla vale também pelos nomes por
    extenso, como alternativas do mesmo grupo. `None` não expande nada.
    """
    consulta = _interpretar(q)
    grupos_texto = []
    for g in consulta["grupos"]:
        alternativas = []
        for texto, citado in g:
            alternativas.append(texto)
            if siglas is not None and not citado:
                alternativas.extend(expansao_do_item(texto, siglas) or ())
        grupos_texto.append(alternativas)
    grupos = [[_termo(t, inteira) for t in g] for g in grupos_texto]
    if not grupos and not consulta["excluir"]:
        return {"obras": [], "paginas": []}
    excluir = [_termo(t, inteira) for t in consulta["excluir"]]
    positivos = [t for g in grupos_texto for t in g]

    obras_por_id = {}
    res_obras = []
    for o in obras:
        aid = o["artigo_id"]
        obras_por_id[aid] = o
        casou = _casa({campo: S.normalizar(o.get(campo) or "") for campo in _CAMPOS_OBRA}, grupos, excluir)
        if casou is not None:
            total, campos = casou
            res_obras.append({
                "artigo_id": aid,
                "titulo": o.get("titulo"),
                "ano": o.get("ano"),
                "n_ocorrencias": total,
                "campos": campos,
                "titulo_marcado": S.marcar_ocorrencias_varias(o.get("titulo") or "", positivos, inteira),
                "autores_marcado": S.marcar_ocorrencias_varias(o.get("autores_publicacao") or "", positivos, inteira),
                "snippet_marcado": S.marcar_ocorrencias_varias(o.get("snippet") or "", positivos, inteira),
            })
    res_obras.sort(key=lambda x: (-x["n_ocorrencias"], x["artigo_id"]))

    res_paginas = []
    for p in (paginas if grupos else []):
        aid = p.get("artigo_id")
        obra = obras_por_id.get(aid)
        if obra is None:
            continue
        casou = _casa({"pagina": p.get("norm") or ""}, grupos, excluir)
        if casou is not None:
            res_paginas.append({
                "artigo_id": aid,
                "titulo": obra.get("titulo"),
                "documento_id": p["documento_id"],
                "numero": p["numero"],
                "n_ocorrencias": casou[0],
            })
    res_paginas.sort(key=lambda x: (-x["n_ocorrencias"], x["artigo_id"], x["numero"]))

    return {"obras": res_obras, "paginas": res_paginas}


def trechos_da_consulta(texto, q, inteira, largura, maximo, texto_norm=None):
    """Até `maximo` trechos da página em torno do primeiro item de `q` que aparece nela, com todos os itens positivos marcados."""
    positivos = [t for g in interpretar_consulta(q)["grupos"] for t in g]
    norm = texto_norm if texto_norm is not None else S.normalizar(texto)
    achados = [(norm.find(_termo(t, inteira)), k, t) for k, t in enumerate(positivos)]
    achados = [a for a in achados if a[0] >= 0]
    if not achados:
        return []
    _, _, alvo = min(achados)
    return [
        S.marcar_ocorrencias_varias("".join(pedaco for pedaco, _ in trecho), positivos, inteira)
        for trecho in S.trechos_marcados(texto, alvo, inteira, largura, maximo, norm)
    ]
