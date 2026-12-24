import argparse
import contextlib
import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

import config.execucao_paga as config_execucao_paga
import config.settings as S
from config import consultas as C, matriz as CM, prompts as P, vocabulario as V, triagem_escopo as TE
from config.categorias_referencias import CATEGORIAS_REFERENCIAS
from config.eixos_tematicos import EIXOS_EXPLORACAO, EIXOS_TEMATICOS
from config.modelos_exportacao import MODELOS_REFERENCIAS, MODELO_REFERENCIAS_PADRAO
from composicao import Fabrica, banco_do_ambiente, banco_escolhido
from dominio.esquemas import esquema_classificacao
from dominio.modelos import ParametrosClassificacao
from dominio.precos import preco_valido
from dominio import comandos as CMD
from dominio import prompt_execucao as PE
from dominio.erros import ColetaEmAndamento, CotaDiariaEsgotada
from dominio.execucao_paga import (
    COMANDOS_EXECUTAVEIS_POR_PEDIDO,
    COMANDO_JOB_ADMINISTRATIVO,
    M_ARGUMENTOS_RECUSADOS,
    M_BANCO,
    M_COMANDO_NAO_EXECUTADO,
    M_EXECUCAO_TERMINOU,
    M_JOB_ADMIN_INVALIDO,
    M_JOB_ADMIN_SO_MIGRAR,
    M_NUVEM_SEM_PEDIDO,
    M_PEDIDO_INDISPONIVEL,
    M_PEDIDO_INVALIDO,
    M_SEM_EXECUCAO,
    valor_usd_valido,
)
from dominio.entrada import separar_runs, descricao_motivos_falha_download
from dominio import parametros_coleta as PC
from dominio.parametros_coleta import M_ESTRATIFICAR_REFERENCIAS, M_LIMITE_ACADEMICO, M_LISTAR_RETOMAR, OpcoesBuscaGeral
from dominio import auditoria_negativos as AN
from dominio import cadastro_termos, casos_estaduais, vitrine_rsl
from dominio.erros import CotaDiariaEsgotada, ErroCadastroTermos
from dominio.modelos import Termo
from dominio.rotulagem import FOLGA_PADRAO as FOLGA_PADRAO_ROTULAGEM
from dominio.servicos import gerar_consultas_web, palavras_chave_tecnologia, dominio_de
from dominio.triagem_escopo import atomo_do_modelo_de_consulta, estimar_custo
from dominio import embeddings as DE
from aplicacao import busca_academica, busca_literatura, busca_web, classificacao, download, embeddings as embeddings_app, estimativa_coleta, exportacao, manual, rotulagem, triagem_escopo, catalogo, matriz as matriz_app, metadados as metadados_app
from aplicacao.planejamento import planejar_download, planejar_classificacao
from infra.log import iniciar_log
from infra.util import coletar_ambiente

ETAPAS = {
    "academico": ["academico"],
    "busca-web": ["busca_web"],
    "baixar": ["download"],
    "classificar": ["classificacao"],
    "pipeline-uf": ["busca_web", "download", "classificacao"],
    "tudo": ["academico", "busca_web", "download", "classificacao"],
    "buscar-literatura": ["literatura"],
}


# arquivos de acompanhamento que nao mudam o comportamento do codigo: nao contam para "arvore suja"
_FORA_DO_CODIGO = (":!DECISIONS.md", ":!.gitignore")


def _git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL, cwd=S.RAIZ)


def _commit_git():
    """Commit curto. Com alteracoes nao commitadas (inclusive arquivos novos), acrescenta `+sujo:<hash>` do
    conteudo, para que a execucao nao seja atribuida a um commit cujo codigo ela nao rodou."""
    try:
        commit = _git("rev-parse", "--short", "HEAD").decode().strip()
        status = _git("status", "--porcelain", "--untracked-files=all", "--", ".", *_FORA_DO_CODIGO).decode()
        if not status.strip():
            return commit
        h = hashlib.sha256(status.encode())
        h.update(_git("diff", "HEAD", "--", ".", *_FORA_DO_CODIGO))
        for linha in status.splitlines():
            if linha.startswith("??"):
                try:
                    h.update((Path(S.RAIZ) / linha[3:]).read_bytes())
                except OSError:
                    pass
        return f"{commit}+sujo:{h.hexdigest()[:8]}"
    except Exception:
        v = (os.environ.get("CODIGO_COMMIT") or "").strip()
        return v if re.fullmatch(r"[0-9a-f]{7,40}", v) else None


def _ambiente(args):
    """Versoes, pausas e argumentos da execucao: ficam em execucoes.ambiente_json, fora do hash da configuracao."""
    lock = Path(S.RAIZ) / "requirements.lock.txt"
    return json.dumps(coletar_ambiente({
        "pausas": S.PAUSAS, "argumentos": vars(args),
        "requirements_lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.exists() else None}),
        ensure_ascii=False, sort_keys=True, default=str)


def _params_classificacao():
    esquema = esquema_classificacao(tuple(V.TECNOLOGIAS), tuple(V.STATUS), V.CONFIANCA)
    return ParametrosClassificacao(
        versao_prompt=P.PROMPT_VERSAO, sistema=P.SYSTEM_PROMPT, usuario_template=P.USER_PROMPT,
        esquema=esquema, tecnologias=tuple(V.TECNOLOGIAS), status=tuple(V.STATUS),
        max_chars=S.CLASSIFICACAO["max_chars_texto"],
        usar_snippet_se_falhar=S.CLASSIFICACAO["usar_snippet_se_falhar"],
        palavras_tecnologia={k: tuple(sorted(palavras_chave_tecnologia(v))) for k, v in V.TECNOLOGIAS.items()})


_AJUDA_TECNOLOGIAS = ("busca só estas tecnologias (chaves de config/vocabulario.py::TECNOLOGIAS: " + ", ".join(V.TECNOLOGIAS)
                      + "); padrão: todas. Serve para amostras pequenas")


def _tecnologias_da_busca(args):
    """RC14: tecnologias que a busca web usa. Sem --tecnologias, todas as de `V.TECNOLOGIAS`; com ele, só as listadas
    (amostra pequena, regra 11). Só restringe a BUSCA: o classificador continua aceitando todas as categorias."""
    pedidas = getattr(args, "tecnologias", None)
    if not pedidas:
        return dict(V.TECNOLOGIAS)
    invalidas = [t for t in pedidas if t not in V.TECNOLOGIAS]
    if invalidas:
        raise SystemExit(f"Tecnologia desconhecida em --tecnologias: {', '.join(invalidas)}. "
                         f"Chaves válidas: {', '.join(V.TECNOLOGIAS)}.")
    return {k: v for k, v in V.TECNOLOGIAS.items() if k in pedidas}


def estimar(args):
    tecnologias = _tecnologias_da_busca(args)
    ufs = {k: v for k, v in C.UFS.items() if not getattr(args, "ufs", None) or k in args.ufs}
    consultas = gerar_consultas_web(C.MODELOS_WEB, tecnologias, ufs, C.MUNICIPIOS, C.MODELOS_WEB_MUNICIPAIS)
    termos = _termos_padrao(getattr(args, "banco", "real"))
    print(f"Academic terms: {len(termos)} | pages per term (max.): {C.MAX_PAGINAS_ACADEMICO}")
    print(f"Academic search credits (worst case): {len(termos) * C.MAX_PAGINAS_ACADEMICO}")
    print(f"Web queries: {len(consultas)} | estimated cost: US$ {len(consultas) * S.PRECO_BUSCA_WEB_USD:.2f}")
    print(f"Pages to download (ceiling): {C.POLITICA_DOWNLOAD.max_urls_por_uf * len(ufs)}")
    print(f"Classifications (ceiling): {C.POLITICA_DOWNLOAD.max_urls_por_uf * len(ufs)} (cost depends on the model and text sizes)")
    fab = Fabrica(simulado=args.simulado)
    # C9: sem chave (ou sem adaptador) a estimativa continua valendo; so o saldo fica indisponivel.
    # O endpoint de conta da SerpApi e gratuito e nao conta na cota (documentacao, consultada em 14/10/2026).
    try:
        saldo = getattr(fab.academico, "saldo", lambda: None)()
        print(f"Academic provider balance: {saldo}")
    except (Exception, SystemExit) as e:      # a fabrica encerra com SystemExit quando falta a chave
        print(f"Saldo: indisponível ({e})")


def _avisar_cota_diaria(e, cmd, run_id):
    """Mensagem unica para a parada por cota diaria esgotada (sem traceback): a execucao fica interrompida e se retoma."""
    if getattr(e, "motivo", "") == "saldo":
        logging.warning("Parada: %s Depois de colocar crédito no projeto, retome com: python main.py %s ... --retomar %s",
                        e, cmd, run_id)
        return
    logging.warning("Parada: %s Resume com --retomar %s depois que a cota renovar (a cota diária renova à meia-noite no "
                    "horário do Pacífico, 04h no horário de Brasília durante o horário de verão americano e 05h fora "
                    "dele). Comando: python main.py %s ... --retomar %s", e, run_id, cmd, run_id)


def listagem_download(repo, de, ufs, limite, so_sem_pagina, so_falha=None, urls=None) -> dict:
    """O que `baixar` faria: candidatos, descartes, páginas escolhidas e a tentativa anterior de cada par. Só lê o banco."""
    cands, decisao, _ = planejar_download(repo, de, C.POLITICA_DOWNLOAD, set(ufs), 0, "", so_sem_pagina, so_falha, urls)
    ultimas = repo.ultimas_tentativas_download()
    escolhidas, vistas = [], set()
    for c, ok, _motivo in sorted(decisao, key=lambda d: (d[0].url_id, d[0].uf)):
        if ok:
            if limite and c.url_id not in vistas and len(vistas) >= limite:
                break
            vistas.add(c.url_id)
            escolhidas.append(c)
    descartes = {}
    for _, ok, motivo in decisao:
        if not ok:
            descartes[motivo] = descartes.get(motivo, 0) + 1
    return {
        "candidatos": len(cands),
        "descartes": dict(sorted(descartes.items())),
        "paginas": len(vistas),
        "itens": [{"url_id": c.url_id, "uf": c.uf, "dominio": c.dominio,
                   "tentativa_anterior": ":".join(ultimas[c.url_id]) if c.url_id in ultimas else "nunca_tentada"}
                  for c in escolhidas],
    }


def listagem_classificacao(repo, de, ufs, limite, so_nao_classificadas, urls, params, classificador_nome) -> dict:
    """O que `classificar` faria: itens que entram (página, trecho ou sem texto) e quantos são usáveis. Só lê o banco."""
    itens = planejar_classificacao(repo, de, set(ufs), urls, so_nao_classificadas, params.versao_prompt, classificador_nome)
    linhas, usaveis = [], 0
    for i in itens:
        if i.texto_path:
            texto = "pagina"
        elif params.usar_snippet_se_falhar and (i.titulo or i.snippet):
            texto = "snippet"
        else:
            texto = "sem_texto"
        if texto != "sem_texto":
            if limite and usaveis >= limite:
                break
            usaveis += 1
        linhas.append({"url_id": i.url_id, "uf": i.uf, "dominio": dominio_de(i.url), "texto": texto})
    return {"usaveis": usaveis, "itens": linhas}


def _listar_download(args, repo, de, ufs):
    """--listar de `baixar`: mostra o que SERIA baixado. So le o banco: nada e baixado nem gravado (nem a execucao)."""
    r = listagem_download(repo, de, ufs, args.limite, args.so_sem_pagina, args.so_falha, args.urls)
    filtros = [f for f, v in (("--so-sem-pagina", args.so_sem_pagina), (f"--so-falha {args.so_falha}", args.so_falha),
                              ("--urls " + " ".join(str(u) for u in args.urls or []), args.urls)) if v] or ["nenhum"]
    print(f"Execuções de entrada (--de): {', '.join(de)} | filtros de resgate: {', '.join(filtros)}")
    print(f"Candidatos depois dos filtros: {r['candidatos']} | descartados na seleção: "
          + (", ".join(f"{m} {n}" for m, n in r["descartes"].items()) or "0"))
    print(f"Seriam baixadas: {r['paginas']} páginas ({len(r['itens'])} pares URL/UF; uma página serve a todas as UFs em que "
          f"aparece; por --limite: {args.limite or 'sem limite'}). Nada foi baixado nem gravado.")
    if args.auditoria:
        print("A amostra de --auditoria depende do run_id da execução e não é mostrada aqui.")
    print("url_id  UF  domínio  motivo  tentativa anterior (resultado:motivo)")
    for i in r["itens"]:
        print(f"{i['url_id']:>6}  {i['uf']}  {i['dominio']}  selecionada  {i['tentativa_anterior']}")


def _listar_classificacao(args, repo, de, ufs, params, classificador_nome):
    """--listar de `classificar`: mostra o que SERIA classificado. So le o banco: nenhuma chamada e nenhuma gravacao."""
    r = listagem_classificacao(repo, de, ufs, args.limite, args.so_nao_classificadas, args.urls, params, classificador_nome)
    filtros = [f for f, v in (("--so-nao-classificadas", args.so_nao_classificadas),
                              ("--urls " + " ".join(str(u) for u in args.urls or []), args.urls)) if v] or ["nenhum"]
    print(f"Execuções de entrada (--de): {', '.join(de)} | filtros: {', '.join(filtros)} | prompt {params.versao_prompt}")
    print(f"Seriam classificados: {r['usaveis']} itens (por --limite: {args.limite or 'sem limite'}). "
          "Nenhuma chamada foi feita e nada foi gravado.")
    print("url_id  UF  domínio  motivo (texto enviado)")
    for i in r["itens"]:
        motivo = "sem_texto (seria ignorado)" if i["texto"] == "sem_texto" else i["texto"]
        print(f"{i['url_id']:>6}  {i['uf']}  {i['dominio']}  {motivo}")


def _nome_do_classificador() -> str:
    """O mesmo `nome` que o adaptador do classificador configurado monta (`provedor:modelo`)."""
    return f"{S.PROVEDORES['classificador']}:{_opcoes_llm()['modelo']}"


def _limite(texto):
    """--limite: inteiro maior ou igual a 1 (zero ou negativo significariam "sem limite" e chamadas pagas sem teto)."""
    try:
        n = int(texto)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError("precisa ser um inteiro maior ou igual a 1")
    return n


@contextlib.contextmanager
def _com_trava_de_coleta(repo):
    """Executa sob a trava de coleta do repositório, convertendo conflito em SystemExit."""
    try:
        with repo.trava_de_coleta():
            yield
    except ColetaEmAndamento:
        raise SystemExit(M_COLETA_EM_ANDAMENTO)


def _semear_cadastro_vies(repo) -> bool:
    """Carrega o cadastro de termos do banco vies com os conjuntos iniciais, se ele ainda estiver vazio (ver
    `RepositorioSQLite.garantir_cadastro`). Devolve True quando carregou."""
    return repo.garantir_cadastro(C.CONJUNTOS_LITERATURA, datetime.now(timezone.utc).isoformat())


def rodar(args, etapas):
    banco = getattr(args, "banco", "real")
    usa_cadastro = banco == "vies" and ("academico" in etapas or "literatura" in etapas)
    livres_limpos = _conferir_consultas_livres(args, conferir_escolhidos=not usa_cadastro)
    if "literatura" in etapas and not getattr(args, "conjunto", None) and not livres_limpos:
        raise SystemExit("buscar-literatura precisa de --conjunto ou --consultas-livres.")
    tecnologias = _tecnologias_da_busca(args)       # valida antes de abrir o banco ou exigir chave
    if "literatura" in etapas and banco == "real" and not args.simulado:
        raise SystemExit("buscar-literatura grava no banco vies: use --banco vies (ou --simulado para testar sem custo).")
    if "literatura" in etapas and banco == "real" and getattr(args, "conjunto", None):
        for cj in args.conjunto:
            if cj not in C.CONJUNTOS_LITERATURA:
                raise SystemExit(f"--conjunto: {cj} não é conjunto de config/consultas.py.")
    if args.limite and "academico" in etapas:
        raise SystemExit(M_LIMITE_ACADEMICO)
    if getattr(args, "listar", False) and args.retomar:
        raise SystemExit(M_LISTAR_RETOMAR)
    fab = Fabrica(simulado=args.simulado)
    repo = fab.repo
    snap = None if usa_cadastro else S.snapshot_config(banco)
    # C5: na retomada, sem --de, reaproveita o --de guardado na execucao original (uma ou varias execucoes)
    de = separar_runs(args.de) or separar_runs(repo.obter_run_origem(args.retomar) if args.retomar else None)
    if args.retomar and args.limite is None:
        gravados = repo.argumentos_da_execucao(args.retomar)
        if gravados is None:
            raise SystemExit(f"Os argumentos gravados da execução {args.retomar} estão ilegíveis. Ao retomar, informe --limite.")
        anterior = gravados.get("limite")
        if anterior:
            raise SystemExit(f"Esta execução foi criada com --limite {anterior}. Ao retomar, repita --limite {anterior}: "
                             "sem ele a retomada não teria teto de chamadas.")
    if args.retomar and args.cmd in ("classificar", "pipeline-uf"):
        gravados = repo.argumentos_da_execucao(args.retomar)
        if gravados is None:
            raise SystemExit(f"Os argumentos gravados da execução {args.retomar} estão ilegíveis: "
                             "não dá para conferir o --max-custo da retomada.")
        anterior = gravados.get("max_custo")
        if anterior is not None and anterior != getattr(args, "max_custo", None):
            raise SystemExit(f"Esta execução foi criada com --max-custo {anterior}. Ao retomar, repita --max-custo {anterior}: "
                             "sem ele a retomada não teria teto de custo.")
    if args.retomar and "literatura" in etapas:
        # a retomada nao amplia a busca (regra 11): mesmo comando e mesmos conjuntos, na mesma ordem
        gravados = repo.argumentos_da_execucao(args.retomar)
        if gravados is None:
            raise SystemExit(f"Os argumentos gravados da execução {args.retomar} estão ilegíveis: "
                             "não dá para conferir o --conjunto da retomada.")
        if gravados.get("cmd") != "buscar-literatura":
            raise SystemExit(f"A execução {args.retomar} não é uma execução de buscar-literatura neste banco.")
        antes = gravados.get("conjunto")
        if not (isinstance(antes, list) and antes and all(isinstance(c, str) for c in antes)):
            raise SystemExit(f"Os argumentos gravados da execução {args.retomar} estão ilegíveis: "
                             "não dá para conferir o --conjunto da retomada.")
        antes = list(dict.fromkeys(antes))
        if antes != list(dict.fromkeys(args.conjunto)):
            raise SystemExit(f"Esta execução foi criada com --conjunto {' '.join(antes)}. Ao retomar, repita "
                             f"--conjunto {' '.join(antes)}: ampliar a busca exige uma execução nova.")
    # C5: etapa que le o resultado de outra etapa que nao roda no mesmo comando exige --de
    precisa_de = (("download" in etapas and "busca_web" not in etapas)
                  or ("classificacao" in etapas and "download" not in etapas))
    if precisa_de and not de:
        raise SystemExit(f"O comando '{args.cmd}' lê dados de uma etapa anterior que não roda nele: "
                         "informe --de <run_id> com a execução que contém essa entrada.")
    # filtros de resgate e --listar (so `baixar` e `classificar`): validam e mostram antes de criar a execucao
    so_sem_pagina, so_falha, urls = (getattr(args, k, None) for k in ("so_sem_pagina", "so_falha", "urls"))
    so_nao_classificadas, listar = getattr(args, "so_nao_classificadas", False), getattr(args, "listar", False)
    ufs = {k: v for k, v in C.UFS.items() if not args.ufs or k in args.ufs}
    if listar or so_sem_pagina or so_falha or urls or so_nao_classificadas:
        repo.validar_runs_origem(de)
        if etapas == ["download"]:
            if listar:
                return _listar_download(args, repo, de, ufs)
            planejar_download(repo, de, C.POLITICA_DOWNLOAD, set(ufs), 0, "", so_sem_pagina, so_falha, urls)
        elif etapas == ["classificacao"]:
            nome_cl = fab.classificador.nome if so_nao_classificadas else None
            if listar:
                return _listar_classificacao(args, repo, de, ufs, _params_classificacao(), nome_cl)
            planejar_classificacao(repo, de, set(ufs), urls, so_nao_classificadas, P.PROMPT_VERSAO, nome_cl)
    precos_cl = tokens_cl = None
    if getattr(args, "max_custo", None) is not None:
        teto_cl = _teto_da_classificacao()
        if teto_cl is None:
            raise SystemExit(M_MAX_CUSTO_SEM_PRECO)
        precos_cl, tokens_cl = teto_cl
    with _com_trava_de_coleta(repo):
        vigente = None
        if usa_cadastro:
            _semear_cadastro_vies(repo)
            vigente = _cadastro_vigente(repo)
            termos_vigentes, conjuntos_vigentes, _ = vigente
            if "academico" in etapas and getattr(args, "termos", None):
                ids_vigentes = {t.id for t in termos_vigentes}
                for tid in args.termos:
                    if tid not in ids_vigentes:
                        raise SystemExit(f"--termos: {tid} não é termo do cadastro do banco vies.")
            if "literatura" in etapas and getattr(args, "conjunto", None):
                for cj in args.conjunto:
                    if cj not in conjuntos_vigentes:
                        raise SystemExit(f"--conjunto: {cj} não é conjunto do cadastro do banco vies.")
            if livres_limpos:
                escolhidos = (
                    _termos_da_execucao(args, vigente=vigente)
                    if "academico" in etapas
                    else [t for _, ts in _conjuntos_da_execucao(args, vigente=vigente) for t in ts]
                )
                _conferir_livres_ja_escolhidas(livres_limpos, escolhidos)
            snap = S.snapshot_config("vies", cadastro=vigente)
        run_id = repo.iniciar_execucao(args.cmd + (" [simulado]" if args.simulado else ""),
                                       snap["hash"], snap["json"], _commit_git(), args.retomar, run_origem=de,
                                       ambiente_json=_ambiente(args))
        iniciar_log(run_id, S.LOG_DIR)
        termos = _termos_da_execucao(args, vigente=vigente) if "academico" in etapas else _termos_da_execucao(args)
        # where each stage reads from: from the run itself if the previous stage runs together; otherwise from --de
        origem_dl = run_id if "busca_web" in etapas else de
        origem_cl = run_id if "download" in etapas else de
        logging.info("run_id=%s | stages=%s | states=%d | simulated=%s", run_id, etapas, len(ufs), args.simulado)

        status = "concluida"
        try:
            if getattr(args, "pedido", None) is not None:
                repo.vincular_run_pedido_execucao_paga(pedido_id=args.pedido, run_id=run_id)
            if "academico" in etapas:
                saldo = getattr(fab.academico, "saldo", lambda: None)
                repo.registrar_saldo(run_id, fab.academico.nome, "inicio", saldo())
                filtros_acad = _filtros_academicos(args)
                termos_acad = termos + _resolver_consultas_livres(repo, run_id, livres_limpos, vigente=vigente)
                if banco == "vies" and termos_acad:
                    repo.registrar_consultas_da_execucao(run_id, [(t.id, t.query) for t in termos_acad])
                busca_academica.executar(repo, fab.bruto, fab.academico, run_id, termos_acad, filtros_acad,
                                         args.paginas or C.MAX_PAGINAS_ACADEMICO, fab.segredos, S.PAUSAS["busca_academica"])
                repo.registrar_saldo(run_id, fab.academico.nome, "fim", saldo())
            if "literatura" in etapas:
                conjuntos = _conjuntos_da_execucao(args, vigente=vigente)
                termos_livres = _resolver_consultas_livres(repo, run_id, livres_limpos, vigente=vigente)
                if termos_livres:
                    conjuntos = [*conjuntos, ("livre", termos_livres)]
                todas_lit = [t for _, ts in conjuntos for t in ts]
                if banco == "vies" and todas_lit:
                    repo.registrar_consultas_da_execucao(run_id, [(t.id, t.query) for t in todas_lit])
                busca_literatura.executar(repo, fab.bruto, fab.busca_web, run_id, conjuntos, C.FILTROS_LITERATURA_WEB,
                                          fab.segredos, S.PAUSAS["busca_web"], args.limite)
            if "busca_web" in etapas:
                consultas = _consultas_busca_web(args)
                busca_web.executar(repo, fab.bruto, fab.busca_web, run_id, consultas, C.PERFIS_BUSCA_WEB,
                                   fab.segredos, S.PAUSAS["busca_web"], args.limite)
            if "download" in etapas:
                download.executar(repo, fab.bruto, fab.fetcher, fab.extrator, run_id, origem_dl,
                                  C.POLITICA_DOWNLOAD, fab.segredos, S.PAUSAS["download"], args.limite, set(ufs),
                                  auditoria=args.auditoria or 0, semente=run_id,
                                  max_falhas_por_pagina=S.DOWNLOAD["max_falhas_por_pagina"],
                                  so_sem_pagina=bool(so_sem_pagina), so_falha=so_falha, urls=urls)
            if "classificacao" in etapas:
                classificacao.executar(repo, fab.bruto, fab.classificador, run_id, origem_cl, _params_classificacao(),
                                       C.UFS, fab.segredos, S.PAUSAS["classificacao"], args.limite, set(ufs),
                                       max_falhas_por_item=S.CLASSIFICACAO["max_falhas_por_item"],
                                       so_nao_classificadas=so_nao_classificadas, urls=urls,
                                       max_custo_usd=getattr(args, "max_custo", None), precos=precos_cl,
                                       tokens_saida_max=tokens_cl, caracteres_por_token=TE.CARACTERES_POR_TOKEN)
        except KeyboardInterrupt:
            repo.desfazer()                             # o que ficou pendente (sem confirmar) nao entra no banco
            status = "interrompida"
            logging.warning("Interrupted. Resume with: python main.py %s --retomar %s", args.cmd + _sufixo_banco(args), run_id)
        except CotaDiariaEsgotada as e:
            status = "interrompida"
            _avisar_cota_diaria(e, args.cmd + _sufixo_banco(args), run_id)
        except SystemExit:
            # a fabrica encerra com SystemExit (ex.: falta de chave); a execucao nao pode constar como concluida
            repo.desfazer()
            status = "falhou"
            raise
        except Exception:
            repo.desfazer()
            status = "falhou"
            logging.exception("Run failed")
        finally:
            repo.finalizar_execucao(run_id, status)
            logging.info("Run %s: %s", run_id, status)


def _termos_padrao(banco):
    """Os termos academicos que rodam sem --termos: no banco real, os da Tarefa 2 sem os compostos (desligados por
    padrao); no de vies, as consultas dos conjuntos A e B."""
    return list(C.TERMOS) if banco == "real" else S.termos_do_banco(banco)


def _conferir_cadastro_lido(termos_c, conjuntos_c) -> str:
    """Confere os campos de texto do cadastro lido (conjuntos antes de termos) e devolve a versão."""
    for cj in conjuntos_c:
        for campo in ("nome", "descricao"):
            if not isinstance(getattr(cj, campo), str):
                ident = cj.nome if isinstance(cj.nome, str) else repr(cj.nome)
                raise SystemExit(
                    f"O cadastro de termos do banco vies tem um valor inválido no conjunto {ident}; corrija pelo painel."
                )
    for t in termos_c:
        for campo in ("id", "texto", "idioma", "grupo", "conjunto", "pai", "variante"):
            if not isinstance(getattr(t, campo), str):
                ident = t.id if isinstance(t.id, str) else repr(t.id)
                raise SystemExit(
                    f"O cadastro de termos do banco vies tem um valor inválido no termo {ident}; corrija pelo painel."
                )
    return cadastro_termos.versao_cadastro(termos_c, conjuntos_c)


def _cadastro_vigente(repo):
    """Lê o cadastro duas vezes em sequência, valida consistência/tipos e devolve termos, conjuntos e versão."""
    def _ler():
        try:
            return repo.cadastro_termos()
        except TypeError:
            raise SystemExit(
                "O cadastro de termos do banco vies tem um valor inválido; corrija pelo painel."
            ) from None

    termos_1, conjuntos_1 = _ler()
    versao_1 = _conferir_cadastro_lido(termos_1, conjuntos_1)
    termos_2, conjuntos_2 = _ler()
    versao_2 = _conferir_cadastro_lido(termos_2, conjuntos_2)
    if versao_1 != versao_2:
        raise SystemExit("O cadastro de termos do banco vies mudou durante a leitura; rode o comando de novo.")

    termos_vigentes, conjuntos_vigentes, versao = cadastro_termos.vigente_do_cadastro(termos_2, conjuntos_2)
    if not termos_vigentes:
        raise SystemExit("O cadastro de termos do banco vies não tem termo ativo.")
    return termos_vigentes, conjuntos_vigentes, versao


def _termos_da_execucao(args, vigente=None):
    """Resolve os termos da coleta a partir de `args`, usando o cadastro vigente no `vies` ou o padrão do banco."""
    if vigente is not None:
        todos_termos = vigente[0]
        if getattr(args, "termos", None):
            return [t for t in todos_termos if t.id in args.termos]
        return list(todos_termos)
    banco = getattr(args, "banco", "real")
    if getattr(args, "termos", None):
        todos_termos = S.termos_do_banco(banco)
        return [t for t in todos_termos if t.id in args.termos]
    return _termos_padrao(banco)


def _filtros_academicos(args):
    """Monta os filtros acadêmicos da coleta aplicando `--idioma-resultados` quando informado."""
    idioma = getattr(args, "idioma_resultados", None)
    return dataclasses.replace(C.FILTROS_ACADEMICOS, idioma_resultados=idioma) if idioma else C.FILTROS_ACADEMICOS


def _conjuntos_da_execucao(args, vigente=None):
    """Resolve os conjuntos da busca de literatura na ordem informada, sem repetições."""
    mapa = vigente[1] if vigente is not None else C.CONJUNTOS_LITERATURA
    return [(k, mapa[k]) for k in dict.fromkeys(args.conjunto or ())]


def _conferir_livres_ja_escolhidas(limpos: list[str], escolhidos) -> None:
    """Recusa consulta livre que repete um termo já incluído na coleta."""
    chaves_escolhidas = {cadastro_termos.chave_igualdade(t.query) for t in escolhidos}
    for limpo in limpos:
        if cadastro_termos.chave_igualdade(limpo) in chaves_escolhidas:
            raise SystemExit(f"--consultas-livres: {limpo} já está entre os termos escolhidos.")


def _conferir_consultas_livres(args, conferir_escolhidos: bool = True) -> list[str]:
    """Valida `--consultas-livres` antes de abrir o banco; devolve os textos limpos."""
    brutas = getattr(args, "consultas_livres", None)
    if brutas is None:
        return []
    if getattr(args, "banco", "real") != "vies":
        raise SystemExit("--consultas-livres só vale no banco vies (use --banco vies).")
    if getattr(args, "retomar", None) is not None:
        raise SystemExit("--consultas-livres não vale com --retomar.")
    limpos: list[str] = []
    vistas: set[str] = set()
    for texto in brutas:
        try:
            limpo = cadastro_termos.limpar_texto_termo(texto, ())
        except ErroCadastroTermos as e:
            raise SystemExit(f"--consultas-livres: {e}") from None
        chave = cadastro_termos.chave_igualdade(limpo)
        if chave in vistas:
            raise SystemExit(f"--consultas-livres: consulta repetida: {limpo}")
        vistas.add(chave)
        limpos.append(limpo)

    if conferir_escolhidos:
        escolhidos = (
            _termos_da_execucao(args)
            if getattr(args, "cmd", None) == "academico"
            else [t for _, ts in _conjuntos_da_execucao(args) for t in ts]
        )
        _conferir_livres_ja_escolhidas(limpos, escolhidos)
    return limpos


def _resolver_consultas_livres(repo, run_id: str, livres_limpos: list[str], vigente=None) -> list[Termo]:
    """Mapeia cada consulta livre para um termo vigente/configurado igual ou um termo temporário `LX`."""
    if not livres_limpos:
        return []
    base = vigente[0] if vigente is not None else S.termos_do_banco("vies")
    configurados: dict[str, Termo] = {}
    for t in base:
        configurados.setdefault(cadastro_termos.chave_igualdade(t.query), t)
    resolvidos: list[Termo] = []
    for texto in livres_limpos:
        chave = cadastro_termos.chave_igualdade(texto)
        if chave in configurados:
            resolvidos.append(configurados[chave])
        else:
            codigo = repo.registrar_termo_temporario(texto, run_id, datetime.now(timezone.utc).isoformat())
            resolvidos.append(Termo(codigo, texto, "pt", "livre"))
    return resolvidos


def _consultas_busca_web(args) -> list:
    """Lista de `ConsultaWeb` da etapa `busca-web` para execução e estimativa."""
    tecnologias = _tecnologias_da_busca(args)
    ufs = {k: v for k, v in C.UFS.items() if not args.ufs or k in args.ufs}
    return [
        c
        for c in gerar_consultas_web(C.MODELOS_WEB, tecnologias, ufs, C.MUNICIPIOS, C.MODELOS_WEB_MUNICIPAIS)
        if not args.perfil or c.perfil == args.perfil
    ]


def opcoes_estadual_do_pedido() -> PC.OpcoesEstadual:
    """Opções da busca estadual na web do banco `vies` lidas da configuração."""
    return PC.OpcoesEstadual(
        bancos=("vies",),
        ufs=tuple(C.UFS),
        tecnologias=tuple(V.TECNOLOGIAS),
        perfis=tuple(C.PERFIS_BUSCA_WEB),
    )


def opcoes_triagem_do_pedido() -> PC.OpcoesTriagem:
    """Opções de triagem de escopo do banco `vies` lidas da configuração."""
    return PC.OpcoesTriagem(
        fontes=("artigos", "referencias"),
        lote_maximo=TE.LOTE_MAXIMO_VIES,
        lote_padrao=TE.LOTE_PADRAO_VIES,
        max_custo_padrao_usd=TE.MAX_CUSTO_PADRAO_VIES_USD,
        config_prompt=TE.config_vies(EIXOS_EXPLORACAO),
    )


def _valores_estaduais_do_ns(ns) -> dict:
    """Os valores de um comando estadual lidos do namespace: sem os que não foram informados, sem as caixas desligadas e
    sem `--auditoria 0` (o padrão)."""
    valores = {}
    for chave in ("banco", "de", "ufs", "tecnologias", "perfil", "limite", "auditoria", "max_custo",
                  "so_sem_pagina", "so_nao_classificadas"):
        val = getattr(ns, chave, None)
        if val is None or val is False or (chave == "auditoria" and val == 0):
            continue
        valores[chave] = val
    return valores


def validar_argumentos_do_pedido(argumentos, vigente=None) -> argparse.Namespace:
    """Valida a lista de argumentos de um pedido pago e devolve o namespace da CLI."""
    if not isinstance(argumentos, list) or not argumentos or not all(isinstance(x, str) for x in argumentos):
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if argumentos[0] not in COMANDOS_EXECUTAVEIS_POR_PEDIDO:
        raise ValueError(M_COMANDO_NAO_EXECUTADO.format(comando=argumentos[0]))
    try:
        ns = construir_parser().parse_args(list(argumentos))
    except SystemExit:
        raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
    if getattr(ns, "simulado", False) or getattr(ns, "retomar", None) is not None:
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd == "buscar-literatura" and not getattr(ns, "conjunto", None) and getattr(ns, "consultas_livres", None) is None:
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd == "buscar-literatura" and getattr(ns, "conjunto", None):
        conjuntos_validos = vigente[1] if vigente is not None else C.CONJUNTOS_LITERATURA
        for cj in ns.conjunto:
            if cj not in conjuntos_validos:
                raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd == "academico" and vigente is not None and getattr(ns, "termos", None):
        ids_vigentes = {t.id for t in vigente[0]}
        for tid in ns.termos:
            if tid not in ids_vigentes:
                raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd == "academico" and ns.paginas is not None and not (1 <= ns.paginas <= C.MAX_PAGINAS_ACADEMICO):
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd == "triar-escopo":
        if ns.tudo or ns.estimar or ns.curta:
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        if ns.prompt_arquivo is not None:
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        if ns.prompt is not None and not PE.sha256_valido(ns.prompt):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        if ns.amostra is not None and not (1 <= ns.amostra <= 100000):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        if ns.limite is not None and not (1 <= ns.limite <= 100000):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        valores = {
            "fonte": ns.fonte,
            "amostra": ns.amostra,
            "estratificar": ns.estratificar,
            "semente": ns.semente,
            "lote": ns.lote,
            "limite": ns.limite,
            "max_custo": ns.max_custo,
            "refazer": ns.refazer,
            "tudo": ns.tudo,
        }
        opcoes = opcoes_triagem_do_pedido()
        try:
            PC.comando_triagem(valores, opcoes)
        except PC.ErroParametrosColeta:
            raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
    if ns.cmd == "busca-web":
        valores = {}
        for chave in ("banco", "ufs", "tecnologias", "perfil", "limite", "de", "termos", "paginas", "idioma_resultados", "auditoria"):
            val = getattr(ns, chave, None)
            if val is None or (chave == "auditoria" and val == 0):
                continue
            valores[chave] = val
        try:
            PC.comando_estadual("busca-web", valores, opcoes_estadual_do_pedido())
        except PC.ErroParametrosColeta:
            raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
    if ns.cmd in ("baixar", "classificar", "pipeline-uf"):
        if getattr(ns, "listar", False):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        if ns.cmd != "baixar" and getattr(ns, "max_custo", None) is None:
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        valores = _valores_estaduais_do_ns(ns)
        try:
            forma = PC.comando_estadual(ns.cmd, valores, opcoes_estadual_do_pedido())
        except PC.ErroParametrosColeta:
            raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
        if forma != list(argumentos):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd == "indexar-embeddings":
        if getattr(ns, "estimar", False):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
        valores = {}
        for chave in ("banco", "limite", "ids", "lote", "max_custo"):
            val = getattr(ns, chave, None)
            if val is not None:
                valores[chave] = val
        try:
            forma = PC.comando_indexacao(valores)
        except PC.ErroParametrosColeta:
            raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
        if forma != list(argumentos):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if ns.cmd in ("matriz-buscar-documentos", "matriz-preencher"):
        valores = {}
        for chave in ("banco", "limite", "ids", "max_custo", "refazer", "sem_contexto", "leitura_api", "repetir_falhas",
                      "doi_aberto", "core"):
            val = getattr(ns, chave, None)
            if val is None or val is False:
                continue
            valores[chave] = val
        try:
            forma = PC.comando_matriz(ns.cmd, valores)
        except PC.ErroParametrosColeta:
            raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
        if forma != list(argumentos):
            raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if getattr(ns, "banco", "real") != "vies":
        raise ValueError(M_BANCO)
    try:
        if vigente is not None:
            limpos = _conferir_consultas_livres(ns, conferir_escolhidos=False)
            if limpos:
                escolhidos = (
                    _termos_da_execucao(ns, vigente=vigente)
                    if ns.cmd == "academico"
                    else [t for _, ts in _conjuntos_da_execucao(ns, vigente=vigente) for t in ts]
                )
                _conferir_livres_ja_escolhidas(limpos, escolhidos)
        else:
            _conferir_consultas_livres(ns)
    except SystemExit:
        raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
    return ns


def listagem_estadual(argumentos, repo) -> dict:
    """A prévia sem custo de um pedido de `baixar` ou `classificar`: confere a lista no formato do pedido, confere se as
    execuções de entrada existem e devolve o que o comando faria. Não grava nada e não abre a rede."""
    if not isinstance(argumentos, list) or not argumentos or not all(isinstance(x, str) for x in argumentos):
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    if argumentos[0] not in ("baixar", "classificar"):
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    try:
        ns = construir_parser().parse_args(list(argumentos))
    except SystemExit:
        raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
    if getattr(ns, "simulado", False) or getattr(ns, "retomar", None) is not None or getattr(ns, "listar", False):
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    try:
        forma = PC.comando_estadual(ns.cmd, _valores_estaduais_do_ns(ns), opcoes_estadual_do_pedido())
    except PC.ErroParametrosColeta:
        raise ValueError(M_ARGUMENTOS_RECUSADOS) from None
    if forma != list(argumentos):
        raise ValueError(M_ARGUMENTOS_RECUSADOS)
    try:
        repo.validar_runs_origem(ns.de)
    except SystemExit as e:
        raise ValueError(e.code) from None
    if ns.cmd == "baixar":
        listagem = listagem_download(repo, ns.de, ns.ufs, ns.limite, bool(ns.so_sem_pagina))
    else:
        listagem = listagem_classificacao(
            repo, ns.de, ns.ufs, ns.limite, bool(ns.so_nao_classificadas), None, _params_classificacao(),
            _nome_do_classificador() if ns.so_nao_classificadas else None)
    return {"comando": ns.cmd, "de": list(ns.de), "ufs": list(ns.ufs), "limite": ns.limite, **listagem}


def estimativa_do_pedido(argumentos, vigente=None) -> estimativa_coleta.Estimativa:
    """Calcula o custo máximo estimado de um pedido pago a partir dos argumentos, sem abrir banco nem rede."""
    ns = validar_argumentos_do_pedido(argumentos, vigente=vigente)
    if ns.cmd == "indexar-embeddings":
        n = ns.limite if ns.limite is not None else len(ns.ids)
        custo = float(ns.max_custo) if _preco_embeddings() is not None else None
        return estimativa_coleta.Estimativa(-(-n // ns.lote), 0, custo)
    if ns.cmd == "triar-escopo":
        n = min(x for x in (ns.amostra, ns.limite) if x is not None)
        lote = ns.lote if ns.lote is not None else TE.LOTE_PADRAO_VIES
        chamadas_maximas = -(-n // lote)
        custo = (
            float(ns.max_custo if ns.max_custo is not None else TE.MAX_CUSTO_PADRAO_VIES_USD)
            if _precos_triagem() is not None
            else None
        )
        return estimativa_coleta.Estimativa(chamadas_maximas, 0, custo)
    if ns.cmd == "baixar":
        return estimativa_coleta.Estimativa(0, 0, 0.0)
    if ns.cmd == "matriz-buscar-documentos" and not ns.leitura_api:
        return estimativa_coleta.Estimativa(None, 0, 0.0)
    if ns.cmd in ("matriz-buscar-documentos", "matriz-preencher"):
        return estimativa_coleta.Estimativa(None, 0, float(ns.max_custo) if _precos_triagem() is not None else None)
    chave_provedor = "academico" if ns.cmd == "academico" else "busca_web"
    provedor = S.PROVEDORES[chave_provedor]
    preco_bruto = S.OPCOES.get(provedor, {}).get("preco_por_requisicao_usd")
    preco = preco_bruto if valor_usd_valido(preco_bruto) else None
    if ns.cmd == "busca-web":
        return estimativa_coleta.estimar_busca_web(
            _consultas_busca_web(ns),
            ns.limite,
            preco_por_chamada_usd=preco,
        )
    if ns.cmd == "classificar":
        return estimativa_coleta.Estimativa(ns.limite, 0, float(ns.max_custo) if _teto_da_classificacao() else None)
    if ns.cmd == "pipeline-uf":
        w = estimativa_coleta.estimar_busca_web(_consultas_busca_web(ns), ns.limite, preco_por_chamada_usd=preco)
        if w.custo_maximo_usd is None or _teto_da_classificacao() is None:
            return estimativa_coleta.Estimativa(w.chamadas_maximas + ns.limite, 0, None)
        return estimativa_coleta.Estimativa(w.chamadas_maximas + ns.limite, 0,
                                            round(w.custo_maximo_usd + float(ns.max_custo), 6))
    if ns.cmd == "academico":
        termos_est = _termos_da_execucao(ns, vigente=vigente) + [
            Termo(f"LIVRE{i}", t, "pt", "livre")
            for i, t in enumerate(getattr(ns, "consultas_livres", None) or ())
        ]
        return estimativa_coleta.estimar_academico(
            None,
            provedor,
            termos_est,
            _filtros_academicos(ns),
            ns.paginas or C.MAX_PAGINAS_ACADEMICO,
            preco_por_chamada_usd=preco,
        )
    conjuntos_est = _conjuntos_da_execucao(ns, vigente=vigente)
    livres_est = [
        Termo(f"LIVRE{i}", t, "pt", "livre")
        for i, t in enumerate(getattr(ns, "consultas_livres", None) or ())
    ]
    if livres_est:
        conjuntos_est = [*conjuntos_est, ("livre", livres_est)]
    return estimativa_coleta.estimar_literatura(
        None,
        provedor,
        conjuntos_est,
        C.FILTROS_LITERATURA_WEB,
        limite=ns.limite,
        preco_por_chamada_usd=preco,
    )


def _sufixo_banco(a):
    """O que acrescentar a um comando sugerido numa mensagem para ele rodar no mesmo banco (D111)."""
    return CMD.sufixo_banco(getattr(a, "banco", "real"))


def _textos_termos_vies(fonte) -> dict[str, str]:
    """Mapa `{codigo: texto}` de todos os termos do cadastro do `vies` (ou da configuração se vazio)."""
    try:
        termos_c, conjuntos_c = fonte.cadastro_termos()
    except TypeError:
        raise SystemExit(
            "O cadastro de termos do banco vies tem um valor inválido; corrija pelo painel."
        ) from None
    _conferir_cadastro_lido(termos_c, conjuntos_c)
    if not termos_c:
        return {t.id: t.query for t in S.termos_do_banco("vies")}
    return {t.id: t.texto for t in termos_c}


def _mapas_termos_triagem(banco="real", temporarios=None, termos=None):
    """Textos dos termos de cada consulta, para a triagem de escopo (o banco guarda so os ids).

    Artigos: o texto de cada termo do Scholar e das buscas manuais (`config/consultas.py::TERMOS`).
    Resultados web: nao ha um "termo" unico; os termos sao os ATOMOS ALTERAVEIS da consulta: o rotulo da tecnologia
    (`config/vocabulario.py::TECNOLOGIAS`) e as palavras fixas do modelo de consulta (o template sem {tec}, {nome}, {uf} e
    {cidade}). UF, estado e cidade nao entram: nao sao escolhas de redacao da consulta."""
    artigo = dict(termos) if termos is not None else {t.id: t.query for t in S.termos_do_banco(banco)}
    if temporarios:
        for codigo, texto in temporarios.items():
            artigo.setdefault(codigo, texto)
    return {"artigo": artigo,
            "web": {"tecnologias": dict(V.TECNOLOGIAS),
                    "modelos": {m.id: atomo_do_modelo_de_consulta(m.template)
                                for m in list(C.MODELOS_WEB) + list(C.MODELOS_WEB_MUNICIPAIS)}}}


def _opcoes_llm():
    """Opcoes do provedor de LLM configurado para o classificador (a triagem usa o mesmo modelo, preco e chave)."""
    return S.OPCOES[S.PROVEDORES["classificador"]]


def _precos_triagem():
    o = _opcoes_llm()
    if o.get("preco_entrada_por_m") is not None and o.get("preco_saida_por_m") is not None:
        return {"entrada": o["preco_entrada_por_m"], "saida": o["preco_saida_por_m"]}
    tabela = o.get("precos_por_m")
    if isinstance(tabela, dict) and preco_valido(tabela.get("entrada")) and preco_valido(tabela.get("saida")):
        return {"entrada": tabela["entrada"], "saida": tabela["saida"]}
    return None


def _teto_da_classificacao():
    """(preços, máximo de tokens de saída) do classificador para conferir o --max-custo, ou None se algum estiver inválido."""
    precos = _precos_triagem()
    opcoes = _opcoes_llm()
    tokens = opcoes["max_tokens_saida"] if "max_tokens_saida" in opcoes else opcoes.get("max_tokens")
    if precos is None or not preco_valido(precos.get("entrada")) or not preco_valido(precos.get("saida")):
        return None
    if not isinstance(tokens, int) or isinstance(tokens, bool) or tokens < 1:
        return None
    return precos, tokens


def _config_triagem_run(lote, cfg, banco="real"):
    """Configuracao da execucao de `triar-escopo`: o snapshot geral (sem alterar `settings.snapshot_config`) mais a
    configuracao da triagem (versao do prompt, prompts, vocabularios, tamanho do lote) e um hash proprio."""
    snap = S.snapshot_config(banco)
    conteudo = json.loads(snap["json"])
    conteudo["triagem_escopo"] = {**cfg.como_dict(), "lote": lote, "max_tokens_saida": TE.MAX_TOKENS_SAIDA,
                                  "max_falhas_por_lote": TE.MAX_FALHAS_POR_LOTE}
    texto = json.dumps(conteudo, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(texto.encode()).hexdigest()[:12], texto


def _imprimir_estimativa(a, fonte, itens, resumo, lote, precos, cfg):
    est = estimar_custo(itens, lote, precos, cfg) if precos else None
    print(f"Triagem de escopo (prompt {cfg.versao}) | fonte: {a.fonte}")
    if cfg.curta:
        print(f"Artigos anteriores a {cfg.ano_minimo} no banco: {resumo['total']} | na amostra: {resumo['na_amostra']} | "
              f"já triados (qualquer prompt): {resumo['ja_triados']} | a triar: {resumo['a_triar']}")
    else:
        print(f"Itens no banco: {resumo['total']} | na amostra: {resumo['na_amostra']} | já triados com este prompt: "
              f"{resumo['ja_triados']} | a triar: {resumo['a_triar']}")
    if est is None:
        print("Preços do modelo não configurados: custo indisponível.")
        return
    n = est["niveis"]
    print(f"Lote: {lote} | chamadas (requisições): {est['chamadas']} | modelo: {_opcoes_llm()['modelo']} "
          f"(US$/M tokens: entrada {precos['entrada']}, saída {precos['saida']})")
    print(f"Tokens de entrada: {est['tokens_entrada']} no total | por chamada (média): {est['tokens_entrada_por_chamada']} | "
          f"maior chamada: {est['tokens_entrada_maior_chamada']} ({est['pct_janela_contexto']}% da janela de contexto de "
          f"{TE.JANELA_CONTEXTO_TOKENS:,} tokens)".replace(",", "."))
    print(f"Tokens de saída (baixo / médio / alto): {n['baixo']['tokens_saida']} / {n['medio']['tokens_saida']} / "
          f"{n['alto']['tokens_saida']}")
    print(f"Custo estimado (US$): baixo {n['baixo']['custo_usd']:.4f} | médio {n['medio']['custo_usd']:.4f} | "
          f"alto {n['alto']['custo_usd']:.4f}")
    print(f"Nível gratuito: limite de {TE.LIMITE_DIARIO_GRATUITO} requisições por dia por modelo (documentado no erro 429 da "
          f"API); esta execução usaria {100 * est['chamadas'] / TE.LIMITE_DIARIO_GRATUITO:.1f}% da cota diária "
          "(compartilhada com a classificação, que usa o mesmo modelo e a mesma chave).")
    print("Tokens estimados a 3,4 caracteres por token, sem o tokenizador oficial: ordem de grandeza, não valor exato.")


def triar_escopo(a):
    """Triagem de escopo por LLM (so lê o banco e grava `triagem_escopo`). Regra de busca amostral do projeto (regra 11): sem --amostra ou
    --limite o comando recusa, salvo --tudo explicito. --estimar nao chama nada e nao pede chave."""
    if (getattr(a, "prompt", None) is not None or getattr(a, "prompt_arquivo", None) is not None) \
            and getattr(a, "banco", "real") != "vies":
        raise SystemExit("--prompt e --prompt-arquivo valem só com --banco vies.")
    if getattr(a, "prompt", None) is not None and not PE.sha256_valido(a.prompt):
        raise SystemExit("--prompt precisa ser o sha256 de um prompt registrado (64 caracteres de 0 a 9 e de a a f).")
    banco = getattr(a, "banco", "real")
    if banco == "vies":                    # a busca de vies tem a triagem propria, no escopo combinado para ela
        if a.curta:
            raise SystemExit("--curta não vale com --banco vies.")
        if a.fonte == "web":
            raise SystemExit("Com --banco vies, a triagem é de --fonte artigos ou --fonte referencias.")
        if a.estratificar and a.fonte == "referencias":
            raise SystemExit(M_ESTRATIFICAR_REFERENCIAS)
        cfg = TE.config_vies(EIXOS_EXPLORACAO)
    elif a.fonte == "referencias":
        raise SystemExit("--fonte referencias vale só com --banco vies.")
    else:
        cfg = TE.CONFIG_CURTA if a.curta else TE.CONFIG
    if a.curta and a.fonte != "artigos":
        raise SystemExit("--curta vale só para --fonte artigos.")
    sha_prompt = None                      # sha256 do prompt alterado desta execução (None: vale o padrão)
    prompt_padrao_do_arquivo = False
    texto_a_registrar = None
    if getattr(a, "prompt_arquivo", None) is not None:
        caminho = a.prompt_arquivo
        try:
            bruto = Path(caminho).read_bytes()
        except OSError:
            raise SystemExit(f"Não foi possível ler o arquivo do prompt: {caminho}")
        try:
            texto = bruto.decode("utf-8")
        except UnicodeDecodeError:
            raise SystemExit(f"O arquivo do prompt não está em UTF-8: {caminho}")
        try:
            t = PE.validar(texto, cfg)
            cfg, sha_prompt = PE.config_com_prompt(cfg, t)
        except PE.ErroPrompt as e:
            raise SystemExit(str(e))
        prompt_padrao_do_arquivo = sha_prompt is None
        texto_a_registrar = t if sha_prompt is not None else None
    lote = cfg.lote_padrao if a.lote is None else a.lote
    if lote < 1 or lote > cfg.lote_maximo:
        raise SystemExit(f"--lote deve estar entre 1 e {cfg.lote_maximo} (recebido: {lote}).")
    if not a.estimar and not (a.amostra or a.limite or a.tudo):
        raise SystemExit(
            "Recusado (regra 11 do projeto, busca amostral): a triagem de escopo gasta créditos e, enquanto não houver protocolo final "
            "de busca, deve rodar só sobre uma amostra pequena. Informe --amostra N (com --estratificar para espalhar "
            "por termo e relevância) ou --limite N. Veja o custo antes, sem chamada, com --estimar. Para triar todos os "
            "itens, passe --tudo de forma explícita (o custo estimado será mostrado antes).")
    fonte = {"artigos": "artigo", "web": "web", "referencias": "referencia"}[a.fonte]
    fab = Fabrica(simulado=a.simulado)
    repo, precos = fab.repo, _precos_triagem()
    if getattr(a, "prompt", None) is not None:
        guardado = repo.prompt_execucao(a.prompt)
        if guardado is None:
            raise SystemExit(f"Prompt não encontrado no banco: {a.prompt}.")
        try:
            cfg, sha_guardado = PE.config_com_prompt(cfg, guardado["texto"])
            motivo = None if PE.sha256_texto(guardado["texto"]) == a.prompt else "o sha256 do texto não confere."
        except PE.ErroPrompt as e:
            motivo = str(e)
        if motivo is not None:
            raise SystemExit(f"O prompt {a.prompt} guardado no banco é inválido: {motivo}")
        sha_prompt = a.prompt if sha_guardado is not None else None
    banco_triagem = getattr(a, "banco", "real")
    temporarios = repo.textos_dos_temporarios() if banco_triagem == "vies" else None
    mapas = _mapas_termos_triagem(banco_triagem, temporarios, termos=_textos_termos_vies(repo) if banco_triagem == "vies" else None)
    with _com_trava_de_coleta(repo):
        itens, resumo = triagem_escopo.selecionar(repo, fonte, mapas, cfg, a.amostra, a.estratificar,
                                                  a.semente, a.limite, a.refazer)
        if sha_prompt is not None:
            print(f"Prompt alterado: sha256 {sha_prompt} | versão {cfg.versao}")
        elif prompt_padrao_do_arquivo:
            print(f"O prompt do arquivo é igual ao padrão: vale o prompt padrão (versão {cfg.versao}).")
        if a.estimar or a.tudo:
            _imprimir_estimativa(a, fonte, itens, resumo, lote, precos, cfg)
        if a.estimar:
            return
        if not itens:
            if cfg.curta:
                print(f"Nada a triar: todos os artigos anteriores a {cfg.ano_minimo} da seleção já têm triagem respondida (use --refazer para repetir).")
            else:
                print("Nada a triar: todos os itens da seleção já têm triagem com este prompt (use --refazer para repetir).")
            return
        teto = a.max_custo if a.max_custo is not None else cfg.max_custo_padrao_usd
        if precos is None:
            raise SystemExit("Preços do modelo não configurados em config/settings.py: o teto de custo não pode ser aplicado.")
        if texto_a_registrar is not None:
            repo.registrar_prompt_execucao(texto_a_registrar, TE.PROMPT_TRIAGEM_VIES_VERSAO, None,
                                           datetime.now(timezone.utc).isoformat())
        h, config_json = _config_triagem_run(lote, cfg, getattr(a, "banco", "real"))
        run_id = repo.iniciar_execucao(a.cmd + (" [simulado]" if a.simulado else ""), h, config_json, _commit_git(),
                                       a.retomar, run_origem=None, ambiente_json=_ambiente(a))
        iniciar_log(run_id, S.LOG_DIR)
        logging.info("run_id=%s | triar-escopo fonte=%s | teto US$ %.2f | simulated=%s", run_id, a.fonte, teto, a.simulado)
        status = "concluida"
        try:
            if getattr(a, "pedido", None) is not None:
                repo.vincular_run_pedido_execucao_paga(pedido_id=a.pedido, run_id=run_id)
            r = triagem_escopo.executar(repo, fab.bruto, fab.triador, run_id, fonte, mapas, cfg, precos, fab.segredos,
                                        0 if a.simulado else TE.PAUSA_SEGUNDOS, lote, a.amostra, a.estratificar, a.semente,
                                        a.limite, teto, a.refazer, TE.MAX_FALHAS_POR_LOTE)
            print(f"Execução {run_id}: {r['itens_triados']} itens triados em {r['chamadas']} chamadas "
                  f"({r['lotes_falhos']} lotes com falha, {r['itens_sem_resposta']} itens sem resposta) | "
                  f"custo US$ {r['custo_usd']:.4f} (teto US$ {teto:.2f})")
            if r["parou_por_custo"]:
                print("PARADA pelo teto de custo antes de terminar; os itens restantes seguem sem triagem (ver metricas_run).")
        except KeyboardInterrupt:
            repo.desfazer()
            status = "interrompida"
            logging.warning("Interrupted. Rode de novo o mesmo comando: os itens já triados são pulados.")
        except CotaDiariaEsgotada as e:
            status = "interrompida"
            _avisar_cota_diaria(e, a.cmd + _sufixo_banco(a), run_id)
        except SystemExit:
            repo.desfazer()
            status = "falhou"
            raise
        except Exception:
            repo.desfazer()
            status = "falhou"
            logging.exception("Run failed")
        finally:
            repo.finalizar_execucao(run_id, status)
            logging.info("Run %s: %s", run_id, status)


_MAX_ID_BANCO = 9_223_372_036_854_775_807


def _id_positivo(texto):
    t = texto.strip()
    if not t.isascii() or not t.isdigit():
        raise argparse.ArgumentTypeError("precisa ser um inteiro positivo")
    n = int(t)
    if n < 1 or n > _MAX_ID_BANCO:
        raise argparse.ArgumentTypeError("fora da faixa de IDs do banco")
    return n


def _ids(texto):
    partes = [p.strip() for p in texto.split(",")]
    if not partes or any(not p for p in partes):
        raise argparse.ArgumentTypeError("informe IDs separados por vírgula")
    return list(dict.fromkeys(_id_positivo(p) for p in partes))


def _max_custo_positivo(texto):
    try:
        v = float(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("precisa ser um número positivo") from exc
    if not math.isfinite(v) or v <= 0:
        raise argparse.ArgumentTypeError("precisa ser um número finito maior que zero")
    return v


def _pausa_nao_negativa(texto):
    try:
        v = float(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("precisa ser um número maior ou igual a zero") from exc
    if not math.isfinite(v) or v < 0:
        raise argparse.ArgumentTypeError("precisa ser um número finito maior ou igual a zero")
    return v


def _imprimir_resumo_matriz(resultados):
    contagens = {}
    for r in resultados:
        sit = r["situacao"]
        contagens[sit] = contagens.get(sit, 0) + 1
    for sit, n in contagens.items():
        print(f"{sit}: {n}")
    print(f"Total: {len(resultados)} artigos.")


def _config_run_com_extra(a, chave: str, valor: dict) -> tuple[str, str]:
    snap = S.snapshot_config(getattr(a, "banco", "real"))
    conteudo = json.loads(snap["json"])
    conteudo[chave] = valor
    texto = json.dumps(conteudo, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(texto.encode()).hexdigest()[:12], texto


def _config_run_matriz(a):
    return _config_run_com_extra(
        a,
        "matriz",
        {"versao_matriz": CM.PROMPT_MATRIZ_VERSAO, "versao_leitura_pdf": CM.PROMPT_LEITURA_PDF_VERSAO},
    )


def matriz_enviar_pdf(a, fab):
    """Registra um PDF enviado manualmente para um artigo da matriz."""
    caminho = Path(a.arquivo)
    if not caminho.is_file():
        raise SystemExit(f"Arquivo não encontrado: {a.arquivo}")
    conteudo = caminho.read_bytes()
    try:
        res = matriz_app.registrar_documento(
            fab.repo, fab.bruto, fab.extrator_pdf, a.artigo, conteudo,
            "envio", enviado_por="linha-de-comando")
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if res["novo"]:
        print(f"Documento registrado: artigo {a.artigo}, {res['n_paginas']} páginas ({res['paginas_com_texto']} com texto).")
    else:
        print(f"Este documento já estava registrado para o artigo {a.artigo}.")


def matriz_importar_pdfs(a, fab):
    """Registra em lote todos os PDFs `<artigo_id>.pdf` de uma pasta."""
    pasta = Path(a.pasta)
    if not pasta.is_dir():
        raise SystemExit(f"Pasta não encontrada: {a.pasta}")
    arquivos = sorted((p for p in pasta.iterdir() if p.is_file()), key=lambda p: p.name)
    resultado = matriz_app.registrar_lote(
        fab.repo,
        fab.bruto,
        fab.extrator_pdf,
        [(p.name, p.stat().st_size, p.read_bytes) for p in arquivos],
        "linha-de-comando",
    )
    for linha in resultado["linhas"]:
        print(linha)
    print(resultado["resumo"])


def matriz_pendentes(a, fab):
    """Gera planilha .xlsx com os artigos admitidos na matriz ainda sem documento."""
    if a.saida is not None and not a.saida.strip():
        raise SystemExit("Informe um caminho de arquivo em --saida.")
    linhas = matriz_app.pendentes_de_documento(fab.repo)
    dados = exportacao.planilha_pendentes(linhas)
    caminho = Path(a.saida) if a.saida is not None else S.OUT_DIR / f"matriz_pendentes_{a.banco}.xlsx"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_bytes(dados)
    print(f"Planilha com {len(linhas)} artigos sem documento: {caminho}")


def matriz_buscar_documentos(a, fab):
    """Baixa documentos (HTML/PDF) para os artigos da matriz ainda sem documento."""
    if a.limite is None and a.ids is None:
        raise SystemExit("Informe --limite ou --ids: a busca de documentos acessa a internet.")
    if a.leitura_api and not a.simulado and _precos_triagem() is None:
        raise SystemExit("Preços do modelo não configurados em config/settings.py: o teto de custo não pode ser aplicado.")
    rotas_doi = fab.rotas_doi if a.doi_aberto else ()
    repo = fab.repo
    with _com_trava_de_coleta(repo):
        artigos = repo.artigos_para_buscar_documento(a.limite, a.ids, repetir=a.repetir_falhas)
        h, config_json = _config_run_matriz(a)
        run_id = repo.iniciar_execucao(
            a.cmd + (" [simulado]" if a.simulado else ""), h, config_json, _commit_git(),
            None, run_origem=None, ambiente_json=_ambiente(a))
        iniciar_log(run_id, S.LOG_DIR)
        leitor_api = fab.leitor_pdf if a.leitura_api else None
        status = "concluida"
        try:
            if getattr(a, "pedido", None) is not None:
                repo.vincular_run_pedido_execucao_paga(pedido_id=a.pedido, run_id=run_id)
            resultados = matriz_app.obter_documentos(
                repo, fab.bruto, fab.fetcher, fab.extrator_pdf, fab.extrator_html,
                run_id, artigos, leitor_api=leitor_api, segredos=fab.segredos,
                pausa=0.0 if a.simulado else a.pausa,
                min_caracteres_html=CM.MIN_CARACTERES_HTML,
                fracao_minima_texto=CM.FRACAO_MINIMA_TEXTO,
                max_custo_usd=a.max_custo if a.max_custo is not None else CM.MAX_CUSTO_PADRAO_USD,
                texto_aberto=fab.texto_aberto if a.core else None,
                rotas_doi=rotas_doi,
            )
            _imprimir_resumo_matriz(resultados)
        except KeyboardInterrupt:
            repo.desfazer()
            status = "interrompida"
            logging.warning("Interrupted.")
        except CotaDiariaEsgotada as e:
            status = "interrompida"
            _avisar_cota_diaria(e, a.cmd + _sufixo_banco(a), run_id)
        except SystemExit:
            repo.desfazer()
            status = "falhou"
            raise
        except Exception:
            repo.desfazer()
            status = "falhou"
            logging.exception("Run failed")
            raise
        finally:
            repo.finalizar_execucao(run_id, status)
            logging.info("Run %s: %s", run_id, status)


def matriz_metadados(a, fab):
    """Busca o DOI e o resumo pelo título (Crossref, depois OpenAlex) dos artigos admitidos na matriz."""
    if a.limite is None and a.ids is None:
        raise SystemExit("Informe --limite ou --ids: a busca de DOI e resumo acessa a internet.")
    fontes = fab.fontes_metadados
    repo = fab.repo
    artigos = repo.artigos_para_metadados(a.limite, a.ids)
    h, config_json = _config_run_matriz(a)
    run_id = repo.iniciar_execucao(
        a.cmd + (" [simulado]" if a.simulado else ""), h, config_json, _commit_git(),
        None, run_origem=None, ambiente_json=_ambiente(a))
    iniciar_log(run_id, S.LOG_DIR)
    status = "concluida"
    try:
        resultados = metadados_app.buscar_metadados(
            repo, fab.bruto, fontes, run_id, artigos,
            segredos=fab.segredos, pausa=0.0 if a.simulado else a.pausa,
        )
        _imprimir_resumo_matriz(resultados)
    except KeyboardInterrupt:
        repo.desfazer()
        status = "interrompida"
        logging.warning("Interrupted.")
    except SystemExit:
        repo.desfazer()
        status = "falhou"
        raise
    except Exception:
        repo.desfazer()
        status = "falhou"
        logging.exception("Run failed")
        raise
    finally:
        repo.finalizar_execucao(run_id, status)
        logging.info("Run %s: %s", run_id, status)


def _preco_embeddings():
    """O preço de entrada dos embeddings, se for um número positivo, finito e que cabe em float; senão None."""
    preco = S.OPCOES[S.PROVEDORES["embeddings"]].get("preco_entrada_por_m")
    if isinstance(preco, bool) or not isinstance(preco, (int, float)):
        return None
    try:
        return preco if math.isfinite(preco) and preco > 0 else None
    except OverflowError:
        return None


def indexar_embeddings(a, fab):
    """Gera um vetor por campo (título, resumo ou trecho da busca) dos artigos selecionados, com teto de custo obrigatório."""
    if isinstance(a.lote, bool) or not isinstance(a.lote, int) or not (1 <= a.lote <= 100):
        raise SystemExit(f"--lote deve estar entre 1 e 100 (recebido: {a.lote}).")
    if not a.estimar and a.limite is None and a.ids is None:
        raise SystemExit(
            "Recusado (regra 11 do projeto, busca amostral): informe --limite N ou --ids. "
            "A indexação chama a API de embeddings, que é paga; veja o custo antes, sem chamada, com --estimar."
        )
    if not a.estimar and a.max_custo is None:
        raise SystemExit("Informe --max-custo (teto em US$): a indexação chama a API de embeddings, que é paga.")
    preco = _preco_embeddings()
    if preco is None:
        raise SystemExit("Preço dos embeddings não configurado em config/settings.py: o custo não pode ser estimado nem limitado.")

    repo = fab.repo
    gerador = fab.embeddings
    with _com_trava_de_coleta(repo):
        artigos = repo.artigos_para_embeddings(a.limite, a.ids)
        pendentes, resumo = embeddings_app.selecionar(repo, gerador, artigos)
        pares = [(None, p["texto"]) for p in pendentes]
        tokens = DE.tokens_estimados(pares, TE.CARACTERES_POR_TOKEN)
        custo = DE.custo_estimado_usd(tokens, preco)
        print(
            f"Artigos selecionados: {resumo['selecionados']} | sem título: {resumo['sem_titulo']} | "
            f"textos já indexados com {gerador.modelo} ({gerador.dimensao} dimensões): {resumo['ja_indexados']} | "
            f"textos a indexar: {resumo['a_indexar']} (títulos: {resumo['a_indexar_titulo']}, "
            f"resumos: {resumo['a_indexar_resumo']}, trechos da busca: {resumo['a_indexar_trecho']})"
        )
        print(
            f"Chamadas: {math.ceil(resumo['a_indexar'] / a.lote)} (lote de {a.lote}) | "
            f"tokens estimados: {tokens} | custo estimado: US$ {custo:.4f}"
        )
        print("Tokens estimados a 3,4 caracteres por token, sem o tokenizador oficial: ordem de grandeza, não valor exato.")
        if a.estimar:
            print("Nenhuma chamada foi feita e nada foi gravado.")
            return
        if not pendentes:
            print("Nada a indexar na seleção (já indexados ou sem título).")
            return

        h, config_json = _config_run_com_extra(
            a,
            "embeddings",
            {"modelo": gerador.modelo, "dimensao": gerador.dimensao, "lote": a.lote},
        )
        run_id = repo.iniciar_execucao(
            a.cmd + (" [simulado]" if a.simulado else ""),
            h,
            config_json,
            _commit_git(),
            None,
            run_origem=None,
            ambiente_json=_ambiente(a),
        )
        iniciar_log(run_id, S.LOG_DIR)
        status = "concluida"
        try:
            if getattr(a, "pedido", None) is not None:
                repo.vincular_run_pedido_execucao_paga(pedido_id=a.pedido, run_id=run_id)
            res = embeddings_app.indexar(
                repo,
                fab.bruto,
                gerador,
                run_id,
                pendentes,
                a.lote,
                a.max_custo,
                preco,
                TE.CARACTERES_POR_TOKEN,
                segredos=fab.segredos,
                pausa=0.0 if a.simulado else a.pausa,
                max_falhas_por_lote=embeddings_app.MAX_FALHAS_POR_LOTE,
            )
            print(
                f"Execução {run_id}: {res['textos_gravados']} textos indexados em {res['chamadas']} chamadas "
                f"({res['lotes_falhos']} lotes com falha) | custo US$ {res['custo_usd']:.4f} (teto US$ {a.max_custo:.2f})"
            )
            if res["parou_por_custo"]:
                print(
                    "PARADA pelo teto de custo antes de terminar; os textos restantes seguem sem vetor "
                    "(ver metricas_run)."
                )
        except KeyboardInterrupt:
            repo.desfazer()
            status = "interrompida"
            logging.warning("Interrupted.")
        except CotaDiariaEsgotada:
            status = "interrompida"
            logging.warning(
                "Parada pela cota diária da API de embeddings. Rode de novo o mesmo comando depois que a cota "
                "renovar: os textos já indexados são pulados."
            )
        except SystemExit:
            repo.desfazer()
            status = "falhou"
            raise
        except Exception:
            repo.desfazer()
            status = "falhou"
            logging.exception("Run failed")
            raise
        finally:
            repo.finalizar_execucao(run_id, status)
            logging.info("Run %s: %s", run_id, status)


def matriz_preencher(a, fab):
    """Preenche a matriz de revisão de literatura uma coluna por chamada."""
    if a.limite is None and a.ids is None:
        raise SystemExit("Informe --limite ou --ids: o preenchimento chama o modelo de linguagem, que é pago.")
    if not a.simulado and _precos_triagem() is None:
        raise SystemExit("Preços do modelo não configurados em config/settings.py: o teto de custo não pode ser aplicado.")
    teto = a.max_custo if a.max_custo is not None else CM.MAX_CUSTO_PADRAO_USD
    repo = fab.repo
    with _com_trava_de_coleta(repo):
        repo.garantir_colunas_fixas(list(CM.COLUNAS_FIXAS))
        artigos_ids = repo.artigos_da_matriz(a.limite, a.ids, refazer=a.refazer)
        colunas = repo.colunas_matriz()
        h, config_json = _config_run_matriz(a)
        run_id = repo.iniciar_execucao(
            a.cmd + (" [simulado]" if a.simulado else ""), h, config_json, _commit_git(),
            None, run_origem=None, ambiente_json=_ambiente(a))
        iniciar_log(run_id, S.LOG_DIR)
        cfg = {
            "versao": CM.PROMPT_MATRIZ_VERSAO,
            "sistema": CM.SISTEMA,
            "esquema": CM.ESQUEMA_COLUNA,
            "limite_caracteres": CM.LIMITE_CARACTERES_TEXTO,
        }
        status = "concluida"
        try:
            if getattr(a, "pedido", None) is not None:
                repo.vincular_run_pedido_execucao_paga(pedido_id=a.pedido, run_id=run_id)
            resultados = matriz_app.preencher(
                repo, fab.bruto, fab.preenchedor_matriz, run_id, artigos_ids, colunas, cfg,
                segredos=fab.segredos, pausa=0.0 if a.simulado else CM.PAUSA_SEGUNDOS,
                max_custo_usd=teto, refazer=a.refazer,
                usar_contexto=not getattr(a, "sem_contexto", False),
            )
            _imprimir_resumo_matriz(resultados)
        except KeyboardInterrupt:
            repo.desfazer()
            status = "interrompida"
            logging.warning("Interrupted.")
        except CotaDiariaEsgotada as e:
            status = "interrompida"
            _avisar_cota_diaria(e, a.cmd + _sufixo_banco(a), run_id)
        except SystemExit:
            repo.desfazer()
            status = "falhou"
            raise
        except Exception:
            repo.desfazer()
            status = "falhou"
            logging.exception("Run failed")
            raise
        finally:
            repo.finalizar_execucao(run_id, status)
            logging.info("Run %s: %s", run_id, status)


def _avisar_conflitos(repo, rotulo):
    """Linhas ignoradas porque o banco mudou depois da exportacao (painel ou outra planilha): nada foi sobrescrito."""
    conflitos = getattr(repo, "conflitos_importacao", [])
    if conflitos:
        print(f"CONFLITOS: {len(conflitos)} linha(s) ignorada(s), pois o {rotulo} mudou no banco depois que a planilha foi exportada. "
              f"Nada foi sobrescrito; exporte de novo e refaça essas linhas. {rotulo.capitalize()} (linha da planilha): "
              + ", ".join(f"{i} (linha {l})" for i, l in conflitos))


def _caminho_contas(fab, simulado, demo=False):
    caminho = fab.caminho_banco.parent / ("contas_simulado.db" if simulado else "contas_demo.db" if demo else "contas.db")
    if caminho == fab.caminho_banco:
        raise SystemExit("O banco da pesquisa não pode se chamar contas.db nem contas_simulado.db.")
    return caminho


def _gerador_busca_sentido(fab, autenticacao):
    """Gerador de embeddings da busca por sentido: só com login e com a chave no ambiente. Sem a chave não se toca em
    `fab.embeddings`, que sairia com SystemExit. A chave nunca é impressa nem registrada."""
    if not autenticacao:
        return None
    provedor = S.PROVEDORES["embeddings"]
    if provedor not in S.SEGREDOS:       # provedor sem chave conhecida (ex.: o de teste): sem busca paga, sem erro
        return None
    if not os.getenv(S.SEGREDOS[provedor]):
        return None
    return fab.embeddings


def _config_busca_sentido(gerador):
    """Registro da busca por sentido (D221): provedor, modelo, dimensão e versão do formato da consulta; sem chave e sem limite."""
    texto = json.dumps({"embeddings": {"provedor": gerador.nome, "modelo": gerador.modelo, "dimensao": gerador.dimensao},
                        "operacao": "buscar-por-sentido", "formato": "consulta-v1"}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(texto.encode()).hexdigest()[:12], texto


def vitrine_rsl_do_ambiente(banco) -> bool:
    """Indica se a vitrine pública preliminar (`PAINEL_VITRINE_RSL=1`) está ativa para `banco`."""
    return vitrine_rsl.ativa(os.environ.get("PAINEL_VITRINE_RSL"), banco)


def abrir_painel(a, fab):
    """Liga o painel aos adaptadores e o serve em 127.0.0.1; com --servidor, atras de um proxy reverso (Caddy) com HTTPS, sempre
    com login. Importa o servidor so aqui: as demais etapas nao precisam dele."""
    servidor = getattr(a, "servidor", False)
    if a.simulado and a.demo:
        raise SystemExit("Use --simulado ou --demo, não os dois.")
    if servidor:
        if a.somente_leitura:
            raise SystemExit("--somente-leitura desliga o login e não vale com --servidor.")
        dominios = tuple(h.strip().lower() for h in os.environ.get("PAINEL_HOSTS", "").split(",") if h.strip())
        if not dominios:
            raise SystemExit("--servidor exige a variável PAINEL_HOSTS com o domínio do painel "
                             "(por exemplo, revisao.exemplo.br; vários separados por vírgula).")
        for d in dominios:
            if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*", d):
                raise SystemExit(f"PAINEL_HOSTS aceita só nomes de domínio, sem esquema, porta, barra ou '*': {d}")
        # origens publicas de um proxy na frente (Firebase Hosting, dominio proprio): o Origin do navegador que vale alem do Host
        origens = tuple(o.strip().lower() for o in os.environ.get("PAINEL_ORIGENS", "").split(",") if o.strip())
        for o in origens:
            if not re.fullmatch(r"https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*", o):
                raise SystemExit(f"PAINEL_ORIGENS aceita só endereços https://<domínio>, sem porta, caminho, barra final ou '*': {o}")
    elif a.host not in ("127.0.0.1", "localhost"):
        raise SystemExit("O painel só aceita conexões locais (127.0.0.1).")
    import uvicorn
    from adaptadores.extrator_paginas import ExtratorPaginas
    from adaptadores.repositorio_sqlite import RepositorioSQLite
    from adaptadores.contas_sqlite import ContasSQLite
    from aplicacao.execucao_paga_painel import ConfigExecucaoPaga
    from config import apresentacao as config_apresentacao, execucao_paga as config_execucao_paga
    from painel.app import Contexto, criar_app
    banco = "demo" if a.demo else "simulado" if a.simulado else getattr(a, "banco", "real")
    if a.demo:        # a demonstração tem as suas soluções (fictícias, presentes nos dados dela); a lista real é do pesquisador e vale para o banco real e o simulado
        from painel_demo import SOLUCOES_CONHECIDAS_DEMO as SOLUCOES_CONHECIDAS
    else:
        from config.solucoes_conhecidas import SOLUCOES_CONHECIDAS
    autenticacao = servidor or (not a.demo and not a.somente_leitura)   # no servidor o login vale ate na demonstracao
    contas = fab.contas(_caminho_contas(fab, a.simulado, a.demo)) if autenticacao else None
    painel_vies_pago = getattr(a, "banco", "real") == "vies" and not a.simulado and not a.demo and autenticacao
    gerador_busca = _gerador_busca_sentido(fab, autenticacao)
    contexto = Contexto(
        banco=banco, nome_banco=fab.caminho_banco.name, somente_leitura=a.somente_leitura,
        pasta_backup=S.DATA_DIR / "backups", ufs=dict(C.UFS), status_permitidos=set(V.STATUS) | set(V.STATUS_FINAL_EXTRA),
        status_definicoes=dict(V.STATUS), termos={t.id: t.query for t in S.termos_do_banco(getattr(a, "banco", "real"))}, bases=tuple(C.BASES_MANUAIS),
        solucoes_conhecidas=tuple(SOLUCOES_CONHECIDAS),
        comando_criar_banco="python main.py painel-demo" if a.demo else
        "python main.py tudo --simulado --ufs PI CE --paginas 1" if a.simulado else
        f"python main.py buscar-literatura --conjunto A --limite 5{_sufixo_banco(a)}" if getattr(a, "banco", "real") != "real" else
        "python main.py pipeline-uf --ufs PI --limite 5",
        autenticacao=autenticacao, modelos_referencias=dict(MODELOS_REFERENCIAS),
        categorias_referencias=dict(CATEGORIAS_REFERENCIAS), eixos_tematicos=dict(EIXOS_TEMATICOS),
        conjunto_da_consulta={t.id: nome for nome, ts in C.CONJUNTOS_LITERATURA.items() for t in ts},
        eixos_exploracao=dict(EIXOS_EXPLORACAO), versao_triagem_vies=TE.PROMPT_TRIAGEM_VIES_VERSAO,
        versoes_triagem_vies=TE.VERSOES_TRIAGEM_VIES, recortes_vies=dict(TE.RECORTES_VIES),
        consultas_literatura={t.id: t.query for ts in C.CONJUNTOS_LITERATURA.values() for t in ts},
        apresentacao=dict(config_apresentacao.APRESENTACAO.get(banco, {})),
        teto_mensal_por_pessoa_usd=config_execucao_paga.TETO_MENSAL_POR_PESSOA_USD,
        execucao_paga=(
            ConfigExecucaoPaga(
                config_execucao_paga.EXECUCAO_PAGA_PELO_PAINEL,
                config_execucao_paga.TETO_EXECUCAO_USD,
                config_execucao_paga.TETO_MENSAL_PESQUISA_USD,
                config_execucao_paga.TETO_MENSAL_POR_PESSOA_USD,
            )
            if painel_vies_pago
            else None
        ),
        opcoes_busca_geral=(
            OpcoesBuscaGeral(
                bancos=("vies",),
                termos_por_banco={"vies": tuple(t.id for t in S.termos_do_banco("vies"))},
                conjuntos=tuple(C.CONJUNTOS_LITERATURA),
                max_paginas=C.MAX_PAGINAS_ACADEMICO,
                idiomas=(),
            )
            if painel_vies_pago
            else None
        ),
        opcoes_triagem=opcoes_triagem_do_pedido() if painel_vies_pago else None,
        opcoes_estadual=opcoes_estadual_do_pedido() if painel_vies_pago else None,
        estimar_pedido=estimativa_do_pedido if painel_vies_pago else None,
        listar_pedido=listagem_estadual if painel_vies_pago else None,
        embeddings_chave=(S.OPCOES[S.PROVEDORES["embeddings"]]["modelo"], S.OPCOES[S.PROVEDORES["embeddings"]]["dimensao"]),
        busca_sentido_limite=S.BUSCA_SENTIDO_LIMITE_DIARIO,
        busca_sentido_config=_config_busca_sentido(gerador_busca) if gerador_busca is not None else None,
        vitrine=vitrine_rsl_do_ambiente(banco),
    )
    if servidor:
        contexto.hosts_permitidos = dominios + ("127.0.0.1", "localhost")   # o dominio publico e o acesso de dentro da VM
        contexto.origens_publicas, contexto.exige_https = origens, True
    if fab.postgres:
        # PostgreSQL (painel na nuvem): o painel nunca migra; so confere que as migracoes estao todas aplicadas
        pendentes = fab.esquema_postgres_pendente()
        if pendentes:
            raise SystemExit(f"O esquema PostgreSQL está desatualizado: rode python main.py pg-migrar{_sufixo_banco(a)} (faltam: "
                             + ", ".join(pendentes) + ").")
        pendentes = fab.esquema_postgres_pendente(contas=True) if getattr(a, "banco", "real") != "real" else []
        if pendentes:
            raise SystemExit("O esquema PostgreSQL das contas está desatualizado: rode python main.py pg-migrar (faltam: "
                             + ", ".join(pendentes) + ").")
        contexto.nome_banco = "PostgreSQL"
        contexto.brutos_aqui = False                 # os arquivos brutos ficam no computador da coleta (D99)
        contexto.aquecer_busca_literatura = False
        # so a nuvem recebe envios de coleta (D98): no SQLite a juntada seguraria o banco; e so o banco real (o enviar recusa o vies)
        contexto.aceita_envios = getattr(a, "banco", "real") == "real"
    elif not fab.caminho_banco.exists() and a.demo:
        raise SystemExit("O banco de demonstração não existe. Rode antes: python main.py painel-demo")
    elif fab.caminho_banco.exists():
        # o painel le o banco sem aplicar o esquema; depois de uma atualizacao do codigo faltariam colunas e views. Aplica-se aqui,
        # uma unica vez (abrir o repositorio so grava se a assinatura do esquema mudou: D55). Em --somente-leitura nao se grava.
        if not a.somente_leitura:
            fab.novo_repositorio().fechar()
        elif not RepositorioSQLite.esquema_atualizado(fab.caminho_banco):
            raise SystemExit("O esquema do banco está desatualizado em relação ao código e --somente-leitura não grava. "
                             "Abra o painel sem essa opção (ou rode qualquer comando de coleta) uma vez para atualizá-lo.")
    if getattr(a, "banco", "real") == "vies" and not a.demo and not a.simulado and not a.somente_leitura:
        try:
            carregou = _semear_cadastro_vies(fab.repo)
        except ErroCadastroTermos as erro:
            raise SystemExit(str(erro))
        if carregou:
            print("Cadastro de termos do banco vies carregado com os conjuntos iniciais.")
    contexto.colunas_matriz_fixas = tuple(CM.COLUNAS_FIXAS)
    if contas is not None:
        extras_app = {"contas": contas, "extrator_pdf": ExtratorPaginas(), "gerador_embeddings": gerador_busca}
        if painel_vies_pago:
            extras_app["executor"] = fab.executor
        app = criar_app(fab.leitura_painel(), fab.novo_repositorio, fab.bruto, contexto, **extras_app)
    else:
        app = criar_app(fab.leitura_painel(), fab.novo_repositorio, fab.bruto, contexto, extrator_pdf=ExtratorPaginas())
    if servidor:
        # atras do Caddy: o esquema (https) vem do X-Forwarded-Proto, aceito so de quem esta em PAINEL_PROXY_IPS (padrao: a
        # propria maquina; o docker-compose.yml libera a rede interna, onde so o Caddy alcanca a porta)
        proxy = os.environ.get("PAINEL_PROXY_IPS", "").strip() or "127.0.0.1"
        print(f"Painel ({banco}, servidor): 0.0.0.0:{a.porta} para {', '.join(dominios)}")
        uvicorn.run(app, host="0.0.0.0", port=a.porta, log_level="warning", proxy_headers=True, forwarded_allow_ips=proxy)
        return
    print(f"Painel ({banco}): http://{a.host}:{a.porta}   (Ctrl+C para encerrar)")
    uvicorn.run(app, host=a.host, port=a.porta, log_level="warning")


def usuario_admin(a):
    """Cria ou redefine um administrador do painel com senha informada no terminal."""
    import getpass
    from datetime import datetime, timezone
    from dominio.autenticacao import validar_login, validar_nome, validar_senha, hash_senha
    from adaptadores.contas_sqlite import ContasSQLite

    if a.simulado and a.demo:                       # antes de pedir a senha
        raise SystemExit("Use --simulado ou --demo, não os dois.")
    try:
        senha1 = getpass.getpass("Senha: ")
        senha2 = getpass.getpass("Repita a senha: ")
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Nada foi gravado.\nSenha não informada.")

    msgs = []
    msgs.extend(validar_login(a.login))
    msgs.extend(validar_nome(a.nome))
    msgs.extend(validar_senha(senha1))
    if senha1 != senha2:
        msgs.append("As senhas não conferem.")

    if msgs:
        raise SystemExit("Nada foi gravado.\n" + "\n".join(msgs))

    fab = Fabrica(simulado=a.simulado, demo=a.demo)
    caminho = _caminho_contas(fab, a.simulado, a.demo)
    contas = fab.contas(caminho)
    agora = datetime.now(timezone.utc).isoformat()
    try:
        resultado = contas.definir_admin(a.login, a.nome.strip(), hash_senha(senha1), agora)
    except ValueError as e:
        raise SystemExit(f"Nada foi gravado.\n{e}")

    print(f"Administrador {resultado}: {a.login}")


def atribuir_permissoes(a):
    """Dá as permissões novas aos grupos que já viam esses dados com ver_painel (ou com --grupo)."""
    import shlex
    from datetime import datetime, timezone
    from aplicacao import atribuicao_permissoes

    if a.simulado and a.demo:
        raise SystemExit("Use --simulado ou --demo, não os dois.")

    fab = Fabrica(simulado=a.simulado, demo=a.demo)
    caminho = None
    if not fab.postgres:
        caminho = _caminho_contas(fab, a.simulado, a.demo)
        if not caminho.exists():
            raise SystemExit(f"O banco de contas {caminho.name} ainda não existe: não há grupos para atualizar.")
    contas = fab.contas(caminho)

    try:
        if a.confirmar is None:
            linhas = atribuicao_permissoes.prever(contas, a.grupo)
        else:
            agora = datetime.now(timezone.utc).isoformat()
            linhas = atribuicao_permissoes.confirmar(contas, a.grupo, a.confirmar, agora)
    except ValueError as e:
        raise SystemExit("Nada foi gravado.\n" + atribuicao_permissoes.nome_exibido(str(e)))

    for l in linhas:
        print(l)

    if a.confirmar is None and linhas and linhas[-1].startswith("Nada foi gravado. Código desta prévia: "):
        codigo = linhas[-1].split("Código desta prévia: ")[1].strip()
        cmd = f"Para gravar exatamente isto: python main.py atribuir-permissoes --confirmar {codigo}"
        for g in a.grupo:
            cmd += f" --grupo {shlex.quote(g)}"
        cmd += _sufixo_banco(a)
        if a.simulado:
            cmd += " --simulado"
        elif a.demo:
            cmd += " --demo"
        print(cmd)


def divulgacao_inicial(a):
    """Grava o estado inicial da divulgação pública só quando ainda não existe."""
    from datetime import datetime, timezone
    from aplicacao import divulgacao_inicial as DI

    if a.simulado and a.demo:
        raise SystemExit("Use --simulado ou --demo, não os dois.")

    fab = Fabrica(simulado=a.simulado, demo=a.demo)
    caminho = None
    if not fab.postgres:
        caminho = _caminho_contas(fab, a.simulado, a.demo)
        if not caminho.exists():
            raise SystemExit(f"O banco de contas {caminho.name} ainda não existe: não há política a gravar.")
    contas = fab.contas(caminho)

    banco = "simulado" if a.simulado else ("demo" if a.demo else a.banco)

    try:
        if a.confirmar is None:
            linhas = DI.prever(contas, banco)
        else:
            agora = datetime.now(timezone.utc).isoformat()
            linhas = DI.confirmar(contas, banco, a.confirmar, agora)
    except ValueError as e:
        raise SystemExit("Nada foi gravado.\n" + str(e))

    for l in linhas:
        print(l)

    if a.confirmar is None and linhas and linhas[-1].startswith("Nada foi gravado. Código desta prévia: "):
        codigo = linhas[-1].split("Código desta prévia: ")[1].strip()
        cmd = f"Para gravar exatamente isto: python main.py divulgacao-inicial --confirmar {codigo}"
        cmd += _sufixo_banco(a)
        if a.simulado:
            cmd += " --simulado"
        elif a.demo:
            cmd += " --demo"
        print(cmd)


def gerar_relatorio(a, fab):
    """Gera UM arquivo HTML autocontido (CSS e SVG embutidos, sem scripts) com os resultados do banco escolhido.
    Importa o painel so aqui: as demais etapas nao precisam dele."""
    from painel import relatorio
    if a.simulado and a.demo:
        raise SystemExit("Use --simulado ou --demo, não os dois.")
    if not fab.caminho_banco.exists():
        raise SystemExit(f"O banco {fab.caminho_banco.name} ainda não existe: não há o que relatar. "
                         + ("Rode antes: python main.py painel-demo" if a.demo else f"Rode antes o pipeline (por exemplo, python main.py pipeline-uf --ufs PI --limite 5{_sufixo_banco(a)})."))
    banco = "demo" if a.demo else "simulado" if a.simulado else getattr(a, "banco", "real")
    agora = datetime.now()
    leitura = fab.leitura_painel()
    banco_cfg = getattr(a, "banco", "real")
    termos_mapa = (
        _textos_termos_vies(leitura)
        if banco_cfg == "vies"
        else {t.id: t.query for t in S.termos_do_banco(banco_cfg)}
    )
    dados = relatorio.coletar_dados(leitura, dict(C.UFS), termos_mapa, tuple(C.BASES_MANUAIS),
                                    banco, fab.caminho_banco.name, agora.isoformat(timespec="seconds"), a.incluir_nao_verificados)
    estaticos = Path(relatorio.__file__).parent / "static"
    css = "\n".join((estaticos / nome).read_text(encoding="utf-8") for nome in ("painel.css", "metodologia.css"))
    html = relatorio.montar_relatorio(dados, a.incluir_nao_verificados, css)
    prefixo = "demo_" if a.demo else "simulado_" if a.simulado else ""
    saida = Path(a.saida) if a.saida else S.OUT_DIR / f"{prefixo}relatorio_{agora:%Y%m%d_%H%M}.html"
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(html, encoding="utf-8")
    print("Generated:", saida)


def auditoria_negativos_modelo(a, fab):
    """Sorteia, entre as paginas que o modelo classificou SEM achados (texto da pagina, classificacao vigente), a amostra que
    uma pessoa vai ler para dizer se havia uma aplicacao de IA que o modelo perdeu. So le o banco; nao grava nada nele."""
    saida = Path(a.saida) if a.saida else S.OUT_DIR / "auditoria_negativos_amostra.csv"
    if saida.exists():
        raise SystemExit(f"{saida} já existe e pode ter respostas: escolha outro nome com --saida ou apague o arquivo")
    candidatos = fab.repo.candidatos_auditoria_negativos()
    amostra = AN.amostrar(candidatos, a.amostra, a.semente)
    saida.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame([{c: l.get(c) for c in AN.COLUNAS_AMOSTRA} for l in amostra], columns=list(AN.COLUNAS_AMOSTRA))
    df.to_csv(saida, index=False, encoding="utf-8-sig")
    print(f"Páginas sem achado ainda não conferidas: {len(candidatos)} | amostra sorteada: {len(amostra)} (semente {a.semente!r}, "
          f"por UF em proporção ao tamanho de cada UF)")
    print("Gerado:", saida)
    raiz_texto = S.DATA_DIR / "raw_simulado" if a.simulado else S.OPCOES["local"]["raiz"]
    print(f"texto_path é relativo a {raiz_texto}.")
    print("Para cada linha: leia o texto em texto_path (ou a página em url) e preencha revisor, tinha_aplicacao (1 = havia uma "
          "aplicação de IA que o modelo não marcou; 0 = o modelo acertou) e, se 1, tecnologia. Depois: "
          f"python main.py auditoria-negativos-importar <arquivo>{_sufixo_banco(a)}")


def auditoria_negativos_importar(a, fab):
    df = pd.read_csv(a.arquivo, encoding="utf-8-sig", dtype=str)
    registros, sem_resposta = AN.validar_respostas(df.to_dict("records"), set(V.TECNOLOGIAS))
    r = fab.repo.importar_auditoria_negativos(registros)
    print(f"Respostas novas: {r['novas']} | já gravadas iguais: {r['iguais']} | linhas sem resposta (puladas): {sem_resposta}")
    if r["conflitos"]:
        print(f"CONFLITOS: {len(r['conflitos'])} resposta(s) diferente(s) de uma já gravada para o mesmo revisor; nada foi sobrescrito. "
              "Classificação (revisor, linha): " + ", ".join(f"{c} ({rev}, linha {l})" for c, rev, l in r["conflitos"]))


def rotulagem_modelo(a, fab):
    """Gera, em uma pasta, so as linhas que faltam para destravar H2, H5 e a auditoria dos negativos (ver `aplicacao/rotulagem.py`).
    Com --listar so mostra as contagens. So le o banco; recusa sobrescrever arquivos que ja existam."""
    pasta = Path(a.saida) if a.saida else S.OUT_DIR / "rotulagem"
    try:
        pasta_txt = pasta.relative_to(Path.cwd()).as_posix()
    except ValueError:
        pasta_txt = pasta.as_posix()
    plano = rotulagem.planejar(fab.repo, a.folga, a.semente, a.semente, a.aleatoria, a.h4, a.meta_h4 / 100, pasta_txt,
                               _sufixo_banco(a))
    print(f"Rotulagem mínima (folga de {a.folga:g}%, semente {plano['parametros']['semente']!r}):")
    print("\n".join(rotulagem.resumo_texto(plano)))
    arquivos = rotulagem.arquivos_do_plano(plano)
    if not arquivos:
        print("Nada a gerar: as três análises já estão destravadas.")
        return
    if a.listar:
        print("Arquivos que seriam gerados em " + pasta_txt + ": " + ", ".join(f"{n} ({k} linhas)" for n, k in arquivos))
        print("Nada foi gravado (--listar). Para gerar: python main.py rotulagem-modelo" + (f" --saida {pasta_txt}" if a.saida else "")
              + _sufixo_banco(a))
        return
    alvos = [pasta / n for n, _ in arquivos] + [pasta / rotulagem.ARQ_LEIAME]
    existentes = [str(p) for p in alvos if p.exists()]
    if existentes:
        raise SystemExit("Já existem (podem ter respostas): " + ", ".join(existentes) + ". Escolha outra pasta com --saida ou apague os arquivos.")
    planilhas, csvs = exportacao.tabelas_rotulagem(plano, sorted(set(V.STATUS) | set(V.STATUS_FINAL_EXTRA)))
    pasta.mkdir(parents=True, exist_ok=True)
    for nome, tabelas in planilhas.items():
        fab.exportador.exportar(tabelas, pasta / nome)
    for nome, df in csvs.items():
        df.to_csv(pasta / nome, index=False, encoding="utf-8-sig")
    (pasta / rotulagem.ARQ_LEIAME).write_text("\n".join(rotulagem.leiame_pasta(plano)) + "\n", encoding="utf-8")
    print("Gerado:")
    for p in alvos:
        print("  ", p)
    print(f"Tempo estimado: cerca de {rotulagem.estimativa_horas(plano) / 60:.1f} h (ritmo suposto; veja o LEIA-ME.txt).")
    print("Próximos comandos (depois de preencher cada arquivo):")
    for nome, _ in arquivos:
        imp = {rotulagem.ARQ_ACHADOS: "achados-importar", rotulagem.ARQ_AUDITORIA: "auditoria-negativos-importar"}.get(nome, "triagem-importar")
        print(f"  python main.py {imp} {pasta_txt}/{nome}{_sufixo_banco(a)}")


def migrar_robots(a, fab):
    """Reclassifica `bloqueado_por_robots` em `robots_inacessivel` quando o robots.txt nao foi lido (so conta, sem --aplicar)."""
    r = fab.repo.reclassificar_bloqueios_robots(aplicar=a.aplicar, pasta_backup=S.DATA_DIR / "backups")
    c = r["por_classe"]
    print(f"Chamadas de download com 'bloqueado_por_robots': {r['total']}")
    print(f"  robots.txt lido (HTTP 2xx), proibição do site, ficam como estão: {c['status_2xx']}")
    print(f"  robots.txt com erro 5xx, viram 'robots_inacessivel': {c['status_5xx']}")
    print(f"  robots.txt sem resposta (tempo esgotado ou rede), viram 'robots_inacessivel': {c['sem_status']}")
    if c["outro_status"]:
        print(f"  outro status (ficam como estão): {c['outro_status']}")
    if not a.aplicar:
        print(f"Nada foi alterado. Para gravar ({r['para_inacessivel']} chamadas), rode: python main.py migrar-robots --aplicar{_sufixo_banco(a)}")
    elif r["atualizadas"]:
        print(f"Cópia de segurança: {r['backup']}")
        print(f"Chamadas atualizadas: {r['atualizadas']} (os arquivos brutos e as outras tabelas não foram tocados).")
    else:
        print("Nada a atualizar: o banco já está migrado.")


def _pg_url_direta():
    url = os.environ.get("DATABASE_URL_DIRECT", "").strip()
    if not url:
        raise SystemExit("Defina DATABASE_URL_DIRECT no ambiente: a conexão direta do PostgreSQL (no Neon, a URL sem -pooler).")
    return url


def _pg_demo():
    """Carrega o banco de demonstracao no PostgreSQL ja migrado e vazio (uma vez; nunca apaga nem sobrescreve nada). A
    copia de um banco com dados reais nao tem comando: o banco da nuvem comeca vazio (D97)."""
    import tempfile
    import painel_demo
    from adaptadores import migrador_postgres
    from adaptadores.postgres import importador
    url = _pg_url_direta()
    try:
        migrador_postgres.conferir_url(url)
        if migrador_postgres.pendentes(url):
            raise SystemExit("O esquema PostgreSQL está desatualizado: rode antes python main.py pg-migrar.")
        with tempfile.TemporaryDirectory() as pasta:
            relatorio = importador.importar(painel_demo.construir(Path(pasta)), url)
    except (migrador_postgres.ErroMigracao, importador.ErroImportacao) as erro:
        raise SystemExit(str(erro))
    for tabela, (n, _) in relatorio.items():
        print(f"{tabela}: {n}")
    print(f"Importação conferida: {sum(n for n, _ in relatorio.values())} linhas em {len(relatorio)} tabelas.")


def _pg_importar(banco):
    """Copia o banco local do `vies` para o seu esquema no PostgreSQL, ja migrado e vazio (uma vez; nunca apaga nem
    sobrescreve). O banco real nao tem copia: ele chega a nuvem pelo enviar (D97)."""
    from adaptadores import migrador_postgres
    from adaptadores.postgres import importador
    if banco == "real":
        raise SystemExit("pg-importar só vale com --banco vies: o banco real chega à nuvem pelo enviar (D97).")
    url = _pg_url_direta()
    esquema = S.ESQUEMAS_POSTGRES[banco]
    with banco_escolhido(banco):
        origem = Path(S.OPCOES["sqlite"]["caminho"])
    if not origem.is_file():
        raise SystemExit(f"O banco local {origem} não existe.")
    try:
        migrador_postgres.conferir_url(url)
        if migrador_postgres.pendentes(url, esquema=esquema):
            raise SystemExit(f"O esquema PostgreSQL do banco {banco} está desatualizado: rode antes python main.py pg-migrar --banco {banco}.")
        relatorio = importador.importar(origem, url, esquema=esquema)
    except (migrador_postgres.ErroMigracao, importador.ErroImportacao) as erro:
        raise SystemExit(str(erro))
    for tabela, (n, _) in relatorio.items():
        print(f"{tabela}: {n}")
    print(f"Importação conferida: {sum(n for n, _ in relatorio.values())} linhas em {len(relatorio)} tabelas (esquema {esquema}).")


def _pg_migrar(banco="real"):
    """Aplica as migracoes do PostgreSQL com a conexao direta (no Neon, a URL sem -pooler), no esquema do banco. Nunca
    roda ao subir o painel."""
    from adaptadores import migrador_postgres
    url = _pg_url_direta()
    try:
        feitos = migrador_postgres.aplicar(url, esquema=S.ESQUEMAS_POSTGRES[banco])
    except migrador_postgres.ErroMigracao as erro:          # mensagens fixas: nunca repetem a URL
        raise SystemExit(str(erro))
    print(("Migrações aplicadas: " + ", ".join(feitos)) if feitos else "Esquema PostgreSQL em dia: nenhuma migração pendente.")
    if banco != "vies":
        return
    from adaptadores.repositorio_postgres import RepositorioPostgres
    pool, chaves = Fabrica._pool_postgres(url, S.ESQUEMAS_POSTGRES["vies"])
    try:
        repo = RepositorioPostgres(pool, chaves)
        try:
            carregou = _semear_cadastro_vies(repo)
        except ErroCadastroTermos as erro:
            raise SystemExit(str(erro))
        finally:
            repo.fechar()
    finally:
        pool.close()
    print("Cadastro de termos do banco vies carregado com os conjuntos iniciais." if carregou
          else "Cadastro de termos do banco vies já tem termos: nada mudou.")


def enviar_execucoes(a, fab):
    """Envia cada execucao indicada (so os dados da coleta, D99) para o painel na nuvem, na ordem dada; para no primeiro
    erro (a seguinte pode depender dela). Reenviar e seguro: a nuvem so acrescenta e atualiza o que mudou (D100)."""
    from adaptadores.envio_nuvem import ErroEnvio
    from dominio.pacote_coleta import ErroPacote, conferir
    banco = getattr(a, "banco", "real")
    if banco != "real":
        raise SystemExit(f"enviar não vale com --banco {banco}: a nuvem tem só o banco da pesquisa.")
    envio = fab.envio_nuvem()
    for run in dict.fromkeys(a.run):
        try:
            pacote = fab.repo.pacote_da_execucao(run)
        except ErroPacote as e:
            raise SystemExit(str(e))
        erros = conferir(pacote)
        if erros:
            raise SystemExit(f"A execução {run} não passa na conferência local: " + " ".join(erros[:5]))
        try:
            resposta = envio.enviar(pacote)
        except ErroEnvio as e:
            raise SystemExit(f"Execução {run}: {e}")
        soma = {k: sum(v[k] for v in resposta["tabelas"].values()) for k in ("novas", "atualizadas", "iguais")}
        print(f"Execução {run} enviada: {soma['novas']} linhas novas, {soma['atualizadas']} atualizadas, {soma['iguais']} iguais.")


# com DB_BACKEND=postgres (o painel na nuvem, D96) so estes comandos rodam; a coleta e o resto ficam no SQLite local
COMANDOS_NO_POSTGRES = ("painel", "usuario-admin", "atribuir-permissoes", "divulgacao-inicial", "pg-migrar", "pg-demo", "pg-importar")
COMANDOS_COLETA_NO_POSTGRES = ("academico", "buscar-literatura", "triar-escopo", "matriz-buscar-documentos", "matriz-preencher", "executar-pedido")
M_COLETA_EM_ANDAMENTO = "Outra coleta está em andamento neste banco: tente de novo quando ela terminar."
M_MAX_CUSTO_SEM_PRECO = ("--max-custo exige os preços por milhão de tokens e o máximo de tokens de saída do classificador "
                         "em config/settings.py.")


def construir_parser():
    """Constrói e devolve o parser de linha de comando da aplicação."""
    p = argparse.ArgumentParser(description="Survey automation (AI in Public Security)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("estimar"); s.add_argument("--simulado", action="store_true")
    s.add_argument("--ufs", nargs="*", help="conta só estas UFs (padrão: as 27)")
    s.add_argument("--tecnologias", nargs="+", metavar="TECNOLOGIA", help=_AJUDA_TECNOLOGIAS)
    for nome in ETAPAS:
        s = sub.add_parser(nome)
        s.add_argument("--retomar", help="run_id of an interrupted run (same configuration)")
        if nome == "buscar-literatura":
            s.add_argument("--conjunto", nargs="+",
                           help="conjuntos de consultas da busca de literatura, na ordem dada (repetidos contam uma vez)")
            s.add_argument("--consultas-livres", nargs="+", metavar="TEXTO", default=None,
                           help="consultas livres no banco vies (ganham código temporário LX)")
            s.add_argument("--simulado", action="store_true", help="fake adapters, no cost")
            s.add_argument("--limite", type=_limite, help="no máximo N consultas (a execução inteira, retomadas incluídas)")
            s.set_defaults(de=None, ufs=None, termos=None, paginas=None, perfil=None, idioma_resultados=None, auditoria=0)
            continue
        multi = nome in ("baixar", "classificar")
        s.add_argument("--de", nargs="+" if multi else None,
                       help="run_id that holds the input data for this stage" + ("; aceita varios (a entrada e a uniao deles, "
                                                                                "sem repeticoes)" if multi else ""))
        s.add_argument("--simulado", action="store_true", help="fake adapters, no cost")
        s.add_argument("--ufs", nargs="*"); s.add_argument("--termos", nargs="*")
        if nome == "academico":
            s.add_argument("--consultas-livres", nargs="+", metavar="TEXTO", default=None,
                           help="consultas livres no banco vies (ganham código temporário LX)")
        if "busca_web" in ETAPAS[nome]:
            s.add_argument("--tecnologias", nargs="+", metavar="TECNOLOGIA", help=_AJUDA_TECNOLOGIAS)
        s.add_argument("--paginas", type=int); s.add_argument("--perfil")
        s.add_argument("--idioma-resultados", metavar="LR",
                       help="filtro de idioma dos resultados no Scholar (lr, ex. lang_pt)")
        s.add_argument("--limite", type=_limite, help="max. items per stage (testing)")
        s.add_argument("--auditoria", type=int, default=0,
                       help="N URLs descartadas pelo pre-filtro de palavras-chave tambem sao baixadas e classificadas (auditoria)")
        if nome in ("classificar", "pipeline-uf"):
            s.add_argument("--max-custo", type=_max_custo_positivo,
                           help="teto de custo da execução em US$, conferido antes de cada chamada de classificação (sem teto se omitido)")
        if nome in ("baixar", "classificar"):
            s.add_argument("--urls", type=int, nargs="+", metavar="URL_ID",
                           help="so estes url_id (erro se nenhum deles for candidato nas execucoes de --de)")
            s.add_argument("--listar", action="store_true",
                           help="mostra o que seria " + ("baixado" if nome == "baixar" else "classificado")
                           + " (quantidade, url_id, UF, dominio e motivo) e sai: sem rede, sem chamada de API e sem gravar nada")
        if nome == "baixar":
            s.add_argument("--so-sem-pagina", action="store_true",
                           help="pula as URLs que ja tem pagina com texto extraido em QUALQUER execucao (dentro ou fora do relatorio)")
            s.add_argument("--so-falha", metavar="MOTIVO",
                           help="so as URLs cuja tentativa de download MAIS RECENTE falhou com este motivo: "
                                + descricao_motivos_falha_download())
        if nome == "classificar":
            s.add_argument("--so-nao-classificadas", action="store_true",
                           help="pula os pares (url_id, UF) que ja tem classificacao valida com o mesmo prompt_versao e o mesmo "
                                "classificador em alguma execucao do relatorio (uma nova versao do prompt reclassifica)")
    s = sub.add_parser("triar-escopo", help="pergunta ao modelo de linguagem, em lotes, se cada resultado coletado esta no escopo (so por amostra)")
    s.add_argument("--fonte", required=True, choices=("artigos", "web", "referencias"),
                   help="artigos ou web; com --banco vies, artigos ou referencias (as referencias da busca de literatura na web)")
    s.add_argument("--amostra", type=int, help="tamanho da amostra deterministica (regra 11: use amostras pequenas)")
    s.add_argument("--estratificar", action="store_true", help="espalha a amostra por relevancia e termo (artigos) ou UF e download (web)")
    s.add_argument("--semente", default="triagem-escopo", help="semente da amostra (a mesma semente repete a mesma amostra)")
    s.add_argument("--lote", type=int, help=f"itens por chamada (padrao {TE.LOTE_PADRAO}, maximo {TE.LOTE_MAXIMO}; com --curta, padrao {TE.LOTE_PADRAO_CURTA}, maximo {TE.LOTE_MAXIMO_CURTA}; com --banco vies, padrao {TE.LOTE_PADRAO_VIES}, maximo {TE.LOTE_MAXIMO_VIES})")
    s.add_argument("--limite", type=_limite, help="maximo de itens a enviar nesta execucao")
    s.add_argument("--max-custo", type=float, help=f"teto de custo da execucao em US$ (padrao {TE.MAX_CUSTO_PADRAO_USD}; com --banco vies, {TE.MAX_CUSTO_PADRAO_VIES_USD})")
    s.add_argument("--refazer", action="store_true", help="triar de novo itens que ja tem triagem com este prompt")
    s.add_argument("--estimar", action="store_true", help="mostra itens, chamadas e custo, sem nenhuma chamada e sem chave")
    s.add_argument("--tudo", action="store_true", help="permite rodar sem --amostra nem --limite (mostra a estimativa antes)")
    s.add_argument("--retomar", help="run_id de uma execucao interrompida (mesma configuracao e mesmo --lote)")
    s.add_argument("--curta", action="store_true", help=f"triagem curta (só relevância, confiança e escopo geográfico) dos artigos com ano anterior a {TE.ANO_MINIMO}, com prompt e resposta mínimos")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--prompt-arquivo", help='arquivo UTF-8 com o prompt desta execução (só com --banco vies): as instruções do sistema, a linha "===== MODELO DA MENSAGEM DO USUÁRIO =====" e o modelo da mensagem do usuário; igual ao padrão, vale o padrão')
    g.add_argument("--prompt", help="sha256 de um prompt já registrado no banco (só com --banco vies)")
    s.add_argument("--simulado", action="store_true", help="triador falso, sem custo")
    # C6: exportacao e importacoes tambem aceitam --simulado (usam o banco simulado)
    s = sub.add_parser("exportar"); s.add_argument("--saida"); s.add_argument("--simulado", action="store_true")
    sub.add_parser("manual-modelo")
    s = sub.add_parser("execucao-excluir", help="tira uma execucao (piloto/teste) das views agregadas do relatorio")
    s.add_argument("run_id"); s.add_argument("--motivo", default=""); s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("execucao-incluir", help="devolve uma execucao as views agregadas do relatorio")
    s.add_argument("run_id"); s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("migrar-robots", help="separa, nas chamadas de download ja gravadas, a proibicao do site da falha de leitura do robots.txt (por padrao so mostra os totais)")
    s.add_argument("--aplicar", action="store_true", help="grava a mudanca (antes faz uma copia de seguranca em data/backups); sem isso nada e alterado")
    s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("auditoria-negativos-modelo",
                       help="sorteia (por UF, reproduzivel) paginas que o modelo classificou sem achado, para uma pessoa conferir se perdeu alguma aplicacao")
    s.add_argument("--amostra", type=int, default=AN.AMOSTRA_PADRAO, help=f"tamanho da amostra (padrao {AN.AMOSTRA_PADRAO})")
    s.add_argument("--semente", default=AN.SEMENTE_PADRAO, help="semente do sorteio (a mesma semente repete a mesma amostra)")
    s.add_argument("--saida", help="arquivo .csv de saida (padrao: outputs/auditoria_negativos_amostra.csv)")
    s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("rotulagem-modelo", help="gera so as linhas que faltam para destravar H2, H5 e a auditoria dos negativos (planilhas e CSV em outputs/rotulagem/)")
    s.add_argument("--saida", help="pasta de saida (padrao: outputs/rotulagem)")
    s.add_argument("--semente", help="semente dos sorteios (a mesma semente repete a mesma selecao); padrao 'rotulagem' (e 'auditoria-negativos' na auditoria)")
    s.add_argument("--folga", type=float, default=FOLGA_PADRAO_ROTULAGEM, help="folga percentual sobre o que falta (padrao 10)")
    s.add_argument("--aleatoria", action="store_true", help="achados: amostra aleatoria simples (serve a precisao global) em vez da enriquecida em provaveis erros")
    s.add_argument("--h4", action="store_true", help="gera tambem rotulagem_triagem_h4.xlsx, com artigos excluidos pelo modelo para a falsa exclusao (H4)")
    s.add_argument("--meta-h4", type=float, default=5.0, choices=(5.0, 2.0), help="meta de falsa exclusao em %% para o tamanho de --h4 (padrao 5)")
    s.add_argument("--listar", "--estimar", dest="listar", action="store_true", help="so mostra as contagens; nao grava nada")
    s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("auditoria-negativos-importar", help="importa o CSV preenchido da auditoria dos negativos do modelo (idempotente)")
    s.add_argument("arquivo"); s.add_argument("--simulado", action="store_true")
    sub.add_parser("manual-artigos-modelo")
    sub.add_parser("painel-demo", help="cria data/demo.db com dados ficticios para conhecer o painel")
    s = sub.add_parser("painel", help="abre o painel de resultados e de revisao no navegador")
    s.add_argument("--simulado", action="store_true"); s.add_argument("--demo", action="store_true")
    s.add_argument("--porta", type=int, default=8000); s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--somente-leitura", action="store_true", help="nenhuma decisao pode ser gravada")
    s.add_argument("--servidor", action="store_true",
                   help="serve atrás de um proxy com HTTPS (Caddy), sempre com login; exige PAINEL_HOSTS")
    s = sub.add_parser("painel-relatorio", help="gera um arquivo HTML unico (sem scripts) com os resultados do banco")
    s.add_argument("--simulado", action="store_true"); s.add_argument("--demo", action="store_true")
    s.add_argument("--saida", help="arquivo .html de saida (padrao: outputs/relatorio_AAAAMMDD_HHMM.html)")
    s.add_argument("--incluir-nao-verificados", action="store_true",
                   help="acrescenta, em secao separada e marcados, os achados ainda nao verificados por humano")
    for nome in ("manual-importar", "manual-artigos-importar", "triagem-importar", "achados-importar"):
        s = sub.add_parser(nome); s.add_argument("arquivo"); s.add_argument("--simulado", action="store_true")
        if nome in ("triagem-importar", "achados-importar"):
            s.add_argument("--independente", action="store_true",
                           help="revisao independente: so entra no historico, nao altera a decisao final")
    s = sub.add_parser("exportar-referencias", help="exporta o catalogo de referencias em um modelo de planilha (padrao ou professor)")
    s.add_argument("--modelo", choices=list(MODELOS_REFERENCIAS.keys()), default=MODELO_REFERENCIAS_PADRAO, help="modelo de planilha (config/modelos_exportacao.py)")
    s.add_argument("--saida", help="caminho do .xlsx (padrao: outputs/<arquivo do modelo>)")
    s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("exportar-casos", help="exporta os achados no modelo de planilha de casos estaduais (D112)")
    s.add_argument("--saida", help="caminho do .xlsx (padrao: outputs/casos_estaduais_<data>.xlsx)")
    s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("leitura-importar", help="importa categoria, eixo, prioridade, status de leitura e notas preenchidos no catalogo")
    s.add_argument("arquivo")
    s.add_argument("--modelo", choices=list(MODELOS_REFERENCIAS.keys()), default=MODELO_REFERENCIAS_PADRAO, help="modelo de planilha (config/modelos_exportacao.py)")
    s.add_argument("--simulado", action="store_true")
    s = sub.add_parser("usuario-admin", help="cria ou redefine um administrador do painel (a senha é pedida no terminal)")
    s.add_argument("--login", required=True)
    s.add_argument("--nome", required=True)
    s.add_argument("--simulado", action="store_true")
    s.add_argument("--demo", action="store_true", help="contas do painel de demonstração no servidor (contas_demo.db)")

    s = sub.add_parser("enviar", help="envia execucoes do banco local para o painel na nuvem (usa PAINEL_NUVEM_URL e PAINEL_TOKEN do .env)")
    s.add_argument("--run", action="append", required=True, metavar="RUN_ID",
                   help="execucao a enviar (repita para varias; vao na ordem dada; a dona de uma pagina usada por outra vai antes)")
    sub.add_parser("pg-migrar", help="aplica as migracoes do banco PostgreSQL do painel na nuvem (usa DATABASE_URL_DIRECT do ambiente)")
    sub.add_parser("pg-demo", help="carrega o banco de demonstracao no PostgreSQL vazio (usa DATABASE_URL_DIRECT; nunca sobrescreve)")
    sub.add_parser("pg-importar", help="copia o banco local do vies para o seu esquema no PostgreSQL migrado e vazio (usa DATABASE_URL_DIRECT; nunca sobrescreve)")
    s = sub.add_parser("atribuir-permissoes",
                       help="dá ver_registros_revisao e ver_custos aos grupos que já viam esses dados; sem --confirmar só mostra a prévia")
    s.add_argument("--grupo", action="append", default=[], help="grupo aprovado individualmente a receber as permissões novas")
    s.add_argument("--confirmar", metavar="CODIGO", help="grava as permissões previstas com o código informado")
    s.add_argument("--simulado", action="store_true", help="fake adapters, no cost")
    s.add_argument("--demo", action="store_true", help="banco de demonstração")
    s = sub.add_parser("divulgacao-inicial",
                       help="grava o estado inicial da divulgação pública só quando ainda não existe; sem --confirmar só mostra a prévia")
    s.add_argument("--confirmar", metavar="CODIGO", help="grava o estado previsto com o código informado")
    s.add_argument("--simulado", action="store_true", help="fake adapters, no cost")
    s.add_argument("--demo", action="store_true", help="banco de demonstração")

    s = sub.add_parser("matriz-enviar-pdf", help="registra manualmente um PDF para um artigo da matriz")
    s.add_argument("--artigo", required=True, type=_id_positivo, help="ID do artigo")
    s.add_argument("--arquivo", required=True, help="caminho do arquivo PDF")
    s.add_argument("--simulado", action="store_true")

    _desc_importar = "registra de uma vez os PDFs de uma pasta, cada um com o nome <número do artigo>.pdf"
    s = sub.add_parser("matriz-importar-pdfs", help=_desc_importar, description=_desc_importar)
    s.add_argument("pasta", help="pasta com os arquivos")
    s.add_argument("--simulado", action="store_true")

    _desc_pendentes = "gera a planilha dos artigos da matriz ainda sem documento, para baixar à mão"
    s = sub.add_parser("matriz-pendentes", help=_desc_pendentes, description=_desc_pendentes)
    s.add_argument("--saida", help="arquivo .xlsx de saída (padrão: outputs/matriz_pendentes_<banco>.xlsx)")
    s.add_argument("--simulado", action="store_true")

    s = sub.add_parser("matriz-buscar-documentos", help="baixa o texto completo (HTML ou PDF) dos artigos da matriz sem documento")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--limite", type=_limite, help="máximo de artigos nesta execução")
    g.add_argument("--ids", type=_ids, help="IDs de artigos separados por vírgula")
    s.add_argument("--leitura-api", action="store_true", help="usa o leitor pago por API quando o PDF local não tiver texto")
    s.add_argument("--max-custo", type=_max_custo_positivo, help=f"teto de custo em US$ (padrão {CM.MAX_CUSTO_PADRAO_USD})")
    s.add_argument("--repetir-falhas", action="store_true", help="inclui artigos cuja busca de documento já foi tentada")
    s.add_argument("--core", action="store_true", help="tenta a CORE pelo título quando o artigo fica sem documento (gratuito, usa CORE_API_KEY)")
    s.add_argument("--doi-aberto", action="store_true", help="tenta o PDF aberto pelo DOI (OpenAlex, Unpaywall, Semantic Scholar) antes da CORE quando o artigo fica sem documento (gratuito, usa RESEARCHER_EMAIL)")
    s.add_argument("--pausa", type=_pausa_nao_negativa, default=1.0, help="pausa em segundos após cada artigo com chamada (padrão 1.0)")
    s.add_argument("--simulado", action="store_true")

    s = sub.add_parser("matriz-metadados", help="busca o DOI e o resumo pelo título (Crossref, depois OpenAlex) dos artigos da matriz que ainda não os têm")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--limite", type=_limite, help="máximo de artigos nesta execução")
    g.add_argument("--ids", type=_ids, help="IDs de artigos separados por vírgula")
    s.add_argument("--pausa", type=_pausa_nao_negativa, default=1.0, help="pausa em segundos após cada artigo com chamada (padrão 1.0)")
    s.add_argument("--simulado", action="store_true")

    s = sub.add_parser("indexar-embeddings", help="gera vetores de embeddings separados do título e do resumo (ou do trecho da busca) dos artigos que ainda não os têm com o modelo configurado")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--limite", type=_limite, help="máximo de artigos nesta execução")
    g.add_argument("--ids", type=_ids, help="IDs de artigos separados por vírgula")
    s.add_argument("--estimar", action="store_true", help="mostra artigos, textos, chamadas e custo, sem nenhuma chamada e sem gravar nada")
    s.add_argument("--lote", type=int, default=100, help="textos por chamada, de 1 a 100 (padrão 100)")
    s.add_argument("--max-custo", type=_max_custo_positivo, help="teto de custo em US$ (obrigatório, salvo com --estimar)")
    s.add_argument("--pausa", type=_pausa_nao_negativa, default=1.0, help="pausa em segundos após cada chamada (padrão 1.0)")
    s.add_argument("--simulado", action="store_true")

    s = sub.add_parser("matriz-preencher", help="preenche a matriz de revisão uma coluna por chamada")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--limite", type=_limite, help="máximo de artigos nesta execução")
    g.add_argument("--ids", type=_ids, help="IDs de artigos separados por vírgula")
    s.add_argument("--max-custo", type=_max_custo_positivo, help=f"teto de custo em US$ (padrão {CM.MAX_CUSTO_PADRAO_USD})")
    s.add_argument("--refazer", action="store_true", help="reprocessa células ainda no estado `ia` (decisões humanas são preservadas)")
    s.add_argument("--sem-contexto", action="store_true", help="desativa o cache explícito de contexto por artigo")
    s.add_argument("--simulado", action="store_true")

    s = sub.add_parser(
        "executar-pedido",
        help="Roda um pedido de execução paga já confirmado no painel (o Job da nuvem só aceita este comando).",
    )
    s.add_argument("--pedido", required=True, help="número do pedido confirmado")

    # --banco em todo comando que abre o banco da pesquisa (D111) e nos do PostgreSQL que escolhem o esquema; a demonstracao tem banco proprio
    for nome, s in sub.choices.items():
        if nome not in ("pg-demo", "painel-demo"):
            s.add_argument("--banco", choices=S.BANCOS, default="real",
                           help="banco da pesquisa: real (data/, o padrão) ou vies (data/vies/, a busca de viés algorítmico)")
    sub.choices["executar-pedido"].set_defaults(banco="vies")
    return p


def _conferir_job_da_nuvem(a):
    """Dentro de um Job do Cloud Run (CLOUD_RUN_EXECUTION preenchida). Com JOB_ADMINISTRATIVO igual ao valor exato
    `pg-migrar`, o Job e administrativo e so roda pg-migrar (nem executar-pedido, nem simulado); com qualquer outro valor
    nao vazio, nada roda. Sem ela (ausente ou vazia), so roda executar-pedido ou um comando com --simulado. Fora de um
    Job, nada muda (D205)."""
    if not os.environ.get("CLOUD_RUN_EXECUTION", "").strip():
        return
    administrativo = os.environ.get("JOB_ADMINISTRATIVO", "")
    if administrativo:
        if administrativo != COMANDO_JOB_ADMINISTRATIVO:
            raise SystemExit(M_JOB_ADMIN_INVALIDO)
        if a.cmd != COMANDO_JOB_ADMINISTRATIVO:
            raise SystemExit(M_JOB_ADMIN_SO_MIGRAR)
        return
    if a.cmd != "executar-pedido" and not getattr(a, "simulado", False):
        raise SystemExit(M_NUVEM_SEM_PEDIDO)


def main():
    a = construir_parser().parse_args()
    _conferir_job_da_nuvem(a)
    if a.cmd not in COMANDOS_NO_POSTGRES and a.cmd not in COMANDOS_COLETA_NO_POSTGRES and banco_do_ambiente() == "postgres":
        raise SystemExit(f"O comando {a.cmd} roda só no SQLite local: tire DB_BACKEND=postgres do ambiente.")
    if a.cmd == "usuario-admin" and a.banco != "real" and banco_do_ambiente() == "postgres":
        raise SystemExit("usuario-admin no PostgreSQL não usa --banco: as contas são as mesmas nos dois bancos (esquema public).")
    if a.cmd == "atribuir-permissoes" and a.banco != "real" and banco_do_ambiente() == "postgres":
        raise SystemExit("atribuir-permissoes no PostgreSQL não usa --banco: as contas são as mesmas nos dois bancos (esquema public).")
    if a.cmd == "pg-migrar":
        _pg_migrar(a.banco)
        return
    if a.cmd == "pg-importar":
        _pg_importar(a.banco)
        return
    if a.cmd == "pg-demo":
        _pg_demo()
        return
    with banco_escolhido(getattr(a, "banco", "real"), getattr(a, "simulado", False), getattr(a, "demo", False)):
        _executar_comando(a)


def executar_pedido(a):
    """Executa um pedido pago já confirmado, vinculando a execução e gravando o estado e custo final."""
    texto = a.pedido
    t = texto.strip()
    valido = (
        texto == t
        and bool(re.fullmatch(r"[0-9]+", t))
        and len(t.lstrip("0")) <= 19
        and int(t.lstrip("0") or "0") <= 9223372036854775807
    )
    n = int(t.lstrip("0") or "0") if valido else 0
    if not valido or n < 1:
        raise SystemExit(M_PEDIDO_INVALIDO)
    if getattr(a, "banco", "real") != "vies":
        raise SystemExit(M_BANCO)

    repo = Fabrica().repo
    r = repo.iniciar_pedido_execucao_paga(
        pedido_id=n,
        agora=datetime.now(timezone.utc).isoformat(),
        chave_geral=config_execucao_paga.EXECUCAO_PAGA_PELO_PAINEL,
    )
    if r["resultado"] == "indisponivel":
        raise SystemExit(M_PEDIDO_INDISPONIVEL)
    if r["resultado"] == "recusado":
        raise SystemExit(r["motivo"])

    def _terminar(sucesso, detalhe):
        repo.terminar_pedido_execucao_paga(
            pedido_id=n,
            sucesso=sucesso,
            detalhe=detalhe,
            agora=datetime.now(timezone.utc).isoformat(),
        )

    def _falhar_e_sair(msg):
        _terminar(False, msg)
        raise SystemExit(msg)

    try:
        termos_c, conjuntos_c = repo.cadastro_termos()
    except TypeError:
        _falhar_e_sair("O cadastro de termos do banco vies tem um valor inválido; corrija pelo painel.")
    try:
        _conferir_cadastro_lido(termos_c, conjuntos_c)
    except SystemExit as e:
        _falhar_e_sair(e.code if isinstance(e.code, str) else str(e))
    vigente_calc = cadastro_termos.vigente_do_cadastro(termos_c, conjuntos_c)
    vigente = vigente_calc if vigente_calc[0] else None

    try:
        ns = validar_argumentos_do_pedido(r["argumentos"], vigente=vigente)
    except ValueError as e:
        _falhar_e_sair(str(e))

    ns.pedido = n
    try:
        if ns.cmd == "triar-escopo":
            triar_escopo(ns)
        elif ns.cmd == "matriz-buscar-documentos":
            matriz_buscar_documentos(ns, Fabrica())
        elif ns.cmd == "matriz-preencher":
            matriz_preencher(ns, Fabrica())
        elif ns.cmd == "indexar-embeddings":
            indexar_embeddings(ns, Fabrica())
        else:
            rodar(ns, ETAPAS[ns.cmd])
    except BaseException as e:
        detalhe = (
            e.code if isinstance(e, SystemExit) and isinstance(e.code, str)
            else "SystemExit" if isinstance(e, SystemExit)
            else type(e).__name__
        )
        try:
            _terminar(False, detalhe)
        except BaseException:
            pass
        raise

    pedido_atual = repo.pedido_execucao_paga(n)
    run_id = pedido_atual["run_id"] if pedido_atual is not None else None
    status_exec = repo.status_execucao(run_id)
    if status_exec is None:
        _falhar_e_sair(M_SEM_EXECUCAO)
    if status_exec == "concluida":
        _terminar(True, None)
    else:
        _falhar_e_sair(M_EXECUCAO_TERMINOU.format(estado=status_exec))


def _executar_comando(a):
    """O comando escolhido, ja com as pastas do banco (D111)."""
    fab = Fabrica(simulado=getattr(a, "simulado", False), demo=getattr(a, "demo", False))
    if a.cmd == "estimar":
        estimar(a)
    elif a.cmd == "executar-pedido":
        executar_pedido(a)
    elif a.cmd in ETAPAS:
        rodar(a, ETAPAS[a.cmd])
    elif a.cmd == "triar-escopo":
        triar_escopo(a)
    elif a.cmd == "matriz-enviar-pdf":
        matriz_enviar_pdf(a, fab)
    elif a.cmd == "matriz-importar-pdfs":
        matriz_importar_pdfs(a, fab)
    elif a.cmd == "matriz-pendentes":
        matriz_pendentes(a, fab)
    elif a.cmd == "matriz-buscar-documentos":
        matriz_buscar_documentos(a, fab)
    elif a.cmd == "matriz-metadados":
        matriz_metadados(a, fab)
    elif a.cmd == "indexar-embeddings":
        indexar_embeddings(a, fab)
    elif a.cmd == "matriz-preencher":
        matriz_preencher(a, fab)
    elif a.cmd == "exportar":
        tabelas = exportacao.montar_tabelas(fab.repo, C.UFS)
        # C6: com --simulado o arquivo padrao ganha o prefixo "simulado_"
        saida = a.saida or S.OPCOES["excel"]["pasta"] / f"{'simulado_' if a.simulado else ''}resultado_{datetime.now():%Y%m%d_%H%M}.xlsx"
        print("Generated:", fab.exportador.exportar(tabelas, saida))
    elif a.cmd == "manual-modelo":
        S.OUT_DIR.mkdir(parents=True, exist_ok=True)
        caminho = S.OUT_DIR / "buscas_manuais_modelo.csv"
        pd.DataFrame(manual.gerar_modelo_manual(_termos_padrao(getattr(a, "banco", "real")), C.BASES_MANUAIS)).to_csv(
            caminho, index=False, encoding="utf-8-sig")
        print("Generated:", caminho)
    elif a.cmd == "painel-demo":
        import painel_demo
        print("Generated:", painel_demo.construir(S.DATA_DIR))
    elif a.cmd == "painel":
        abrir_painel(a, fab)
    elif a.cmd == "enviar":
        enviar_execucoes(a, fab)
    elif a.cmd == "painel-relatorio":
        gerar_relatorio(a, fab)
    elif a.cmd == "execucao-excluir":
        fab.repo.definir_no_relatorio(a.run_id, False, a.motivo or None)
        print(f"Execução {a.run_id} fora do relatório (os dados continuam no banco; reverta com execucao-incluir).")
    elif a.cmd == "execucao-incluir":
        fab.repo.definir_no_relatorio(a.run_id, True)
        print(f"Execução {a.run_id} dentro do relatório.")
    elif a.cmd == "migrar-robots":
        migrar_robots(a, fab)
    elif a.cmd == "auditoria-negativos-modelo":
        auditoria_negativos_modelo(a, fab)
    elif a.cmd == "rotulagem-modelo":
        rotulagem_modelo(a, fab)
    elif a.cmd == "auditoria-negativos-importar":
        auditoria_negativos_importar(a, fab)
    elif a.cmd == "manual-artigos-modelo":
        S.OUT_DIR.mkdir(parents=True, exist_ok=True)
        caminho = S.OUT_DIR / "artigos_manuais_modelo.csv"
        pd.DataFrame(columns=manual.COLUNAS_ARTIGOS_MANUAIS).to_csv(caminho, index=False, encoding="utf-8-sig")
        print("Generated:", caminho)
    elif a.cmd == "manual-artigos-importar":
        df = pd.read_csv(a.arquivo, encoding="utf-8-sig", dtype=str)
        manual.validar_artigos_manuais(df, _termos_padrao(getattr(a, "banco", "real")), C.BASES_MANUAIS)
        ocorrencias, novos = fab.repo.importar_artigos_manuais(df)
        print(f"Ocorrências novas: {ocorrencias} | artigos novos: {novos} | linhas no arquivo: {len(df)}")
    elif a.cmd == "manual-importar":
        df = pd.read_csv(a.arquivo, encoding="utf-8-sig")        # C7: o modelo e gravado com BOM
        manual.validar_manuais(df[df["n_resultados"].notna()], _termos_padrao(getattr(a, "banco", "real")), C.BASES_MANUAIS)
        print("Rows imported:", fab.repo.importar_buscas_manuais(df))
    elif a.cmd == "triagem-importar":
        print("Rows imported:", fab.repo.importar_triagem(pd.read_excel(a.arquivo, sheet_name="Triagem"),
                                                    so_historico=a.independente))
        _avisar_conflitos(fab.repo, "artigo")
    elif a.cmd == "achados-importar":
        permitidos = set(V.STATUS) | set(V.STATUS_FINAL_EXTRA)
        print("Findings verified:", fab.repo.importar_verificacao_achados(
            pd.read_excel(a.arquivo, sheet_name="Achados"), permitidos, so_historico=a.independente))
        _avisar_conflitos(fab.repo, "achado")
    elif a.cmd == "exportar-referencias":
        modelo = MODELOS_REFERENCIAS[a.modelo]
        linhas = fab.repo.linhas_catalogo()
        cat = catalogo.montar_catalogo(linhas)
        abas = exportacao.planilhas_referencias(cat, modelo, CATEGORIAS_REFERENCIAS, EIXOS_TEMATICOS)
        caminho = Path(a.saida) if a.saida else S.OUT_DIR / modelo.arquivo
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(exportacao.planilha_xlsx(abas))           # o mesmo arquivo do download pelo painel
        print(f"Catalogo ({modelo.nome}): {len(cat)} referencias -> {caminho}")
    elif a.cmd == "exportar-casos":
        from painel import rotulos
        linhas = fab.leitura_painel().linhas_casos_estaduais()
        prefixo = "simulado_" if a.simulado else ""       # C6
        caminho = Path(a.saida) if a.saida else S.OUT_DIR / f"{prefixo}casos_estaduais_{datetime.now():%Y%m%d_%H%M}.xlsx"
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_bytes(exportacao.planilha_casos_estaduais(linhas, dict(C.UFS), rotulos.TECNOLOGIAS, rotulos.STATUS))
        n = len(casos_estaduais.casos(linhas, dict(C.UFS), rotulos.TECNOLOGIAS, rotulos.STATUS))     # as linhas da aba de casos
        print(f"Casos estaduais: {n} achados -> {caminho}")
    elif a.cmd == "leitura-importar":
        modelo = MODELOS_REFERENCIAS[a.modelo]
        try:
            linhas = exportacao.ler_leituras(a.arquivo, modelo, CATEGORIAS_REFERENCIAS, EIXOS_TEMATICOS)
            n = fab.repo.salvar_leitura(linhas)
        except ValueError as erro:
            raise SystemExit(f"Nada foi gravado.\n{erro}")
        print(f"Leituras alteradas: {n}")
    elif a.cmd == "usuario-admin":
        usuario_admin(a)
    elif a.cmd == "atribuir-permissoes":
        atribuir_permissoes(a)
    elif a.cmd == "divulgacao-inicial":
        divulgacao_inicial(a)


if __name__ == "__main__":
    main()
