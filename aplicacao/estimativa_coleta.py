"""Estimativa sem custo da busca geral (`academico` e `buscar-literatura`) e da busca estadual (`busca-web`)."""

from dataclasses import dataclass

from aplicacao import busca_academica, busca_literatura


@dataclass(frozen=True)
class Estimativa:
    """Resultado da estimativa de chamadas e custo máximo de uma execução."""

    chamadas_maximas: int
    ja_feitas: int
    custo_maximo_usd: float | None = None


def _custo_maximo(chamadas_maximas: int, preco_por_chamada_usd) -> float | None:
    if preco_por_chamada_usd is None:
        return None
    return float(round(chamadas_maximas * preco_por_chamada_usd, 6))


def estimar_academico(
    repo,
    nome_provedor,
    termos,
    filtros,
    paginas,
    retomar=None,
    preco_por_chamada_usd=None,
) -> Estimativa:
    """Estima as chamadas máximas e já feitas da etapa `academico` sem executar chamadas ou gravações."""
    chamadas_maximas = 0
    ja_feitas = 0
    for termo in termos:
        for p in range(paginas):
            chave = busca_academica.chave_pagina(nome_provedor, termo.id, filtros, p * filtros.por_pagina)
            if retomar and repo.ja_feito(retomar, chave):
                ja_feitas += 1
                feito = repo.resultado_chamada(retomar, chave)
                if feito is not None and feito[1] is not None and feito[1] < filtros.por_pagina:
                    break
                continue
            chamadas_maximas += 1
    return Estimativa(
        chamadas_maximas=chamadas_maximas,
        ja_feitas=ja_feitas,
        custo_maximo_usd=_custo_maximo(chamadas_maximas, preco_por_chamada_usd),
    )


def estimar_literatura(
    repo,
    nome_provedor,
    conjuntos,
    filtros,
    limite=None,
    retomar=None,
    preco_por_chamada_usd=None,
) -> Estimativa:
    """Estima as chamadas máximas e já feitas da etapa `buscar-literatura` sem executar chamadas ou gravações."""
    feitas = set(repo.chaves_com_chamada(retomar, "busca_literatura")) if retomar else set()
    chamadas_maximas = 0
    ja_feitas = 0
    for _, termos in conjuntos:
        for t in termos:
            chave = busca_literatura.chave_consulta(nome_provedor, t.id, filtros)
            if retomar and repo.ja_feito(retomar, chave):
                ja_feitas += 1
                continue
            if limite and chave not in feitas and len(feitas) >= limite:
                return Estimativa(
                    chamadas_maximas=chamadas_maximas,
                    ja_feitas=ja_feitas,
                    custo_maximo_usd=_custo_maximo(chamadas_maximas, preco_por_chamada_usd),
                )
            feitas.add(chave)
            chamadas_maximas += 1
    return Estimativa(
        chamadas_maximas=chamadas_maximas,
        ja_feitas=ja_feitas,
        custo_maximo_usd=_custo_maximo(chamadas_maximas, preco_por_chamada_usd),
    )


def estimar_busca_web(consultas, limite=None, preco_por_chamada_usd=None) -> Estimativa:
    """Estima as chamadas máximas e já feitas da etapa `busca-web` sem executar chamadas ou gravações."""
    total = len(consultas)
    chamadas_maximas = total if limite is None else min(total, limite)
    return Estimativa(
        chamadas_maximas=chamadas_maximas,
        ja_feitas=0,
        custo_maximo_usd=_custo_maximo(chamadas_maximas, preco_por_chamada_usd),
    )
