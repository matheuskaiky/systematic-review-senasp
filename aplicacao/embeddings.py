"""Etapa de indexação dos artigos por embeddings (título e resumo)."""
import logging
import time

from aplicacao.comum import item_gravado
from dominio import embeddings as DE
from dominio.erros import CotaDiariaEsgotada
from dominio.servicos import hash_chave

ETAPA = "embeddings_artigos"
MAX_FALHAS_POR_LOTE = 3


def selecionar(repo, gerador, artigos) -> tuple[list[dict], dict]:
    """Filtra `artigos` que têm título e ainda não estão indexados com `(modelo, dimensao, texto_sha256)`."""
    gravadas = repo.chaves_de_embeddings(
        gerador.modelo, gerador.dimensao, [a["artigo_id"] for a in artigos]
    )
    pendentes: list[dict] = []
    ja_indexados = 0
    sem_titulo = 0
    for artigo in artigos:
        try:
            titulo, texto = DE.texto_do_artigo(artigo)
        except ValueError:
            sem_titulo += 1
            continue
        sha = DE.sha256_do_texto(titulo, texto)
        if (artigo["artigo_id"], sha) in gravadas:
            ja_indexados += 1
            continue
        pendentes.append({
            "artigo_id": artigo["artigo_id"],
            "titulo": titulo,
            "texto": texto,
            "sha256": sha,
        })
    resumo = {
        "selecionados": len(artigos),
        "ja_indexados": ja_indexados,
        "sem_titulo": sem_titulo,
        "a_indexar": len(pendentes),
    }
    return pendentes, resumo


def indexar(
    repo,
    bruto,
    gerador,
    run_id,
    pendentes,
    lote,
    max_custo_usd,
    preco_por_m,
    caracteres_por_token,
    segredos=(),
    pausa=0.0,
    dormir=time.sleep,
    max_falhas_por_lote=MAX_FALHAS_POR_LOTE,
) -> dict:
    """Indexa `pendentes` em lotes de tamanho `lote`, respeitando idempotência, teto de custo e cota diária."""
    if isinstance(lote, bool) or not isinstance(lote, int) or not (1 <= lote <= 100):
        raise ValueError("lote deve estar entre 1 e 100")

    grupos = [pendentes[i:i + lote] for i in range(0, len(pendentes), lote)]
    acumulado = repo.custo_execucao(run_id)
    chamadas = 0
    artigos_gravados = 0
    lotes_falhos = 0
    desistencias = 0
    parou_por_custo = False

    for grupo in grupos:
        chave = hash_chave(
            ETAPA,
            gerador.nome,
            gerador.modelo,
            gerador.dimensao,
            *(f"{item['artigo_id']}:{item['sha256']}" for item in grupo),
        )
        if repo.ja_feito(run_id, chave):
            continue
        if repo.contar_falhas(run_id, chave) >= max_falhas_por_lote:
            desistencias += 1
            logging.warning(
                "[%s] %d falhas deste lote nesta execução; lote abandonado",
                ETAPA, max_falhas_por_lote,
            )
            continue

        pares = [(item["titulo"], item["texto"]) for item in grupo]
        estimado = DE.custo_estimado_usd(
            DE.tokens_estimados(pares, caracteres_por_token), preco_por_m
        )
        if acumulado + estimado > max_custo_usd:
            parou_por_custo = True
            logging.warning(
                "[%s] parada antes da chamada: custo acumulado US$ %.4f + estimativa US$ %.4f passaria do teto US$ %.4f",
                ETAPA, acumulado, estimado, max_custo_usd,
            )
            repo.registrar_metrica(run_id, "embeddings_parou_por_custo", 1)
            repo.registrar_metrica(run_id, "embeddings_custo_estimado_proxima_chamada_usd", estimado)
            repo.registrar_metrica(run_id, "embeddings_teto_custo_usd", max_custo_usd)
            break

        vetores, reg = gerador.gerar(pares, "documento")
        chamadas += 1
        acumulado += reg.custo_usd or 0.0
        cota = reg.extras.get("cota_diaria_esgotada")

        with item_gravado(
            repo,
            bruto,
            run_id,
            ETAPA,
            "lote",
            f"artigos:{len(grupo)}:{grupo[0]['artigo_id']}",
            chave,
            reg,
            segredos,
        ) as chamada_id:
            if cota:
                repo.registrar_metrica(run_id, "embeddings_parada_cota_diaria", 1)
                repo.registrar_metrica(run_id, "embeddings_artigos_gravados", artigos_gravados)
            elif vetores is None:
                lotes_falhos += 1
                logging.error(
                    "[%s] FALHA do lote (artigos=%d primeiro=%s): %s",
                    ETAPA, len(grupo), grupo[0]["artigo_id"], reg.erro,
                )
            else:
                for item, vetor in zip(grupo, vetores):
                    if repo.salvar_embedding(
                        item["artigo_id"],
                        gerador.modelo,
                        gerador.dimensao,
                        item["sha256"],
                        vetor,
                        chamada_id,
                        reg.requisitado_em,
                    ):
                        artigos_gravados += 1

        if cota:
            raise CotaDiariaEsgotada(
                gerador.nome,
                "Os artigos do lote afetado seguem sem vetor.",
                reg.extras.get("cota_renova_em_s"),
                "cota_diaria",
            )
        dormir(pausa)

    for chave_m, valor in (
        ("embeddings_artigos_gravados", artigos_gravados),
        ("embeddings_lotes_falhos", lotes_falhos),
        ("embeddings_desistencias", desistencias),
        ("embeddings_lote", lote),
    ):
        repo.registrar_metrica(run_id, chave_m, valor)
    repo.confirmar()

    return {
        "lotes": len(grupos),
        "chamadas": chamadas,
        "artigos_gravados": artigos_gravados,
        "lotes_falhos": lotes_falhos,
        "desistencias": desistencias,
        "parou_por_custo": parou_por_custo,
        "custo_usd": acumulado,
    }
