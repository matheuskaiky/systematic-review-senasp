"""Busca por palavras sobre o catálogo da literatura e as páginas dos documentos."""
from dominio import solucoes as S

_CAMPOS_OBRA = ("titulo", "autores_publicacao", "snippet")


def buscar_palavras(q, obras, paginas, inteira):
    """Ranqueia obras e páginas pelas ocorrências de `q` usando a regra de casamento de `dominio.solucoes`."""
    alvo = S.normalizar(q)
    if not alvo.strip():
        return {"obras": [], "paginas": []}
    termo = alvo if inteira else alvo.strip()

    obras_por_id = {}
    res_obras = []
    for o in obras:
        aid = o["artigo_id"]
        obras_por_id[aid] = o
        campos = []
        total = 0
        for campo in _CAMPOS_OBRA:
            n = S.contar_ocorrencias(S.normalizar(o.get(campo) or ""), termo)
            if n > 0:
                campos.append(campo)
                total += n
        if total > 0:
            res_obras.append({
                "artigo_id": aid,
                "titulo": o.get("titulo"),
                "ano": o.get("ano"),
                "n_ocorrencias": total,
                "campos": campos,
                "titulo_marcado": S.marcar_ocorrencias(o.get("titulo") or "", q, inteira),
                "autores_marcado": S.marcar_ocorrencias(o.get("autores_publicacao") or "", q, inteira),
                "snippet_marcado": S.marcar_ocorrencias(o.get("snippet") or "", q, inteira),
            })
    res_obras.sort(key=lambda x: (-x["n_ocorrencias"], x["artigo_id"]))

    res_paginas = []
    for p in paginas:
        aid = p.get("artigo_id")
        obra = obras_por_id.get(aid)
        if obra is None:
            continue
        norm = p.get("norm") or ""
        n = S.contar_ocorrencias(norm, termo)
        if n > 0:
            res_paginas.append({
                "artigo_id": aid,
                "titulo": obra.get("titulo"),
                "documento_id": p["documento_id"],
                "numero": p["numero"],
                "n_ocorrencias": n,
            })
    res_paginas.sort(key=lambda x: (-x["n_ocorrencias"], x["artigo_id"], x["numero"]))

    return {"obras": res_obras, "paginas": res_paginas}
