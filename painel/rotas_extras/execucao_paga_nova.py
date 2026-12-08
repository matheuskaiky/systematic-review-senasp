"""Página "Nova execução paga": formulários da busca acadêmica e de literatura, prévia e criação do pedido."""

import dataclasses
from datetime import datetime, timezone
import json
import re
import secrets
import shlex

from fastapi import Request
from fastapi.responses import RedirectResponse

from aplicacao import execucao_paga_painel
from aplicacao.execucao_paga_painel import limite_mensal_efetivo
from dominio import autenticacao, cadastro_termos, execucao_paga, parametros_coleta
from dominio import prompt_execucao as PE
from painel import rotulos

M_FORMULARIO = "Formulário inválido: escolha a busca acadêmica, a de literatura, a estadual ou a triagem de escopo."
M_CONFIRMACAO_INVALIDA = "Formulário de confirmação inválido: gere uma nova prévia."
M_SEM_CONSULTAS_LIVRES = "Seu grupo não tem permissão para usar consultas livres."
_CAMPOS_FORMULARIO = (
    "comando", "termos", "paginas", "conjunto", "limite",
    "fonte", "amostra", "semente", "lote", "max_custo", "estratificar", "refazer",
    "ufs", "tecnologias", "perfil", "de", "so_sem_pagina", "so_nao_classificadas",
    "ids", "doi_aberto", "core", "repetir_falhas", "leitura_api",
)
_MAX_TAMANHO_CAMPO = 100
# campos que os cartões das buscas e da triagem enviam e a indexação não tem: presentes (até vazios), recusam o formulário
_CAMPOS_DE_OUTROS_CARTOES = (
    "termos", "paginas", "conjunto", "fonte", "amostra", "semente", "estratificar", "refazer", "ufs", "tecnologias",
    "perfil", "de", "so_sem_pagina", "so_nao_classificadas", "ids", "doi_aberto", "core", "repetir_falhas", "leitura_api",
    "consultas_livres",
)
_MAX_CONSULTAS_LIVRES = 6000


def _sem_cache(resposta):
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


def _formatar_teto(valor) -> str:
    return execucao_paga.formatar_usd(valor) if execucao_paga.valor_usd_valido(valor) else "não configurado"


def _formatar_se_valido(valor) -> str | None:
    return execucao_paga.formatar_usd(valor) if execucao_paga.valor_usd_valido(valor) else None


def gerar_codigo() -> str:
    """Gera um código aleatório de confirmação usando o alfabeto e tamanho configurados."""
    return "".join(secrets.choice(execucao_paga.ALFABETO_CODIGO) for _ in range(execucao_paga.TAMANHO_CODIGO))


def gerar_sal() -> str:
    """Gera um sal hexadecimal aleatório de 16 bytes."""
    return secrets.token_hex(16)


def situacao_da_concessao(c, usuario_id, agora):
    """Lê o estado da concessão de `usuario_id` ou retorna M_DESLIGADO se a chave geral estiver desligada."""
    if c.contexto.execucao_paga.chave_geral is not True:
        return None, None, execucao_paga.M_DESLIGADO
    concessao = c.contas.concessao_execucao_paga(usuario_id, "vies")
    estado = execucao_paga.estado_concessao(concessao, True, agora)
    return concessao, estado, execucao_paga.motivo_da_concessao(estado)


def _inteiro_canonico(t: str) -> int | None:
    if not (
        re.fullmatch(r"[0-9]+", t)
        and len(t.lstrip("0")) <= 19
        and int(t.lstrip("0") or "0") <= 9223372036854775807
    ):
        return None
    return int(t.lstrip("0") or "0")


def _numero_do_formulario(form, nome):
    vs = form.getlist(nome)
    if not vs:
        return None, False
    if len(vs) > 1:
        return vs, True
    t = vs[0].strip()
    if t == "":
        return None, False
    val = _inteiro_canonico(t)
    return (val if val is not None else vs[0]), True


def _confirmacao_do_formulario(form) -> tuple[int, str]:
    valores = {}
    for campo in ("pedido", "codigo"):
        vs = form.getlist(campo)
        if len(vs) != 1 or not isinstance(vs[0], str) or len(vs[0]) > _MAX_TAMANHO_CAMPO:
            raise ValueError(M_CONFIRMACAO_INVALIDA)
        valores[campo] = vs[0]

    pedido_id = _inteiro_canonico(valores["pedido"].strip())
    if pedido_id is None or valores["codigo"].strip() == "":
        raise ValueError(M_CONFIRMACAO_INVALIDA)
    return pedido_id, valores["codigo"]


M_MAX_CUSTO_OBRIGATORIO = "--max-custo é obrigatório"


def _max_custo_do_formulario(form, valores) -> None:
    """Lê o teto de custo do formulário para `valores` (quando informado): número com ponto ou vírgula, valor bruto se não
    couber no padrão, lista se repetido; nada se vazio."""
    vs = form.getlist("max_custo")
    if len(vs) == 1:
        t = vs[0].strip()
        if t != "":
            valores["max_custo"] = (
                float(t.replace(",", "."))
                if re.fullmatch(r"[0-9]{1,10}([.,][0-9]{1,6})?", t)
                else vs[0]
            )
    elif len(vs) > 1:
        valores["max_custo"] = vs


def _booleano_do_formulario(form, nome, valores) -> None:
    """Lê uma caixa de verdadeiro ou falso para `valores` (no lugar): um `1` vira verdadeiro; outro valor não vazio, o texto
    aparado; vazio, nada; repetido, a lista dos valores aparados."""
    vs = form.getlist(nome)
    if len(vs) == 1:
        t = vs[0].strip()
        if t != "":
            valores[nome] = True if t == "1" else t
    elif len(vs) > 1:
        valores[nome] = [v.strip() for v in vs]


_CMDS_ESTADUAIS_FORMULARIO = ("busca-web", "pipeline-uf", "baixar", "classificar")
# execuções que servem de entrada (`--de`) de cada etapa: o download lê as buscas estaduais e o pipeline; a classificação, os
# downloads e o pipeline
ENTRADA_BAIXAR = ("busca-web", "pipeline-uf")
ENTRADA_CLASSIFICAR = ("baixar", "pipeline-uf")


def _valores_do_formulario(form, *, aceita_triagem: bool = False, aceita_estadual: bool = False) -> tuple[str, dict]:
    for campo in _CAMPOS_FORMULARIO:
        for v in form.getlist(campo):
            if not isinstance(v, str) or len(v) > _MAX_TAMANHO_CAMPO:
                raise ValueError(M_FORMULARIO)

    livres = form.getlist("consultas_livres")
    if len(livres) > 1 or (len(livres) == 1 and (not isinstance(livres[0], str) or len(livres[0]) > _MAX_CONSULTAS_LIVRES)):
        raise ValueError(M_FORMULARIO)

    cmds = form.getlist("comando")
    permitidos = ["academico", "buscar-literatura", "matriz-buscar-documentos"]
    if aceita_estadual:
        permitidos.extend(_CMDS_ESTADUAIS_FORMULARIO)
    if aceita_triagem:
        permitidos.append("triar-escopo")
        permitidos.append("indexar-embeddings")
    if len(cmds) != 1 or cmds[0].strip() not in permitidos:
        raise ValueError(M_FORMULARIO)

    cmd = cmds[0].strip()
    if (cmd in ("busca-web", "pipeline-uf", "baixar", "classificar", "triar-escopo", "matriz-buscar-documentos",
                "indexar-embeddings")) and livres:
        raise ValueError(M_FORMULARIO)
    if cmd == "indexar-embeddings":
        if any(form.getlist(campo) for campo in _CAMPOS_DE_OUTROS_CARTOES):
            raise ValueError(M_FORMULARIO)
        valores = {"banco": "vies"}
        limite, informado = _numero_do_formulario(form, "limite")
        if informado:
            valores["limite"] = limite
        lote, informado = _numero_do_formulario(form, "lote")
        valores["lote"] = lote if informado else 100
        _max_custo_do_formulario(form, valores)
        return cmd, valores

    if cmd == "matriz-buscar-documentos":
        raws = form.getlist("ids")
        if len(raws) > parametros_coleta.MAX_ARTIGOS_POR_BUSCA:
            raise ValueError(M_FORMULARIO)
        valores = {"banco": "vies"}
        ids = []
        for bruto in raws:
            n = _inteiro_canonico(bruto.strip())
            if n is None or n < 1:
                raise ValueError(M_FORMULARIO)
            ids.append(n)
        if ids:
            valores["ids"] = ids
        for nome in ("leitura_api", "repetir_falhas", "doi_aberto", "core"):
            _booleano_do_formulario(form, nome, valores)
        _max_custo_do_formulario(form, valores)
        return cmd, valores

    if cmd in _CMDS_ESTADUAIS_FORMULARIO:
        valores: dict = {"banco": "vies"}
        for campo in ("ufs", "tecnologias") if cmd in ("busca-web", "pipeline-uf") else ("ufs",):
            vs = form.getlist(campo)
            if vs:
                valores[campo] = [v.strip() for v in vs]
        if cmd in ("busca-web", "pipeline-uf"):
            perfis = form.getlist("perfil")
            if len(perfis) == 1:
                t = perfis[0].strip()
                if t != "":
                    valores["perfil"] = t
            elif len(perfis) > 1:
                valores["perfil"] = [v.strip() for v in perfis]
        val, informado = _numero_do_formulario(form, "limite")
        if informado:
            valores["limite"] = val
        if cmd in ("baixar", "classificar"):
            de = [v.strip() for v in form.getlist("de")]
            if de:
                valores["de"] = de
        if cmd == "baixar":
            _booleano_do_formulario(form, "so_sem_pagina", valores)
        if cmd == "classificar":
            _booleano_do_formulario(form, "so_nao_classificadas", valores)
        if cmd in ("pipeline-uf", "classificar"):
            _max_custo_do_formulario(form, valores)
        return cmd, valores

    if cmd == "triar-escopo":
        valores = {}
        for nome in ("fonte", "semente"):
            vs = form.getlist(nome)
            if len(vs) == 1:
                t = vs[0].strip()
                if t != "":
                    valores[nome] = t
            elif len(vs) > 1:
                valores[nome] = [v.strip() for v in vs]
        for nome in ("amostra", "lote"):
            val, informado = _numero_do_formulario(form, nome)
            if informado:
                valores[nome] = val
        _max_custo_do_formulario(form, valores)
        for nome in ("estratificar", "refazer"):
            _booleano_do_formulario(form, nome, valores)
        return cmd, valores

    valores = {"banco": "vies"}
    if cmd == "academico":
        termos = [t.strip() for t in form.getlist("termos")]
        if termos:
            valores["termos"] = termos
        val, informado = _numero_do_formulario(form, "paginas")
        if informado:
            valores["paginas"] = val
    else:
        conjunto = [k.strip() for k in form.getlist("conjunto")]
        if conjunto:
            valores["conjunto"] = conjunto
        val, informado = _numero_do_formulario(form, "limite")
        if informado:
            valores["limite"] = val
    if livres:
        linhas = [linha for linha in livres[0].splitlines() if linha.strip()]
        if linhas:
            valores["consultas_livres"] = linhas
    return cmd, valores


def _prompt_do_formulario(form) -> str | None:
    """Texto do campo `prompt` (editor da triagem): None quando não veio; mais de um valor, um arquivo ou um texto acima de
    2 * MAX_CARACTERES (o navegador manda CRLF e o domínio converte) é formulário inválido."""
    vs = form.getlist("prompt")
    if not vs:
        return None
    if len(vs) > 1 or not isinstance(vs[0], str) or len(vs[0]) > 2 * PE.MAX_CARACTERES:
        raise ValueError(M_FORMULARIO)
    return vs[0]


def legenda_da_execucao(argumentos, termos, conjunto_da_consulta) -> list[tuple[str, str]]:
    """Lista `(codigo, texto)` das consultas explicitadas em `argumentos`, sem repetir."""
    por_conjunto: dict[str, list[str]] = {}
    for tid, conj in conjunto_da_consulta.items():
        por_conjunto.setdefault(conj, []).append(tid)

    saida: list[tuple[str, str]] = []
    vistos: set[str] = set()
    opcao = None
    for item in argumentos:
        if item.startswith("--"):
            opcao = item
            continue
        if opcao == "--consultas-livres":
            saida.append(("livre", item))
            continue
        if opcao == "--termos":
            codigos = (item,)
        elif opcao == "--conjunto":
            codigos = por_conjunto.get(item, ())
        else:
            continue
        for cod in codigos:
            if cod not in vistos:
                vistos.add(cod)
                saida.append((cod, termos.get(cod, "")))
    return saida


def _pedido_tem_consultas_livres(pedido, usuario_id) -> bool:
    if not pedido or pedido.get("usuario_id") != usuario_id:
        return False
    try:
        argumentos = json.loads(pedido.get("argumentos_json") or "")
    except (TypeError, ValueError):
        return False
    return isinstance(argumentos, list) and "--consultas-livres" in argumentos


def _vigente(c):
    termos_cad, conjuntos_cad = c.leitura.cadastro_termos()
    op = cadastro_termos.opcoes_do_cadastro(termos_cad, conjuntos_cad)
    if op is None:
        return c.contexto.termos, c.contexto.conjunto_da_consulta, c.contexto.opcoes_busca_geral, None
    base = c.contexto.opcoes_busca_geral
    opcoes = (
        dataclasses.replace(
            base,
            termos_por_banco={"vies": tuple(op["termos"])},
            conjuntos=op["conjuntos"],
        )
        if base is not None
        else None
    )
    v = cadastro_termos.vigente_do_cadastro(termos_cad, conjuntos_cad)
    vigente = v if v[0] else None
    return op["termos"], op["conjunto_da_consulta"], opcoes, vigente


MAX_LINHAS_LISTAGEM = 200

# os tipos de busca da aba Busca, na ordem dos cartões: (tipo, título, descrição); os quatro últimos só com a busca estadual
TIPOS_BUSCA = (
    ("academico", "Busca acadêmica (Google Scholar)", "Termos do cadastro no Google Acadêmico, por páginas de resultados."),
    ("buscar-literatura", "Busca de literatura na web", "Conjuntos de consultas na web, em busca de artigos e documentos."),
    ("busca-web", "Busca estadual na web", "Sites das secretarias estaduais, por UF, tecnologia e perfil."),
    ("pipeline-uf", "Busca, download e classificação por UF",
     "A busca estadual seguida do download e da classificação das páginas."),
    ("baixar", "Download das páginas", "Baixa as páginas das buscas estaduais concluídas."),
    ("classificar", "Classificação das páginas", "Classifica as páginas baixadas com o modelo de linguagem."),
)
TIPOS_BUSCA_ESTADUAIS = ("busca-web", "pipeline-uf", "baixar", "classificar")


def endereco_de_volta(cmd) -> str:
    """Para onde o botão de volta leva: ao tipo de busca do comando, à aba Triagem, ou à página inicial (qualquer valor que
    não seja texto, ou que não seja um comando conhecido)."""
    if not isinstance(cmd, str):
        return "/nova-execucao"
    if cmd in {t for t, _, _ in TIPOS_BUSCA}:
        return f"/nova-execucao?aba=busca&tipo={cmd}"
    if cmd in ("triar-escopo", "indexar-embeddings"):
        return "/nova-execucao?aba=triagem"
    return "/nova-execucao"


def _execucoes_desconhecidas(c, cmd, valores) -> list[str]:
    """Um motivo por execução de entrada (`--de`) que não está na lista da etapa, na ordem do formulário."""
    if cmd not in ("baixar", "classificar"):
        return []
    entrada = c.leitura.execucoes_de_entrada(ENTRADA_BAIXAR if cmd == "baixar" else ENTRADA_CLASSIFICAR)
    conhecidas = {e["run_id"] for e in entrada}
    return [f"--de: {d} não é uma execução concluída que sirva de entrada" for d in valores["de"] if d not in conhecidas]


def _render_listagem(c, request: Request, *, status: int, motivos=(), cmd=None, argumentos=None, listagem=None,
                     volta_cmd=None):
    linhas = listagem["itens"][:MAX_LINHAS_LISTAGEM] if listagem is not None else []
    return _sem_cache(
        c.pagina(
            request,
            "execucao_paga_listagem.html",
            status=status,
            motivos=motivos,
            comando=cmd,
            comando_texto=shlex.join(["python", "main.py", *argumentos, "--listar"]) if argumentos else None,
            listagem=listagem,
            linhas=linhas,
            total_linhas=len(listagem["itens"]) if listagem is not None else 0,
            volta=endereco_de_volta(volta_cmd),
        )
    )


def _render_previa(c, request: Request, *, status: int, argumentos, previa, motivos, termos=None, conjunto_da_consulta=None,
                   prompt_sha=None, prompt_versao=None, volta_cmd=None):
    teto_pesquisa = c.contexto.execucao_paga.teto_mensal_global_usd
    return _sem_cache(
        c.pagina(
            request,
            "execucao_paga_previa.html",
            status=status,
            argumentos=argumentos,
            comando_texto=shlex.join(["python", "main.py", *argumentos]) if argumentos else None,
            legenda=legenda_da_execucao(
                argumentos or (),
                c.contexto.termos if termos is None else termos,
                c.contexto.conjunto_da_consulta if conjunto_da_consulta is None else conjunto_da_consulta,
            ),
            previa=previa,
            motivos=execucao_paga.motivos_para_quem_ve(motivos, "ver_custos" in c.perms(request)),
            estimativa_texto=_formatar_se_valido(previa.estimativa_usd) if previa is not None else None,
            uso_usuario_texto=_formatar_se_valido(previa.uso_usuario_usd) if previa is not None else None,
            limite_usuario_texto=_formatar_se_valido(previa.limite_usuario_usd) if previa is not None else None,
            uso_pesquisa_texto=_formatar_se_valido(previa.uso_pesquisa_usd) if previa is not None else None,
            teto_pesquisa_texto=_formatar_se_valido(teto_pesquisa),
            minutos_validade=execucao_paga.MINUTOS_VALIDADE_CODIGO,
            max_tentativas=execucao_paga.MAX_TENTATIVAS_CODIGO,
            prompt_sha=prompt_sha,
            prompt_versao=prompt_versao,
            volta=endereco_de_volta(volta_cmd),
        )
    )


def _render_confirmacao(c, request: Request, *, status: int, resultado, motivos, pedido_id):
    return _sem_cache(
        c.pagina(
            request,
            "execucao_paga_confirmacao.html",
            status=status,
            resultado=resultado,
            motivos=execucao_paga.motivos_para_quem_ve(motivos, "ver_custos" in c.perms(request)),
            pedido_id=pedido_id,
        )
    )


def registrar(c) -> None:
    if not c.contexto.autenticacao:
        return

    def redirecionar_nova_execucao(request: Request):
        destino = "/nova-execucao" + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(destino, status_code=308)

    for caminho in ("/execucoes-pagas/nova", "/nova-execucao/"):
        c.app.add_api_route(caminho, redirecionar_nova_execucao, methods=["GET", "POST"], include_in_schema=False)

    @c.app.get("/nova-execucao")
    def execucao_paga_nova_view(request: Request):
        if not c.contexto.tem_execucao_paga():
            return _sem_cache(c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel."))

        cfg = c.contexto.execucao_paga
        usuario = request.state.usuario
        agora = datetime.now(timezone.utc)

        try:
            concessao, _, motivo = situacao_da_concessao(c, usuario["usuario_id"], agora)
        except autenticacao.ContasOcupadas:
            return _sem_cache(c.contas_ocupadas(request))

        limite = (
            limite_mensal_efetivo(concessao["limite_mensal_usd"], cfg.teto_mensal_por_pessoa_usd)
            if motivo is None
            else None
        )

        termos_textos, conjunto_da_consulta, opcoes, _ = _vigente(c)
        consultas_conj: dict[str, list[tuple[str, str]]] = {}
        for tid, k_conj in conjunto_da_consulta.items():
            consultas_conj.setdefault(k_conj, []).append((tid, termos_textos.get(tid, "")))
        conjuntos = [
            {"codigo": k, "n": len(consultas_conj.get(k, ())), "consultas": consultas_conj.get(k, [])}
            for k in (opcoes.conjuntos if opcoes is not None else ())
        ]
        termos_ids = opcoes.termos_por_banco.get("vies", ()) if opcoes is not None else ()
        max_paginas = opcoes.max_paginas if opcoes is not None else 0
        triagem = c.contexto.opcoes_triagem
        teto_padrao_triagem_texto = _formatar_teto(triagem.max_custo_padrao_usd) if triagem is not None else None
        estadual = c.contexto.opcoes_estadual
        ufs_estadual = [(sigla, c.contexto.ufs.get(sigla, sigla)) for sigla in estadual.ufs] if estadual is not None else []
        tecnologias_estadual = [
            (chave, rotulos.rotulo(rotulos.TECNOLOGIAS, chave)) for chave in estadual.tecnologias
        ] if estadual is not None else []
        perfis_estadual = [(p, p[:1].upper() + p[1:]) for p in estadual.perfis] if estadual is not None else []

        aba = "triagem" if triagem is not None and request.query_params.getlist("aba") == ["triagem"] else "busca"
        escopos = ("triagem",) if aba == "triagem" else ("geral", "estadual")
        situacao = c.leitura.situacao_execucoes(escopos)
        tipos_busca = [(t, titulo, descricao) for t, titulo, descricao in TIPOS_BUSCA
                       if estadual is not None or t not in TIPOS_BUSCA_ESTADUAIS]
        pedidos_tipo = request.query_params.getlist("tipo")
        tipo_busca = pedidos_tipo[0] if len(pedidos_tipo) == 1 and pedidos_tipo[0] in {t for t, _, _ in tipos_busca} \
            else "academico"
        entrada_baixar = c.leitura.execucoes_de_entrada(ENTRADA_BAIXAR) if aba == "busca" and tipo_busca == "baixar" else []
        entrada_classificar = (c.leitura.execucoes_de_entrada(ENTRADA_CLASSIFICAR)
                               if aba == "busca" and tipo_busca == "classificar" else [])

        return _sem_cache(
            c.pagina(
                request,
                "execucao_paga_nova.html",
                motivo=motivo,
                entrada_baixar=entrada_baixar,
                entrada_classificar=entrada_classificar,
                tipo_busca=tipo_busca,
                tipos_busca=tipos_busca,
                situacao=situacao,
                teto_execucao=_formatar_teto(cfg.teto_execucao_usd),
                teto_mensal=_formatar_teto(cfg.teto_mensal_global_usd),
                limite_texto=execucao_paga.formatar_usd(limite) if limite is not None else None,
                termos_ids=termos_ids,
                max_paginas=max_paginas,
                conjuntos=conjuntos,
                triagem=triagem,
                prompt_padrao=PE.texto_padrao(triagem.config_prompt) if triagem is not None and triagem.config_prompt is not None else None,
                teto_padrao_triagem_texto=teto_padrao_triagem_texto,
                estadual=estadual,
                ufs_estadual=ufs_estadual,
                tecnologias_estadual=tecnologias_estadual,
                perfis_estadual=perfis_estadual,
                termos_textos=termos_textos,
                aba=aba,
                consultas_livres=("usar_consultas_livres" in c.perms(request)),
            )
        )

    @c.app.post("/nova-execucao")
    async def execucao_paga_previa_view(request: Request):
        cmd_volta = None
        if not c.contexto.tem_execucao_paga():
            return _sem_cache(c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel."))

        form = await request.form()
        bloqueio = c.checar_escrita(request, form.get("csrf", ""))
        if bloqueio:
            return _sem_cache(bloqueio)

        try:
            cmd, valores = _valores_do_formulario(
                form,
                aceita_triagem=c.contexto.opcoes_triagem is not None,
                aceita_estadual=c.contexto.opcoes_estadual is not None,
            )
            cmd_volta = cmd
            prompt_cfg = c.contexto.opcoes_triagem.config_prompt if cmd == "triar-escopo" else None
            texto = _prompt_do_formulario(form) if prompt_cfg is not None else None
        except ValueError as e:
            motivos = e.erros if isinstance(e, parametros_coleta.ErroParametrosColeta) else (str(e),)
            return _render_previa(c, request, volta_cmd=cmd_volta, status=400, argumentos=None, previa=None, motivos=motivos)

        if "consultas_livres" in valores and "usar_consultas_livres" not in c.perms(request):
            return _render_previa(
                c, request, volta_cmd=cmd_volta, status=403, argumentos=None, previa=None, motivos=(M_SEM_CONSULTAS_LIVRES,)
            )

        termos_textos, conjunto_da_consulta, opcoes_busca, vigente = _vigente(c)
        try:
            if cmd == "triar-escopo":
                argumentos = parametros_coleta.comando_triagem(valores, c.contexto.opcoes_triagem)
            elif cmd == "busca-web":
                argumentos = parametros_coleta.comando_estadual("busca-web", valores, c.contexto.opcoes_estadual)
            elif cmd == "indexar-embeddings":
                argumentos = parametros_coleta.comando_indexacao(valores)
            elif cmd == "matriz-buscar-documentos":
                argumentos = parametros_coleta.comando_matriz(cmd, valores)
            elif cmd in ("pipeline-uf", "baixar", "classificar"):
                argumentos = parametros_coleta.comando_estadual(cmd, valores, c.contexto.opcoes_estadual)
            else:
                argumentos = parametros_coleta.comando_equivalente(cmd, valores, opcoes_busca)
        except ValueError as e:
            motivos = e.erros if isinstance(e, parametros_coleta.ErroParametrosColeta) else (str(e),)
            return _render_previa(c, request, volta_cmd=cmd_volta, status=400, argumentos=None, previa=None, motivos=motivos)
        if argumentos:
            cmd_volta = argumentos[0]
        if cmd in ("pipeline-uf", "classificar") and "max_custo" not in valores:
            return _render_previa(c, request, volta_cmd=cmd_volta, status=400, argumentos=None, previa=None,
                                  motivos=(M_MAX_CUSTO_OBRIGATORIO,))
        motivos_de = _execucoes_desconhecidas(c, cmd, valores)
        if motivos_de:
            return _render_previa(c, request, volta_cmd=cmd_volta, status=400, argumentos=None, previa=None, motivos=tuple(motivos_de))

        usuario = request.state.usuario
        agora_dt = datetime.now(timezone.utc)
        try:
            concessao, estado, motivo = situacao_da_concessao(c, usuario["usuario_id"], agora_dt)
        except autenticacao.ContasOcupadas:
            return _sem_cache(c.contas_ocupadas(request))

        if motivo is not None:
            return _render_previa(
                c, request, volta_cmd=cmd_volta, status=403, argumentos=argumentos, previa=None, motivos=(motivo,),
                termos=termos_textos, conjunto_da_consulta=conjunto_da_consulta,
            )

        sha = None
        if texto is not None:
            try:
                _, sha = PE.config_com_prompt(prompt_cfg, texto)
            except PE.ErroPrompt as e:
                return _render_previa(c, request, volta_cmd=cmd_volta, status=400, argumentos=None, previa=None, motivos=(str(e),))
            if sha is not None:
                argumentos = argumentos + ["--prompt", sha]

        estimar = (
            (lambda args: c.contexto.estimar_pedido(args, vigente=vigente))
            if vigente is not None and c.contexto.estimar_pedido is not None
            else c.contexto.estimar_pedido
        )
        repo = c.novo_repositorio()
        try:
            previa = execucao_paga_painel.preparar_previa(
                repo,
                argumentos=argumentos,
                estimar=estimar,
                config=c.contexto.execucao_paga,
                usuario_id=usuario["usuario_id"],
                login=usuario["login"],
                estado_concessao=estado,
                limite_concessao_usd=concessao["limite_mensal_usd"],
                agora=agora_dt.isoformat(),
                gerar_codigo=gerar_codigo,
                gerar_sal=gerar_sal,
                versao_cadastro=vigente[2] if vigente is not None else None,
            )
            prompt_sha = prompt_versao = None
            if sha is not None and previa.pedido_id is not None:
                repo.registrar_prompt_execucao(PE.validar(texto, prompt_cfg), prompt_cfg.versao, usuario["login"], agora_dt.isoformat())
                prompt_sha, prompt_versao = sha, PE.versao_efetiva(prompt_cfg.versao, sha)
        finally:
            repo.fechar()

        return _render_previa(
            c, request, volta_cmd=cmd_volta, status=200, argumentos=argumentos, previa=previa, motivos=previa.motivos,
            termos=termos_textos, conjunto_da_consulta=conjunto_da_consulta,
            prompt_sha=prompt_sha, prompt_versao=prompt_versao,
        )

    @c.app.post("/nova-execucao/listagem")
    async def execucao_paga_listagem_view(request: Request):
        """Prévia sem custo de `baixar` e `classificar`: nada é gravado, nenhum pedido é criado e a concessão não é exigida."""
        cmd_volta = None
        if not c.contexto.tem_execucao_paga() or c.contexto.listar_pedido is None:
            return _sem_cache(c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel."))

        form = await request.form()
        bloqueio = c.checar_escrita(request, form.get("csrf", ""))
        if bloqueio:
            return _sem_cache(bloqueio)

        try:
            cmd, valores = _valores_do_formulario(
                form,
                aceita_triagem=False,
                aceita_estadual=c.contexto.opcoes_estadual is not None,
            )
        except ValueError as e:
            motivos = e.erros if isinstance(e, parametros_coleta.ErroParametrosColeta) else (str(e),)
            return _render_listagem(c, request, volta_cmd=cmd_volta, status=400, motivos=motivos)
        cmd_volta = cmd
        if cmd not in ("baixar", "classificar"):
            return _render_listagem(c, request, volta_cmd=cmd_volta, status=400, motivos=(M_FORMULARIO,))
        try:
            argumentos = parametros_coleta.comando_estadual(cmd, valores, c.contexto.opcoes_estadual)
        except ValueError as e:
            motivos = e.erros if isinstance(e, parametros_coleta.ErroParametrosColeta) else (str(e),)
            return _render_listagem(c, request, volta_cmd=cmd_volta, status=400, motivos=motivos)
        if argumentos:
            cmd_volta = argumentos[0]
        motivos_de = _execucoes_desconhecidas(c, cmd, valores)
        if motivos_de:
            return _render_listagem(c, request, volta_cmd=cmd_volta, status=400, motivos=tuple(motivos_de))

        repo = c.novo_repositorio()
        try:
            listagem = c.contexto.listar_pedido(argumentos, repo)
        except ValueError as e:
            return _render_listagem(c, request, volta_cmd=cmd_volta, status=400, motivos=(str(e),))
        finally:
            repo.fechar()
        return _render_listagem(c, request, volta_cmd=cmd_volta, status=200, cmd=cmd, argumentos=argumentos, listagem=listagem)

    @c.app.post("/execucoes-pagas/confirmar")
    async def execucao_paga_confirmacao_view(request: Request):
        if not c.contexto.tem_execucao_paga():
            return _sem_cache(c.erro(request, 404, "Página não encontrada", "O endereço não existe neste painel."))

        form = await request.form()
        bloqueio = c.checar_escrita(request, form.get("csrf", ""))
        if bloqueio:
            return _sem_cache(bloqueio)

        try:
            pedido_id, codigo_digitado = _confirmacao_do_formulario(form)
        except ValueError:
            return _render_confirmacao(
                c,
                request,
                status=400,
                resultado=None,
                motivos=(M_CONFIRMACAO_INVALIDA,),
                pedido_id=None,
            )

        usuario = request.state.usuario
        agora_dt = datetime.now(timezone.utc)
        try:
            concessao, estado, motivo = situacao_da_concessao(c, usuario["usuario_id"], agora_dt)
        except autenticacao.ContasOcupadas:
            return _sem_cache(c.contas_ocupadas(request))

        if motivo is not None:
            return _render_confirmacao(
                c,
                request,
                status=403,
                resultado=None,
                motivos=(motivo,),
                pedido_id=pedido_id,
            )

        repo = c.novo_repositorio()
        try:
            if "usar_consultas_livres" not in c.perms(request) and _pedido_tem_consultas_livres(
                repo.pedido_execucao_paga(pedido_id), usuario["usuario_id"]
            ):
                return _render_confirmacao(
                    c,
                    request,
                    status=403,
                    resultado=None,
                    motivos=(M_SEM_CONSULTAS_LIVRES,),
                    pedido_id=pedido_id,
                )
            conf = execucao_paga_painel.confirmar_e_disparar(
                repo,
                c.executor,
                pedido_id=pedido_id,
                usuario_id=usuario["usuario_id"],
                digitado=codigo_digitado,
                agora=agora_dt.isoformat(),
                config=c.contexto.execucao_paga,
                estado_concessao=estado,
                limite_concessao_usd=concessao["limite_mensal_usd"],
            )
        finally:
            repo.fechar()

        return _render_confirmacao(
            c,
            request,
            status=200,
            resultado=conf.resultado,
            motivos=conf.motivos,
            pedido_id=pedido_id,
        )
