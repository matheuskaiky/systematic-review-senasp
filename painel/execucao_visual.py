"""Página da execução em linguagem simples (UX-57): a frase e as etapas por tipo de comando, e a situação da execução.
Funções puras: os números e as palavras no singular ou no plural vêm de `painel.formatacao`."""
from painel import formatacao as fmt, graficos
from painel.rotulos_escopo import CATEGORIAS, ESCOPOS

FAMILIAS = ("busca-web", "baixar", "classificar", "pipeline-uf", "tudo", "academico", "buscar-literatura", "triar-escopo",
            "matriz-buscar-documentos", "matriz-preencher", "matriz-metadados", "indexar-embeddings")
MAXIMO = 10 ** 15


def familia(comando) -> str:
    """O tipo da execução, pela primeira palavra do comando gravado; o que não é conhecido vira "outro"."""
    if not isinstance(comando, str):
        return "outro"
    partes = comando.split()
    primeira = partes[0] if partes else ""
    return primeira if primeira in FAMILIAS else "outro"


NOMES_DO_TIPO = {
    "busca-web": "Pesquisa na web sobre as secretarias",
    "baixar": "Download das páginas encontradas",
    "classificar": "Leitura das páginas pelo modelo de IA",
    "pipeline-uf": "Busca, download e leitura por estado",
    "tudo": "Busca, download e leitura por estado",
    "academico": "Busca de artigos no Google Acadêmico",
    "buscar-literatura": "Busca de textos sobre o tema na web",
    "triar-escopo": "Triagem de títulos e resumos pelo modelo de IA",
    "matriz-buscar-documentos": "Busca do texto completo dos artigos",
    "matriz-preencher": "Preenchimento da matriz de revisão pelo modelo de IA",
    "matriz-metadados": "Busca do DOI e do resumo dos artigos",
    "indexar-embeddings": "Preparação da busca por semelhança",
    "outro": "Outra execução",
}


def nome_do_tipo(comando) -> str:
    """O nome do tipo da execução, em palavras simples (o de familia(comando))."""
    return NOMES_DO_TIPO[familia(comando)]


def _n(d, chave):
    """Um número lido do banco: só um inteiro (não booleano) de 0 a 10**15 vale; o resto conta zero."""
    v = d.get(chave)
    return v if type(v) is int and 0 <= v <= MAXIMO else 0


def historia(comando, status, funil, resumo, metricas) -> dict:
    """A frase e as etapas da execução. A frase muda só pelo estado (até agora, antes de parar); as etapas, nunca."""
    f = funil if isinstance(funil, dict) else {}
    r = resumo if isinstance(resumo, dict) else {}
    m = metricas if isinstance(metricas, dict) else {}
    fam = familia(comando)
    if fam == "busca-web":
        a, b, c = _n(f, "consultas_web_ok"), _n(f, "resultados"), _n(f, "urls_unicas")
        frase = (f"Pesquisou na web {fmt.numero(a)} {fmt.pl(a, 'vez', 'vezes')} e trouxe {fmt.numero(b)} "
                 f"{fmt.pl(b, 'resultado', 'resultados')}, de {fmt.numero(c)} {fmt.pl(c, 'endereço diferente', 'endereços diferentes')}.")
        etapas = [("Pesquisas na web", a), ("Resultados", b), ("Endereços diferentes", c)]
    elif fam == "baixar":
        a, b, c = _n(f, "pares_url_uf_selecionados"), _n(f, "paginas_baixadas"), _n(f, "paginas_com_texto")
        frase = (f"Escolheu {fmt.numero(a)} {fmt.pl(a, 'página', 'páginas')} para baixar e conseguiu ler o texto de "
                 f"{fmt.numero(c)}.")
        etapas = [("Páginas escolhidas", a), ("Páginas baixadas", b), ("Páginas com texto", c)]
    elif fam == "classificar":
        a, b, c, d = _n(f, "classificacoes"), _n(f, "achados"), _n(f, "achados_evidencia_ok"), _n(f, "achados_verificados")
        frase = (f"O modelo de IA leu {fmt.numero(a)} {fmt.pl(a, 'página', 'páginas')} e encontrou {fmt.numero(b)} "
                 f"{fmt.pl(b, 'sinal', 'sinais')} de uso de IA; {fmt.numero(d)} "
                 f"{fmt.pl(d, 'já foi conferido', 'já foram conferidos')} por pessoas.")
        etapas = [("Páginas lidas pelo modelo", a), ("Sinais de uso de IA", b), ("Trecho conferido no texto", c),
                  ("Conferidos por pessoas", d)]
    elif fam in ("pipeline-uf", "tudo"):
        a, p, b, e, d = (_n(f, "consultas_web_ok"), _n(f, "paginas_com_texto"), _n(f, "achados"), _n(r, "ufs_com_achados"),
                         _n(f, "achados_verificados"))
        frase = (f"Pesquisou na web, leu {fmt.numero(p)} {fmt.pl(p, 'página', 'páginas')} e encontrou {fmt.numero(b)} "
                 f"{fmt.pl(b, 'sinal', 'sinais')} de uso de IA em {fmt.numero(e)} {fmt.pl(e, 'estado', 'estados')}.")
        etapas = [("Pesquisas na web", a), ("Páginas com texto", p), ("Sinais de uso de IA", b), ("Estados com sinais", e),
                  ("Conferidos por pessoas", d)]
    elif fam == "academico":
        a, b = _n(r, "artigos_retornados"), _n(r, "artigos_novos")
        frase = (f"Buscou artigos no Google Acadêmico e trouxe {fmt.numero(a)} {fmt.pl(a, 'resultado', 'resultados')}; "
                 f"{fmt.numero(b)} {fmt.pl(b, 'artigo novo', 'artigos novos')} para a revisão.")
        etapas = [("Resultados", a), ("Artigos novos", b)]
    elif fam == "buscar-literatura":
        a, b = _n(r, "referencias_retornadas"), _n(r, "referencias_distintas")
        frase = (f"Buscou textos sobre o tema na web e trouxe {fmt.numero(a)} {fmt.pl(a, 'resultado', 'resultados')}, de "
                 f"{fmt.numero(b)} {fmt.pl(b, 'documento diferente', 'documentos diferentes')}.")
        etapas = [("Resultados", a), ("Documentos diferentes", b)]
    elif fam == "triar-escopo":
        a, b, c, d = _n(r, "triados"), _n(r, "elegiveis"), _n(r, "quarentena"), _n(r, "excluidos")
        frase = (f"O modelo de IA leu {fmt.numero(a)} {fmt.pl(a, 'título e resumo', 'títulos e resumos')} e separou "
                 f"{fmt.numero(b)} dentro do tema, {fmt.numero(c)} em dúvida e {fmt.numero(d)} fora do tema.")
        etapas = [("Lidos pelo modelo", a), ("Dentro do tema", b), ("Em dúvida", c), ("Fora do tema", d)]
    elif fam == "matriz-buscar-documentos":
        a, b = _n(m, "chamadas"), _n(r, "documentos")
        frase = (f"Procurou o texto completo dos artigos e guardou {fmt.numero(b)} {fmt.pl(b, 'documento', 'documentos')}.")
        etapas = [("Chamadas feitas", a), ("Documentos guardados", b)]
    elif fam == "matriz-preencher":
        a, b = _n(m, "chamadas"), _n(r, "celulas")
        frase = (f"O modelo de IA leu os documentos e preencheu campos da matriz de revisão; {fmt.numero(b)} "
                 f"{fmt.pl(b, 'ainda guarda', 'ainda guardam')} o valor desta execução.")
        etapas = [("Chamadas ao modelo", a), ("Campos com o valor desta execução", b)]
    else:
        a, b = _n(m, "chamadas"), _n(m, "sucesso")
        frase = (f"Fez {fmt.numero(a)} {fmt.pl(a, 'chamada', 'chamadas')} a serviços externos; {fmt.numero(b)} "
                 f"{fmt.pl(b, 'deu certo', 'deram certo')}.")
        etapas = [("Chamadas", a), ("Deram certo", b)]
    if status == "em_andamento":
        frase = "Até agora, " + frase[:1].lower() + frase[1:]
    elif status in ("falhou", "interrompida"):
        frase = "Antes de parar, " + frase[:1].lower() + frase[1:]
    return {"frase": frase, "etapas": [{"rotulo": rotulo, "valor": valor} for rotulo, valor in etapas]}


def situacao(status, iniciado_em, finalizado_em) -> str:
    """Uma linha sobre o estado e a data da execução."""
    if status == "concluida":
        return f"Concluída em {fmt.data_hora(finalizado_em)}."
    if status == "em_andamento":
        return f"Em andamento desde {fmt.data_hora(iniciado_em)}. Esta página se atualiza sozinha a cada 5 segundos."
    if status == "falhou":
        return f"Parou antes do fim em {fmt.data_hora(finalizado_em)}."
    if status == "interrompida":
        return f"Parou antes do fim em {fmt.data_hora(iniciado_em)}."
    return f"Situação: {status}."


DESTINOS_TRIAGEM = (("elegivel", "be-conf", "Dentro do tema"), ("quarentena", "be-duvida", "Em dúvida"),
                    ("excluido", "be-desc", "Fora do tema"))
CONFIANCA_TRIAGEM = {"alta": "confiança alta", "media": "confiança média", "baixa": "confiança baixa"}


def _lista(valor):
    return valor if isinstance(valor, list) else []


def _rotulo_motivo(chave):
    """O motivo de saída em palavras simples; sem motivo vira "sem motivo informado"; desconhecido fica como está."""
    if not isinstance(chave, str) or not chave:
        return "sem motivo informado"
    return CATEGORIAS.get(chave, chave)


def _item_triagem(i):
    """Um exemplo da triagem: título, frase do modelo, confiança e motivo em palavras simples."""
    confianca = i.get("confianca")
    motivo = i.get("motivo")
    return {"tipo": i.get("tipo"), "id": i.get("id"), "titulo": i.get("titulo"),
            "frase": i.get("justificativa") if isinstance(i.get("justificativa"), str) else "",
            "confianca": CONFIANCA_TRIAGEM.get(confianca, "") if isinstance(confianca, str) else "",
            "motivo": CATEGORIAS.get(motivo, motivo) if isinstance(motivo, str) and motivo else ""}


def triagem(resumo, recortes) -> dict:
    """O modelo da página da triagem: a barra dos três destinos, o aviso e o próximo passo, os motivos de saída, os temas
    das que ficaram (eixo, recorte, Brasil ou exterior) e os exemplos de cada destino. Valor inválido conta zero."""
    r = resumo if isinstance(resumo, dict) else {}
    destinos = r.get("destinos") if isinstance(r.get("destinos"), dict) else {}
    contagem = {chave: _n(destinos, chave) for chave, _, _ in DESTINOS_TRIAGEM}
    nao = _n(r, "nao_conferidas")
    quarentena = contagem["quarentena"]
    recortes = recortes if isinstance(recortes, dict) else {}
    exemplos = r.get("exemplos") if isinstance(r.get("exemplos"), dict) else {}
    return {
        "barra": [(contagem[chave], classe, rotulo) for chave, classe, rotulo in DESTINOS_TRIAGEM],
        "total": sum(contagem.values()),
        "aviso": "" if nao == 0 else (f"{fmt.numero(nao)} {fmt.pl(nao, 'resposta do modelo não passou', 'respostas do modelo não passaram')}"
                                      " na conferência automática."),
        "proximo": "" if quarentena == 0 else (f"{fmt.numero(quarentena)} {fmt.pl(quarentena, 'item em dúvida aguarda', 'itens em dúvida aguardam')}"
                                               " a decisão de uma pessoa."),
        "motivos": [(_rotulo_motivo(m.get("chave")), _n(m, "n")) for m in _lista(r.get("motivos")) if isinstance(m, dict)],
        "eixos": [(e.get("chave"), _n(e, "n")) for e in _lista(r.get("eixos")) if isinstance(e, dict)],
        "recortes": [(recortes.get(c.get("chave"), c.get("chave")), _n(c, "n")) for c in _lista(r.get("recortes")) if isinstance(c, dict)],
        "escopos": [(ESCOPOS.get(e.get("chave"), e.get("chave")), _n(e, "n")) for e in _lista(r.get("escopos")) if isinstance(e, dict)],
        "exemplos": [{"chave": chave, "nome": rotulo, "n": contagem[chave],
                      "itens": [_item_triagem(i) for i in _lista(exemplos.get(chave)) if isinstance(i, dict)]}
                     for chave, _, rotulo in DESTINOS_TRIAGEM],
    }


def busca(resumo, textos) -> dict:
    """O modelo da página de uma busca (UX-57e): uma barra por termo, a linha de contagens e o próximo passo.
    Rótulo = código e texto quando o texto existe; valor inválido conta zero."""
    r = resumo if isinstance(resumo, dict) else {}
    textos = textos if isinstance(textos, dict) else {}
    termos = r.get("termos") if isinstance(r.get("termos"), list) else []
    barras = []
    for t in termos:
        if not isinstance(t, dict):
            continue
        codigo = t.get("codigo")
        if type(codigo) is not str or not codigo:
            continue
        texto = textos.get(codigo)
        rotulo = f"{codigo} · {texto.strip()}" if isinstance(texto, str) and texto.strip() else codigo
        barras.append((rotulo, _n(t, "n")))
    d, n, j, s = _n(r, "distintas"), _n(r, "novas"), _n(r, "ja_vistas"), _n(r, "sem_triagem")
    if d == 0:
        return {"barras": barras, "linha": "", "proximo": ""}
    linha = (f"Obras distintas: {fmt.numero(d)} · novas nesta execução: {fmt.numero(n)} · "
             f"já vistas em buscas anteriores: {fmt.numero(j)}")
    if s > 0:
        proximo = f"{fmt.numero(s)} {fmt.pl(s, 'obra desta busca aguarda', 'obras desta busca aguardam')} a triagem do modelo."
    else:
        proximo = "Todas as obras desta busca já passaram pela triagem do modelo."
    return {"barras": barras, "linha": linha, "proximo": proximo}


def leitura(resumo, ufs, tecnologias) -> dict:
    """O modelo da página da leitura: o mapa dos estados lidos (a regra da página Estados), as tecnologias, quão confiável é,
    os exemplos por estado e o próximo passo. Valor inválido conta zero."""
    r = resumo if isinstance(resumo, dict) else {}
    ufs = ufs if isinstance(ufs, dict) else {}
    tecnologias = tecnologias if isinstance(tecnologias, dict) else {}
    exemplos = r.get("exemplos") if isinstance(r.get("exemplos"), dict) else {}
    por_uf = [p for p in _lista(r.get("por_uf")) if isinstance(p, dict) and isinstance(p.get("uf"), str)]
    linhas = {uf: {"uf": uf, "n_achados": 0, "n_confirmados": 0}
              for uf in _lista(r.get("ufs_lidas")) if isinstance(uf, str)}
    for p in por_uf:
        linhas[p["uf"]] = {"uf": p["uf"], "n_achados": _n(p, "n"), "n_confirmados": _n(p, "confirmados")}
    tecs = [(tecnologias.get(t["chave"], t["chave"]), _n(t, "n")) for t in _lista(r.get("tecnologias"))
            if isinstance(t, dict) and isinstance(t.get("chave"), str) and t["chave"]]
    grupos = []
    for p in sorted(por_uf, key=lambda p: (-_n(p, "n"), p["uf"])):
        itens = []
        for i in _lista(exemplos.get(p["uf"])):
            if not isinstance(i, dict):
                continue
            tec = i.get("tecnologia")
            url = i.get("url")
            cidade = i.get("cidade")
            itens.append({"id": i.get("id"),
                          "tecnologia": tecnologias.get(tec, tec) if isinstance(tec, str) else "",
                          "trecho": i.get("trecho") if isinstance(i.get("trecho"), str) else "",
                          "url": url if isinstance(url, str) and url.startswith(("http://", "https://")) else "",
                          "oficial": bool(i.get("oficial")),
                          "cidade": cidade.strip() if isinstance(cidade, str) else ""})
        grupos.append({"uf": p["uf"], "nome": ufs.get(p["uf"], p["uf"]), "n": _n(p, "n"), "itens": itens})
    n, ev = _n(r, "n"), _n(r, "evidencia_ok")
    v, c = _n(r, "verificados"), _n(r, "confirmados")
    confianca = "" if n == 0 else (
        f"Em {fmt.numero(ev)} dos {fmt.numero(n)} {fmt.pl(n, 'sinal', 'sinais')}, o trecho citado pelo modelo foi encontrado na página. "
        f"{fmt.numero(v)} {fmt.pl(v, 'já foi conferido', 'já foram conferidos')} por pessoas; "
        f"{fmt.numero(c)} {fmt.pl(c, 'foi confirmado', 'foram confirmados')}.")
    pendentes = n - v
    proximo = (f"{fmt.numero(pendentes)} {fmt.pl(pendentes, 'sinal aguarda', 'sinais aguardam')} a conferência de uma pessoa."
               if pendentes > 0 else "")
    return {"mapa": graficos.estados_do_mapa(list(linhas.values())), "tecnologias": tecs, "confianca": confianca,
            "grupos": grupos, "proximo": proximo}
