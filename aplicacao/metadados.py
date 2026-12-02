"""Etapa de aplicação que busca DOI e resumo por título nas fontes abertas em ordem."""
import time

from aplicacao.comum import item_gravado
from dominio import metadados as DM
from dominio import titulos
from dominio.documentos import normalizar_doi
from dominio.servicos import hash_chave

ETAPA_METADADOS = "matriz_metadados"
_MAX_ID = 9223372036854775807


def _artigo_id_valido(artigo_id):
    return not isinstance(artigo_id, bool) and isinstance(artigo_id, int) and 1 <= artigo_id <= _MAX_ID


def buscar_metadados(repo, bruto, fontes, run_id, artigos, segredos=(), pausa=0.0, dormir=time.sleep):
    """Consulta `fontes` em ordem pelo título de cada artigo e grava o primeiro casamento estrito."""
    resultados = []
    desligadas = set()

    for art in artigos:
        artigo_id = art.get("artigo_id")
        if not _artigo_id_valido(artigo_id):
            resultados.append({"artigo_id": artigo_id, "situacao": "artigo_invalido"})
            continue

        if repo.metadados_do_artigo(artigo_id):
            resultados.append({"artigo_id": artigo_id, "situacao": "ja_tem"})
            continue

        titulo = art.get("titulo")
        ano = art.get("ano")
        if not titulos.titulo_normalizado(titulo) or isinstance(ano, bool) or not isinstance(ano, int):
            resultados.append({"artigo_id": artigo_id, "situacao": "sem_titulo_ou_ano"})
            continue

        situacao = None
        fez_chamada = False
        for idx, fonte in enumerate(fontes):
            if idx in desligadas:
                continue
            chave = hash_chave(ETAPA_METADADOS, fonte.nome, artigo_id, f"titulo:{titulo}")
            if repo.ja_feito(run_id, chave):
                continue

            obras, reg = fonte.buscar(titulo)
            if reg is None:
                continue

            fez_chamada = True
            gravou = False
            with item_gravado(
                repo, bruto, run_id, ETAPA_METADADOS, "artigo", str(artigo_id), chave, reg, segredos
            ) as chamada_id:
                if reg.extras.get("cota_esgotada"):
                    desligadas.add(idx)
                elif reg.erro is None:
                    m = DM.escolher_metadados(titulo, ano, obras)
                    if m is not None:
                        try:
                            doi_norm = normalizar_doi(m.get("doi"))
                            repo.salvar_metadados_artigo(
                                artigo_id,
                                fonte.nome,
                                doi_norm,
                                m.get("resumo"),
                                m.get("titulo"),
                                m.get("ano"),
                                chamada_id,
                                reg.requisitado_em,
                            )
                            gravou = True
                        except ValueError:
                            pass
            if gravou:
                situacao = fonte.nome
                break

        resultados.append({"artigo_id": artigo_id, "situacao": situacao or "sem_casamento"})
        if fez_chamada:
            dormir(pausa)

    return resultados
