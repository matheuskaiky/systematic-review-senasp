"""Casos de uso da matriz de revisão de literatura: registro de documentos enviados e pipeline de obtenção."""
import hashlib
import json
import re
import time
from urllib.parse import urlsplit

from aplicacao.comum import item_gravado
from dominio import documentos as _doc
from dominio.documentos import doi_seguro, extrair_doi
from dominio.documentos_crawler import (
    doi_para_seguir,
    e_endereco_local,
    e_pagina_de_desafio,
    e_pagina_de_login,
    links_de_pdf,
    origem,
)
from dominio.documentos_dspace import href_bitstreams_original, href_pdf, rota_bitstream_dspace, rota_dspace, uuid_do_item_api
from dominio.documentos_html import metadados_html
from dominio.erros import CotaDiariaEsgotada
from dominio.matriz import montar_texto_paginas, validar_resposta_matriz
from dominio.modelos import Instrucoes
from dominio.servicos import hash_chave
from dominio.titulos import titulo_normalizado

ETAPA_DOCUMENTO = "matriz_documento"
ETAPA_LEITURA_API = "matriz_leitura_api"
ETAPA_PREENCHER = "matriz_preencher"


class _DescritorExtrator:
    def __init__(self, nome, formato):
        self.nome = nome
        self.formato = formato


def _contar_paginas_com_texto(paginas):
    return sum(1 for _, texto in paginas if texto.strip())


def _copiar_documento(repo, artigo_id, doc, origem, enviado_por=None, url=None, doi=None, chamada_id=None):
    doi_final = doc["doi"] if doc.get("doi") else doi
    return repo.salvar_documento_artigo(
        artigo_id, doc["formato"], origem, doc["raw_path"], doc["raw_sha256"],
        doc["paginas"], doc["extrator"], enviado_por=enviado_por, url=url,
        doi=doi_final, chamada_id=chamada_id)


def registrar_documento(repo, bruto, extrator, artigo_id, conteudo, origem, enviado_por=None, url=None, doi=None,
                        chamada_id=None, run_id="envios", max_bytes=20_000_000, paginas=None):
    """Valida, extrai páginas se necessário, salva o arquivo bruto e registra o documento no repositório."""
    if len(conteudo) > max_bytes:
        raise ValueError(f"O arquivo passa de {max_bytes // 1_000_000} MB.")
    if extrator.formato == "pdf" and not conteudo.startswith(b"%PDF-"):
        raise ValueError("O arquivo não é um PDF.")

    sha256 = hashlib.sha256(conteudo).hexdigest()
    existente = repo.documento_por_conteudo(sha256)
    if existente is not None:
        doc_id, novo = _copiar_documento(
            repo, artigo_id, existente, origem, enviado_por=enviado_por, url=url, doi=doi, chamada_id=chamada_id)
        pags = existente["paginas"]
        return {
            "documento_id": doc_id,
            "novo": novo,
            "reaproveitado": True,
            "n_paginas": len(pags),
            "paginas_com_texto": _contar_paginas_com_texto(pags),
        }

    pags = paginas if paginas is not None else extrator.extrair(conteudo)
    pags_com_texto = _contar_paginas_com_texto(pags)
    if pags_com_texto == 0:
        raise ValueError("O documento não tem texto em nenhuma página.")

    raw_path, _ = bruto.salvar(ETAPA_DOCUMENTO, run_id, f"artigo-{artigo_id}", conteudo, extrator.formato)
    doc_id, novo = repo.salvar_documento_artigo(
        artigo_id, extrator.formato, origem, raw_path, sha256, pags, extrator.nome,
        enviado_por=enviado_por, url=url, doi=doi, chamada_id=chamada_id)
    return {
        "documento_id": doc_id,
        "novo": novo,
        "reaproveitado": False,
        "n_paginas": len(pags),
        "paginas_com_texto": pags_com_texto,
    }


def registrar_lote(repo, bruto, extrator, arquivos, enviado_por):
    """Registra em lote PDFs `(nome, tamanho, ler)` na ordem recebida e devolve linhas e resumo."""
    linhas = []
    r = j = x = i = 0
    for nome, tamanho, ler in arquivos:
        mostrado = _doc.nome_exibido(nome)
        artigo_id = _doc.artigo_do_nome_de_arquivo(nome)
        if artigo_id is None:
            linhas.append(f"{mostrado}: ignorado (o nome deve ser <número do artigo>.pdf)")
            i += 1
            continue
        if tamanho > 20_000_000:
            linhas.append(f"{mostrado}: recusado (O arquivo passa de 20 MB.)")
            x += 1
            continue
        conteudo = ler()
        try:
            res = registrar_documento(
                repo, bruto, extrator, artigo_id, conteudo, "envio", enviado_por=enviado_por
            )
        except ValueError as exc:
            linhas.append(f"{mostrado}: recusado ({exc})")
            x += 1
        else:
            if res["novo"]:
                linhas.append(
                    f"{mostrado}: registrado para o artigo {artigo_id}, "
                    f"{res['n_paginas']} páginas ({res['paginas_com_texto']} com texto)."
                )
                r += 1
            else:
                linhas.append(f"{mostrado}: já estava registrado para o artigo {artigo_id}.")
                j += 1
    resumo = f"Registrados: {r}. Já registrados: {j}. Recusados: {x}. Ignorados: {i}."
    return {
        "linhas": linhas,
        "resumo": resumo,
        "registrados": r,
        "ja_registrados": j,
        "recusados": x,
        "ignorados": i,
    }


def pendentes_de_documento(fonte):
    """Lista artigos da matriz sem documento com sua última tentativa de obtenção, na ordem da seleção."""
    sel = fonte.artigos_para_buscar_documento(repetir=True)
    tent = fonte.ultima_tentativa_documento([x["artigo_id"] for x in sel])
    return [
        {
            "artigo_id": x["artigo_id"],
            "titulo": x["titulo"],
            "link": x["link"],
            "tentativa": tent.get(x["artigo_id"]),
        }
        for x in sel
    ]


def _tratar_pdf(repo, bruto, extrator_pdf, artigo_id, conteudo, url, cid, doi, run_id, max_bytes,
                leitor_api, fracao_minima_texto):
    sha = hashlib.sha256(conteudo).hexdigest()
    existente = repo.documento_por_conteudo(sha)
    if existente is not None:
        try:
            _copiar_documento(repo, artigo_id, existente, "download", url=url, doi=doi, chamada_id=cid)
            return "reaproveitado_conteudo", None
        except ValueError as exc:
            return f"recusado: {exc}", None

    try:
        paginas = extrator_pdf.extrair(conteudo)
    except ValueError:
        return "pdf_ilegivel", None

    total = len(paginas)
    com_texto = _contar_paginas_com_texto(paginas)
    fracao = (com_texto / total) if total > 0 else 0.0
    if leitor_api is not None and fracao < fracao_minima_texto:
        return None, (conteudo, url, doi)
    if com_texto == 0:
        return "sem_texto", None

    try:
        registrar_documento(
            repo, bruto, extrator_pdf, artigo_id, conteudo, "download",
            url=url, doi=doi, chamada_id=cid, run_id=run_id, max_bytes=max_bytes, paginas=paginas)
        return "pdf", None
    except ValueError as exc:
        if str(exc) == "O documento não tem texto em nenhuma página.":
            return "sem_texto", None
        return f"recusado: {exc}", None


def _processar_html(repo, bruto, extrator_html, artigo_id, arquivo, cid, run_id, max_bytes, min_caracteres_html):
    html_txt = arquivo.conteudo.decode("utf-8", errors="replace")
    meta = metadados_html(html_txt, arquivo.url_final)
    meta_doi = meta["doi"]
    if meta_doi:
        doc_doi = repo.documento_por_doi(meta_doi)
        if doc_doi is not None:
            try:
                _copiar_documento(repo, artigo_id, doc_doi, "download", url=arquivo.url_final, doi=meta_doi, chamada_id=cid)
                return "reaproveitado_doi", None, meta_doi
            except ValueError as exc:
                return f"recusado: {exc}", None, meta_doi

    secoes = extrator_html.extrair(arquivo.conteudo)
    total_chars = sum(len(t) for _, t in secoes)
    if secoes and total_chars >= min_caracteres_html:
        try:
            res = registrar_documento(
                repo, bruto, extrator_html, artigo_id, arquivo.conteudo, "download",
                url=arquivo.url_final, doi=meta_doi, chamada_id=cid, run_id=run_id,
                max_bytes=max_bytes, paginas=secoes)
            return ("reaproveitado_conteudo" if res["reaproveitado"] else "html"), None, meta_doi
        except ValueError as exc:
            return f"recusado: {exc}", None, meta_doi

    if meta["pdf_url"] and not e_endereco_local(meta["pdf_url"]):
        return None, meta["pdf_url"], meta_doi
    return "sem_texto_completo", None, meta_doi


def _baixar_registrado(repo, bruto, fetcher, run_id, artigo_id, url, segredos, ao_sucesso=None):
    """Baixa `url`, grava a chamada com sigilo e devolve `(arq, erro_ou_situacao, pdf_para_api)`."""
    chave = hash_chave(ETAPA_DOCUMENTO, fetcher.nome, artigo_id, url)
    arq = fetcher.baixar(url)
    with item_gravado(repo, bruto, run_id, ETAPA_DOCUMENTO, "artigo", str(artigo_id),
                      chave, arq.chamada, segredos) as cid:
        if arq.chamada.erro:
            return arq, f"falha: {arq.chamada.erro}", None
        if arq.truncado:
            return arq, "truncado", None
        if ao_sucesso is not None:
            return arq, *ao_sucesso(arq, cid)
    return arq, None, None


def _baixar_pdf_da_meta(repo, bruto, fetcher, extrator_pdf, artigo_id, url, doi,
                        run_id, max_bytes, leitor_api, fracao_minima_texto, segredos):
    """Baixa o PDF indicado pela meta `citation_pdf_url`, parando só em recusa, truncamento ou PDF válido."""
    chave_pdf = hash_chave(ETAPA_DOCUMENTO, fetcher.nome, artigo_id, url)
    arq_pdf = fetcher.baixar(url)
    with item_gravado(repo, bruto, run_id, ETAPA_DOCUMENTO, "artigo", str(artigo_id),
                      chave_pdf, arq_pdf.chamada, segredos) as cid_pdf:
        if arq_pdf.chamada.erro:
            return (f"falha: {arq_pdf.chamada.erro}" if _e_recusa(arq_pdf.chamada) else "sem_texto_completo"), None
        if arq_pdf.truncado:
            return "truncado", None
        if arq_pdf.conteudo.startswith(b"%PDF-"):
            return _tratar_pdf(
                repo, bruto, extrator_pdf, artigo_id, arq_pdf.conteudo, arq_pdf.url_final,
                cid_pdf, doi, run_id, max_bytes, leitor_api, fracao_minima_texto)
        return "sem_texto_completo", None


def _seguir_doi(repo, bruto, fetcher, extrator_pdf, artigo_id, doi, orig_pagina,
                run_id, max_bytes, leitor_api, fracao_minima_texto, segredos):
    """Segue um DOI único uma vez até a página de destino e tenta obter o PDF."""
    def _tratar_destino(arq, cid):
        orig_dest = origem(arq.url_final)
        if orig_dest is None or orig_dest == orig_pagina:
            return None, None
        if arq.conteudo.startswith(b"%PDF-"):
            return _tratar_pdf(
                repo, bruto, extrator_pdf, artigo_id, arq.conteudo, arq.url_final,
                cid, doi, run_id, max_bytes, leitor_api, fracao_minima_texto)
        return None, None

    arq, sit, pdf_para_api = _baixar_registrado(
        repo, bruto, fetcher, run_id, artigo_id, f"https://doi.org/{doi}", segredos, ao_sucesso=_tratar_destino)
    if arq.chamada.erro:
        return (sit if _e_recusa(arq.chamada) else None), None
    if arq.truncado:
        return "truncado", None
    orig_dest = origem(arq.url_final)
    if orig_dest is None or orig_dest == orig_pagina:
        return None, None
    if sit is not None or pdf_para_api is not None:
        return sit, pdf_para_api

    texto = arq.conteudo.decode("utf-8", errors="replace")
    if e_pagina_de_desafio(texto):
        return "bloqueado_desafio", None
    if e_pagina_de_login(texto):
        return "bloqueado_login", None

    meta_pdf = metadados_html(texto, arq.url_final)["pdf_url"]
    if meta_pdf and not e_endereco_local(meta_pdf):
        sit_meta, pdf_meta = _baixar_pdf_da_meta(
            repo, bruto, fetcher, extrator_pdf, artigo_id, meta_pdf, doi,
            run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
        if sit_meta != "sem_texto_completo":
            return sit_meta, pdf_meta

    candidatos = links_de_pdf(texto, arq.url_final)
    if meta_pdf:
        candidatos = [u for u in candidatos if u != meta_pdf]
    if candidatos:
        sit_cand, pdf_cand = _rastrear_pdf_pagina(
            repo, bruto, fetcher, extrator_pdf, artigo_id, candidatos, orig_dest, doi,
            run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
        if sit_cand != "sem_pdf_na_pagina":
            return sit_cand, pdf_cand
    return None, None


def _baixar_conteudo_dspace(repo, bruto, fetcher, extrator_pdf, artigo_id, url, doi,
                            run_id, max_bytes, leitor_api, fracao_minima_texto, segredos):
    """Baixa e trata o conteúdo PDF do endpoint público do DSpace 7."""
    def _tratar_conteudo(arq_cont, cid_cont):
        if arq_cont.conteudo.startswith(b"%PDF-"):
            return _tratar_pdf(
                repo, bruto, extrator_pdf, artigo_id, arq_cont.conteudo, arq_cont.url_final,
                cid_cont, doi, run_id, max_bytes, leitor_api, fracao_minima_texto)
        return "nao_e_pdf", None

    _, situacao, pdf_para_api = _baixar_registrado(
        repo, bruto, fetcher, run_id, artigo_id, url, segredos, ao_sucesso=_tratar_conteudo)
    return situacao, pdf_para_api


def _buscar_pdf_dspace(repo, bruto, fetcher, extrator_pdf, artigo_id, rota, doi,
                       run_id, max_bytes, leitor_api, fracao_minima_texto, segredos):
    """Tenta obter o PDF do bundle `ORIGINAL` via API REST pública de um repositório DSpace 7."""
    api = rota["api"]

    def _baixar(url, ao_sucesso=None):
        return _baixar_registrado(repo, bruto, fetcher, run_id, artigo_id, url, segredos, ao_sucesso=ao_sucesso)

    def _baixar_json(url):
        arq, erro, _ = _baixar(url)
        if erro is not None:
            return None, erro
        try:
            dados = json.loads(arq.conteudo.decode("utf-8"))
        except (ValueError, RecursionError):
            return None, "dspace_resposta_invalida"
        if not isinstance(dados, dict):
            return None, "dspace_resposta_invalida"
        return dados, None

    if rota["handle"]:
        arq_pid, erro, _ = _baixar(f"{api}/pid/find?id={rota['handle']}")
        if erro is not None:
            return erro, None
        uuid = uuid_do_item_api(arq_pid.url_final, api)
        if uuid is None:
            return "dspace_sem_item", None
    else:
        uuid = rota["uuid"]

    dados_bundles, erro = _baixar_json(f"{api}/core/items/{uuid}/bundles")
    if erro is not None:
        return erro, None
    href_bits = href_bitstreams_original(dados_bundles, api)
    if href_bits is None:
        return "dspace_sem_original", None

    dados_bits, erro = _baixar_json(href_bits)
    if erro is not None:
        return erro, None
    href_conteudo = href_pdf(dados_bits, api, max_bytes)
    if href_conteudo is None:
        return "dspace_sem_pdf", None

    return _baixar_conteudo_dspace(
        repo, bruto, fetcher, extrator_pdf, artigo_id, href_conteudo, doi,
        run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)


def _dspace_em_desafio(
    repo, bruto, fetcher, extrator_pdf, artigo_id, html_pagina, url_final, link_limpo, doi,
    run_id, max_bytes, leitor_api, fracao_minima_texto, segredos,
):
    """Tenta obter o PDF pela API REST pública do DSpace quando a página mostra desafio anti-robô."""
    if e_pagina_de_login(html_pagina):
        return "bloqueado_desafio", None
    candidatos_url = (url_final,) if link_limpo == url_final else (url_final, link_limpo)
    for url in candidatos_url:
        rota = rota_dspace(url)
        if rota is not None:
            situacao, pdf_para_api = _buscar_pdf_dspace(
                repo, bruto, fetcher, extrator_pdf, artigo_id, rota, doi,
                run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
            break
        rota_bs = rota_bitstream_dspace(url)
        if rota_bs is not None:
            url_conteudo = f"{rota_bs['api']}/core/bitstreams/{rota_bs['bitstream']}/content"
            situacao, pdf_para_api = _baixar_conteudo_dspace(
                repo, bruto, fetcher, extrator_pdf, artigo_id, url_conteudo, doi,
                run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
            break
    else:
        return "bloqueado_desafio", None

    if pdf_para_api is not None or situacao in ("pdf", "reaproveitado_conteudo"):
        return situacao, pdf_para_api
    return "bloqueado_desafio", None


def _e_recusa(chamada) -> bool:
    """Indica se a chamada falhou por recusa de acesso (HTTP 401/402/403 ou robots.txt)."""
    if getattr(chamada, "http_status", None) in (401, 402, 403):
        return True
    erro = getattr(chamada, "erro", None)
    if not isinstance(erro, str):
        return False
    return (
        erro in ("bloqueado_por_robots", "robots_inacessivel")
        or erro.startswith("bloqueado_por_robots_apos_redirecionamento")
        or erro.startswith("robots_inacessivel_apos_redirecionamento")
    )


def _rastrear_pdf_pagina(repo, bruto, fetcher, extrator_pdf, artigo_id, candidatos, orig_pagina, doi,
                         run_id, max_bytes, leitor_api, fracao_minima_texto, segredos):
    """Tenta até 3 links candidatos da página na mesma origem, parando em bloqueios."""
    def _tratar_candidato(arq, cid):
        if origem(arq.url_final) != orig_pagina:
            return None, None
        if arq.conteudo.startswith(b"%PDF-"):
            return _tratar_pdf(
                repo, bruto, extrator_pdf, artigo_id, arq.conteudo, arq.url_final,
                cid, doi, run_id, max_bytes, leitor_api, fracao_minima_texto)
        texto = arq.conteudo.decode("utf-8", errors="replace")
        if e_pagina_de_desafio(texto):
            return "bloqueado_desafio", None
        if e_pagina_de_login(texto):
            return "bloqueado_login", None
        return None, None

    for url in candidatos[:3]:
        arq, situacao, pdf_para_api = _baixar_registrado(
            repo, bruto, fetcher, run_id, artigo_id, url, segredos, ao_sucesso=_tratar_candidato)
        if arq.chamada.erro:
            if _e_recusa(arq.chamada):
                return situacao, None
            continue
        if arq.truncado:
            continue
        if situacao is not None or pdf_para_api is not None:
            return situacao, pdf_para_api
    return "sem_pdf_na_pagina", None


def _url_http_valida(url):
    if not isinstance(url, str):
        return False
    try:
        return urlsplit(url).scheme.lower() in ("http", "https")
    except ValueError:
        return False


def _buscar_pdf_core(repo, bruto, fetcher, extrator_pdf, texto_aberto, artigo_id, titulo,
                     situacao_atual, meta_doi, doi_link, run_id, max_bytes, leitor_api,
                     fracao_minima_texto, segredos):
    """Tenta obter o PDF na CORE pelo título quando o artigo ficou sem documento."""
    chave_core = hash_chave(ETAPA_DOCUMENTO, texto_aberto.nome, artigo_id, f"titulo:{titulo}")
    if repo.ja_feito(run_id, chave_core):
        return situacao_atual, None, True, False
    obras, reg_core = texto_aberto.buscar(titulo)
    if reg_core is None:
        return situacao_atual, None, True, False
    with item_gravado(repo, bruto, run_id, ETAPA_DOCUMENTO, "artigo", str(artigo_id),
                      chave_core, reg_core, segredos):
        pass
    if reg_core.extras.get("cota_esgotada"):
        return situacao_atual, None, False, True

    alvo_norm = titulo_normalizado(titulo)
    escolhida = None
    if alvo_norm:
        for obra in obras:
            if (
                isinstance(obra, dict)
                and titulo_normalizado(obra.get("titulo")) == alvo_norm
                and _url_http_valida(obra.get("download_url"))
            ):
                escolhida = obra
                break
    if escolhida is None:
        return situacao_atual, None, True, True

    _tratar_core = _manipulador_pdf(
        repo, bruto, extrator_pdf, artigo_id, escolhida.get("doi") or meta_doi or doi_link,
        run_id, max_bytes, leitor_api, fracao_minima_texto)

    _, situacao_pdf, pdf_para_api = _baixar_registrado(
        repo, bruto, fetcher, run_id, artigo_id, escolhida["download_url"], segredos, ao_sucesso=_tratar_core)
    if situacao_pdf in ("pdf", "reaproveitado_conteudo"):
        return f"core_{situacao_pdf}", None, True, True
    if pdf_para_api is not None:
        return situacao_atual, pdf_para_api, True, True
    return situacao_atual, None, True, True


def _manipulador_pdf(repo, bruto, extrator_pdf, artigo_id, doi, run_id, max_bytes, leitor_api, fracao_minima_texto):
    def _tratar(arq, cid):
        if arq.conteudo.startswith(b"%PDF-"):
            return _tratar_pdf(
                repo, bruto, extrator_pdf, artigo_id, arq.conteudo, arq.url_final,
                cid, doi, run_id, max_bytes, leitor_api, fracao_minima_texto)
        return None, None
    return _tratar


def _escolher_doi_rotas(repo, artigo_id, meta_doi, doi_link):
    informado = repo.doi_informado(artigo_id)
    for candidato in ((informado or {}).get("doi"), meta_doi, doi_link):
        if isinstance(candidato, str):
            norm = doi_seguro(candidato)
            if norm is not None:
                return norm
    for m in repo.metadados_do_artigo(artigo_id):
        candidato = m.get("doi") if isinstance(m, dict) else None
        if isinstance(candidato, str):
            norm = doi_seguro(candidato)
            if norm is not None:
                return norm
    return None


def _url_rota_valida(pdf_url):
    if not _url_http_valida(pdf_url):
        return False
    try:
        host = urlsplit(pdf_url).hostname
    except ValueError:
        return False
    return bool(host) and not e_endereco_local(pdf_url)


def _buscar_pdf_rotas_doi(repo, bruto, fetcher, extrator_pdf, rotas_doi, rotas_desligadas, artigo_id,
                          situacao_atual, meta_doi, doi_link, run_id, max_bytes, leitor_api,
                          fracao_minima_texto, segredos):
    """Consulta as rotas abertas por DOI em ordem e baixa o primeiro PDF utilizável."""
    doi = _escolher_doi_rotas(repo, artigo_id, meta_doi, doi_link)
    if doi is None:
        return situacao_atual, None, False, False

    fez_chamada = False
    urls_tentadas = set()
    tratar_pdf = _manipulador_pdf(
        repo, bruto, extrator_pdf, artigo_id, doi, run_id, max_bytes, leitor_api, fracao_minima_texto)

    for idx, rota in enumerate(rotas_doi):
        if idx in rotas_desligadas:
            continue
        chave = hash_chave(ETAPA_DOCUMENTO, rota.nome, artigo_id, f"doi:{doi}")
        if repo.ja_feito(run_id, chave):
            continue
        local, reg = rota.buscar_por_doi(doi)
        if reg is None:
            continue
        fez_chamada = True
        with item_gravado(repo, bruto, run_id, ETAPA_DOCUMENTO, "artigo", str(artigo_id), chave, reg, segredos):
            pass
        if reg.extras.get("cota_esgotada"):
            rotas_desligadas.add(idx)
            continue
        if reg.erro is not None:
            continue
        if not isinstance(local, dict):
            continue
        pdf_url = local.get("pdf_url")
        if not _url_rota_valida(pdf_url) or pdf_url in urls_tentadas:
            continue
        urls_tentadas.add(pdf_url)
        _, situacao_pdf, pdf_para_api = _baixar_registrado(
            repo, bruto, fetcher, run_id, artigo_id, pdf_url, segredos, ao_sucesso=tratar_pdf)
        if situacao_pdf in ("pdf", "reaproveitado_conteudo"):
            return f"{rota.nome}_{situacao_pdf}", None, True, fez_chamada
        if pdf_para_api is not None:
            return situacao_atual, pdf_para_api, True, fez_chamada

    return situacao_atual, None, False, fez_chamada


def obter_documentos(repo, bruto, fetcher, extrator_pdf, extrator_html, run_id, artigos,
                     leitor_api=None, segredos=(), pausa=0.0, dormir=time.sleep, max_bytes=20_000_000,
                     min_caracteres_html=8000, fracao_minima_texto=0.5, max_custo_usd=None,
                     texto_aberto=None, rotas_doi=()):
    """Obtém o texto completo de cada artigo (reaproveitando DOI/hash, HTML completo, PDF local, rotas DOI, CORE ou API)."""
    resultados = []
    parou_por_custo = False
    core_ativa = texto_aberto is not None
    rotas_desligadas = set()
    for item in artigos:
        artigo_id = item["artigo_id"]
        if parou_por_custo or (max_custo_usd is not None and repo.custo_execucao(run_id) >= max_custo_usd):
            parou_por_custo = True
            resultados.append({"artigo_id": artigo_id, "situacao": "parou_por_custo"})
            continue

        situacao = None
        pdf_url_seguir = None
        meta_doi = None
        pdf_para_api = None
        doi_link = None
        fez_chamada = False

        link = item.get("link")
        if not isinstance(link, str) or not link.strip():
            situacao = "sem_link"
        else:
            link_limpo = link.strip()
            doi_link = extrair_doi(link_limpo)
            if doi_link:
                doc_doi = repo.documento_por_doi(doi_link)
                if doc_doi is not None:
                    try:
                        _copiar_documento(repo, artigo_id, doc_doi, "download", url=link_limpo, doi=doi_link)
                        resultados.append({"artigo_id": artigo_id, "situacao": "reaproveitado_doi"})
                    except ValueError as exc:
                        resultados.append({"artigo_id": artigo_id, "situacao": f"recusado: {exc}"})
                    continue

            chave = hash_chave(ETAPA_DOCUMENTO, fetcher.nome, artigo_id, link_limpo)
            if repo.ja_feito(run_id, chave):
                resultados.append({"artigo_id": artigo_id, "situacao": "ja_tentado"})
                continue

            fez_chamada = True
            arquivo = fetcher.baixar(link_limpo)

            with item_gravado(repo, bruto, run_id, ETAPA_DOCUMENTO, "artigo", str(artigo_id),
                              chave, arquivo.chamada, segredos) as cid:
                if arquivo.chamada.erro:
                    situacao = f"falha: {arquivo.chamada.erro}"
                elif arquivo.truncado:
                    situacao = "truncado"
                elif arquivo.conteudo.startswith(b"%PDF-"):
                    situacao, pdf_para_api = _tratar_pdf(
                        repo, bruto, extrator_pdf, artigo_id, arquivo.conteudo, arquivo.url_final,
                        cid, doi_link, run_id, max_bytes, leitor_api, fracao_minima_texto)
                elif "html" in (arquivo.content_type or "").lower() or arquivo.conteudo.lstrip().startswith(b"<"):
                    situacao, pdf_url_seguir, meta_doi = _processar_html(
                        repo, bruto, extrator_html, artigo_id, arquivo, cid, run_id, max_bytes, min_caracteres_html)
                else:
                    situacao = "formato_nao_suportado"

            if pdf_url_seguir:
                html_pagina = arquivo.conteudo.decode("utf-8", errors="replace")
                if e_pagina_de_desafio(html_pagina):
                    situacao, pdf_para_api = _dspace_em_desafio(
                        repo, bruto, fetcher, extrator_pdf, artigo_id, html_pagina,
                        arquivo.url_final, link_limpo, meta_doi or doi_link,
                        run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
                else:
                    situacao, pdf_para_api = _baixar_pdf_da_meta(
                        repo, bruto, fetcher, extrator_pdf, artigo_id, pdf_url_seguir, meta_doi or doi_link,
                        run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)

            if situacao == "sem_texto_completo":
                html_pagina = arquivo.conteudo.decode("utf-8", errors="replace")
                if e_pagina_de_desafio(html_pagina):
                    situacao, pdf_para_api = _dspace_em_desafio(
                        repo, bruto, fetcher, extrator_pdf, artigo_id, html_pagina,
                        arquivo.url_final, link_limpo, meta_doi or doi_link,
                        run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
                elif e_pagina_de_login(html_pagina):
                    situacao = "bloqueado_login"
                else:
                    rota = rota_dspace(arquivo.url_final)
                    if rota is not None:
                        situacao, pdf_para_api = _buscar_pdf_dspace(
                            repo, bruto, fetcher, extrator_pdf, artigo_id, rota, meta_doi or doi_link,
                            run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
                    else:
                        rota_bs = rota_bitstream_dspace(arquivo.url_final)
                        if rota_bs is not None:
                            url_conteudo = f"{rota_bs['api']}/core/bitstreams/{rota_bs['bitstream']}/content"
                            situacao, pdf_para_api = _baixar_conteudo_dspace(
                                repo, bruto, fetcher, extrator_pdf, artigo_id, url_conteudo, meta_doi or doi_link,
                                run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
                        else:
                            candidatos = links_de_pdf(html_pagina, arquivo.url_final)
                            if pdf_url_seguir:
                                candidatos = [u for u in candidatos if u != pdf_url_seguir]
                            if candidatos:
                                situacao, pdf_para_api = _rastrear_pdf_pagina(
                                    repo, bruto, fetcher, extrator_pdf, artigo_id, candidatos,
                                    origem(arquivo.url_final), meta_doi or doi_link,
                                    run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
                            if situacao in ("sem_texto_completo", "sem_pdf_na_pagina"):
                                doi = doi_para_seguir(html_pagina, meta_doi)
                                doi_link_base = re.split(r"[?#]", doi_link, maxsplit=1)[0] if doi_link else None
                                if doi is not None and doi != doi_link_base:
                                    sit_doi, pdf_doi = _seguir_doi(
                                        repo, bruto, fetcher, extrator_pdf, artigo_id, doi, origem(arquivo.url_final),
                                        run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
                                    if sit_doi is not None:
                                        situacao, pdf_para_api = sit_doi, pdf_doi

        resolvido_por_rota = False
        if (
            rotas_doi
            and pdf_para_api is None
            and situacao not in ("pdf", "html", "pdf_api", "reaproveitado_doi", "reaproveitado_conteudo", "ja_tentado", "parou_por_custo")
        ):
            situacao, pdf_para_api, resolvido_por_rota, fez_rotas = _buscar_pdf_rotas_doi(
                repo, bruto, fetcher, extrator_pdf, rotas_doi, rotas_desligadas, artigo_id,
                situacao, meta_doi, doi_link, run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
            fez_chamada = fez_chamada or fez_rotas

        if (
            core_ativa
            and not resolvido_por_rota
            and pdf_para_api is None
            and situacao not in ("pdf", "html", "pdf_api", "reaproveitado_doi", "reaproveitado_conteudo", "ja_tentado", "parou_por_custo")
        ):
            situacao, pdf_para_api, core_ativa, fez_core = _buscar_pdf_core(
                repo, bruto, fetcher, extrator_pdf, texto_aberto, artigo_id, item.get("titulo"),
                situacao, meta_doi, doi_link, run_id, max_bytes, leitor_api, fracao_minima_texto, segredos)
            fez_chamada = fez_chamada or fez_core

        if pdf_para_api is not None:
            conteudo_pdf, url_pdf, doi_pdf = pdf_para_api
            sha_pdf = hashlib.sha256(conteudo_pdf).hexdigest()
            chave_api = hash_chave(ETAPA_LEITURA_API, leitor_api.nome, sha_pdf)
            paginas_api, reg_api = leitor_api.ler(conteudo_pdf)
            with item_gravado(repo, bruto, run_id, ETAPA_LEITURA_API, "artigo", str(artigo_id),
                              chave_api, reg_api, segredos) as cid2:
                if reg_api.erro:
                    situacao = f"falha_api: {reg_api.erro}"
                elif not paginas_api or _contar_paginas_com_texto(paginas_api) == 0:
                    situacao = "sem_texto"
                else:
                    descritor = _DescritorExtrator(leitor_api.nome, "pdf")
                    try:
                        registrar_documento(
                            repo, bruto, descritor, artigo_id, conteudo_pdf, "download",
                            url=url_pdf, doi=doi_pdf, chamada_id=cid2, run_id=run_id,
                            max_bytes=max_bytes, paginas=paginas_api)
                        situacao = "pdf_api"
                    except ValueError as exc:
                        if str(exc) == "O documento não tem texto em nenhuma página.":
                            situacao = "sem_texto"
                        else:
                            situacao = f"recusado: {exc}"
            if reg_api.extras.get("cota_diaria_esgotada"):
                raise CotaDiariaEsgotada(
                    leitor_api.nome,
                    "Os artigos restantes seguem sem documento.",
                    reg_api.extras.get("cota_renova_em_s"),
                    reg_api.extras.get("cota_motivo", "cota_diaria"),
                )

        resultados.append({"artigo_id": artigo_id, "situacao": situacao})
        if fez_chamada:
            dormir(pausa)

    return resultados


def mensagem_artigo(titulo, texto):
    """Monta a parte do artigo (título e texto por página) para envio ou criação de contexto."""
    return f"Artigo: {titulo}\n\nTexto do artigo:\n{texto.rstrip(chr(10))}"


def mensagem_pergunta(coluna):
    """Monta a pergunta de uma coluna da matriz."""
    return f"Coluna: {coluna['rotulo']}\nInstrução: {coluna['instrucao']}"


def mensagem_coluna(titulo, texto, coluna):
    """Monta a mensagem do usuário com o texto do artigo no início e a coluna no fim."""
    return mensagem_artigo(titulo, texto) + "\n\n" + mensagem_pergunta(coluna)


def _recusar_constante(constante):
    raise ValueError(f"Constante JSON inválida: {constante}")


def resposta_da_coluna(coluna_id, resposta):
    """Converte a resposta JSON de uma coluna no formato `{"celulas": [...]}` do domínio, ou `None`."""
    if not isinstance(resposta, str) or not resposta.strip():
        return None
    try:
        obj = json.loads(resposta, parse_constant=_recusar_constante)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    pagina = obj.get("pagina")
    if isinstance(pagina, int) and not isinstance(pagina, bool) and pagina == 0:
        pagina = None
    return {
        "celulas": [{
            "coluna": coluna_id,
            "valor": obj.get("valor"),
            "evidencia": obj.get("evidencia"),
            "pagina": pagina,
        }]
    }


def preencher(repo, bruto, preenchedor, run_id, artigo_ids, colunas, config, segredos=(), pausa=0.0,
              dormir=time.sleep, max_custo_usd=None, refazer=False, usar_contexto=True):
    """Preenche a matriz uma coluna por chamada para cada artigo de `artigo_ids`."""
    resultados = []
    parou_por_custo = False
    chamadas_feitas = 0
    versao = config["versao"]

    for artigo_id in artigo_ids:
        if parou_por_custo or (max_custo_usd is not None and repo.custo_execucao(run_id) >= max_custo_usd):
            parou_por_custo = True
            resultados.append({"artigo_id": artigo_id, "situacao": "parou_por_custo"})
            continue

        doc = repo.documento_do_artigo(artigo_id)
        if doc is None:
            resultados.append({"artigo_id": artigo_id, "situacao": "sem_documento"})
            continue

        existentes = {c["coluna_id"]: c for c in repo.celulas_matriz([artigo_id])}
        pendentes = []
        for col in colunas:
            cid_col = col["coluna_id"]
            cel_atual = existentes.get(cid_col)
            if cel_atual is not None:
                if cel_atual["estado"] in ("revisada", "rejeitada"):
                    continue
                if not refazer and cel_atual["documento_id"] == doc["documento_id"]:
                    continue
            chave = hash_chave(ETAPA_PREENCHER, preenchedor.nome, versao, artigo_id, doc["raw_sha256"], cid_col)
            if repo.ja_feito(run_id, chave):
                continue
            pendentes.append((col, chave))

        if not pendentes:
            resultados.append({"artigo_id": artigo_id, "situacao": "ja_preenchido"})
            continue

        texto, numeros = montar_texto_paginas(doc["paginas"], config["limite_caracteres"])
        mapa_paginas = dict(doc["paginas"])
        if len(numeros) == 1:
            n0 = numeros[0]
            cab = f"[página {n0}]\n"
            bloco_completo = f"{cab}{mapa_paginas[n0].strip()}\n"
            if len(texto) < len(bloco_completo):
                texto_enviado = texto[len(cab):] if texto.startswith(cab) else ""
                paginas_enviadas = [(n0, texto_enviado)]
            else:
                paginas_enviadas = [(n0, mapa_paginas[n0])]
        else:
            paginas_enviadas = [(n, mapa_paginas[n]) for n in numeros]

        nome_contexto = None
        modo_citacoes = getattr(preenchedor, "modo", "json") == "citacoes"
        pode_contexto = usar_contexto and not modo_citacoes and len(pendentes) >= 2 and callable(getattr(preenchedor, "criar_contexto", None))
        if pode_contexto:
            chave_ctx = hash_chave(
                ETAPA_PREENCHER, "contexto", preenchedor.nome, versao, artigo_id, doc["raw_sha256"],
                *(col["coluna_id"] for col, _ in pendentes),
            )
            if not repo.ja_feito(run_id, chave_ctx):
                nome_contexto, reg_ctx = preenchedor.criar_contexto(
                    config["sistema"], mensagem_artigo(doc["titulo"], texto))
                chamadas_feitas += 1
                with item_gravado(repo, bruto, run_id, ETAPA_PREENCHER, "artigo", str(artigo_id),
                                  chave_ctx, reg_ctx, segredos):
                    pass
                if reg_ctx.extras.get("cota_diaria_esgotada"):
                    raise CotaDiariaEsgotada(
                        preenchedor.nome,
                        "Os artigos restantes seguem sem preenchimento.",
                        reg_ctx.extras.get("cota_renova_em_s"),
                        reg_ctx.extras.get("cota_motivo", "cota_diaria"),
                    )
                dormir(pausa)

        gravadas = invalidas = falhas = 0
        parou_no_meio = False
        try:
            for col, chave in pendentes:
                if chamadas_feitas > 0 and max_custo_usd is not None and repo.custo_execucao(run_id) >= max_custo_usd:
                    parou_por_custo = True
                    parou_no_meio = True
                    break

                if nome_contexto is not None:
                    instr = Instrucoes(versao, config["sistema"], mensagem_pergunta(col), config["esquema"])
                    res = preenchedor.preencher(instr, col, paginas_enviadas, contexto=nome_contexto)
                elif modo_citacoes:
                    instr = Instrucoes(
                        versao, config["sistema"], f"Artigo: {doc['titulo']}\n\n" + mensagem_pergunta(col), config["esquema"])
                    res = preenchedor.preencher(instr, col, paginas_enviadas)
                else:
                    instr = Instrucoes(
                        versao, config["sistema"], mensagem_coluna(doc["titulo"], texto, col), config["esquema"])
                    res = preenchedor.preencher(instr, col, paginas_enviadas)
                chamadas_feitas += 1
                reg = res.chamada
                resp_col = None
                if reg.erro is None:
                    resp_col = resposta_da_coluna(col["coluna_id"], res.texto_resposta)
                    if resp_col is None:
                        reg.erro = "resposta_json_invalida"

                with item_gravado(repo, bruto, run_id, ETAPA_PREENCHER, "artigo", str(artigo_id),
                                  chave, reg, segredos) as cid:
                    if reg.erro is not None:
                        falhas += 1
                    else:
                        celulas, _ = validar_resposta_matriz(
                            [{"id": col["coluna_id"]}], dict(paginas_enviadas), resp_col)
                        res_salvo = repo.salvar_celulas_matriz(artigo_id, doc["documento_id"], celulas, cid, versao)
                        gravadas += res_salvo["gravadas"]
                        invalidas += sum(1 for c in celulas if not c["valido"])

                if reg.extras.get("cota_diaria_esgotada"):
                    raise CotaDiariaEsgotada(
                        preenchedor.nome,
                        "Os artigos restantes seguem sem preenchimento.",
                        reg.extras.get("cota_renova_em_s"),
                        reg.extras.get("cota_motivo", "cota_diaria"),
                    )
                dormir(pausa)
        finally:
            if nome_contexto is not None and callable(getattr(preenchedor, "apagar_contexto", None)):
                preenchedor.apagar_contexto(nome_contexto)

        resultados.append({
            "artigo_id": artigo_id,
            "situacao": "parou_por_custo" if parou_no_meio else "preenchido",
            "gravadas": gravadas,
            "invalidas": invalidas,
            "falhas": falhas,
        })

    return resultados
