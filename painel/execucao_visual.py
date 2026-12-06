"""Página da execução em linguagem simples (UX-57): a frase e as etapas por tipo de comando, e a situação da execução.
Funções puras: os números e as palavras no singular ou no plural vêm de `painel.formatacao`."""
from painel import formatacao as fmt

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
