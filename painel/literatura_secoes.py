"""Dados das seções da literatura (anos, artigos mais citados, buscas manuais, termos em comum), usados pela página Literatura e pela aba Literatura de Análises."""
from painel.graficos import colunas, mapa_de_calor


def montar(leitura, termos) -> dict:
    """Lê os dados da literatura uma vez e monta o gráfico anual e o mapa de calor entre termos."""
    d = leitura.literatura()
    anos = [(str(l["ano"]), l["n_artigos"]) for l in d["por_ano"]]
    grafico_anos = colunas(
        anos,
        "Artigos por ano",
        "Quantidade de artigos únicos encontrados, por ano de publicação",
        "ano",
        "artigos",
    )
    lista_termos = [l["termo_id"] for l in d["por_termo"]]
    valores = {(l["termo_a"], l["termo_b"]): l["n_em_comum"] for l in d["sobreposicao"]}
    valores.update({(l["termo_id"], l["termo_id"]): l["n_artigos"] for l in d["por_termo"]})
    do_cadastro = leitura.textos_dos_termos(lista_termos)
    legenda, dicas = [], {}
    for t in lista_termos:
        cadastro = do_cadastro.get(t)
        texto = cadastro.strip() if isinstance(cadastro, str) else ""
        if not texto:
            configurado = termos.get(t)
            texto = configurado.strip() if isinstance(configurado, str) else ""
        if texto:
            dicas[t] = texto
        legenda.append({"codigo": t, "texto": texto or "sem texto cadastrado"})
    calor = mapa_de_calor(
        lista_termos,
        valores,
        "Artigos em comum entre termos",
        "Cada célula é o número de artigos encontrados pelos dois termos",
        dicas,
    )
    return {"d": d, "grafico_anos": grafico_anos, "calor": calor, "legenda_termos": legenda}
